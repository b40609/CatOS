"""Regression tests for OKX monthly discovery and the Windows trial cache."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

from tools.windows import trial_market as trial

history = trial.history
ZONE = timezone(timedelta(hours=8))


def ms(year, month, day):
    return int(datetime(year, month, day, tzinfo=ZONE).timestamp()) * 1000


class TrialMarketTests(TestCase):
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
