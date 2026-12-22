"""tools/shadow_archive_update.py: append-only daily refresh of the shadow-follow archive (offline, fake OKX)."""

from __future__ import annotations

import contextlib
from decimal import Decimal
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

from shadow_archive_fixture import DAY, END_MS, H4, H8, drop_rows, rows, write_archive

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "tools") not in sys.path:
    sys.path.insert(0, str(REPO / "tools"))

import fetch_okx_multi_research as okx
import shadow_archive_update as tool

from catos.v2_shadow_bridge import V2ShadowSignalProvider
from catos_lite.process_lock import SingleInstanceLock
from catos_lite.shadow_follow import ShadowFollowEngine, ShadowSlotConfig

D = Decimal
MINUTE = 60_000
GAP = 21 * DAY  # the real archive stopped 21 days before this tool was written
OLD_END = END_MS - GAP
NOW = END_MS + 10 * MINUTE
BTC, SOL, SPOT = "BTC-USDT-SWAP", "SOL-USDT-SWAP", "BTC-USDT"


class FakeOKX:
    """Serves the full archive through the two public endpoints, newest first, 100 rows a page."""

    def __init__(self, full: Path) -> None:
        self.full = full
        self.now_ms = NOW
        self.calls: list[tuple[str, str]] = []
        self.slept = 0.0
        self.unclosed: set[int] = set()
        self.hidden: set[tuple[str, int]] = set()  # (instrument, timestamp) OKX does not return
        self.funding_from = 0
        self.changed: dict[tuple[str, str, int], str] = {}  # (instrument, file, timestamp) -> other value
        self.down = False
        self._rows: dict[tuple[str, str], dict[int, dict[str, str]]] = {}

    def client(self) -> okx.PacedClient:
        clock = [0.0]

        def sleep(seconds: float) -> None:
            clock[0] += seconds
            self.slept += seconds

        return okx.PacedClient(opener=self, clock=lambda: clock[0], sleep=sleep)

    def series(self, inst: str, name: str) -> dict[int, dict[str, str]]:
        source = inst if inst.endswith("-SWAP") else f"{inst}-SWAP"
        if (source, name) not in self._rows:
            self._rows[(source, name)] = rows(self.full, source, name)
        return {ts: r for ts, r in self._rows[(source, name)].items() if (inst, ts) not in self.hidden}

    def __call__(self, url: str) -> tuple[int, bytes]:
        if self.down:
            raise OSError("no network")
        parts, q = urlparse(url), {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        inst, after = q["instId"], int(q["after"])
        self.calls.append((parts.path, inst))
        if parts.path == okx.CANDLES_PATH:
            data = [
                [str(ts), r["open"], r["high"], r["low"], self.changed.get((inst, tool.CANDLES, ts), r["close"]), "1", "1", "1",
                 "0" if ts in self.unclosed else "1"]
                for ts, r in sorted(self.series(inst, tool.CANDLES).items(), reverse=True)
                if ts < after and ts <= self.now_ms
            ]
        elif parts.path == okx.FUNDING_PATH:
            data = [
                {"fundingTime": str(ts), "realizedRate": self.changed.get((inst, tool.FUNDING, ts), r["funding_rate"])}
                for ts, r in sorted(self.series(inst, tool.FUNDING).items(), reverse=True)
                if self.funding_from <= ts < after and ts <= self.now_ms
            ]
        else:
            raise AssertionError(f"unexpected endpoint {parts.path}")
        return 200, json.dumps({"code": "0", "data": data[: int(q["limit"])]}).encode()


def write_manifest(folder: Path) -> None:
    names = [n for n in (tool.CANDLES, tool.FUNDING) if (folder / n).is_file()]
    first = int((folder / tool.CANDLES).read_text("utf-8").splitlines()[1].split(",")[0])
    manifest = {
        "inst_id": folder.name, "bar": "4H", "actual_start_ms": first, "end_ms": 0,
        "files": {n: okx.sha256_file(folder / n) for n in names},
    }
    (folder / "manifest.json").write_text(json.dumps(manifest), "utf-8")


class ArchiveUpdateCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.full = write_archive(Path(cls._tmp.name) / "full")
        cls.old = Path(shutil.copytree(cls.full, Path(cls._tmp.name) / "old"))
        for sym in okx.DEFAULT_SWAPS:
            drop_rows(cls.old, sym, tool.CANDLES, lambda ts: ts >= OLD_END)
            drop_rows(cls.old, sym, tool.FUNDING, lambda ts: ts >= OLD_END)
        (cls.old / SPOT).mkdir()
        shutil.copy(cls.old / BTC / tool.CANDLES, cls.old / SPOT / tool.CANDLES)
        for folder in cls.old.iterdir():
            write_manifest(folder)

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(shutil.copytree(self.old, Path(tmp.name) / "archive"))
        self.state = Path(tmp.name) / "state"
        self.okx = FakeOKX(self.full)
        self.told: list[tuple[str, str]] = []

    def notify(self, title: str, body: str) -> dict:
        self.told.append((title, body))
        return {"ok": True, "detail": "test"}

    def run_tool(self, now_ms: int = NOW, *, daily: bool = True) -> dict:
        self.okx.now_ms = now_ms
        self.okx.calls.clear()
        return tool.run_once(
            root=self.root, state_dir=self.state, now_ms=now_ms, daily=daily, client=self.okx.client(),
            local=self.notify, remote=self.notify,
        )

    def snapshot(self) -> dict[str, bytes]:
        return {str(p.relative_to(self.root)): p.read_bytes() for p in sorted(self.root.rglob("*")) if p.is_file()}

    def assert_complete(self) -> None:
        for sym in okx.DEFAULT_SWAPS:
            self.assertEqual((self.root / sym / tool.CANDLES).read_bytes(), (self.full / sym / tool.CANDLES).read_bytes())
            got, want = rows(self.root, sym, tool.FUNDING), rows(self.full, sym, tool.FUNDING)
            self.assertEqual({t: r["funding_rate"] for t, r in got.items()}, {t: r["funding_rate"] for t, r in want.items()})
        self.assertEqual((self.root / SPOT / tool.CANDLES).read_bytes(), (self.full / BTC / tool.CANDLES).read_bytes())


class CatchUpTests(ArchiveUpdateCase):
    def test_catches_up_21_days_append_only(self) -> None:
        before = self.snapshot()
        out = self.run_tool()
        self.assertEqual((out["status"], len(out["updated"])), ("updated", 11))
        self.assertEqual((out["covered_midnight_ms"], out["archive_end_ms"]), (END_MS, END_MS))
        self.assert_complete()
        after = self.snapshot()
        self.assertEqual(set(after), set(before))
        for name, old in before.items():
            if name.endswith(".csv"):
                self.assertTrue(after[name].startswith(old), name)
        for folder in self.root.iterdir():
            self.assertTrue(okx.verify_existing_dir(folder, END_MS), folder.name)
        self.assertEqual(self.told, [])

    def test_uses_two_public_endpoints_paced_and_few_requests(self) -> None:
        out = self.run_tool()
        self.assertEqual({path for path, _ in self.okx.calls}, {okx.CANDLES_PATH, okx.FUNDING_PATH})
        self.assertEqual(out["requests"], len(self.okx.calls))
        self.assertLessEqual(out["requests"], 32)
        self.assertGreaterEqual(self.okx.slept, (out["requests"] - 1) * okx.MIN_INTERVAL_S - 1e-9)

    def test_the_settlement_at_midnight_is_included(self) -> None:
        self.run_tool()
        self.assertIn(END_MS, rows(self.root, BTC, tool.FUNDING))

    def test_blocked_shadow_slot_runs_again_after_the_update(self) -> None:
        eng = ShadowFollowEngine(project_root=REPO, work_dir=self.state / "ledger", data_dir=self.root)
        for sid, kind in (("crowding_short_only", "crowding_short_only"), ("v2_funding_panic_long",) * 2):
            eng.register_slot(
                ShadowSlotConfig(
                    slot_id=sid, strategy_kind=kind, gate_tier="weak", label="測試", alloc_pct=D("5"),
                    initial_equity_usdt=D("1000"),
                )
            )
        with mock.patch.object(V2ShadowSignalProvider, "core3_daily_returns", return_value={}):
            stale = eng.tick_all(now_ms=NOW)
            self.assertTrue(all(r["status"].startswith("blocked:stale_bar") for r in stale), stale)
            self.run_tool()
            fresh = eng.tick_all(now_ms=NOW)  # same long-lived engine, no restart
        self.assertEqual([r["status"] for r in fresh], ["ok", "ok"])
        self.assertTrue(all(r["positions"] for r in fresh), fresh)

    def test_daily_mode_asks_okx_once_per_utc_day(self) -> None:
        short = END_MS - DAY
        self.assertEqual(self.run_tool(short + MINUTE)["status"], "updated")
        for later in (short + 30 * MINUTE, short + 5 * 3_600_000, END_MS - MINUTE):
            out = self.run_tool(later)
            self.assertEqual((out["status"], out["requests"]), ("current", 0))
        self.assertEqual(self.run_tool(NOW)["status"], "updated")
        self.assert_complete()

    def test_manual_run_goes_to_the_last_closed_4h_bar(self) -> None:
        self.run_tool(END_MS - DAY + MINUTE)
        out = self.run_tool(END_MS - DAY + H8 + MINUTE, daily=False)
        self.assertEqual((out["status"], out["archive_end_ms"]), ("updated", END_MS - DAY + H8))
        self.assertIn(END_MS - DAY + H8, rows(self.root, SOL, tool.FUNDING))

    def test_missing_spot_folder_is_not_created(self) -> None:
        shutil.rmtree(self.root / SPOT)
        self.assertEqual(self.run_tool()["status"], "updated")
        self.assertFalse((self.root / SPOT).exists())


class FailClosedTests(ArchiveUpdateCase):
    def assert_nothing_written(self, status: str, **kw) -> dict:
        before = self.snapshot()
        out = self.run_tool(**kw)
        self.assertEqual(out["status"], status, out)
        self.assertEqual(self.snapshot(), before)
        return out

    def test_incomplete_answers_write_nothing_for_any_instrument(self) -> None:
        last = okx.DEFAULT_SWAPS[-1]
        cases = {
            "newest bar not closed yet": lambda: self.okx.unclosed.add(END_MS - H4),
            "newest bar missing": lambda: self.okx.hidden.add((last, END_MS - H4)),
            "gap in the middle": lambda: self.okx.hidden.add((last, END_MS - 5 * DAY)),
            "midnight funding missing": lambda: self.okx.hidden.add((last, END_MS)),
            "no network": lambda: setattr(self.okx, "down", True),
        }
        for name, arrange in cases.items():
            with self.subTest(name):
                self.okx = FakeOKX(self.full)
                arrange()
                self.assert_nothing_written("behind")
        self.okx = FakeOKX(self.full)
        self.assertEqual(self.run_tool()["status"], "updated")
        self.assert_complete()

    def test_edited_or_missing_archive_is_refused_without_a_request(self) -> None:
        with (self.root / SOL / tool.CANDLES).open("a", encoding="utf-8") as fh:
            fh.write(f"{OLD_END},1,1,1,1\n")
        self.assertEqual(self.assert_nothing_written("needs_refetch")["requests"], 0)
        shutil.rmtree(self.root / SOL)
        self.assertEqual(self.assert_nothing_written("needs_refetch")["requests"], 0)
        self.assertEqual(len(self.told), 2)  # told at once, once per channel, not again on the second run

    def test_history_that_no_longer_matches_okx_is_refused(self) -> None:
        bar = rows(self.full, SOL, tool.CANDLES)[OLD_END - H4]
        self.okx.changed[(SOL, tool.CANDLES, OLD_END - H4)] = bar["high"]
        self.assertIn("與 OKX 現在的數值不同", self.assert_nothing_written("needs_refetch")["error"])
        self.okx = FakeOKX(self.full)
        self.run_tool(END_MS - DAY + MINUTE)
        self.okx.changed[(SOL, tool.FUNDING, END_MS - DAY)] = "0.0001"
        self.assertIn("與 OKX 現在的數值不同", self.assert_nothing_written("needs_refetch")["error"])

    def test_funding_older_than_okx_keeps_needs_a_full_refetch(self) -> None:
        self.okx.funding_from = OLD_END + DAY
        self.assertIn("停更太久", self.assert_nothing_written("needs_refetch")["error"])

    def test_a_run_that_dies_while_writing_is_repaired_by_the_next(self) -> None:
        real = tool._write
        for dies_at in (2, 3, 4, 8):
            with self.subTest(dies_at=dies_at):
                shutil.rmtree(self.root)
                shutil.copytree(self.old, self.root)
                count = [0]

                def dying(path: Path, text: str) -> None:
                    count[0] += 1
                    if count[0] == dies_at:
                        raise KeyboardInterrupt
                    real(path, text)

                with mock.patch.object(tool, "_write", dying), self.assertRaises(KeyboardInterrupt):
                    self.run_tool()
                self.assertEqual(self.run_tool()["status"], "updated")
                self.assert_complete()

    def test_a_file_open_elsewhere_is_retried(self) -> None:
        real, refused = okx._atomic_write_text, []

        def busy(path: Path, text: str) -> None:
            if len(refused) < 3:
                refused.append(path)
                raise PermissionError("in use")
            real(path, text)

        with mock.patch.object(okx, "_atomic_write_text", busy), mock.patch.object(tool.time, "sleep"):
            self.assertEqual(self.run_tool()["status"], "updated")
        self.assert_complete()

    def test_only_one_run_at_a_time(self) -> None:
        lock = SingleInstanceLock(self.state / "update.lock")
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        out = self.run_tool()
        self.assertEqual((out["status"], out["requests"]), ("busy", 0))


class AlertTests(ArchiveUpdateCase):
    def test_alerts_only_when_the_archive_stays_behind_and_once_when_it_recovers(self) -> None:
        self.run_tool(END_MS - DAY + MINUTE)
        self.okx.down = True
        for quiet in (MINUTE, 119 * MINUTE):
            self.assertEqual(self.run_tool(END_MS + quiet)["status"], "behind")
        self.assertEqual(self.told, [])
        self.run_tool(END_MS + 120 * MINUTE)
        self.assertEqual(len(self.told), 2)  # this computer and the phone
        self.assertIn("只完整到 2026-11-30T00:00:00Z", self.told[0][1])
        self.run_tool(END_MS + 150 * MINUTE)
        self.assertEqual(len(self.told), 2)
        self.okx.down = False
        self.assertEqual(self.run_tool(END_MS + 180 * MINUTE)["status"], "updated")
        self.assertEqual(len(self.told), 3)
        self.assertIn("解除", self.told[-1][1])

    def test_last_check_says_how_far_the_archive_goes(self) -> None:
        self.run_tool()
        got = json.loads((self.state / "last_check.json").read_text("utf-8"))
        self.assertEqual((got["status"], got["covered_midnight_utc"]), ("updated", "2026-12-01T00:00:00Z"))


class CommandTests(unittest.TestCase):
    def cli(self, *argv: str, **patches) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = tool.main(list(argv))
        return code, out.getvalue()

    def test_install_command(self) -> None:
        cmd = tool.build_install_task_ps(REPO)
        for part in (
            "pythonw.exe", "'-B tools\\shadow_archive_update.py --daily'", "-Minutes 30", "-MultipleInstances IgnoreNew",
            "-StartWhenAvailable", "-LogonType Interactive", "'CatOS-Shadow-ArchiveUpdate'", str(REPO),
        ):
            self.assertIn(part, cmd)
        s4u = tool.build_install_task_ps(REPO, logon_type="s4u")
        self.assertIn("-AtStartup", s4u)
        self.assertIn("-LogonType S4U -RunLevel Limited", s4u)
        with self.assertRaises(ValueError):
            tool.build_install_task_ps(REPO, logon_type="service")

    def test_print_only_registers_nothing(self) -> None:
        with mock.patch.object(tool.subprocess, "run", side_effect=AssertionError("must not run")):
            code, text = self.cli("--install-task", "--print-only")
        self.assertEqual(code, 0)
        self.assertIn("Register-ScheduledTask", text)

    def test_install_reports_what_task_scheduler_answered(self) -> None:
        def answer(code: int, out: str, err: str = ""):
            return mock.Mock(returncode=code, stdout=out, stderr=err)

        with mock.patch.object(tool.subprocess, "run", return_value=answer(0, "CatOS-Shadow-ArchiveUpdate|S4U|Ready\n")):
            self.assertEqual(self.cli("--install-task", "--logon-type", "s4u")[0], 0)
        with mock.patch.object(tool.subprocess, "run", return_value=answer(1, "", "Access is denied")):
            code, text = self.cli("--install-task", "--logon-type", "s4u")
        self.assertEqual(code, 2)
        self.assertIn("Access is denied", text)
        self.assertIn("系統管理員", text)

    def test_own_failure_is_recorded_and_exits_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(tool, "run_once", side_effect=RuntimeError("boom")):
            code, _ = self.cli("--daily", "--no-notify", "--state-dir", tmp, "--data-dir", tmp)
            self.assertEqual(code, 1)
            self.assertIn("boom", (Path(tmp) / "errors.log").read_text("utf-8"))


if __name__ == "__main__":
    unittest.main()
