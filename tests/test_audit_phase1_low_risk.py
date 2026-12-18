"""Phase 1 low-risk audit fixes regression tests (P0-1, P0-2 reporting, P2-1, P2-2, P2-5).

All tests run in isolated temporary directories / subprocesses without touching
outputs/, strategies/, port 8770, or external networks.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from catos import (
    account_lock,
    reporting,
    research_catalog,
    strategy_approvals as approvals,
    strategy_folder,
)
from catos.demo_bot_view import mount_demo_bot
from catos.research import (
    AccountView,
    BacktestConfig,
    BacktestResult,
    ContractSpec,
    Performance,
)
from kill_isolation import setUpModule, tearDownModule  # noqa: F401

D = Decimal

# Strategy that only trades when bar open_time_ms produces >= 100 complete 4H buckets
# (fails with 0 trades on default 15m synthetic bars, trades on 1H bars).
TIMEFRAME_4H_AGG_STRATEGY = '''
from collections import deque
from decimal import Decimal
from catos.research import Strategy

FOUR_H_MS = 14_400_000


class Agg4HStrategy(Strategy):
    def __init__(self, lookback_bars, quantity):
        self.lookback_bars = lookback_bars
        self.quantity = quantity
        self.bars = deque(maxlen=lookback_bars)

    def update_indicators(self, bar):
        self.bars.append(bar)

    @property
    def ready(self):
        return len(self.bars) == self.bars.maxlen

    def on_bar(self, bar, account):
        buckets = {}
        for b in self.bars:
            key = b.open_time_ms // FOUR_H_MS
            buckets.setdefault(key, []).append(b)
        step = self.bars[-1].open_time_ms - self.bars[-2].open_time_ms
        per_4h = max(1, FOUR_H_MS // step)
        complete = [rows[-1].close for rows in buckets.values() if len(rows) == per_4h]
        if len(complete) < 50:
            return None
        return self.quantity if complete[-1] > complete[-2] else Decimal("0")
'''

# Strategy sized like SOL (1 base / contract, 45% cap on 10,000 equity -> 4,500 USDT):
# at price 60,000 it rounds down to 0 contracts (0 trades), at low_price 100 it trades
# and deliberately has a stateful bug inside the holding branch.
LOW_PRICE_STATEFUL_HOLDING = '''
from collections import deque
from decimal import Decimal, ROUND_DOWN
from catos.research import Strategy


class LowPriceStateful(Strategy):
    def __init__(self, window, quantity):
        self.window = window
        self.quantity = quantity
        self.bars = deque(maxlen=window)
        self.hold_counter = 0

    def update_indicators(self, bar):
        self.bars.append(bar)

    @property
    def ready(self):
        return len(self.bars) == self.bars.maxlen

    def on_bar(self, bar, account):
        if account.position != Decimal("0"):
            self.hold_counter += 1
            if self.hold_counter >= 3:
                return Decimal("0")
            return None
        max_notional = account.equity * Decimal("0.45")
        contracts = (max_notional / bar.close).to_integral_value(rounding=ROUND_DOWN)
        if contracts <= Decimal("0"):
            return None
        return min(self.quantity, contracts)
'''

# Strategy that never trades under any synthetic scale.
NEVER_TRADES_STRATEGY = '''
from collections import deque
from decimal import Decimal
from catos.research import Strategy


class NeverTrades(Strategy):
    def __init__(self, window, quantity):
        self.window = window
        self.quantity = quantity
        self.closes = deque(maxlen=window)

    def update_indicators(self, bar):
        self.closes.append(bar.close)

    @property
    def ready(self):
        return len(self.closes) == self.closes.maxlen

    def on_bar(self, bar, account):
        return None
'''


def _write_folder_strategy(home: Path, strategy_id: str, entry: str, param_name: str, default: int, source: str):
    directory = home / "strategies" / strategy_id
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema": "catos.user-strategy",
        "schema_version": 1,
        "strategy_id": strategy_id,
        "version": "v1",
        "name": f"Test {strategy_id}",
        "description": "Isolated test strategy.",
        "entry": entry,
        "parameters": [{"name": param_name, "min": 2, "max": 512, "default": default}],
        "lookback": param_name,
        "constraints": [],
    }
    (directory / "strategy.json").write_text(json.dumps(manifest), encoding="utf-8")
    (directory / "strategy.py").write_text(source, encoding="utf-8")
    return directory


class _FakeDemoClient:
    def account_config(self):
        return {
            "uid": "test-uid-phase1",
            "acct_lv": "2",
            "pos_mode": "net_mode",
            "role_type": "0",
            "perm": "read_only,trade",
            "label": "demo-test",
        }

    def instrument(self, inst_id):
        return {
            "inst_id": inst_id,
            "state": "live",
            "ct_val": D("0.01"),
            "tick_sz": D("0.1"),
            "lot_sz": D("1"),
            "min_sz": D("1"),
        }

    def account_snapshot(self):
        return {"usdt_eq": D("5000")}

    def positions(self):
        return []

    def pending_orders(self):
        return []

    def pending_algos(self):
        return []

    def mark_price(self, inst_id):
        return D("60000")


class Phase1P01FolderCheckTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        patcher = patch.dict(os.environ, {strategy_folder.HOME_ENV: str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_timeframe_passthrough_unlocks_4h_aggregation_trades(self):
        sid = "test-agg-4h"
        _write_folder_strategy(self.home, sid, "Agg4HStrategy", "lookback_bars", 240, TIMEFRAME_4H_AGG_STRATEGY)
        source = research_catalog.provenance(research_catalog.DATASET_ID, sid)

        # On default 15m synthetic bars, 240 bars only span 15 complete 4H buckets (< 50) -> 0 trades.
        rep_15m = research_catalog.execute_check({"strategy_id": sid}, source)
        self.assertTrue(rep_15m["ok"])
        self.assertEqual(rep_15m["trades"], 0)
        self.assertTrue(rep_15m["holding_branch_untested"])
        self.assertEqual(rep_15m["timeframe_ms"], 900_000)

        # With deployment timeframe_ms=1H (3,600,000), 240 bars span 60 complete 4H buckets -> trades > 0!
        rep_1h = research_catalog.execute_check({"strategy_id": sid, "timeframe_ms": 3_600_000}, source)
        self.assertTrue(rep_1h["ok"] and rep_1h["bot_eligible"], rep_1h)
        self.assertGreater(rep_1h["trades"], 0)
        self.assertFalse(rep_1h["holding_branch_untested"])
        self.assertEqual(rep_1h["timeframe_ms"], 3_600_000)

    def test_multiscale_retry_catches_hidden_holding_branch_state_bug(self):
        sid = "test-lowprice-bug"
        _write_folder_strategy(self.home, sid, "LowPriceStateful", "window", 20, LOW_PRICE_STATEFUL_HOLDING)
        source = research_catalog.provenance(research_catalog.DATASET_ID, sid)

        # Default 60,000 gives 0 contracts, so multi-scale retry switches to low_price (100.0),
        # triggers trades, enters the holding branch, and catches the stateful hold_counter bug!
        rep = research_catalog.execute_check({"strategy_id": sid}, source)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["scale_used"], "low_price")
        self.assertGreater(rep["trades"], 0)
        self.assertFalse(rep["holding_branch_untested"])
        self.assertFalse(rep["bot_eligible"])
        self.assertIn("不能上 Bot", rep["bot_reason"])

    def test_zero_trades_marks_holding_branch_untested_without_hard_blocking(self):
        sid = "test-never-trades"
        _write_folder_strategy(self.home, sid, "NeverTrades", "window", 10, NEVER_TRADES_STRATEGY)
        profile = {
            "schema": "catos.strategy-deployment",
            "schema_version": 1,
            "strategy_id": sid,
            "version": "v1",
            "parameters": {"window": 10},
            "quantity": "1",
            "inst_id": "BTC-USDT-SWAP",
            "timeframe_ms": 3_600_000,
            "warmup_bars": 10,
            "initial_balance": "5000",
            "fee_rate": "0.0005",
            "slippage_bps": "2",
        }
        artifact, manifest_sha = approvals.deployment_identity(profile)
        report = approvals.folder_check(profile, artifact, manifest_sha)
        self.assertTrue(report["ok"] and report["bot_eligible"])
        self.assertEqual(report["trades"], 0)
        self.assertTrue(report["holding_branch_untested"])
        self.assertEqual(report["scales_tried"], ["default", "low_price", "high_vol"])
        self.assertIn("holding_branch_untested", report["notice"])

        # CLI summary contains explicit warning.
        text = approvals.summary_text(profile, artifact, manifest_sha, check=report)
        self.assertIn("holding_branch_untested", text)

        # UI preflight marks warn (code="holding_branch_untested") and keeps ready=True (does not hard-block).
        app = FastAPI()
        mount_demo_bot(
            app,
            root=self.home / "demo-root",
            loaded_build="test-build-p1",
            build_fn=lambda: "test-build-p1",
            approvals_path=self.home / "approvals.jsonl",
            kill_path=self.home / "kill.jsonl",
            accounts_dir=self.home / "accounts",
            client_factory=lambda: (_FakeDemoClient(), "fake"),
        )
        client = TestClient(app, base_url="http://127.0.0.1:8770")
        res = client.post(
            "/api/workspace/demo-bot/preflight",
            headers={"Content-Type": "application/json", "Origin": "http://127.0.0.1:8770"},
            json={"profile": profile, "disaster_stop_pct": "10"},
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertTrue(body["ready"])
        self.assertTrue(body["plan"]["holding_branch_untested"])
        restart_check = next(c for c in body["checks"] if c["id"] == "restart_consistency")
        self.assertEqual(restart_check["status"], "warn")
        self.assertEqual(restart_check["code"], "holding_branch_untested")
        self.assertIn("holding_branch_untested", restart_check["detail"])


class Phase1P21AccountLockTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        patcher = patch.object(account_lock, "LOCK_DIRECTORY", self.root / "locks")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_windows_lock_and_db_binding_after_byte_zero(self):
        db_path = self.root / "ledger.sqlite3"
        db_path.write_bytes(b"sqlite")
        lock = account_lock.AccountLock("phase1-win-acc")
        lock.acquire()
        try:
            self.assertFalse(lock.check_database(db_path))
            lock.bind_database(db_path)
            self.assertTrue(lock.check_database(db_path))
            # Second lock on same account must fail busy.
            second = account_lock.AccountLock("phase1-win-acc")
            with self.assertRaises(account_lock.AccountBusy):
                second.acquire()
        finally:
            lock.close()
        # Re-acquire after close preserves byte-1+ database binding.
        reopened = account_lock.AccountLock("phase1-win-acc")
        reopened.acquire()
        try:
            self.assertTrue(reopened.check_database(db_path))
        finally:
            reopened.close()

    def test_posix_flock_branch_and_db_binding_compatibility(self):
        db_path = self.root / "posix.sqlite3"
        db_path.write_bytes(b"sqlite")
        held_paths: set[int] = set()
        calls: list[tuple[int, int]] = []

        fake_fcntl = types.ModuleType("fcntl")
        fake_fcntl.LOCK_EX = 2
        fake_fcntl.LOCK_NB = 4
        fake_fcntl.LOCK_UN = 8

        def fake_flock(fd: int, flags: int):
            calls.append((fd, flags))
            if flags == (fake_fcntl.LOCK_EX | fake_fcntl.LOCK_NB):
                if held_paths:
                    raise BlockingIOError("resource temporarily unavailable")
                held_paths.add(fd)
            elif flags == fake_fcntl.LOCK_UN:
                held_paths.discard(fd)

        fake_fcntl.flock = fake_flock

        with patch.object(account_lock.sys, "platform", "linux"), patch.dict(sys.modules, {"fcntl": fake_fcntl}):
            lock = account_lock.AccountLock("phase1-posix-acc")
            lock.acquire()
            self.assertEqual(calls[-1][1], fake_fcntl.LOCK_EX | fake_fcntl.LOCK_NB)
            self.assertFalse(lock.check_database(db_path))
            lock.bind_database(db_path)
            self.assertTrue(lock.check_database(db_path))

            other = account_lock.AccountLock("phase1-posix-acc")
            with self.assertRaises(account_lock.AccountBusy):
                other.acquire()

            lock.close()
            self.assertEqual(calls[-1][1], fake_fcntl.LOCK_UN)


class Phase1P22LazyOptunaTests(unittest.TestCase):
    def test_optimization_imports_and_exhaustive_grid_run_without_optuna(self):
        code = (
            "import sys\n"
            "sys.modules['optuna'] = None\n"
            "from decimal import Decimal as D\n"
            "from catos import optimization, research, research_optimization\n"
            "class Flat(research.Strategy):\n"
            "    def __init__(self, p): self.p = p\n"
            "    def update_indicators(self, bar): pass\n"
            "    def on_bar(self, bar, account): return None\n"
            "spec = research.ContractSpec('BTC-USDT-SWAP', D('0.01'), D('0.1'), D('1'), D('1'))\n"
            "cfg = research.BacktestConfig(spec, 900_000, D('1000'), D('0'), D('0'), ())\n"
            "bars = [research.Candle(i * 900_000, D('100'), D('101'), D('99'), D('100')) for i in range(6)]\n"
            "res = optimization.optimize(\n"
            "    strategy_factory=lambda params: Flat(params['p']),\n"
            "    search_space={'p': optimization.IntRange(1, 2)},\n"
            "    candles=bars, config=cfg, score=lambda perf: perf.net_pnl,\n"
            "    score_name='net_pnl', n_trials=4, seed=1, warmup_bars=1, exhaustive_small_grid=True,\n"
            ")\n"
            "assert res.sampler == 'exhaustive_grid', res.sampler\n"
            "assert res.optuna_version == 'not_installed', res.optuna_version\n"
            "assert len(res.trials) == 2\n"
            "try:\n"
            "    optimization.optimize(\n"
            "        strategy_factory=lambda params: Flat(params['p']),\n"
            "        search_space={'p': optimization.IntRange(1, 5)},\n"
            "        candles=bars, config=cfg, score=lambda perf: perf.net_pnl,\n"
            "        score_name='net_pnl', n_trials=2, seed=1, warmup_bars=1, exhaustive_small_grid=False,\n"
            "    )\n"
            "except ModuleNotFoundError:\n"
            "    pass\n"
            "else:\n"
            "    raise AssertionError('TPE path must require optuna')\n"
            "print('LAZY_OPTUNA_OK')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", code],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("LAZY_OPTUNA_OK", proc.stdout)


class Phase1P25AndReportingTests(unittest.TestCase):
    def test_deployable_risk_defaults_never_use_scientific_notation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = FastAPI()
            mount_demo_bot(
                app,
                root=root / "demo",
                loaded_build="test-build-p25",
                build_fn=lambda: "test-build-p25",
                approvals_path=root / "approvals.jsonl",
                kill_path=root / "kill.jsonl",
                accounts_dir=root / "accounts",
                client_factory=lambda: (_FakeDemoClient(), "fake"),
            )
            res = TestClient(app, base_url="http://127.0.0.1:8770").get("/api/workspace/demo-bot/deployable")
            self.assertEqual(res.status_code, 200)
            defaults = res.json()["risk_defaults"]
            self.assertEqual(defaults["single_coin_leverage"], "0.5")
            self.assertEqual(defaults["soft_loss_pct"], "5")
            self.assertEqual(defaults["hard_loss_pct"], "10")
            for val in defaults.values():
                self.assertNotIn("E", str(val).upper())

    def test_reporting_renders_max_observed_leverage_pure_decimal(self):
        spec = ContractSpec("BTC-USDT-SWAP", D("0.01"), D("0.1"), D("1"), D("1"))
        cfg = BacktestConfig(spec, 900_000, D("10000"), D("0.0005"), D("2"), ())
        # Long 5 contracts at avg 60,000, close 60,000 -> notional = 5 * 0.01 * 60000 = 3000; equity = 10000 -> 0.3x
        # Short -10 contracts at avg 60,000, close 60,000 -> notional = 6000; equity = 10000 -> 0.6x
        v0 = AccountView(0, D("0"), D("0"), D("10000"), D("0"), D("0"), D("10000"), D("0"), D("0"))
        v1 = AccountView(900_000, D("5"), D("60000"), D("10000"), D("0"), D("0"), D("10000"), D("0"), D("0"))
        v2 = AccountView(1_800_000, D("-10"), D("60000"), D("10000"), D("0"), D("0"), D("10000"), D("0"), D("0"))
        perf = Performance(D("10000"), D("10000"), D("0"), D("0"), D("0"), D("0"), D("0"), D("0"), D("0"), 0)
        res = BacktestResult(
            config=cfg, warmup_bars=0, evaluation_start_ms=0, evaluation_end_ms=1_800_000,
            trades=(), funding=(), equity_curve=(v0, v1, v2), performance=perf,
            pending_intent=None, assumptions=("test",),
        )
        self.assertEqual(reporting.max_observed_leverage(res), D("0.6"))
        html_out = reporting.render_report(res)
        self.assertIn("最高觀測槓桿 (max_observed_leverage)", html_out)
        self.assertIn(">0.6x<", html_out)

        # Short with unrealized profit: pos=-10, base=0.01, avg=60000, close=50000 -> upl = -10*0.01*(50000-60000) = +1000
        # notional = | -6000 + 1000 | = 5000; equity = 11000 -> 5000/11000 = 0.4545...
        v_short_profit = AccountView(1_800_000, D("-10"), D("60000"), D("10000"), D("0"), D("1000"), D("11000"), D("0"), D("0"))
        res2 = replace(res, equity_curve=(v0, v_short_profit))
        lev2 = reporting.max_observed_leverage(res2)
        self.assertAlmostEqual(float(lev2), 5000 / 11000, places=6)
        self.assertIn(">0.4545x<", reporting.render_report(res2))


class AuditPhase1R1ReviewRegressions(unittest.TestCase):
    """Regressions from R1 cross-model audit (Anne Astra 6.3 Low)."""

    def test_p1_multiscale_retry_never_masks_restart_drift_on_default_scale(self):
        """R1 P1-1: a strategy that trades cleanly on low_price but drifts on default 0-trade scale must fail."""
        from types import SimpleNamespace
        from catos import research

        class _DefaultDriftAltClean(research.Strategy):
            def __init__(self, **kw):
                self.n = 0

            def update_indicators(self, bar):
                self.n += 1

            @property
            def ready(self):
                return self.n >= 2

            def on_bar(self, bar, view):
                if bar.close < D("1000"):
                    return D("1")
                return (
                    D("1")
                    if self.n == 3 and bar.open_time_ms > strategy_folder.CHECK_START_MS + 2 * strategy_folder.CHECK_TIMEFRAME_MS
                    else None
                )

        report = strategy_folder.check(SimpleNamespace(lookback="n"), _DefaultDriftAltClean, {"n": 2}, D("1"))
        self.assertFalse(report["bot_eligible"])
        self.assertIsNotNone(report["bot_reason"])
        self.assertIn("default", report["bot_reason"])

    def test_p1_preflight_keeps_holding_branch_untested_warn_when_reusing_approval(self):
        """R1 P1-2: reusing an existing approval for a 0-trade folder strategy must still surface holding_branch_untested."""
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "strategies_home"
            sid = "test-never-trades-reuse"
            _write_folder_strategy(home, sid, "NeverTrades", "window", 10, NEVER_TRADES_STRATEGY)
            approvals_path = root / "approvals.jsonl"
            with (
                patch.dict(os.environ, {strategy_folder.HOME_ENV: str(home)}),
                mock.patch("catos.demo_bot_control._find_demo_approval", return_value={"record_id": "abcd1234" * 4}),
            ):
                app = FastAPI()
                mount_demo_bot(
                    app,
                    root=root / "demo",
                    loaded_build="test-build-r1",
                    build_fn=lambda: "test-build-r1",
                    approvals_path=approvals_path,
                    kill_path=root / "kill.jsonl",
                    accounts_dir=root / "accounts",
                    client_factory=lambda: (_FakeDemoClient(), "fake"),
                )
                profile = {
                    "schema": "catos.strategy-deployment",
                    "schema_version": 1,
                    "strategy_id": sid,
                    "version": "v1",
                    "parameters": {"window": 10},
                    "quantity": "1",
                    "inst_id": "BTC-USDT-SWAP",
                    "timeframe_ms": 3_600_000,
                    "warmup_bars": 10,
                    "initial_balance": "5000",
                    "fee_rate": "0.0005",
                    "slippage_bps": "2",
                }
                res = TestClient(app, base_url="http://127.0.0.1:8770").post(
                    "/api/workspace/demo-bot/preflight",
                    json={"profile": profile, "disaster_stop_pct": "10"},
                    headers={"Content-Type": "application/json", "Origin": "http://127.0.0.1:8770"},
                )
                self.assertEqual(res.status_code, 200, res.text)
                body = res.json()
                self.assertTrue(body["plan"]["holding_branch_untested"])
                rc = next(c for c in body["checks"] if c["id"] == "restart_consistency")
                self.assertEqual(rc["status"], "warn")
                self.assertEqual(rc["code"], "holding_branch_untested")
                self.assertIn("沿用既有核准", rc["detail"])

    def test_p2_optuna_version_does_not_misreport_broken_dependency_as_not_installed(self):
        """R1 P2: _optuna_version does not misreport transitive dependency errors as not_installed."""
        from importlib import metadata
        from unittest import mock
        from catos import optimization

        with (
            mock.patch.object(optimization, "_import_optuna", side_effect=ModuleNotFoundError("No module named 'sqlalchemy'", name="sqlalchemy")),
            mock.patch.object(metadata, "version", return_value="4.9.9"),
        ):
            self.assertEqual(optimization._optuna_version(), "4.9.9")

        with mock.patch.object(optimization, "_import_optuna", side_effect=ModuleNotFoundError("No module named 'optuna'", name="optuna")):
            self.assertEqual(optimization._optuna_version(), "not_installed")


if __name__ == "__main__":
    unittest.main()
