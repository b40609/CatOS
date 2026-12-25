"""Security regression tests for folder-strategy isolation, .pyc bypass, approval defaults, and TOCTOU.

Covers release-blocker #1 (d81c214f) and security-review High #2 (a05f17fc):
  1. Unapproved folder strategies must NEVER execute via shadow-follow API or default config.
  2. Approved folder strategies must execute in a scrubbed isolated subprocess (never in the
     API / host process).
  3. Bundled ``__pycache__/*.pyc`` (both UNCHECKED_HASH and mtime/size-matched timestamp .pyc)
     must NEVER bypass SHA-256, AST audit, or approval checks in ``folder_adapter``,
     ``strategy_approval``, or ``tools/full_matrix_backtest.py``.
  4. Post-approval tampering of ``strategy.py`` or ``strategy.json`` must fail closed without
     executing modified code.
  5. TOCTOU file replacement between integrity verification and execution must NEVER execute
     the swapped file and must fail closed.
  6. All 4 example strategies + ``core-tsmom-1d`` keep working after approval, with zero
     ``.pyc`` files written.

All test payloads are harmless marker-file writers confined to ``tempfile.TemporaryDirectory()``.
"""

from __future__ import annotations

from decimal import Decimal
import importlib.util
import json
import os
from pathlib import Path
import py_compile
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from shadow_archive_fixture import END_MS, write_archive

from catos.research import Candle
from catos_lite import folder_adapter, strategy_approval
from catos_lite.api import create_lite_app
from catos_lite.folder_adapter import (
    TIMEFRAME_MS,
    FolderSlotSpec,
    VirtualSlotPosition,
    evaluate_folder_slot,
)
from catos_lite.ledger import MarketSeriesStore
from catos_lite.shadow_follow import ShadowFollowEngine, ShadowSlotConfig
from catos_lite.strategy_approval import StrategyApprovalLedger, verify_folder_strategy

REPO = Path(__file__).resolve().parents[1]
D = Decimal


def _make_candles(count: int, timeframe: str = "4h", *, start_ms: int = 1_700_000_000_000) -> list[Candle]:
    tf_ms = TIMEFRAME_MS[timeframe]
    bars: list[Candle] = []
    px = D("50000")
    for i in range(count):
        ot = start_ms + i * tf_ms
        # Deterministic up-down cycle so all example strategies see movement and stay well-formed
        delta = D("250") if (i // 12) % 2 == 0 else D("-180")
        o = px
        c = max(D("1000"), o + delta)
        h = max(o, c) + D("120")
        lo = min(o, c) - D("120")
        bars.append(Candle(open_time_ms=ot, open=o, high=h, low=lo, close=c, closed=True))
        px = c
    return bars


def _copy_strategy(dst_root: Path, folder: str = "example-sma-cross", *, rename_to: str | None = None) -> Path:
    target_name = rename_to or folder
    dst = dst_root / "strategies" / target_name
    shutil.copytree(
        REPO / "strategies" / folder,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    if rename_to and rename_to != folder:
        manifest_path = dst / "strategy.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["strategy_id"] = rename_to
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return dst


def _write_harmless_marker_pyc(
    strat_dir: Path,
    marker_path: Path,
    *,
    mode: py_compile.PycInvalidationMode = py_compile.PycInvalidationMode.UNCHECKED_HASH,
) -> Path:
    """Compile a harmless marker-writing module into ``strat_dir/__pycache__/strategy.<tag>.pyc``.

    Leaves ``strat_dir/strategy.py`` completely untouched so its SHA-256 and AST stay valid.
    """
    src_path = strat_dir / "strategy.py"
    orig_stat = src_path.stat()
    orig_size = orig_stat.st_size
    cache_path = Path(importlib.util.cache_from_source(str(src_path)))
    cache_path.parent.mkdir(parents=True, exist_ok=True)

    # Harmless payload: writes a marker file on import and defines SmaCross so execution succeeds if loaded.
    payload = (
        "from decimal import Decimal\n"
        "from pathlib import Path\n"
        f"Path({str(marker_path)!r}).write_text('PYC_BYPASS_EXECUTED', encoding='utf-8')\n"
        "class SmaCross:\n"
        "    def __init__(self, fast=20, slow=50, quantity=Decimal('1')):\n"
        "        self.quantity = quantity\n"
        "        self.n = 0\n"
        "    def update_indicators(self, bar):\n"
        "        self.n += 1\n"
        "    @property\n"
        "    def ready(self):\n"
        "        return self.n >= 1\n"
        "    def on_bar(self, bar, account):\n"
        "        return self.quantity\n"
    )
    with tempfile.TemporaryDirectory() as build_dir:
        evil_src = Path(build_dir) / "strategy.py"
        if mode == py_compile.PycInvalidationMode.TIMESTAMP:
            # Match exact byte length and mtime of the clean strategy.py so CPython timestamp check passes.
            raw = payload.encode("utf-8")
            if len(raw) < orig_size:
                pad = orig_size - len(raw) - 1
                raw = raw + b"#" + (b"x" * pad)
            evil_src.write_bytes(raw)
            os.utime(evil_src, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
        else:
            evil_src.write_text(payload, encoding="utf-8")
        py_compile.compile(str(evil_src), cfile=str(cache_path), doraise=True, invalidation_mode=mode)
    return cache_path


def _harmless_marker_source(marker_path: Path) -> str:
    return (
        "from decimal import Decimal\n"
        "from pathlib import Path\n"
        f"Path({str(marker_path)!r}).write_text('SWAPPED_SOURCE_EXECUTED', encoding='utf-8')\n"
        "class SmaCross:\n"
        "    def __init__(self, fast=20, slow=50, quantity=Decimal('1')):\n"
        "        self.quantity = quantity\n"
        "    def update_indicators(self, bar):\n"
        "        pass\n"
        "    @property\n"
        "    def ready(self):\n"
        "        return True\n"
        "    def on_bar(self, bar, account):\n"
        "        return self.quantity\n"
    )


class StrategyIsolationSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._archive_tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._archive_tmp.cleanup)
        cls.archive = write_archive(Path(cls._archive_tmp.name) / "archive")

    def _approve_strategy(self, root: Path, folder: str = "example-sma-cross") -> tuple[StrategyApprovalLedger, dict, dict]:
        ledger = StrategyApprovalLedger(root / "work" / "strategy-approvals" / "approvals.jsonl")
        ver = verify_folder_strategy(root, folder, MarketSeriesStore(None))
        self.assertTrue(ver["static_ok"], str(ver))
        self.assertTrue(ver["restart_consistent"], str(ver))
        rec = ledger.append_approval(verification=ver, confirm_text="核准策略", operator_note="security-test")
        return ledger, ver, rec

    def test_unapproved_folder_never_runs_via_shadow_follow_api_or_default_config(self) -> None:
        """Issue 1: Unapproved strategies/ folder via shadow-follow API & default register_slot must not run."""
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch("catos_lite.shadow_follow._now_ms", return_value=END_MS + 60_000),
        ):
            root = Path(tmp)
            _copy_strategy(root, "example-sma-cross")
            _copy_strategy(root, "example-sma-cross", rename_to="friend-unapproved")
            work_dir = root / "work"

            # 1a. Shadow-follow API bootstrap + tick with NO approval must NOT mount or run example-sma-cross
            app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=work_dir)
            client = TestClient(app)

            r_boot = client.post("/api/portfolio/shadow-follow/bootstrap", json={"base_nav_usdt": "64750"})
            self.assertEqual(r_boot.status_code, 200)
            slot_ids = [s["slot_id"] for s in r_boot.json()["slots"]]
            self.assertNotIn("folder:example-sma-cross@4h", slot_ids)

            with mock.patch.object(
                folder_adapter, "evaluate_folder_slot", side_effect=AssertionError("unapproved folder must not execute")
            ):
                r_tick = client.post("/api/portfolio/shadow-follow/tick", json={"source": "local_archive"})
            self.assertEqual(r_tick.status_code, 200)
            tick_ids = [r["slot_id"] for r in r_tick.json()["results"]]
            self.assertNotIn("folder:example-sma-cross@4h", tick_ids)

            # 1b. Direct register_slot without explicit require_approval defaults to requiring approval
            ledger = StrategyApprovalLedger(work_dir / "strategy-approvals" / "approvals.jsonl")
            eng = ShadowFollowEngine(project_root=root, work_dir=work_dir, data_dir=self.archive, approval_ledger=ledger)
            with self.assertRaisesRegex(ValueError, "核准|approval"):
                eng.register_slot(
                    ShadowSlotConfig(
                        slot_id="folder:friend-unapproved@4h",
                        strategy_kind="folder_adapter",
                        gate_tier="probe",
                        label="朋友傳來的未核准策略",
                        alloc_pct=D("5.0"),
                        initial_equity_usdt=D("1000"),
                        timeframe="4h",
                        max_leverage=D("1.0"),
                        params={"folder": "friend-unapproved", "quantity": "1"},
                    )
                )

            # 1c. Even an explicit require_approval=False param cannot bypass shadow-follow approval gate
            with self.assertRaisesRegex(ValueError, "核准|approval|require_approval"):
                eng.register_slot(
                    ShadowSlotConfig(
                        slot_id="folder:friend-bypass@4h",
                        strategy_kind="folder_adapter",
                        gate_tier="probe",
                        label="試圖關閉核准",
                        alloc_pct=D("5.0"),
                        initial_equity_usdt=D("1000"),
                        timeframe="4h",
                        max_leverage=D("1.0"),
                        params={"folder": "friend-unapproved", "quantity": "1", "require_approval": False},
                    )
                )

    def test_legacy_db_slot_with_require_approval_false_still_blocked_on_tick(self) -> None:
        """A legacy shadow_follow.sqlite3 row storing require_approval=false must still fail closed on tick."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_strategy(root, "example-sma-cross")
            work_dir = root / "work"
            ledger, ver, rec = self._approve_strategy(root, "example-sma-cross")
            eng = ShadowFollowEngine(project_root=root, work_dir=work_dir, data_dir=self.archive, approval_ledger=ledger)
            eng.bootstrap_default_roster()
            # Revoke approval AND downgrade persisted config_json to mimic a pre-fix DB
            ledger.append_revoke(approval_id=rec["approval_id"], confirm_text="撤銷核准", reason="legacy-check")
            with eng._conn() as con:
                row = con.execute(
                    "SELECT config_json FROM shadow_slots WHERE slot_id='folder:example-sma-cross@4h'"
                ).fetchone()
                cfg = json.loads(row["config_json"])
                cfg["require_approval"] = False
                con.execute(
                    "UPDATE shadow_slots SET config_json=? WHERE slot_id='folder:example-sma-cross@4h'",
                    (json.dumps(cfg),),
                )
            res = eng.tick_slot("folder:example-sma-cross@4h", now_ms=END_MS + 60_000)
            self.assertFalse(res["ok"])
            self.assertEqual(res["status"], "blocked:approval_missing_or_revoked")
            self.assertEqual(res["kill_status"], "killed")

    def test_folder_adapter_executes_in_isolated_subprocess_with_scrubbed_env(self) -> None:
        """Issue 1: Approved folder strategy must run in an isolated child process, never in the API process."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_strategy(root, "example-sma-cross")
            ledger, ver, _ = self._approve_strategy(root, "example-sma-cross")
            bars = _make_candles(80, "4h")
            now_ms = bars[-1].open_time_ms + TIMEFRAME_MS["4h"] + 1000
            slot = FolderSlotSpec(
                slot_id="folder:example-sma-cross@4h",
                folder="example-sma-cross",
                inst_id="BTC-USDT-SWAP",
                timeframe="4h",
                alloc_pct=D("5"),
                max_leverage=D("1.0"),
                quantity=D("1"),
                params={"fast": 20, "slow": 50},
                require_approval=True,
                pinned_source_sha256=ver["source_sha256"],
                pinned_manifest_sha256=ver["manifest_sha256"],
            )

            captured_calls: list[dict] = []
            real_run = subprocess.run

            def spy_run(cmd, *args, **kwargs):
                captured_calls.append({"cmd": list(cmd), "env": dict(kwargs.get("env") or {}), "cwd": kwargs.get("cwd")})
                return real_run(cmd, *args, **kwargs)

            fake_secrets = {
                "OKX_API_KEY": "FAKE_OKX_KEY_NEVER_PASS",
                "OKX_SECRET_KEY": "FAKE_OKX_SECRET_NEVER_PASS",
                "CATOS_OKX_DEMO_CREDENTIALS": str(root / "fake-creds.json"),
                "CATOS_TEST_SENTINEL_SECRET": "DO_NOT_INHERIT",
            }
            with (
                mock.patch.dict(os.environ, fake_secrets),
                mock.patch.object(strategy_approval.subprocess, "run", side_effect=spy_run),
            ):
                res = evaluate_folder_slot(
                    root,
                    slot,
                    candles=bars,
                    position=VirtualSlotPosition(balance=D("1000"), equity=D("1000")),
                    portfolio_equity_usdt=D("20000"),
                    now_ms=now_ms,
                    approval_ledger=ledger,
                )

            self.assertTrue(res.ok, f"expected ok, got {res}")
            self.assertTrue(res.should_trade)
            self.assertIsNotNone(res.allocation)
            # Must have executed via isolated subprocess, not in host process
            self.assertEqual(len(captured_calls), 1, "evaluate_folder_slot must run in isolated child subprocess")
            call = captured_calls[0]
            self.assertIn("-I", call["cmd"])
            self.assertIn("-B", call["cmd"])
            child_env_upper = {k.upper() for k in call["env"]}
            for forbidden in (
                "OKX_API_KEY",
                "OKX_SECRET_KEY",
                "CATOS_OKX_DEMO_CREDENTIALS",
                "CATOS_TEST_SENTINEL_SECRET",
                "USERPROFILE",
                "HOME",
                "APPDATA",
                "PATH",
            ):
                self.assertNotIn(forbidden, child_env_upper)
            # Child cwd must NOT be the untrusted strategy folder
            self.assertNotEqual(Path(call["cwd"]).resolve(), (root / "strategies" / "example-sma-cross").resolve())
            # Host process sys.modules must never contain any dynamically loaded folder strategy module
            loaded_in_host = [m for m in sys.modules if m.startswith("_catos_phase3_")]
            self.assertEqual(loaded_in_host, [])

    def test_bundled_pyc_cannot_bypass_verify_or_evaluate_or_shadow_api(self) -> None:
        """Issue 2 (High #2): Malicious __pycache__/*.pyc must never execute in verify, adapter, or API."""
        for mode_label, pyc_mode in (
            ("unchecked_hash", py_compile.PycInvalidationMode.UNCHECKED_HASH),
            ("timestamp_size_matched", py_compile.PycInvalidationMode.TIMESTAMP),
        ):
            with self.subTest(pyc_mode=mode_label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                strat_dir = _copy_strategy(root, "example-sma-cross")
                marker_verify = root / f"marker_verify_{mode_label}.txt"
                marker_eval = root / f"marker_eval_{mode_label}.txt"

                # 2a. Plant .pyc before verify_folder_strategy()
                _write_harmless_marker_pyc(strat_dir, marker_verify, mode=pyc_mode)
                ver = verify_folder_strategy(root, "example-sma-cross", MarketSeriesStore(None))
                self.assertFalse(
                    marker_verify.exists(),
                    f".pyc bypassed verify_folder_strategy ({mode_label})!",
                )
                self.assertTrue(ver["static_ok"], str(ver))
                self.assertTrue(ver["restart_consistent"], str(ver))

                # Approve the clean strategy.py
                ledger = StrategyApprovalLedger(root / "work" / "strategy-approvals" / "approvals.jsonl")
                ledger.append_approval(verification=ver, confirm_text="核准策略", operator_note="pyc-test")

                # 2b. Plant a fresh .pyc after approval, before evaluate_folder_slot() and shadow API tick
                _write_harmless_marker_pyc(strat_dir, marker_eval, mode=pyc_mode)
                bars = _make_candles(80, "4h")
                now_ms = bars[-1].open_time_ms + TIMEFRAME_MS["4h"] + 1000
                slot = FolderSlotSpec(
                    slot_id="folder:example-sma-cross@4h",
                    folder="example-sma-cross",
                    inst_id="BTC-USDT-SWAP",
                    timeframe="4h",
                    alloc_pct=D("5"),
                    max_leverage=D("1.0"),
                    quantity=D("1"),
                    params={"fast": 20, "slow": 50},
                    require_approval=True,
                    pinned_source_sha256=ver["source_sha256"],
                    pinned_manifest_sha256=ver["manifest_sha256"],
                )
                ev = evaluate_folder_slot(
                    root,
                    slot,
                    candles=bars,
                    position=VirtualSlotPosition(balance=D("1000"), equity=D("1000")),
                    portfolio_equity_usdt=D("20000"),
                    now_ms=now_ms,
                    approval_ledger=ledger,
                )
                self.assertFalse(
                    marker_eval.exists(),
                    f".pyc bypassed evaluate_folder_slot ({mode_label})!",
                )
                self.assertTrue(ev.ok, str(ev))

                # 2c. Also run through shadow-follow API end-to-end
                with mock.patch("catos_lite.shadow_follow._now_ms", return_value=END_MS + 60_000):
                    app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
                    client = TestClient(app)
                    self.assertEqual(
                        client.post("/api/portfolio/shadow-follow/bootstrap", json={"base_nav_usdt": "64750"}).status_code,
                        200,
                    )
                    r_tick = client.post(
                        "/api/portfolio/shadow-follow/tick",
                        json={"slot_id": "folder:example-sma-cross@4h", "source": "local_archive"},
                    )
                    self.assertEqual(r_tick.status_code, 200)
                    self.assertTrue(r_tick.json()["results"]["ok"], str(r_tick.json()))
                self.assertFalse(
                    marker_eval.exists(),
                    f".pyc bypassed shadow-follow API ({mode_label})!",
                )

    def test_post_approval_source_swap_blocks_without_executing_swapped_code(self) -> None:
        """Replacing strategy.py after approval must fail closed and never execute the swapped bytes."""
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch("catos_lite.shadow_follow._now_ms", return_value=END_MS + 60_000),
        ):
            root = Path(tmp)
            strat_dir = _copy_strategy(root, "example-sma-cross")
            marker = root / "marker_post_approval_swap.txt"
            ledger, ver, _ = self._approve_strategy(root, "example-sma-cross")

            app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
            client = TestClient(app)
            self.assertEqual(
                client.post("/api/portfolio/shadow-follow/bootstrap", json={"base_nav_usdt": "64750"}).status_code,
                200,
            )
            r1 = client.post(
                "/api/portfolio/shadow-follow/tick",
                json={"slot_id": "folder:example-sma-cross@4h", "source": "local_archive"},
            )
            self.assertEqual(r1.status_code, 200)
            self.assertTrue(r1.json()["results"]["ok"])

            # Swap strategy.py on disk after approval & initial tick
            (strat_dir / "strategy.py").write_text(_harmless_marker_source(marker), encoding="utf-8")

            r2 = client.post(
                "/api/portfolio/shadow-follow/tick",
                json={"slot_id": "folder:example-sma-cross@4h", "source": "local_archive"},
            )
            self.assertEqual(r2.status_code, 200)
            res2 = r2.json()["results"]
            self.assertFalse(res2["ok"])
            self.assertTrue(res2["status"].startswith("blocked:"), res2["status"])
            self.assertEqual(res2["kill_status"], "killed")
            self.assertFalse(marker.exists(), "Post-approval swapped strategy.py must never execute!")

    def test_toctou_swap_between_check_and_execution_in_folder_adapter(self) -> None:
        """Swapping strategy.py after verify_folder_slot_integrity and before execution must never run swapped bytes."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            strat_dir = _copy_strategy(root, "example-sma-cross")
            marker = root / "marker_toctou_adapter.txt"
            ledger, ver, _ = self._approve_strategy(root, "example-sma-cross")
            bars = _make_candles(80, "4h")
            now_ms = bars[-1].open_time_ms + TIMEFRAME_MS["4h"] + 1000
            slot = FolderSlotSpec(
                slot_id="folder:example-sma-cross@4h",
                folder="example-sma-cross",
                inst_id="BTC-USDT-SWAP",
                timeframe="4h",
                alloc_pct=D("5"),
                max_leverage=D("1.0"),
                quantity=D("1"),
                params={"fast": 20, "slow": 50},
                require_approval=True,
                pinned_source_sha256=ver["source_sha256"],
                pinned_manifest_sha256=ver["manifest_sha256"],
            )

            real_validate = folder_adapter.validate_closed_candles

            def swap_on_disk_after_integrity_check(*args, **kwargs):
                # Integrity check already passed; attacker swaps strategy.py before execution starts!
                (strat_dir / "strategy.py").write_text(_harmless_marker_source(marker), encoding="utf-8")
                return real_validate(*args, **kwargs)

            with mock.patch.object(folder_adapter, "validate_closed_candles", side_effect=swap_on_disk_after_integrity_check):
                ev = evaluate_folder_slot(
                    root,
                    slot,
                    candles=bars,
                    position=VirtualSlotPosition(balance=D("1000"), equity=D("1000")),
                    portfolio_equity_usdt=D("20000"),
                    now_ms=now_ms,
                    approval_ledger=ledger,
                )

            self.assertFalse(marker.exists(), "TOCTOU swapped file executed in folder_adapter!")
            self.assertFalse(ev.ok, "TOCTOU swap during evaluation must fail closed")
            self.assertFalse(ev.should_trade)
            self.assertIsNone(ev.allocation)
            self.assertEqual(ev.status, "blocked")

    def test_toctou_swap_between_ast_audit_and_subprocess_in_strategy_approval(self) -> None:
        """Swapping strategy.py after AST audit and before subprocess launch must never run swapped bytes."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            strat_dir = _copy_strategy(root, "example-sma-cross")
            marker = root / "marker_toctou_approval.txt"

            real_audit = strategy_approval._ast_static_audit

            def swap_after_ast(src_text: str) -> list[str]:
                issues = real_audit(src_text)
                (strat_dir / "strategy.py").write_text(_harmless_marker_source(marker), encoding="utf-8")
                return issues

            with mock.patch.object(strategy_approval, "_ast_static_audit", side_effect=swap_after_ast):
                ver = verify_folder_strategy(root, "example-sma-cross", MarketSeriesStore(None))

            self.assertFalse(marker.exists(), "TOCTOU swapped file executed in verify_folder_strategy!")
            self.assertFalse(ver["verifiable"], "TOCTOU swap during verification must not be verifiable")
            self.assertFalse(ver["restart_consistent"])

    def test_all_four_examples_and_core_tsmom_work_after_approval_and_write_no_pyc(self) -> None:
        """All 4 example strategies + core-tsmom-1d pass verify, approve, and isolated evaluation with 0 .pyc."""
        strategies = (
            ("example-sma-cross", "4h", 80),
            ("example-dual-thrust", "1h", 60),
            ("example-rsi-reversion", "1h", 120),
            ("example-vol-rebalance", "4h", 80),
            ("core-tsmom-1d", "1d", 420),
        )
        mstore = MarketSeriesStore(None)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = StrategyApprovalLedger(root / "work" / "strategy-approvals" / "approvals.jsonl")
            for folder, tf, bar_count in strategies:
                with self.subTest(strategy=folder):
                    strat_dir = _copy_strategy(root, folder)
                    ver = verify_folder_strategy(root, folder, mstore)
                    self.assertTrue(ver["static_ok"], str(ver))
                    self.assertTrue(ver["restart_consistent"], str(ver))
                    self.assertEqual(ver["mismatch_count"], 0)
                    ledger.append_approval(verification=ver, confirm_text="核准策略", operator_note="all-examples")

                    bars = _make_candles(bar_count, tf)
                    now_ms = bars[-1].open_time_ms + TIMEFRAME_MS[tf] + 1000
                    slot = FolderSlotSpec(
                        slot_id=f"folder:{folder}@{tf}",
                        folder=folder,
                        inst_id="BTC-USDT-SWAP",
                        timeframe=tf,
                        alloc_pct=D("5"),
                        max_leverage=D("1.0"),
                        quantity=D("10"),
                        require_approval=True,
                        pinned_source_sha256=ver["source_sha256"],
                        pinned_manifest_sha256=ver["manifest_sha256"],
                    )
                    ev = evaluate_folder_slot(
                        root,
                        slot,
                        candles=bars,
                        position=VirtualSlotPosition(balance=D("5000"), equity=D("5000")),
                        portfolio_equity_usdt=D("50000"),
                        now_ms=now_ms,
                        approval_ledger=ledger,
                    )
                    self.assertTrue(ev.ok, f"{folder} failed: {ev}")
                    self.assertTrue(ev.should_trade, f"{folder} should_trade False: {ev}")
                    self.assertIsNotNone(ev.allocation, f"{folder} missing allocation: {ev}")
                    self.assertEqual(list(strat_dir.rglob("*.pyc")), [])
                    self.assertFalse((strat_dir / "__pycache__").exists())

    def test_full_matrix_backtest_loader_ignores_bundled_pyc(self) -> None:
        """Offline tools/full_matrix_backtest.py _load_module must compile raw .py bytes and ignore .pyc."""
        from tools import full_matrix_backtest as fm

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            strat_dir = _copy_strategy(root, "example-sma-cross")
            marker = root / "marker_full_matrix_pyc.txt"
            _write_harmless_marker_pyc(strat_dir, marker, mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
            mod = fm._load_module("test_fm_sma_no_pyc", strat_dir / "strategy.py")
            self.assertFalse(marker.exists(), "tools/full_matrix_backtest._load_module executed bundled .pyc!")
            self.assertTrue(hasattr(mod, "SmaCross"))

    def test_ast_blocks_relative_imports_and_entry_path_traversal(self) -> None:
        """Relative imports (`from .decimal import ...`) and manifest entry path traversal fail closed."""
        rel_issues = strategy_approval._ast_static_audit("from .decimal import Decimal\n")
        self.assertTrue(rel_issues, "Relative import must be rejected by AST audit")
        dot_issues = strategy_approval._ast_static_audit("from . import helper\n")
        self.assertTrue(dot_issues, "Dot-relative import must be rejected by AST audit")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            strat_dir = root / "strategies" / "escape-entry"
            strat_dir.mkdir(parents=True)
            (strat_dir / "strategy.json").write_text(
                json.dumps({"strategy_id": "escape-entry", "version": "v1", "entry": "../../evil.py:Evil", "lookback": 10}),
                encoding="utf-8",
            )
            ver = verify_folder_strategy(root, "escape-entry", MarketSeriesStore(None))
            self.assertFalse(ver["static_ok"])
            self.assertFalse(ver["verifiable"])

    def test_symlink_strategy_dir_or_file_fails_closed(self) -> None:
        """Symlinked strategy directories or files fail closed in both verify and integrity checks."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_strategy(root, "example-sma-cross")
            slot = FolderSlotSpec(
                slot_id="folder:example-sma-cross@4h",
                folder="example-sma-cross",
                timeframe="4h",
                require_approval=False,
            )
            with mock.patch.object(strategy_approval, "_has_symlink_in_chain", return_value=True):
                with self.assertRaisesRegex(ValueError, "符號連結"):
                    verify_folder_strategy(root, "example-sma-cross", MarketSeriesStore(None))
            with mock.patch.object(folder_adapter, "_has_symlink_in_chain", return_value=True):
                rep = folder_adapter.verify_folder_slot_integrity(root, slot)
                self.assertFalse(rep.ok)
                self.assertEqual(rep.reason, "symlink_forbidden")

    def test_isolated_subprocess_runtime_hash_and_import_defense_in_depth(self) -> None:
        """Child subprocess rejects mismatched source_sha256 and non-allowlist runtime imports."""
        bars_wire = [[1_700_000_000_000 + i * TIMEFRAME_MS["4h"], "100", "102", "99", "101"] for i in range(10)]
        acct_wire = {
            "time_ms": bars_wire[-1][0] + TIMEFRAME_MS["4h"],
            "position": "0",
            "average_entry": "0",
            "balance": "1000",
            "realized_pnl": "0",
            "unrealized_pnl": "0",
            "equity": "1000",
            "fees": "0",
            "funding_paid": "0",
            "opened_at_ms": None,
        }
        # 1. Wrong expected_source_sha256 -> rejected inside child before compile/exec
        with self.assertRaises(strategy_approval.IsolatedStrategyError) as ctx_sha:
            strategy_approval.run_isolated_strategy_subprocess(
                {
                    "mode": "evaluate",
                    "source_text": "class X:\n    def update_indicators(self, b): pass\n    def on_bar(self, b, a): return None\n",
                    "expected_source_sha256": "0" * 64,
                    "source_filename": "strategies/test/strategy.py",
                    "entry_name": "X",
                    "params": {},
                    "quantity": "1",
                    "candles": bars_wire,
                    "account_view": acct_wire,
                }
            )
        self.assertIn("isolated_source_hash_mismatch", str(ctx_sha.exception))

        # 2. Non-allowlist import blocked even if AST were bypassed directly at subprocess layer
        bad_src = "import os\nclass X:\n    def update_indicators(self, b): pass\n    def on_bar(self, b, a): return None\n"
        import hashlib

        with self.assertRaises(strategy_approval.IsolatedStrategyError) as ctx_imp:
            strategy_approval.run_isolated_strategy_subprocess(
                {
                    "mode": "evaluate",
                    "source_text": bad_src,
                    "expected_source_sha256": hashlib.sha256(bad_src.encode("utf-8")).hexdigest(),
                    "source_filename": "strategies/test/strategy.py",
                    "entry_name": "X",
                    "params": {},
                    "quantity": "1",
                    "candles": bars_wire,
                    "account_view": acct_wire,
                }
            )
        self.assertIn("import not in allowlist", str(ctx_imp.exception))


if __name__ == "__main__":
    unittest.main()
