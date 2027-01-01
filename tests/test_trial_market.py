"""Regression tests for OKX monthly discovery and the Windows trial cache."""
import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock
from urllib.parse import parse_qs, urlsplit

from tools.windows import trial_market as trial

history = trial.history
ZONE = timezone(timedelta(hours=8))


def ms(year, month, day):
    return int(datetime(year, month, day, tzinfo=ZONE).timestamp()) * 1000


class RetryTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.end = ms(2026, 12, 31) // history.DAY_MS * history.DAY_MS
        cls.enterClassContext(mock.patch.object(trial.time, "time", return_value=cls.end // 1000))
        base = Path(cls.enterClassContext(TemporaryDirectory()))
        trial.prepare(SimpleNamespace(work_dir=base / "work", ctx=dict), offline=True)
        cls.archive = base / "history"

    def copy_archive(self, omit=None):
        root = Path(self.enterContext(TemporaryDirectory()))
        shutil.copytree(self.archive, root / "history", ignore=shutil.ignore_patterns(omit) if omit else None)
        return SimpleNamespace(work_dir=root / "work", ctx=mock.Mock(return_value={}))

    def repaired(self, runtime, symbol):
        with mock.patch.object(trial, "fake_get", wraps=trial.fake_get) as network:
            try:
                trial.prepare(runtime, offline=True)
            except Exception as exc:
                self.fail(f"{symbol} retry: {type(exc).__name__}, public requests={network.call_count}")
        instruments = [parse_qs(u.query)["instId"][0] for call in network.call_args_list
                       if (u := urlsplit(call.args[0])).path == history.INSTRUMENTS_PATH]
        self.assertEqual(instruments, [symbol])
        directory = runtime.work_dir.parent / "history" / symbol
        self.assertTrue(history.verify_existing_dir(directory, self.end))
        for csv in (self.archive / symbol).glob("*.csv"):
            self.assertEqual((directory / csv.name).read_bytes(), csv.read_bytes())
        self.assertFalse(list((directory.parent / ".staging").glob("*.json")))
        self.assertIsNone(trial._market_activation_error(runtime.ctx()["market_store"]))

    def test_missing_candle_or_early_empty_page_recovers_same_day(self):
        original = trial.fake_get
        for symbol, empty in [("BTC-USDT", False), ("ETH-USDT-SWAP", False), ("BTC-USDT", True)]:
            with self.subTest(symbol=symbol, empty=empty):
                runtime = self.copy_archive(omit=symbol)
                pages = 0

                def incomplete(url):
                    nonlocal pages
                    status, data = original(url)
                    if urlsplit(url).path == history.CANDLES_PATH:
                        pages += 1
                        if pages == 11:
                            reply = json.loads(data)
                            if empty:
                                reply["data"] = []
                            else:
                                reply["data"].pop(50)
                            data = json.dumps(reply).encode()
                    return status, data

                with mock.patch.object(trial, "fake_get", incomplete), self.assertRaises(ValueError):
                    trial.prepare(runtime, offline=True)
                self.assertNotIn("market_store", runtime.ctx())
                self.repaired(runtime, symbol)

    def test_truncated_or_unreadable_csv_is_replaced_before_loading(self):
        for symbol, name, data in [
            ("ETH-USDT-SWAP", "candles_4h.csv", b"open_time_ms,open,high,low,close\n1767139200000,10000"),
            ("BTC-USDT-SWAP", "funding_full.csv", b"funding_time_ms,funding_rate,source\n1767139200000,"),
            ("LINK-USDT", "candles_4h.csv", b"\xff\xfe\x00"),
        ]:
            with self.subTest(name=name, symbol=symbol):
                runtime = self.copy_archive()
                (runtime.work_dir.parent / "history" / symbol / name).write_bytes(data)
                self.repaired(runtime, symbol)

    def test_last_manifest_interruption_finishes_on_retry(self):
        runtime = self.copy_archive(omit="LINK-USDT")
        write = history._atomic_write_json

        def interrupt(path, data):
            if path.name == "manifest.json" and path.parent.name == "LINK-USDT":
                raise OSError("interrupted")
            write(path, data)

        with mock.patch.object(history, "_atomic_write_json", interrupt), self.assertRaises(OSError):
            trial.prepare(runtime, offline=True)
        self.repaired(runtime, "LINK-USDT")

    def test_gap_saved_before_funding_interruption_must_not_survive_retry(self):
        runtime = self.copy_archive(omit="ETH-USDT-SWAP")
        original = trial.fake_get

        def incomplete(url):
            status, data = original(url)
            if urlsplit(url).path == history.CANDLES_PATH:
                reply = json.loads(data)
                reply["data"].pop(50)
                data = json.dumps(reply).encode()
            return status, data

        with mock.patch.object(trial, "fake_get", incomplete), mock.patch.object(
            history, "fetch_funding_full", side_effect=history.FetchError("interrupted")
        ), self.assertRaises((history.FetchError, ValueError)):
            trial.prepare(runtime, offline=True)
        self.repaired(runtime, "ETH-USDT-SWAP")

    def test_final_csv_with_valid_digest_but_truncated_last_value(self):
        runtime = self.copy_archive()
        directory = runtime.work_dir.parent / "history" / "ETH-USDT-SWAP"
        csv = directory / "candles_4h.csv"
        csv.write_bytes(csv.read_bytes().rsplit(b",", 1)[0])
        path = directory / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest["files"][csv.name] = history.sha256_file(csv)
        path.write_text(json.dumps(manifest))
        self.repaired(runtime, directory.name)

    def test_invalid_manifest_cannot_be_reused(self):
        for data in (b"[]", b"\xff\xfe\x00", json.dumps({"end_ms": self.end, "files": {}}).encode()):
            with self.subTest(data=data):
                runtime = self.copy_archive()
                directory = runtime.work_dir.parent / "history" / "BTC-USDT-SWAP"
                (directory / "manifest.json").write_bytes(data)
                self.assertFalse(history.verify_existing_dir(directory, self.end))
                self.repaired(runtime, directory.name)

    def test_transient_replace_lock_retried_and_final_file_synced(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "candles_4h.csv"
        replace = history.os.replace
        events = []

        def locked_once(src, dst):
            events.append("replace")
            if events.count("replace") == 1:
                raise PermissionError
            replace(src, dst)

        with mock.patch.object(history.os, "replace", locked_once), \
                mock.patch.object(history.os, "fsync", side_effect=lambda _: events.append("sync")), \
                mock.patch.object(history.time, "sleep") as wait:
            history._atomic_write_text(path, "complete")
        self.assertEqual(path.read_text(), "complete")
        self.assertEqual(events, ["sync", "replace", "replace"])
        self.assertEqual(wait.call_count, 1)

    def test_persistent_lock_gives_up_without_replacing_previous_file(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "manifest.json"
        path.write_text("original")
        with mock.patch.object(history.os, "replace", side_effect=PermissionError) as replace, \
                mock.patch.object(history.time, "sleep") as wait, self.assertRaises(PermissionError):
            history._atomic_write_text(path, "new")
        self.assertGreater(replace.call_count, 1)
        self.assertLessEqual(sum(c.args[0] for c in wait.call_args_list), 5)
        self.assertEqual(path.read_text(), "original")


class TrialMarketTests(TestCase):
    def test_reopen_partial_archive_resumes_next_page_without_repeating_btc(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        end = ms(2026, 12, 31) // history.DAY_MS * history.DAY_MS
        self.enterContext(mock.patch.object(trial.time, "time", return_value=end // 1000))
        original = trial.fake_get
        pages = []

        def interrupted(url):
            parts = urlsplit(url)
            if parts.path == history.CANDLES_PATH:
                params = parse_qs(parts.query)
                pages.append((params["instId"][0], int(params["after"][0])))
                if len(pages) == 24 + 13:
                    raise history.FetchError("interrupted")
            return original(url)

        with mock.patch.object(trial, "fake_get", interrupted):
            with self.assertRaisesRegex(history.FetchError, "interrupted"):
                trial.prepare(SimpleNamespace(work_dir=root / "work"), offline=True)
            missing_page = pages[-1]
            self.assertEqual(missing_page, ("ETH-USDT-SWAP", end - 1200 * history.BAR_MS["4H"]))
            ctx = {}
            trial.prepare(SimpleNamespace(work_dir=root / "work", ctx=lambda: ctx), offline=True)
        self.assertEqual(pages[37], missing_page)
        self.assertEqual(len(set(pages)), 13 * 24)
        self.assertEqual(len(pages), 13 * 24 + 1)
        self.assertIsNone(trial._market_activation_error(ctx["market_store"]))

    def test_interrupted_funding_reuses_completed_candles(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        runtime = SimpleNamespace(work_dir=root / "work", ctx=dict)
        original = trial.fake_get
        with mock.patch.object(history, "fetch_funding_full", side_effect=history.FetchError("interrupted")):
            with self.assertRaisesRegex(history.FetchError, "interrupted"):
                trial.prepare(runtime, offline=True)

        def retry(url):
            if urlsplit(url).path == history.CANDLES_PATH:
                self.fail("already downloaded the first contract's candles")
            return original(url)

        with mock.patch.object(trial, "fake_get", retry), mock.patch.object(
            history, "fetch_funding_full", side_effect=history.FetchError("funding retried")
        ):
            with self.assertRaisesRegex(history.FetchError, "funding retried"):
                trial.prepare(runtime, offline=True)

    def test_changed_window_or_damaged_checkpoint_restarts_at_end(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "bars.json"
        step = history.BAR_MS["4H"]
        end = ms(2026, 12, 31)
        client = history.PacedClient(opener=trial.fake_get, sleep=lambda _: None)

        def fetch(start):
            return history.fetch_candles_resumable(client, "BTC-USDT-SWAP", "4H", start, end, path,
                                                   checkpoint_pages=1)[0]

        self.assertEqual(len(fetch(end - 100 * step)), 100)
        self.assertEqual(len(fetch(end - 50 * step)), 50)
        for damage in ('{"rows":', path.read_text(encoding="utf-8").replace('"cursor": ', '"cursor": 9')):
            with self.subTest(damage=damage[:20]):
                path.write_text(damage, encoding="utf-8")
                before = client.requests
                self.assertEqual(len(fetch(end - 50 * step)), 50)
                self.assertEqual(client.requests, before + 1)

    def test_monthly_discovery_when_end_day_precedes_start_day(self):
        # OKX omits the first month when counting backwards from an earlier
        # day of the month. Use a leap year and span multiple requests.
        start, end = ms(2024, 2, 20), ms(2025, 3, 5)
        events = [ms(2024, 2, 1), start, ms(2024, 2, 29), ms(2024, 10, 1),
                  ms(2025, 3, 1), end]
        client = mock.Mock()

        def api(path, params):
            if path == history.FUNDING_PATH:
                return []
            self.assertEqual(path, history.MDH_PATH)
            lo, hi = (datetime.fromtimestamp(int(params[k]) // 1000, ZONE) for k in ("begin", "end"))
            self.assertLessEqual((hi.year - lo.year) * 12 + hi.month - lo.month, 9)
            groups = []
            for month in ("2024-02", "2024-10", "2025-03"):
                if lo.strftime("%Y-%m") <= month <= hi.strftime("%Y-%m"):
                    if month == lo.strftime("%Y-%m") and hi.day < lo.day:
                        continue
                    groups.append({"filename": month, "url": month})
            return [{"details": [{"instFamily": "BTC-USDT", "groupDetails": groups}]}]

        def parse(month, symbol):
            return [(t, "0.0001") for t in events
                    if datetime.fromtimestamp(t // 1000, ZONE).strftime("%Y-%m") == month]

        client.get_api.side_effect = api
        client.get_static_zip.side_effect = lambda url: url
        with mock.patch.object(history, "_parse_zip_funding", side_effect=parse):
            rows = history.fetch_funding_full(client, "BTC-USDT-SWAP", start, end)
        self.assertEqual([row[0] for row in rows], events[1:-1])

    def test_retry_repairs_hash_valid_archive_missing_first_month(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        ctx = {}
        runtime = SimpleNamespace(work_dir=root / "work", ctx=lambda: ctx)
        end = ms(2025, 3, 5) // history.DAY_MS * history.DAY_MS
        self.enterContext(mock.patch.object(trial.time, "time", return_value=end // 1000))
        # Produce an R2-style archive: good hashes but a gap before the first fee.
        original = history.fetch_funding_full

        def omit_first_month(client, symbol, start, stop):
            if symbol == "BTC-USDT-SWAP":
                start += 26 * history.DAY_MS
            return original(client, symbol, start, stop)

        with mock.patch.object(history, "fetch_funding_full", side_effect=omit_first_month):
            with self.assertRaisesRegex(ValueError, "Incomplete market history"):
                trial.prepare(runtime, offline=True)
        self.assertTrue(history.verify_existing_dir(root / "history/BTC-USDT-SWAP", end))
        trial.prepare(runtime, offline=True)
        self.assertIsNone(trial._market_activation_error(ctx["market_store"]))
