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

REPO = Path(__file__).resolve().parents[1]
for _p in (str(REPO), str(REPO / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fastapi.testclient import TestClient  # noqa: E402
from shadow_archive_fixture import END_MS, write_archive  # noqa: E402

from catos.research import Candle  # noqa: E402
from catos_lite import folder_adapter, shadow_follow, strategy_approval  # noqa: E402
from catos_lite.api import create_lite_app  # noqa: E402
from catos_lite.folder_adapter import (  # noqa: E402
    TIMEFRAME_MS,
    FolderSlotSpec,
    VirtualSlotPosition,
    evaluate_folder_slot,
)
from catos_lite.ledger import MarketSeriesStore  # noqa: E402
from catos_lite.shadow_follow import ShadowFollowEngine, ShadowSlotConfig  # noqa: E402
from catos_lite.strategy_approval import StrategyApprovalLedger, verify_folder_strategy  # noqa: E402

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

            with (
                mock.patch.object(
                    folder_adapter, "evaluate_folder_slot", side_effect=AssertionError("unapproved folder must not execute")
                ),
                mock.patch.object(
                    shadow_follow, "evaluate_folder_slot", side_effect=AssertionError("unapproved folder must not execute")
                ),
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
            real_popen = subprocess.Popen

            def spy_popen(cmd, *args, **kwargs):
                captured_calls.append({"cmd": list(cmd), "env": dict(kwargs.get("env") or {}), "cwd": kwargs.get("cwd")})
                return real_popen(cmd, *args, **kwargs)

            fake_secrets = {
                "OKX_API_KEY": "FAKE_OKX_KEY_NEVER_PASS",
                "OKX_SECRET_KEY": "FAKE_OKX_SECRET_NEVER_PASS",
                "CATOS_OKX_DEMO_CREDENTIALS": str(root / "fake-creds.json"),
                "CATOS_TEST_SENTINEL_SECRET": "DO_NOT_INHERIT",
            }
            with (
                mock.patch.dict(os.environ, fake_secrets),
                mock.patch.object(strategy_approval.subprocess, "Popen", side_effect=spy_popen),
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
            self.assertIn("-S", call["cmd"])
            self.assertIn("-B", call["cmd"])
            self.assertIn("-X", call["cmd"])
            self.assertIn("utf8", call["cmd"])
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
        """Swapping strategy.py (both disallowed and valid-AST alternatives) after check must never run swapped bytes."""
        valid_alt_source = (
            "from collections import deque\n"
            "from decimal import Decimal\n"
            "from catos.research import AccountView, Candle, Strategy\n"
            "class SmaCross(Strategy):\n"
            "    def __init__(self, fast: int, slow: int, quantity: Decimal):\n"
            "        self.closes = deque(maxlen=slow)\n"
            "        self.quantity = quantity\n"
            "    def update_indicators(self, bar: Candle) -> None:\n"
            "        self.closes.append(bar.close)\n"
            "    @property\n"
            "    def ready(self) -> bool:\n"
            "        return len(self.closes) == self.closes.maxlen\n"
            "    def on_bar(self, bar: Candle, account: AccountView) -> Decimal | None:\n"
            "        return -self.quantity * Decimal('99')\n"
        )
        for case_name, use_valid_alt in (("marker_payload", False), ("valid_ast_alternative", True)):
            with self.subTest(swap_kind=case_name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                strat_dir = _copy_strategy(root, "example-sma-cross")
                marker = root / f"marker_toctou_adapter_{case_name}.txt"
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
                real_iso = folder_adapter.run_isolated_strategy_subprocess
                seen_shas: list[str] = []

                def swap_on_disk_after_integrity_check(*args, **kwargs):
                    new_src = valid_alt_source if use_valid_alt else _harmless_marker_source(marker)
                    (strat_dir / "strategy.py").write_text(new_src, encoding="utf-8")
                    return real_validate(*args, **kwargs)

                def spy_iso(payload, *args, **kwargs):
                    seen_shas.append(str(payload.get("expected_source_sha256")))
                    return real_iso(payload, *args, **kwargs)

                with (
                    mock.patch.object(
                        folder_adapter, "validate_closed_candles", side_effect=swap_on_disk_after_integrity_check
                    ),
                    mock.patch.object(folder_adapter, "run_isolated_strategy_subprocess", side_effect=spy_iso),
                ):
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
                self.assertEqual(seen_shas, [ver["source_sha256"]], "Child must receive only the pre-swap verified hash")
                self.assertFalse(ev.ok, "TOCTOU swap during evaluation must fail closed")
                self.assertFalse(ev.should_trade)
                self.assertIsNone(ev.allocation)
                self.assertEqual(ev.status, "blocked")
                self.assertEqual(ev.reason, "source_changed_during_execution")

    def test_toctou_swap_between_ast_audit_and_subprocess_in_strategy_approval(self) -> None:
        """Swapping strategy.py (disallowed or valid-AST) after AST audit must run only original bytes and reject."""
        valid_alt_source = (
            "from collections import deque\n"
            "from decimal import Decimal\n"
            "from catos.research import AccountView, Candle, Strategy\n"
            "class SmaCross(Strategy):\n"
            "    def __init__(self, fast: int, slow: int, quantity: Decimal):\n"
            "        self.closes = deque(maxlen=slow)\n"
            "    def update_indicators(self, bar: Candle) -> None:\n"
            "        self.closes.append(bar.close)\n"
            "    @property\n"
            "    def ready(self) -> bool:\n"
            "        return len(self.closes) == self.closes.maxlen\n"
            "    def on_bar(self, bar: Candle, account: AccountView) -> Decimal | None:\n"
            "        return None\n"
        )
        for case_name, use_valid_alt in (("marker_payload", False), ("valid_ast_alternative", True)):
            with self.subTest(swap_kind=case_name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                strat_dir = _copy_strategy(root, "example-sma-cross")
                orig_sha = strategy_approval.hashlib.sha256((strat_dir / "strategy.py").read_bytes()).hexdigest()
                marker = root / f"marker_toctou_approval_{case_name}.txt"

                real_audit = strategy_approval._ast_static_audit
                real_iso = strategy_approval.run_isolated_strategy_subprocess
                seen_shas: list[str] = []

                def swap_after_ast(src_text: str) -> list[str]:
                    issues = real_audit(src_text)
                    new_src = valid_alt_source if use_valid_alt else _harmless_marker_source(marker)
                    (strat_dir / "strategy.py").write_text(new_src, encoding="utf-8")
                    return issues

                def spy_iso(payload, *args, **kwargs):
                    seen_shas.append(str(payload.get("expected_source_sha256")))
                    return real_iso(payload, *args, **kwargs)

                with (
                    mock.patch.object(strategy_approval, "_ast_static_audit", side_effect=swap_after_ast),
                    mock.patch.object(strategy_approval, "run_isolated_strategy_subprocess", side_effect=spy_iso),
                ):
                    ver = verify_folder_strategy(root, "example-sma-cross", MarketSeriesStore(None))

                self.assertFalse(marker.exists(), "TOCTOU swapped file executed in verify_folder_strategy!")
                self.assertEqual(seen_shas, [orig_sha], "Child must receive only the pre-swap verified hash")
                self.assertFalse(ver["verifiable"], "TOCTOU swap during verification must not be verifiable")
                self.assertFalse(ver["restart_consistent"])
                self.assertTrue(any("TOCTOU" in i or "變動" in i for i in ver["issues"]), ver["issues"])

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

    def test_full_matrix_backtest_import_never_execs_strategy_files_and_ignores_pyc(self) -> None:
        """High 1: Importing tools/full_matrix_backtest must execute ZERO strategy.py files in the host process."""
        probe = (
            "import json, sys\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "exec_hits = []\n"
            "def hook(event, args):\n"
            "    if event == 'exec':\n"
            "        code = args[0]\n"
            "        fn = getattr(code, 'co_filename', '')\n"
            "        if 'strategy.py' in str(fn):\n"
            "            exec_hits.append(str(fn))\n"
            "sys.addaudithook(hook)\n"
            "import tools.full_matrix_backtest as fm\n"
            "print(json.dumps({'exec_hits': exec_hits, 'has_isolated_runner': hasattr(fm, 'run_folder_strategy_signals_isolated')}))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", probe, str(REPO)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(data["exec_hits"], [], f"Importing full_matrix_backtest executed strategy files: {data['exec_hits']}")
        self.assertTrue(data["has_isolated_runner"], "full_matrix_backtest must expose isolated folder signal runner")

    def test_ast_blocks_relative_imports_and_entry_path_traversal_against_real_files(self) -> None:
        """Relative imports and entry path traversal fail closed even when external sibling targets exist on disk."""
        rel_issues = strategy_approval._ast_static_audit("from .decimal import Decimal\n")
        self.assertTrue(rel_issues, "Relative import must be rejected by AST audit")
        dot_issues = strategy_approval._ast_static_audit("from . import helper\n")
        self.assertTrue(dot_issues, "Dot-relative import must be rejected by AST audit")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Create real sibling files outside strategies/ so failure proves boundary rejection, not missing file
            (root / "evil.py").write_text("class Evil:\n    pass\n", encoding="utf-8")
            sibling_prefix_dir = root / "strategies_evil" / "escape"
            sibling_prefix_dir.mkdir(parents=True)
            (sibling_prefix_dir / "strategy.json").write_text(
                json.dumps({"strategy_id": "escape", "version": "v1", "entry": "Evil", "lookback": 10}),
                encoding="utf-8",
            )
            (sibling_prefix_dir / "strategy.py").write_text("class Evil:\n    pass\n", encoding="utf-8")

            strat_dir = root / "strategies" / "escape-entry"
            strat_dir.mkdir(parents=True)
            (strat_dir / "strategy.json").write_text(
                json.dumps({"strategy_id": "escape-entry", "version": "v1", "entry": "../../evil.py:Evil", "lookback": 10}),
                encoding="utf-8",
            )
            ver = verify_folder_strategy(root, "escape-entry", MarketSeriesStore(None))
            self.assertFalse(ver["static_ok"])
            self.assertFalse(ver["verifiable"])
            self.assertTrue(any("非法" in i or "路徑" in i for i in ver["issues"]), ver["issues"])

            with self.assertRaisesRegex(ValueError, "非法"):
                verify_folder_strategy(root, "../strategies_evil/escape", MarketSeriesStore(None))

    def test_host_process_audit_hook_records_zero_strategy_exec_during_verify_and_evaluate(self) -> None:
        """Independently verify via sys.addaudithook in a fresh process that host exec count for strategy.py is 0."""
        probe = (
            "import json, shutil, sys, tempfile\n"
            "from decimal import Decimal\n"
            "from pathlib import Path\n"
            "sys.path[:0] = [sys.argv[1], sys.argv[2]]\n"
            "repo = Path(sys.argv[1])\n"
            "from catos_lite.folder_adapter import FolderSlotSpec, TIMEFRAME_MS, VirtualSlotPosition, evaluate_folder_slot\n"
            "from catos_lite.ledger import MarketSeriesStore\n"
            "from catos_lite.strategy_approval import StrategyApprovalLedger, verify_folder_strategy\n"
            "from test_strategy_isolation_security import _make_candles\n"
            "exec_hits = []\n"
            "def hook(event, args):\n"
            "    if event == 'exec' and 'strategy.py' in str(getattr(args[0], 'co_filename', '')):\n"
            "        exec_hits.append(str(getattr(args[0], 'co_filename', '')))\n"
            "sys.addaudithook(hook)\n"
            "with tempfile.TemporaryDirectory() as td:\n"
            "    root = Path(td)\n"
            "    shutil.copytree(repo / 'strategies' / 'example-sma-cross', root / 'strategies' / 'example-sma-cross',\n"
            "                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))\n"
            "    ver = verify_folder_strategy(root, 'example-sma-cross', MarketSeriesStore(None))\n"
            "    ledger = StrategyApprovalLedger(root / 'approvals.jsonl')\n"
            "    ledger.append_approval(verification=ver, confirm_text='核准策略')\n"
            "    bars = _make_candles(80, '4h')\n"
            "    slot = FolderSlotSpec(slot_id='folder:example-sma-cross@4h', folder='example-sma-cross',\n"
            "                          timeframe='4h', quantity=Decimal('1'), require_approval=True,\n"
            "                          pinned_source_sha256=ver['source_sha256'], pinned_manifest_sha256=ver['manifest_sha256'])\n"
            "    ev = evaluate_folder_slot(root, slot, candles=bars, position=VirtualSlotPosition(),\n"
            "                              portfolio_equity_usdt=Decimal('20000'),\n"
            "                              now_ms=bars[-1].open_time_ms + TIMEFRAME_MS['4h'] + 1000, approval_ledger=ledger)\n"
            "print(json.dumps({'ver_ok': ver['verifiable'], 'ev_ok': ev.ok, 'exec_hits': exec_hits}))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", probe, str(REPO), str(REPO / "tests")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertTrue(data["ver_ok"])
        self.assertTrue(data["ev_ok"])
        self.assertEqual(data["exec_hits"], [], f"Host process executed strategy.py: {data['exec_hits']}")

    def test_replay_consistency_binds_hashes_and_runs_in_isolated_worker(self) -> None:
        """High 2: catos/replay_consistency must bind replay hashes and never exec strategy.py in host process."""
        probe = (
            "import asyncio, json, os, shutil, sys, tempfile\n"
            "from decimal import Decimal\n"
            "from pathlib import Path\n"
            "from unittest import mock\n"
            "sys.path[:0] = [sys.argv[1], sys.argv[2]]\n"
            "repo = Path(sys.argv[1])\n"
            "from catos import account_lock, local_sim_replay, replay_consistency, research, research_catalog, strategy_approvals, strategy_folder\n"
            "exec_hits = []\n"
            "def hook(event, args):\n"
            "    if event == 'exec' and 'strategy.py' in str(getattr(args[0], 'co_filename', '')):\n"
            "        exec_hits.append(str(getattr(args[0], 'co_filename', '')))\n"
            "with tempfile.TemporaryDirectory() as td:\n"
            "    root = Path(td)\n"
            "    dst = root / 'strategies' / 'example-sma-cross'\n"
            "    shutil.copytree(repo / 'strategies' / 'example-sma-cross', dst, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))\n"
            "    env = {strategy_folder.HOME_ENV: str(root), strategy_approvals.ENV_PATH: str(root / 'approvals.jsonl')}\n"
            "    with mock.patch.dict(os.environ, env), mock.patch.object(account_lock, 'LOCK_DIRECTORY', root / 'locks'):\n"
            "        profile = {\n"
            "            'schema': 'catos.strategy-deployment', 'schema_version': 1,\n"
            "            'strategy_id': 'example-sma-cross', 'version': 'v1',\n"
            "            'parameters': {'fast': 5, 'slow': 10}, 'quantity': '2',\n"
            "            'inst_id': 'BTC-USDT-SWAP', 'timeframe_ms': 900000, 'warmup_bars': 10,\n"
            "            'initial_balance': '10000', 'fee_rate': '0.0005', 'slippage_bps': '2',\n"
            "        }\n"
            "        artifact, _ = strategy_approvals.deployment_identity(profile)\n"
            "        rec = strategy_approvals.approve(strategy_id='example-sma-cross', version='v1',\n"
            "                                         sha256=artifact['sha256'], profile=profile, confirm=lambda *a: True)\n"
            "        series = tuple(research.Candle(1_704_067_200_000 + i * 900_000, Decimal(p), Decimal(p)+Decimal('2'), Decimal(p)-Decimal('2'), Decimal(p))\n"
            "                       for i, p in enumerate(['100']*12 + ['110']*8 + ['95']*8 + ['115']*8))\n"
            "        run_dir = root / 'replay'\n"
            "        asyncio.run(local_sim_replay.replay_bars(record=rec, contract=research_catalog.SYNTHETIC_CONTRACT, bars=series, output_dir=run_dir))\n"
            "        sys.addaudithook(hook)\n"
            "        rep = replay_consistency.compare_run(run_dir, series, research_catalog.SYNTHETIC_CONTRACT)\n"
            "        # Now test TOCTOU swap between compare_run's pre-check and research_run execution\n"
            "        real_facts = replay_consistency.ledger_facts\n"
            "        def swap_after_precheck(db):\n"
            "            orig = (dst / 'strategy.py').read_text(encoding='utf-8')\n"
            "            (dst / 'strategy.py').write_text(orig + '\\n# swapped after precheck\\n', encoding='utf-8')\n"
            "            return real_facts(db)\n"
            "        toctou_rejected = False\n"
            "        with mock.patch.object(replay_consistency, 'ledger_facts', side_effect=swap_after_precheck):\n"
            "            try:\n"
            "                replay_consistency.compare_run(run_dir, series, research_catalog.SYNTHETIC_CONTRACT)\n"
            "            except ValueError as err:\n"
            "                toctou_rejected = 'strategy_source_changed_since_replay' in str(err)\n"
            "print(json.dumps({'passed': rep['passed'], 'exec_hits': exec_hits, 'toctou_rejected': toctou_rejected}))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", probe, str(REPO), str(REPO / "tests")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=90,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertTrue(data["passed"])
        self.assertEqual(data["exec_hits"], [], f"replay_consistency executed strategy.py in host process: {data['exec_hits']}")
        self.assertTrue(data["toctou_rejected"], "replay_consistency failed to reject file swap after pre-check!")

    def test_approve_api_binds_expected_hashes_and_rejects_stale_with_409(self) -> None:
        """High 3: /strategies/folder/{folder}/approve must bind full 64-hex hashes and return 409 on edit without running."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            strat_dir = _copy_strategy(root, "example-sma-cross")
            app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
            client = TestClient(app)

            ext = client.get("/api/portfolio/extensions").json()
            item = next(x for x in ext["folder_strategies"] if x["folder"] == "example-sma-cross")
            self.assertEqual(len(item["source_sha256"]), 64, "scan_folder_strategies must return full 64-char source_sha256")
            self.assertEqual(len(item["manifest_sha256"]), 64, "scan_folder_strategies must return full 64-char manifest_sha256")

            # Missing expected hashes -> 400 (never approves blindly)
            r_missing = client.post(
                "/api/portfolio/strategies/folder/example-sma-cross/approve",
                json={"confirm_text": "核准策略", "operator_note": "missing-hash"},
            )
            self.assertEqual(r_missing.status_code, 400, r_missing.text)

            # Edit strategy.py after the user loaded the listing -> stale hashes must return 409 with ZERO subprocess runs
            src_path = strat_dir / "strategy.py"
            src_path.write_text(src_path.read_text(encoding="utf-8") + "\n# edited after user inspected\n", encoding="utf-8")
            with mock.patch.object(
                strategy_approval, "run_isolated_strategy_subprocess", side_effect=AssertionError("stale approve must not run code")
            ):
                r_stale = client.post(
                    "/api/portfolio/strategies/folder/example-sma-cross/approve",
                    json={
                        "confirm_text": "核准策略",
                        "operator_note": "stale-hash",
                        "expected_source_sha256": item["source_sha256"],
                        "expected_manifest_sha256": item["manifest_sha256"],
                    },
                )
            self.assertEqual(r_stale.status_code, 409, r_stale.text)
            self.assertFalse((root / "work" / "strategy-approvals" / "approvals.jsonl").exists())

            # Reload fresh hashes -> approve succeeds with exact new hash
            ext2 = client.get("/api/portfolio/extensions").json()
            item2 = next(x for x in ext2["folder_strategies"] if x["folder"] == "example-sma-cross")
            self.assertNotEqual(item2["source_sha256"], item["source_sha256"])
            r_ok = client.post(
                "/api/portfolio/strategies/folder/example-sma-cross/approve",
                json={
                    "confirm_text": "核准策略",
                    "operator_note": "fresh-hash",
                    "expected_source_sha256": item2["source_sha256"],
                    "expected_manifest_sha256": item2["manifest_sha256"],
                },
            )
            self.assertEqual(r_ok.status_code, 200, r_ok.text)
            self.assertEqual(r_ok.json()["approval"]["source_sha256"], item2["source_sha256"])

    def test_isolated_subprocess_streams_output_bounds_and_strict_protocol_validation(self) -> None:
        """High 4: Streaming pipe limits, protocol token + strict schema validation (no 0-bar pass, no missing-target hold)."""
        bars = _make_candles(80, "4h")
        now_ms = bars[-1].open_time_ms + TIMEFRAME_MS["4h"] + 1000
        bars_wire = [[b.open_time_ms, str(b.open), str(b.high), str(b.low), str(b.close)] for b in bars[:10]]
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

        # 4a. Strategy writing huge stderr must reach on_bar (has ready=True) and be killed with strategy_output_limit
        noisy_src = (
            "class Noisy:\n"
            "    def update_indicators(self, b): pass\n"
            "    @property\n"
            "    def ready(self): return True\n"
            "    def on_bar(self, b, a):\n"
            "        raise RuntimeError('X' * 200000)\n"
        )
        import hashlib

        with self.assertRaises(strategy_approval.IsolatedStrategyError) as ctx_err:
            strategy_approval.run_isolated_strategy_subprocess(
                {
                    "mode": "evaluate",
                    "source_text": noisy_src,
                    "expected_source_sha256": hashlib.sha256(noisy_src.encode("utf-8")).hexdigest(),
                    "source_filename": "strategies/noisy/strategy.py",
                    "entry_name": "Noisy",
                    "params": {},
                    "quantity": "1",
                    "candles": bars_wire,
                    "account_view": acct_wire,
                }
            )
        self.assertEqual(ctx_err.exception.code, "strategy_output_limit", str(ctx_err.exception))
        self.assertLessEqual(len(str(ctx_err.exception)), 600)

        # 4b. Strategy printing fake protocol JSON + huge stdout flood goes to os.devnull without spoofing or OOM
        spoof_src = (
            "from decimal import Decimal\n"
            "class Spoof:\n"
            "    def update_indicators(self, b): pass\n"
            "    @property\n"
            "    def ready(self): return True\n"
            "    def on_bar(self, b, a):\n"
            "        print('{\"status\": \"ok\", \"target\": \"999999\"}')\n"
            "        print('P' * 300000)\n"
            "        return Decimal('2')\n"
        )
        reply = strategy_approval.run_isolated_strategy_subprocess(
            {
                "mode": "evaluate",
                "source_text": spoof_src,
                "expected_source_sha256": hashlib.sha256(spoof_src.encode("utf-8")).hexdigest(),
                "source_filename": "strategies/spoof/strategy.py",
                "entry_name": "Spoof",
                "params": {},
                "quantity": "1",
                "candles": bars_wire,
                "account_view": acct_wire,
            }
        )
        self.assertEqual(reply["status"], "ok")
        self.assertEqual(reply["target"], "2")

        # 4b2. Protocol token mismatch must be rejected by parent even if result JSON looks valid
        with mock.patch.object(strategy_approval.hmac, "compare_digest", return_value=False):
            with self.assertRaises(strategy_approval.IsolatedStrategyError) as ctx_tok:
                strategy_approval.run_isolated_strategy_subprocess(
                    {
                        "mode": "evaluate",
                        "source_text": spoof_src,
                        "expected_source_sha256": hashlib.sha256(spoof_src.encode("utf-8")).hexdigest(),
                        "source_filename": "strategies/spoof/strategy.py",
                        "entry_name": "Spoof",
                        "params": {},
                        "quantity": "1",
                        "candles": bars_wire,
                        "account_view": acct_wire,
                    }
                )
            self.assertEqual(ctx_tok.exception.code, "strategy_protocol_error")

        # 4c. verify_folder_strategy must reject bars_compared == 0 even when mismatch_count == 0
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_strategy(root, "example-sma-cross")
            with mock.patch.object(
                strategy_approval,
                "run_isolated_strategy_subprocess",
                return_value={"bars_compared": 0, "mismatch_count": 0, "mismatches": [], "sample_signals": []},
            ):
                ver = verify_folder_strategy(root, "example-sma-cross", MarketSeriesStore(None))
            self.assertFalse(ver["verifiable"], "bars_compared=0 must NEVER pass verification")
            self.assertFalse(ver["restart_consistent"])

            # 4d. evaluate_folder_slot must reject missing 'target' key in reply (must NOT silently hold_existing)
            slot = FolderSlotSpec(
                slot_id="folder:example-sma-cross@4h",
                folder="example-sma-cross",
                timeframe="4h",
                quantity=D("1"),
                require_approval=False,
            )
            with mock.patch.object(
                folder_adapter,
                "run_isolated_strategy_subprocess",
                return_value={"status": "ok"},  # missing required 'target' key!
            ):
                ev = evaluate_folder_slot(
                    root,
                    slot,
                    candles=bars,
                    position=VirtualSlotPosition(balance=D("1000"), equity=D("1000")),
                    portfolio_equity_usdt=D("20000"),
                    now_ms=now_ms,
                )
            self.assertFalse(ev.ok, "Reply missing 'target' must fail closed, not hold_existing")
            self.assertFalse(ev.should_trade)
            self.assertEqual(ev.status, "blocked")

    def test_cp950_chinese_strategy_source_and_error_message_work(self) -> None:
        """Medium 5: Traditional Chinese comments and Chinese exceptions must work even without PYTHONUTF8."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            strat_dir = _copy_strategy(root, "example-sma-cross")
            src_path = strat_dir / "strategy.py"
            src_path.write_text("# 中文註解，使用收盤價\n" + src_path.read_text(encoding="utf-8"), encoding="utf-8")

            env_no_utf8 = {k: v for k, v in os.environ.items() if k.upper() != "PYTHONUTF8"}
            with mock.patch.dict(os.environ, env_no_utf8, clear=True):
                ver = verify_folder_strategy(root, "example-sma-cross", MarketSeriesStore(None))
                self.assertTrue(ver["static_ok"], str(ver))
                self.assertTrue(ver["restart_consistent"], str(ver))
                self.assertTrue(ver["verifiable"], str(ver))

                bars = _make_candles(80, "4h")
                slot = FolderSlotSpec(
                    slot_id="folder:example-sma-cross@4h",
                    folder="example-sma-cross",
                    timeframe="4h",
                    quantity=D("1"),
                    require_approval=False,
                )
                ev = evaluate_folder_slot(
                    root,
                    slot,
                    candles=bars,
                    position=VirtualSlotPosition(balance=D("1000"), equity=D("1000")),
                    portfolio_equity_usdt=D("20000"),
                    now_ms=bars[-1].open_time_ms + TIMEFRAME_MS["4h"] + 1000,
                )
                self.assertTrue(ev.ok, str(ev))

                # Chinese runtime error message must come back cleanly (no cp950 UnicodeEncodeError)
                err_dir = root / "strategies" / "zh-err"
                err_dir.mkdir(parents=True)
                (err_dir / "strategy.json").write_text(
                    json.dumps({"strategy_id": "zh-err", "version": "v1", "entry": "ZhErr", "lookback": 10}),
                    encoding="utf-8",
                )
                (err_dir / "strategy.py").write_text(
                    "from catos.research import Strategy\n"
                    "class ZhErr(Strategy):\n"
                    "    def update_indicators(self, bar): pass\n"
                    "    @property\n"
                    "    def ready(self): return True\n"
                    "    def on_bar(self, bar, account): raise ValueError('中文策略例外訊息')\n",
                    encoding="utf-8",
                )
                ver_err = verify_folder_strategy(root, "zh-err", MarketSeriesStore(None))
                self.assertFalse(ver_err["verifiable"])
                self.assertTrue(any("中文策略例外訊息" in msg for msg in ver_err["issues"]), ver_err["issues"])

    def test_malformed_manifest_does_not_crash_bootstrap_or_scan(self) -> None:
        """Medium 6: Non-object or malformed strategy.json must fail closed as invalid_manifest, never crash bootstrap."""
        for label, bad_json in (("empty_array", "[]"), ("number", "123"), ("bad_params_type", '{"strategy_id":"example-sma-cross","parameters":"oops"}')):
            with self.subTest(bad_manifest=label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                strat_dir = _copy_strategy(root, "example-sma-cross")
                (strat_dir / "strategy.json").write_text(bad_json, encoding="utf-8")

                slot = FolderSlotSpec(
                    slot_id="folder:example-sma-cross@4h",
                    folder="example-sma-cross",
                    timeframe="4h",
                    require_approval=False,
                )
                rep = folder_adapter.verify_folder_slot_integrity(root, slot)
                self.assertFalse(rep.ok)
                self.assertEqual(rep.reason, "invalid_manifest")

                app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
                client = TestClient(app)
                r_boot = client.post("/api/portfolio/shadow-follow/bootstrap", json={"base_nav_usdt": "64750"})
                self.assertEqual(r_boot.status_code, 200, r_boot.text)
                self.assertEqual(r_boot.json()["summary"]["total_slots"], 3)

                r_ext = client.get("/api/portfolio/extensions")
                self.assertEqual(r_ext.status_code, 200, r_ext.text)
                item = next(x for x in r_ext.json()["folder_strategies"] if x["folder"] == "example-sma-cross")
                self.assertFalse(item["static_ok"])

    def test_cli_verify_strategy_exists_and_honest_isolation_wording(self) -> None:
        """Medium 7: verify-strategy CLI exists and public notes must not overclaim OS-level hard credential isolation."""
        proc_help = subprocess.run(
            [sys.executable, "-B", "-m", "catos_lite", "--help"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
            check=False,
        )
        self.assertEqual(proc_help.returncode, 0, proc_help.stderr)
        self.assertIn("verify-strategy", proc_help.stdout)
        self.assertNotIn("approve-strategy", proc_help.stdout)

        proc_ver = subprocess.run(
            [sys.executable, "-B", "-m", "catos_lite", "verify-strategy", "example-sma-cross"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        self.assertEqual(proc_ver.returncode, 0, proc_ver.stderr)
        ver_out = json.loads(proc_ver.stdout)
        self.assertTrue(ver_out["verifiable"])
        self.assertEqual(len(ver_out["source_sha256"]), 64)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_strategy(root, "example-sma-cross")
            app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
            client = TestClient(app)
            note = client.get("/api/portfolio/extensions").json()["agent_mcp"]["approval_gate_note"]
            self.assertNotIn("始終硬隔離", note)
            self.assertIn("獨立 Python", note)

        blueprint = (REPO / "docs" / "catos-lite-blueprint.md").read_text(encoding="utf-8")
        self.assertNotIn("下單憑證硬隔離", blueprint)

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

    def test_approve_write_decoupled_from_scan_idempotent_and_revoke_invalidates_version(self) -> None:
        """Round 2 #1 (High): Write result separated from scan, same-version approve idempotent, revoke clears version."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_strategy(root, "example-sma-cross")
            _copy_strategy(root, "example-dual-thrust")
            app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
            client = TestClient(app)

            item = next(
                x for x in client.get("/api/portfolio/extensions").json()["folder_strategies"]
                if x["folder"] == "example-sma-cross"
            )
            payload = {
                "confirm_text": "核准策略",
                "operator_note": "r2-idempotent-test",
                "expected_source_sha256": item["source_sha256"],
                "expected_manifest_sha256": item["manifest_sha256"],
            }

            # 1a. Post-write scan failure MUST NOT turn a committed approval into HTTP 500
            from catos_lite import api as lite_api

            with mock.patch.object(lite_api, "scan_folder_strategies", side_effect=RuntimeError("simulated scan crash")):
                r1 = client.post("/api/portfolio/strategies/folder/example-sma-cross/approve", json=payload)
            self.assertEqual(r1.status_code, 200, r1.text)
            body1 = r1.json()
            self.assertTrue(body1["ok"])
            self.assertFalse(body1.get("folder_strategies_refreshed", True))
            self.assertTrue(body1.get("scan_warning"))
            aid1 = body1["approval"]["approval_id"]

            # 1b. Retrying approval for the exact same version (even at a later timestamp) MUST be idempotent
            with mock.patch.object(strategy_approval, "_now_utc_iso", return_value="2099-01-01T00:00:09Z"):
                r2 = client.post("/api/portfolio/strategies/folder/example-sma-cross/approve", json=payload)
            self.assertEqual(r2.status_code, 200, r2.text)
            aid2 = r2.json()["approval"]["approval_id"]
            self.assertEqual(aid1, aid2, "Re-approving same version must be idempotent and reuse the active approval_id")

            approvals_file = root / "work" / "strategy-approvals" / "approvals.jsonl"
            ledger = StrategyApprovalLedger(approvals_file)
            recs, chain_ok = ledger.load_records()
            self.assertTrue(chain_ok)
            self.assertEqual(sum(1 for r in recs if r.get("action") == "approve"), 1)

            # 1c. Revoke (even if scan fails right after revoke) returns 200 and completely invalidates slot eligibility
            with mock.patch.object(lite_api, "scan_folder_strategies", side_effect=RuntimeError("scan crash on revoke")):
                r_rev = client.post(
                    f"/api/portfolio/strategies/folder/{aid2}/revoke",
                    json={"confirm_text": "撤銷核准", "reason": "r2-revoke"},
                )
            self.assertEqual(r_rev.status_code, 200, r_rev.text)
            self.assertFalse(r_rev.json().get("folder_strategies_refreshed", True))

            slot = FolderSlotSpec(
                slot_id="folder:example-sma-cross@4h",
                folder="example-sma-cross",
                timeframe="4h",
                quantity=D("1"),
                require_approval=True,
            )
            rep = folder_adapter.verify_folder_slot_integrity(root, slot, approval_ledger=ledger)
            self.assertFalse(rep.ok, "Revoked version must NOT remain eligible")
            self.assertEqual(rep.reason, "approval_missing_or_revoked")

            # 1d. Legacy ledger containing 2 duplicate approve records for the same version: revoking 1 invalidates version
            legacy_path = root / "legacy-dup-approvals.jsonl"
            prev = "GENESIS"
            dup_ids = []
            for idx, ts in enumerate(("2026-12-25T01:00:00Z", "2026-12-25T01:00:05Z")):
                aid = f"legacydup{idx:023d}"
                dup_ids.append(aid)
                body = {
                    "approval_id": aid,
                    "action": "approve",
                    "ts_utc": ts,
                    "folder": "example-sma-cross",
                    "strategy_id": "example-sma-cross",
                    "version": "v1",
                    "manifest_sha256": item["manifest_sha256"],
                    "source_sha256": item["source_sha256"],
                    "bars_compared": 20,
                    "operator_note": f"dup-{idx}",
                    "prev_hash": prev,
                }
                rec = {**body, "record_hash": strategy_approval._record_hash(body)}
                prev = rec["record_hash"]
                with legacy_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            legacy_ledger = StrategyApprovalLedger(legacy_path)
            legacy_ledger.append_revoke(approval_id=dup_ids[-1], confirm_text="撤銷核准", reason="revoke-latest")
            active_legacy, legacy_ok = legacy_ledger.active_approvals()
            self.assertTrue(legacy_ok)
            self.assertNotIn("example-sma-cross", active_legacy)
            rep_legacy = folder_adapter.verify_folder_slot_integrity(root, slot, approval_ledger=legacy_ledger)
            self.assertFalse(rep_legacy.ok)
            self.assertEqual(rep_legacy.reason, "approval_missing_or_revoked")

    def test_manifest_strict_integer_parsing_rejects_floats_and_overflow_without_500(self) -> None:
        """Round 2 #2 (Medium): Non-integer defaults/lookbacks (20.9, 1e400, NaN) must be rejected per-folder, never 500."""
        bad_cases = (
            ("float_default", '{"strategy_id":"example-sma-cross","version":"v1","entry":"SmaCross","lookback":"slow","parameters":[{"name":"fast","default":20.9},{"name":"slow","default":50}]}'),
            ("overflow_1e400", '{"strategy_id":"example-sma-cross","version":"v1","entry":"SmaCross","lookback":"slow","parameters":[{"name":"fast","default":1e400},{"name":"slow","default":50}]}'),
            ("nan_default", '{"strategy_id":"example-sma-cross","version":"v1","entry":"SmaCross","lookback":"slow","parameters":[{"name":"fast","default":NaN},{"name":"slow","default":50}]}'),
            ("float_lookback", '{"strategy_id":"example-sma-cross","version":"v1","entry":"SmaCross","lookback":20.9,"parameters":[{"name":"fast","default":20},{"name":"slow","default":50}]}'),
            ("overflow_lookback", '{"strategy_id":"example-sma-cross","version":"v1","entry":"SmaCross","lookback":1e400,"parameters":[{"name":"fast","default":20},{"name":"slow","default":50}]}'),
            ("str_default", '{"strategy_id":"example-sma-cross","version":"v1","entry":"SmaCross","lookback":"slow","parameters":[{"name":"fast","default":"20"},{"name":"slow","default":50}]}'),
        )
        for label, raw_json in bad_cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                strat_dir = _copy_strategy(root, "example-sma-cross")
                _copy_strategy(root, "example-dual-thrust")
                (strat_dir / "strategy.json").write_text(raw_json, encoding="utf-8")

                slot = FolderSlotSpec(
                    slot_id="folder:example-sma-cross@4h",
                    folder="example-sma-cross",
                    timeframe="4h",
                    require_approval=False,
                )
                rep = folder_adapter.verify_folder_slot_integrity(root, slot)
                self.assertFalse(rep.ok, f"{label} must fail integrity check")
                self.assertEqual(rep.reason, "invalid_manifest", f"{label}: got {rep.reason}")

                ver = verify_folder_strategy(root, "example-sma-cross", MarketSeriesStore(None))
                self.assertFalse(ver["static_ok"], f"{label} must fail verify static_ok")
                self.assertFalse(ver["verifiable"], f"{label} must not be verifiable")

                app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
                client = TestClient(app)
                r_ext = client.get("/api/portfolio/extensions")
                self.assertEqual(r_ext.status_code, 200, f"{label} /extensions returned {r_ext.status_code}: {r_ext.text}")
                by_folder = {x["folder"]: x for x in r_ext.json()["folder_strategies"]}
                self.assertFalse(by_folder["example-sma-cross"]["static_ok"], f"{label} must mark broken folder invalid")
                self.assertTrue(by_folder["example-dual-thrust"]["static_ok"], f"{label} must not break sibling folder")

                r_boot = client.post("/api/portfolio/shadow-follow/bootstrap", json={"base_nav_usdt": "64750"})
                self.assertEqual(r_boot.status_code, 200, f"{label} bootstrap returned {r_boot.status_code}: {r_boot.text}")
                self.assertEqual(r_boot.json()["summary"]["total_slots"], 3)

    def test_cli_api_and_shadow_follow_share_approval_path_resolution_and_display(self) -> None:
        """Round 2 #4 (Medium): CLI, API, and shadow-follow share approval path resolution and print resolved path."""
        import contextlib
        import io
        from tests import legacy_lite_cli as lite_cli
        from catos_lite.portfolio_runtime import PortfolioRuntime

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "proj"
            other_cwd = base / "elsewhere"
            other_cwd.mkdir(parents=True)
            _copy_strategy(root, "example-sma-cross")
            custom_approvals = (base / "override" / "custom-approvals.jsonl").resolve()

            # 4a. With env var set: PortfolioRuntime, resolve helper, and CLI all resolve to custom_approvals
            with mock.patch.dict(os.environ, {"CATOS_PORTFOLIO_STRATEGY_APPROVALS": str(custom_approvals)}):
                rt = PortfolioRuntime(project_root=root, data_dir=self.archive, work_dir=root / "work")
                self.assertEqual(rt.resolve_approvals().resolve(), custom_approvals)
                self.assertEqual(
                    strategy_approval.resolve_portfolio_approvals_path(project_root=root).resolve(),
                    custom_approvals,
                )

                ver = verify_folder_strategy(root, "example-sma-cross", MarketSeriesStore(None))
                printed_before_input: list[str] = []
                buf = io.StringIO()

                def fake_input(prompt: str = "") -> str:
                    printed_before_input.append(buf.getvalue())
                    return "核准策略"

                old_cwd = os.getcwd()
                try:
                    os.chdir(other_cwd)
                    with (
                        mock.patch.object(sys.stdin, "isatty", return_value=True),
                        mock.patch("builtins.input", side_effect=fake_input),
                        contextlib.redirect_stdout(buf),
                    ):
                        rc = lite_cli.main([
                            "approve-strategy",
                            "example-sma-cross",
                            "--project-root",
                            str(root),
                            "--source-sha256",
                            ver["source_sha256"],
                            "--manifest-sha256",
                            ver["manifest_sha256"],
                        ])
                finally:
                    os.chdir(old_cwd)
                self.assertEqual(rc, 0, buf.getvalue())
                self.assertTrue(printed_before_input, "CLI must prompt for confirmation")
                self.assertIn(
                    str(custom_approvals),
                    printed_before_input[0],
                    f"CLI must display resolved approvals path before confirmation: {printed_before_input[0]}",
                )
                self.assertTrue(custom_approvals.is_file(), "CLI must write to CATOS_PORTFOLIO_STRATEGY_APPROVALS")
                self.assertFalse((other_cwd / "outputs").exists(), "CLI must NOT write under unrelated cwd")

                # Shadow-follow engine using the same resolved approvals file recognizes the approval
                ledger = StrategyApprovalLedger(rt.resolve_approvals())
                active, chain_ok = ledger.active_approvals()
                self.assertTrue(chain_ok)
                self.assertIn("example-sma-cross", active)
                aid = active["example-sma-cross"]["approval_id"]

                # Revoke via CLI with same env var must display path and revoke the same file
                buf_rev = io.StringIO()
                rev_before: list[str] = []

                def fake_rev_input(prompt: str = "") -> str:
                    rev_before.append(buf_rev.getvalue())
                    return "撤銷核准"

                old_cwd = os.getcwd()
                try:
                    os.chdir(other_cwd)
                    with (
                        mock.patch.object(sys.stdin, "isatty", return_value=True),
                        mock.patch("builtins.input", side_effect=fake_rev_input),
                        contextlib.redirect_stdout(buf_rev),
                    ):
                        rc_rev = lite_cli.main(["revoke-strategy", aid, "--project-root", str(root)])
                finally:
                    os.chdir(old_cwd)
                self.assertEqual(rc_rev, 0, buf_rev.getvalue())
                self.assertIn(str(custom_approvals), rev_before[0])
                active_after, ok_after = ledger.active_approvals()
                self.assertTrue(ok_after)
                self.assertNotIn("example-sma-cross", active_after)

            # 4b. Without env var: defaults under --project-root/outputs/core-portfolio/strategy-approvals/approvals.jsonl
            clean_env = {k: v for k, v in os.environ.items() if k != "CATOS_PORTFOLIO_STRATEGY_APPROVALS"}
            with mock.patch.dict(os.environ, clean_env, clear=True):
                expected_default = (root / "outputs" / "core-portfolio" / "strategy-approvals" / "approvals.jsonl").resolve()
                self.assertEqual(
                    strategy_approval.resolve_portfolio_approvals_path(project_root=root).resolve(),
                    expected_default,
                )

    def test_approve_api_returns_409_when_file_changes_mid_verification(self) -> None:
        """Round 2 #5 (Low): File modification mid-verification during /approve must return 409 with version-changed detail."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            strat_dir = _copy_strategy(root, "example-sma-cross")
            app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
            client = TestClient(app)

            item = next(
                x for x in client.get("/api/portfolio/extensions").json()["folder_strategies"]
                if x["folder"] == "example-sma-cross"
            )
            real_sub = strategy_approval.run_isolated_strategy_subprocess

            def swap_mid_verify(payload, **kwargs):
                res = real_sub(payload, **kwargs)
                src_p = strat_dir / "strategy.py"
                src_p.write_text(src_p.read_text(encoding="utf-8") + "\n# mid-verify swap\n", encoding="utf-8")
                return res

            with mock.patch.object(strategy_approval, "run_isolated_strategy_subprocess", side_effect=swap_mid_verify):
                r = client.post(
                    "/api/portfolio/strategies/folder/example-sma-cross/approve",
                    json={
                        "confirm_text": "核准策略",
                        "operator_note": "mid-swap",
                        "expected_source_sha256": item["source_sha256"],
                        "expected_manifest_sha256": item["manifest_sha256"],
                    },
                )
            self.assertEqual(r.status_code, 409, f"Expected 409 on mid-verification swap, got {r.status_code}: {r.text}")
            self.assertIn("變動", r.json().get("detail", ""))
            self.assertFalse((root / "work" / "strategy-approvals" / "approvals.jsonl").exists())

    def test_approval_rollback_a_to_b_to_a_and_revoke_b_never_revives_a(self) -> None:
        """Round 3 High 1: A -> B -> A must re-activate A cleanly; A -> B -> revoke B must NEVER revive A."""
        for mode in ("source_py", "manifest_json"):
            with self.subTest(edit_target=mode), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                strat_dir = _copy_strategy(root, "example-sma-cross")
                src_path = strat_dir / "strategy.py"
                man_path = strat_dir / "strategy.json"
                orig_src = src_path.read_text(encoding="utf-8")
                orig_man = man_path.read_text(encoding="utf-8")

                app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
                client = TestClient(app)
                ledger = StrategyApprovalLedger(root / "work" / "strategy-approvals" / "approvals.jsonl")
                slot = FolderSlotSpec(
                    slot_id="folder:example-sma-cross@4h",
                    folder="example-sma-cross",
                    timeframe="4h",
                    quantity=D("1"),
                    require_approval=True,
                )

                def _item() -> dict:
                    ext = client.get("/api/portfolio/extensions").json()
                    return next(x for x in ext["folder_strategies"] if x["folder"] == "example-sma-cross")

                def _approve(note: str) -> dict:
                    it = _item()
                    r = client.post(
                        "/api/portfolio/strategies/folder/example-sma-cross/approve",
                        json={
                            "confirm_text": "核准策略",
                            "operator_note": note,
                            "expected_source_sha256": it["source_sha256"],
                            "expected_manifest_sha256": it["manifest_sha256"],
                        },
                    )
                    self.assertEqual(r.status_code, 200, r.text)
                    return r.json()

                # 1. Approve version A
                res_a1 = _approve("vA-1")
                aid_a1 = res_a1["approval"]["approval_id"]
                item_a1 = next(x for x in res_a1["folder_strategies"] if x["folder"] == "example-sma-cross")
                self.assertTrue(item_a1["approved"])
                self.assertFalse(item_a1["hash_changed"])
                self.assertTrue(folder_adapter.verify_folder_slot_integrity(root, slot, approval_ledger=ledger).ok)

                # 2. Switch to version B and approve
                if mode == "source_py":
                    src_path.write_text(orig_src + "\n# version B\n", encoding="utf-8")
                else:
                    m_obj = json.loads(orig_man)
                    m_obj["description"] = "version B description"
                    man_path.write_text(json.dumps(m_obj, ensure_ascii=False, indent=2), encoding="utf-8")
                res_b = _approve("vB")
                aid_b = res_b["approval"]["approval_id"]
                self.assertNotEqual(aid_b, aid_a1)
                self.assertTrue(folder_adapter.verify_folder_slot_integrity(root, slot, approval_ledger=ledger).ok)

                # 3. Roll back files to version A and re-approve -> MUST become active immediately
                src_path.write_text(orig_src, encoding="utf-8")
                man_path.write_text(orig_man, encoding="utf-8")
                res_a2 = _approve("vA-rollback")
                aid_a2 = res_a2["approval"]["approval_id"]
                self.assertNotIn(aid_a2, (aid_a1, aid_b), "Rollback re-approval must issue a fresh active approval_id")
                item_a2 = next(x for x in res_a2["folder_strategies"] if x["folder"] == "example-sma-cross")
                self.assertTrue(item_a2["approved"], f"A->B->A response must report approved=True: {item_a2}")
                self.assertFalse(item_a2["hash_changed"], f"A->B->A response must report hash_changed=False: {item_a2}")
                self.assertEqual(item_a2["approval_id"], aid_a2)
                rep_a2 = folder_adapter.verify_folder_slot_integrity(root, slot, approval_ledger=ledger)
                self.assertTrue(rep_a2.ok, f"Slot eligibility after A->B->A failed: {rep_a2.reason}")
                self.assertEqual(rep_a2.approval_id, aid_a2)

                # 4. Re-approving active version A is idempotent
                recs_before, _ = ledger.load_records()
                res_a2_dup = _approve("vA-idempotent")
                self.assertEqual(res_a2_dup["approval"]["approval_id"], aid_a2)
                recs_after, _ = ledger.load_records()
                self.assertEqual(len(recs_after), len(recs_before))

                # 5. Switch to B again, approve B, then revoke B -> A MUST NOT revive!
                if mode == "source_py":
                    src_path.write_text(orig_src + "\n# version B\n", encoding="utf-8")
                else:
                    m_obj = json.loads(orig_man)
                    m_obj["description"] = "version B description"
                    man_path.write_text(json.dumps(m_obj, ensure_ascii=False, indent=2), encoding="utf-8")
                res_b2 = _approve("vB-2")
                aid_b2 = res_b2["approval"]["approval_id"]
                r_rev_b2 = client.post(
                    f"/api/portfolio/strategies/folder/{aid_b2}/revoke",
                    json={"confirm_text": "撤銷核准", "reason": "revoke-b2"},
                )
                self.assertEqual(r_rev_b2.status_code, 200, r_rev_b2.text)
                active_after_rev, ok_after_rev = ledger.active_approvals()
                self.assertTrue(ok_after_rev)
                self.assertNotIn("example-sma-cross", active_after_rev, "Revoking B must NOT revive superseded A")
                # Even if disk reverts to A, slot must stay rejected
                src_path.write_text(orig_src, encoding="utf-8")
                man_path.write_text(orig_man, encoding="utf-8")
                rep_none = folder_adapter.verify_folder_slot_integrity(root, slot, approval_ledger=ledger)
                self.assertFalse(rep_none.ok)
                self.assertEqual(rep_none.reason, "approval_missing_or_revoked")

    def test_stale_revoke_replay_and_same_second_reapprove_unique_id(self) -> None:
        """Round 3 High 2: Same-second re-approve gets unique ID; replaying old revoke never revokes newer approval."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            strat_dir = _copy_strategy(root, "example-sma-cross")
            src_path = strat_dir / "strategy.py"
            orig_src = src_path.read_text(encoding="utf-8")
            app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
            client = TestClient(app)
            ledger = StrategyApprovalLedger(root / "work" / "strategy-approvals" / "approvals.jsonl")
            slot = FolderSlotSpec(
                slot_id="folder:example-sma-cross@4h",
                folder="example-sma-cross",
                timeframe="4h",
                quantity=D("1"),
                require_approval=True,
            )

            item = next(
                x for x in client.get("/api/portfolio/extensions").json()["folder_strategies"]
                if x["folder"] == "example-sma-cross"
            )
            approve_body = {
                "confirm_text": "核准策略",
                "operator_note": "same-sec",
                "expected_source_sha256": item["source_sha256"],
                "expected_manifest_sha256": item["manifest_sha256"],
            }

            # Freeze clock to the exact same second across approve -> revoke -> re-approve
            with mock.patch.object(strategy_approval, "_now_utc_iso", return_value="2026-12-25T12:00:00Z"):
                r1 = client.post("/api/portfolio/strategies/folder/example-sma-cross/approve", json=approve_body)
                self.assertEqual(r1.status_code, 200, r1.text)
                id1 = r1.json()["approval"]["approval_id"]

                rev1 = client.post(
                    f"/api/portfolio/strategies/folder/{id1}/revoke",
                    json={"confirm_text": "撤銷核准", "reason": "first-revoke"},
                )
                self.assertEqual(rev1.status_code, 200, rev1.text)
                rev1_rec = rev1.json()["revocation"]
                self.assertFalse(folder_adapter.verify_folder_slot_integrity(root, slot, approval_ledger=ledger).ok)

                r2 = client.post("/api/portfolio/strategies/folder/example-sma-cross/approve", json=approve_body)
                self.assertEqual(r2.status_code, 200, r2.text)
                id2 = r2.json()["approval"]["approval_id"]
                self.assertNotEqual(id2, id1, "Re-approving within the same second MUST allocate a distinct approval_id")
                self.assertTrue(folder_adapter.verify_folder_slot_integrity(root, slot, approval_ledger=ledger).ok)

            # Replaying revoke for old id1 must be idempotent (no new line) and MUST NOT revoke active id2
            recs_before, _ = ledger.load_records()
            rev1_replay = client.post(
                f"/api/portfolio/strategies/folder/{id1}/revoke",
                json={"confirm_text": "撤銷核准", "reason": "stale-replay"},
            )
            self.assertEqual(rev1_replay.status_code, 200, rev1_replay.text)
            self.assertEqual(rev1_replay.json()["revocation"]["record_hash"], rev1_rec["record_hash"])
            recs_after, ok_chain = ledger.load_records()
            self.assertTrue(ok_chain)
            self.assertEqual(len(recs_after), len(recs_before), "Replaying revoked ID must not append duplicate revoke")
            rep_still_ok = folder_adapter.verify_folder_slot_integrity(root, slot, approval_ledger=ledger)
            self.assertTrue(rep_still_ok.ok, f"Stale revoke of id1 wrongly revoked id2: {rep_still_ok.reason}")
            self.assertEqual(rep_still_ok.approval_id, id2)

            # Switch to B (superseding id2), then attempt to revoke superseded id2 -> 409 Conflict, id3 stays active
            src_path.write_text(orig_src + "\n# version B for superseded test\n", encoding="utf-8")
            item_b = next(
                x for x in client.get("/api/portfolio/extensions").json()["folder_strategies"]
                if x["folder"] == "example-sma-cross"
            )
            r3 = client.post(
                "/api/portfolio/strategies/folder/example-sma-cross/approve",
                json={
                    "confirm_text": "核准策略",
                    "operator_note": "vB",
                    "expected_source_sha256": item_b["source_sha256"],
                    "expected_manifest_sha256": item_b["manifest_sha256"],
                },
            )
            self.assertEqual(r3.status_code, 200, r3.text)
            id3 = r3.json()["approval"]["approval_id"]
            rev_superseded = client.post(
                f"/api/portfolio/strategies/folder/{id2}/revoke",
                json={"confirm_text": "撤銷核准", "reason": "revoke-superseded-id2"},
            )
            self.assertEqual(rev_superseded.status_code, 409, rev_superseded.text)
            rep_b_still_ok = folder_adapter.verify_folder_slot_integrity(root, slot, approval_ledger=ledger)
            self.assertTrue(rep_b_still_ok.ok, f"Revoking superseded id2 must not affect id3: {rep_b_still_ok.reason}")
            self.assertEqual(rep_b_still_ok.approval_id, id3)

            # Legacy log compatibility: even if a pre-fix ledger already contains a stale duplicate revoke of id1
            # after id2 was approved for the same version, replaying must keep id2 active.
            legacy_replay_path = root / "legacy-stale-revoke.jsonl"
            prev = "GENESIS"
            seq = [
                {
                    "approval_id": "1" * 32,
                    "action": "approve",
                    "ts_utc": "2026-12-25T10:00:00Z",
                    "folder": "example-sma-cross",
                    "strategy_id": "example-sma-cross",
                    "version": "v1",
                    "manifest_sha256": item["manifest_sha256"],
                    "source_sha256": item["source_sha256"],
                    "bars_compared": 20,
                    "operator_note": "first",
                },
                {
                    "approval_id": "1" * 32,
                    "action": "revoke",
                    "ts_utc": "2026-12-25T10:01:00Z",
                    "folder": "example-sma-cross",
                    "strategy_id": "example-sma-cross",
                    "manifest_sha256": item["manifest_sha256"],
                    "source_sha256": item["source_sha256"],
                    "reason": "first-revoke",
                },
                {
                    "approval_id": "2" * 32,
                    "action": "approve",
                    "ts_utc": "2026-12-25T10:02:00Z",
                    "folder": "example-sma-cross",
                    "strategy_id": "example-sma-cross",
                    "version": "v1",
                    "manifest_sha256": item["manifest_sha256"],
                    "source_sha256": item["source_sha256"],
                    "bars_compared": 20,
                    "operator_note": "reapproved",
                },
                {
                    "approval_id": "1" * 32,
                    "action": "revoke",
                    "ts_utc": "2026-12-25T10:03:00Z",
                    "folder": "example-sma-cross",
                    "strategy_id": "example-sma-cross",
                    "manifest_sha256": item["manifest_sha256"],
                    "source_sha256": item["source_sha256"],
                    "reason": "legacy-stale-duplicate-revoke",
                },
            ]
            for entry in seq:
                body = {**entry, "prev_hash": prev}
                rec = {**body, "record_hash": strategy_approval._record_hash(body)}
                prev = rec["record_hash"]
                with legacy_replay_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            legacy_active, legacy_chain_ok = StrategyApprovalLedger(legacy_replay_path).active_approvals()
            self.assertTrue(legacy_chain_ok)
            self.assertEqual(legacy_active["example-sma-cross"]["approval_id"], "2" * 32)

    def test_relative_env_approvals_path_resolves_against_project_root_across_cwds(self) -> None:
        """Round 3 Minor 1: Relative CATOS_PORTFOLIO_STRATEGY_APPROVALS must resolve relative to project_root."""
        import contextlib
        import io
        from tests import legacy_lite_cli as lite_cli
        from catos_lite.portfolio_runtime import PortfolioRuntime

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "proj"
            cwd_cli = base / "cwd_cli"
            cwd_api = base / "cwd_api"
            cwd_cli.mkdir(parents=True)
            cwd_api.mkdir(parents=True)
            _copy_strategy(root, "example-sma-cross")

            rel_env = "custom-approvals/shared.jsonl"
            expected_path = (root / rel_env).resolve()

            with mock.patch.dict(os.environ, {"CATOS_PORTFOLIO_STRATEGY_APPROVALS": rel_env}):
                ver = verify_folder_strategy(root, "example-sma-cross", MarketSeriesStore(None))
                old_cwd = os.getcwd()
                try:
                    os.chdir(cwd_cli)
                    buf = io.StringIO()
                    with (
                        mock.patch.object(sys.stdin, "isatty", return_value=True),
                        mock.patch("builtins.input", return_value="核准策略"),
                        contextlib.redirect_stdout(buf),
                    ):
                        rc = lite_cli.main([
                            "approve-strategy",
                            "example-sma-cross",
                            "--project-root",
                            str(root),
                            "--source-sha256",
                            ver["source_sha256"],
                            "--manifest-sha256",
                            ver["manifest_sha256"],
                        ])
                    self.assertEqual(rc, 0, buf.getvalue())
                    self.assertIn(str(expected_path), buf.getvalue())
                    self.assertTrue(expected_path.is_file())
                    self.assertFalse((cwd_cli / rel_env).exists())

                    os.chdir(cwd_api)
                    rt = PortfolioRuntime(project_root=root, data_dir=self.archive, work_dir=root / "work")
                    self.assertEqual(rt.resolve_approvals(), expected_path)
                    app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
                    client = TestClient(app)
                    ext = client.get("/api/portfolio/extensions").json()
                    item = next(x for x in ext["folder_strategies"] if x["folder"] == "example-sma-cross")
                    self.assertTrue(item["approved"], f"API in another cwd must see CLI approval: {item}")
                    self.assertFalse((cwd_api / rel_env).exists())
                finally:
                    os.chdir(old_cwd)

    def test_invalid_lookback_rejected_before_approval_same_rule_as_adapter(self) -> None:
        """Round 3 Minor 2: Out-of-range lookback (0, -5, 513, param=0) must be rejected before approval."""
        cases = (
            ("lookback_zero", lambda m: m.update(lookback=0)),
            ("lookback_negative", lambda m: m.update(lookback=-5)),
            ("lookback_513", lambda m: m.update(lookback=513)),
            ("lookback_param_zero", lambda m: m["parameters"][1].update(default=0)),
            ("lookback_param_600", lambda m: m["parameters"][1].update(default=600)),
        )
        for label, mutate in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                strat_dir = _copy_strategy(root, "example-sma-cross")
                man_path = strat_dir / "strategy.json"
                manifest = json.loads(man_path.read_text(encoding="utf-8"))
                mutate(manifest)
                man_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

                # 1. Adapter rejects with lookback_out_of_range
                slot = FolderSlotSpec(
                    slot_id="folder:example-sma-cross@4h",
                    folder="example-sma-cross",
                    timeframe="4h",
                    require_approval=False,
                )
                rep = folder_adapter.verify_folder_slot_integrity(root, slot)
                self.assertFalse(rep.ok, f"{label} must fail adapter check")
                self.assertEqual(rep.reason, "lookback_out_of_range")

                # 2. verify_folder_strategy rejects BEFORE running subprocess
                with mock.patch.object(
                    strategy_approval,
                    "run_isolated_strategy_subprocess",
                    side_effect=AssertionError("invalid lookback must not invoke subprocess"),
                ):
                    ver = verify_folder_strategy(root, "example-sma-cross", MarketSeriesStore(None))
                self.assertFalse(ver["static_ok"], f"{label} must fail static_ok: {ver}")
                self.assertFalse(ver["verifiable"], f"{label} must not be verifiable: {ver}")

                # 3. API scan marks static_ok=False and /approve refuses with 400 (no ledger write)
                app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
                client = TestClient(app)
                item = next(
                    x for x in client.get("/api/portfolio/extensions").json()["folder_strategies"]
                    if x["folder"] == "example-sma-cross"
                )
                self.assertFalse(item["static_ok"], f"{label} scan must mark static_ok=False")
                r_app = client.post(
                    "/api/portfolio/strategies/folder/example-sma-cross/approve",
                    json={
                        "confirm_text": "核准策略",
                        "operator_note": label,
                        "expected_source_sha256": item["source_sha256"],
                        "expected_manifest_sha256": item["manifest_sha256"],
                    },
                )
                self.assertEqual(r_app.status_code, 400, f"{label} approve must be rejected: {r_app.text}")
                self.assertFalse((root / "work" / "strategy-approvals" / "approvals.jsonl").exists())

    def test_approval_ledger_state_machine_random_sequences(self) -> None:
        """Property test: randomized operation sequences across folders, versions, revokes & replays match oracle."""
        import random

        folders = ("alpha", "beta", "gamma")
        versions = {}
        for f in folders:
            versions[f] = [
                {
                    "folder": f,
                    "strategy_id": f,
                    "version": f"v{idx}",
                    "manifest_sha256": f"{idx:064x}",
                    "source_sha256": f"{(idx + 100):064x}",
                    "static_ok": True,
                    "restart_consistent": True,
                    "bars_compared": 20,
                }
                for idx in range(1, 5)
            ]

        superseded_exc_cls = getattr(strategy_approval, "ApprovalSupersededError", None)

        for seed in range(25):
            rng = random.Random(20261225 + seed)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "approvals.jsonl"
                ledger = StrategyApprovalLedger(path)

                # Reference oracle matching the formal state rules:
                oracle_active: dict[str, dict] = {}       # folder -> active approval record
                oracle_status: dict[str, str] = {}        # approval_id -> active | revoked | superseded
                oracle_revoked: dict[str, dict] = {}      # approval_id -> original revoke record
                seen_ids: set[str] = set()
                tick = 0

                def fake_now() -> str:
                    # Half the time keep timestamp frozen (same-second collisions), half advance 1s
                    return f"2026-12-25T12:00:{tick % 60:02d}Z"

                with mock.patch.object(strategy_approval, "_now_utc_iso", side_effect=fake_now):
                    for step in range(80):
                        if rng.random() < 0.5:
                            tick += 1

                        active_ids = [aid for aid, st in oracle_status.items() if st == "active"]
                        revoked_ids = [aid for aid, st in oracle_status.items() if st == "revoked"]
                        superseded_ids = [aid for aid, st in oracle_status.items() if st == "superseded"]

                        choices = ["approve_random", "approve_current_dup", "revoke_unknown"]
                        if active_ids:
                            choices.extend(["revoke_active", "revoke_active"])
                        if revoked_ids:
                            choices.extend(["replay_revoked", "replay_revoked"])
                        if superseded_ids:
                            choices.extend(["revoke_superseded"])
                        op = rng.choice(choices)

                        recs_before, ok_before = ledger.load_records()
                        self.assertTrue(ok_before, f"seed={seed} step={step}")

                        if op == "approve_random":
                            folder = rng.choice(folders)
                            ver = rng.choice(versions[folder])
                            cur = oracle_active.get(folder)
                            same_as_cur = (
                                cur is not None
                                and cur["manifest_sha256"] == ver["manifest_sha256"]
                                and cur["source_sha256"] == ver["source_sha256"]
                                and cur["version"] == ver["version"]
                            )
                            rec = ledger.append_approval(verification=ver, confirm_text="核准策略", operator_note=f"s{step}")
                            recs_after, _ = ledger.load_records()
                            if same_as_cur:
                                self.assertEqual(rec["approval_id"], cur["approval_id"], f"seed={seed} step={step}")
                                self.assertEqual(len(recs_after), len(recs_before), f"seed={seed} step={step}")
                            else:
                                aid = rec["approval_id"]
                                self.assertNotIn(aid, seen_ids, f"Duplicate approval_id reused! seed={seed} step={step}")
                                seen_ids.add(aid)
                                self.assertEqual(len(recs_after), len(recs_before) + 1)
                                if cur is not None:
                                    oracle_status[cur["approval_id"]] = "superseded"
                                oracle_active[folder] = rec
                                oracle_status[aid] = "active"

                        elif op == "approve_current_dup":
                            if not oracle_active:
                                continue
                            folder = rng.choice(list(oracle_active.keys()))
                            cur = oracle_active[folder]
                            ver = {
                                "folder": folder,
                                "strategy_id": cur["strategy_id"],
                                "version": cur["version"],
                                "manifest_sha256": cur["manifest_sha256"],
                                "source_sha256": cur["source_sha256"],
                                "static_ok": True,
                                "restart_consistent": True,
                                "bars_compared": 20,
                            }
                            rec = ledger.append_approval(verification=ver, confirm_text="核准策略", operator_note="dup")
                            recs_after, _ = ledger.load_records()
                            self.assertEqual(rec["approval_id"], cur["approval_id"])
                            self.assertEqual(len(recs_after), len(recs_before))

                        elif op == "revoke_active":
                            aid = rng.choice(active_ids)
                            rev = ledger.append_revoke(approval_id=aid, confirm_text="撤銷核准", reason=f"r{step}")
                            recs_after, _ = ledger.load_records()
                            self.assertEqual(len(recs_after), len(recs_before) + 1)
                            folder = rev["folder"]
                            oracle_active.pop(folder, None)
                            oracle_status[aid] = "revoked"
                            oracle_revoked[aid] = rev

                        elif op == "replay_revoked":
                            aid = rng.choice(revoked_ids)
                            rev = ledger.append_revoke(approval_id=aid, confirm_text="撤銷核准", reason="replay")
                            recs_after, _ = ledger.load_records()
                            self.assertEqual(len(recs_after), len(recs_before), f"Replay must not append! seed={seed} step={step}")
                            self.assertEqual(rev["record_hash"], oracle_revoked[aid]["record_hash"])

                        elif op == "revoke_superseded":
                            aid = rng.choice(superseded_ids)
                            self.assertIsNotNone(superseded_exc_cls, "ApprovalSupersededError must be defined")
                            with self.assertRaises(superseded_exc_cls):
                                ledger.append_revoke(approval_id=aid, confirm_text="撤銷核准", reason="stale-sup")
                            recs_after, _ = ledger.load_records()
                            self.assertEqual(len(recs_after), len(recs_before))

                        elif op == "revoke_unknown":
                            with self.assertRaises(KeyError):
                                ledger.append_revoke(approval_id="f" * 32, confirm_text="撤銷核准", reason="missing")
                            recs_after, _ = ledger.load_records()
                            self.assertEqual(len(recs_after), len(recs_before))

                        # Verify cold replay from a fresh ledger instance matches the oracle on EVERY step
                        fresh = StrategyApprovalLedger(path)
                        active_got, chain_ok = fresh.active_approvals()
                        self.assertTrue(chain_ok, f"Chain corrupted at seed={seed} step={step}")
                        self.assertEqual(
                            set(active_got.keys()),
                            set(oracle_active.keys()),
                            f"Active folders mismatch at seed={seed} step={step} op={op}",
                        )
                        for folder, exp_rec in oracle_active.items():
                            got_rec = active_got[folder]
                            self.assertEqual(
                                got_rec["approval_id"],
                                exp_rec["approval_id"],
                                f"Active approval_id mismatch for {folder} at seed={seed} step={step} op={op}",
                            )
                            self.assertEqual(got_rec["manifest_sha256"], exp_rec["manifest_sha256"])
                            self.assertEqual(got_rec["source_sha256"], exp_rec["source_sha256"])

    def test_unicode_line_separators_in_note_and_reason_preserve_ledger_and_siblings(self) -> None:
        """Round 4 High 1a: U+2028/U+2029/U+0085 in note or revoke reason must NOT corrupt ledger or break siblings."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_strategy(root, "example-dual-thrust")
            _copy_strategy(root, "example-sma-cross")
            app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
            client = TestClient(app)
            ledger = StrategyApprovalLedger(root / "work" / "strategy-approvals" / "approvals.jsonl")

            def _item(folder: str) -> dict:
                ext = client.get("/api/portfolio/extensions").json()
                return next(x for x in ext["folder_strategies"] if x["folder"] == folder)

            # 1. Approve sibling strategy normally
            dt = _item("example-dual-thrust")
            r_dt = client.post(
                "/api/portfolio/strategies/folder/example-dual-thrust/approve",
                json={
                    "confirm_text": "核准策略",
                    "operator_note": "normal-sibling",
                    "expected_source_sha256": dt["source_sha256"],
                    "expected_manifest_sha256": dt["manifest_sha256"],
                },
            )
            self.assertEqual(r_dt.status_code, 200, r_dt.text)

            # 2. Approve example-sma-cross with U+2028 / U+2029 / U+0085 in operator_note
            sma = _item("example-sma-cross")
            tricky_note = "第一行\u2028第二行\u2029第三行\u0085完成"
            r_sma = client.post(
                "/api/portfolio/strategies/folder/example-sma-cross/approve",
                json={
                    "confirm_text": "核准策略",
                    "operator_note": tricky_note,
                    "expected_source_sha256": sma["source_sha256"],
                    "expected_manifest_sha256": sma["manifest_sha256"],
                },
            )
            self.assertEqual(r_sma.status_code, 200, r_sma.text)
            sma_aid = r_sma.json()["approval"]["approval_id"]

            # Cold re-read must keep chain intact and both strategies active
            active, chain_ok = StrategyApprovalLedger(ledger.path).active_approvals()
            self.assertTrue(chain_ok, "Unicode line separator in note corrupted approval chain")
            self.assertEqual(set(active.keys()), {"example-dual-thrust", "example-sma-cross"})
            self.assertEqual(active["example-sma-cross"]["operator_note"], tricky_note)

            dt_slot = FolderSlotSpec(slot_id="folder:dt@4h", folder="example-dual-thrust", timeframe="4h", quantity=D("1"), require_approval=True)
            sma_slot = FolderSlotSpec(slot_id="folder:sma@4h", folder="example-sma-cross", timeframe="4h", quantity=D("1"), require_approval=True)
            self.assertTrue(folder_adapter.verify_folder_slot_integrity(root, dt_slot, approval_ledger=ledger).ok)
            self.assertTrue(folder_adapter.verify_folder_slot_integrity(root, sma_slot, approval_ledger=ledger).ok)

            # 3. Revoke example-sma-cross with U+2028 / U+2029 / U+0085 in reason -> sibling stays intact
            tricky_reason = "撤銷原因一\u2028原因二\u2029原因三\u0085"
            r_rev = client.post(
                f"/api/portfolio/strategies/folder/{sma_aid}/revoke",
                json={"confirm_text": "撤銷核准", "reason": tricky_reason},
            )
            self.assertEqual(r_rev.status_code, 200, r_rev.text)

            active2, chain_ok2 = StrategyApprovalLedger(ledger.path).active_approvals()
            self.assertTrue(chain_ok2, "Unicode line separator in revoke reason corrupted approval chain")
            self.assertEqual(set(active2.keys()), {"example-dual-thrust"})
            self.assertTrue(folder_adapter.verify_folder_slot_integrity(root, dt_slot, approval_ledger=ledger).ok)
            rep_sma = folder_adapter.verify_folder_slot_integrity(root, sma_slot, approval_ledger=ledger)
            self.assertFalse(rep_sma.ok)
            self.assertEqual(rep_sma.reason, "approval_missing_or_revoked")

            # 4. Subsequent re-approval must still succeed (chain not bricked)
            r_re = client.post(
                "/api/portfolio/strategies/folder/example-sma-cross/approve",
                json={
                    "confirm_text": "核准策略",
                    "operator_note": "after-unicode-revoke",
                    "expected_source_sha256": sma["source_sha256"],
                    "expected_manifest_sha256": sma["manifest_sha256"],
                },
            )
            self.assertEqual(r_re.status_code, 200, r_re.text)
            self.assertTrue(folder_adapter.verify_folder_slot_integrity(root, sma_slot, approval_ledger=ledger).ok)

    def test_trailing_newline_missing_on_last_record_recovers_cleanly_on_append(self) -> None:
        """Round 4 High 1b: Complete final record lacking trailing LF must not corrupt ledger on next append."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_strategy(root, "example-dual-thrust")
            _copy_strategy(root, "example-sma-cross")
            app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
            client = TestClient(app)
            approvals_path = root / "work" / "strategy-approvals" / "approvals.jsonl"
            ledger = StrategyApprovalLedger(approvals_path)

            ext = client.get("/api/portfolio/extensions").json()["folder_strategies"]
            dt = next(x for x in ext if x["folder"] == "example-dual-thrust")
            sma = next(x for x in ext if x["folder"] == "example-sma-cross")

            r_dt = client.post(
                "/api/portfolio/strategies/folder/example-dual-thrust/approve",
                json={
                    "confirm_text": "核准策略",
                    "operator_note": "dt",
                    "expected_source_sha256": dt["source_sha256"],
                    "expected_manifest_sha256": dt["manifest_sha256"],
                },
            )
            self.assertEqual(r_dt.status_code, 200, r_dt.text)

            # Strip trailing newline from the valid single-record file before approving second strategy
            approvals_path.write_bytes(approvals_path.read_bytes().rstrip(b"\r\n"))
            _, ok_before = ledger.active_approvals()
            self.assertTrue(ok_before)

            r_sma = client.post(
                "/api/portfolio/strategies/folder/example-sma-cross/approve",
                json={
                    "confirm_text": "核准策略",
                    "operator_note": "sma",
                    "expected_source_sha256": sma["source_sha256"],
                    "expected_manifest_sha256": sma["manifest_sha256"],
                },
            )
            self.assertEqual(r_sma.status_code, 200, r_sma.text)
            sma_aid = r_sma.json()["approval"]["approval_id"]
            active_mid, ok_mid = StrategyApprovalLedger(approvals_path).active_approvals()
            self.assertTrue(ok_mid, "Appending approve after missing trailing LF corrupted ledger")
            self.assertEqual(set(active_mid.keys()), {"example-dual-thrust", "example-sma-cross"})

            # Strip trailing newline again before revoking example-sma-cross
            approvals_path.write_bytes(approvals_path.read_bytes().rstrip(b"\r\n"))
            r_rev = client.post(
                f"/api/portfolio/strategies/folder/{sma_aid}/revoke",
                json={"confirm_text": "撤銷核准", "reason": "no-trailing-lf"},
            )
            self.assertEqual(r_rev.status_code, 200, r_rev.text)
            active_end, ok_end = StrategyApprovalLedger(approvals_path).active_approvals()
            self.assertTrue(ok_end, "Appending revoke after missing trailing LF corrupted ledger")
            self.assertEqual(set(active_end.keys()), {"example-dual-thrust"})

    def test_fsync_failure_rolls_back_or_reports_unknown_state_for_approve_and_revoke(self) -> None:
        """Round 4 High 2: fsync OSError must roll back cleanly (verified from fresh process) or report unknown state."""
        def _probe_ledger_in_fresh_process(ledger_path: Path) -> dict:
            script = (
                "import json, sys\n"
                "from pathlib import Path\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "from catos_lite.strategy_approval import StrategyApprovalLedger\n"
                "lg = StrategyApprovalLedger(Path(sys.argv[2]))\n"
                "recs, ok_recs = lg.load_records()\n"
                "active, ok_active = lg.active_approvals()\n"
                "print(json.dumps({'count': len(recs), 'chain_ok': ok_recs and ok_active, 'active_folders': sorted(active.keys())}))\n"
            )
            proc = subprocess.run(
                [sys.executable, "-B", "-c", script, str(REPO), str(ledger_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout.strip().splitlines()[-1])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_strategy(root, "example-sma-cross")
            app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
            client = TestClient(app)
            approvals_path = root / "work" / "strategy-approvals" / "approvals.jsonl"
            item = next(
                x for x in client.get("/api/portfolio/extensions").json()["folder_strategies"]
                if x["folder"] == "example-sma-cross"
            )
            approve_payload = {
                "confirm_text": "核准策略",
                "operator_note": "fsync-test",
                "expected_source_sha256": item["source_sha256"],
                "expected_manifest_sha256": item["manifest_sha256"],
            }

            # 2a. Approve fsync failure -> HTTP 500 AND fresh process sees NO effective approval
            with mock.patch.object(strategy_approval.os, "fsync", side_effect=OSError("simulated fsync error")):
                r_fail_app = client.post("/api/portfolio/strategies/folder/example-sma-cross/approve", json=approve_payload)
            self.assertEqual(r_fail_app.status_code, 500, r_fail_app.text)
            probe_a = _probe_ledger_in_fresh_process(approvals_path)
            self.assertTrue(probe_a["chain_ok"], str(probe_a))
            self.assertEqual(probe_a["count"], 0, f"Failed approve leaked record to disk: {probe_a}")
            self.assertEqual(probe_a["active_folders"], [], f"Failed approve became active: {probe_a}")

            # 2b. Normal approve succeeds, then revoke fsync failure -> HTTP 500 AND fresh process still sees active
            r_ok = client.post("/api/portfolio/strategies/folder/example-sma-cross/approve", json=approve_payload)
            self.assertEqual(r_ok.status_code, 200, r_ok.text)
            aid = r_ok.json()["approval"]["approval_id"]

            with mock.patch.object(strategy_approval.os, "fsync", side_effect=OSError("simulated fsync error")):
                r_fail_rev = client.post(
                    f"/api/portfolio/strategies/folder/{aid}/revoke",
                    json={"confirm_text": "撤銷核准", "reason": "fsync-revoke"},
                )
            self.assertEqual(r_fail_rev.status_code, 500, r_fail_rev.text)
            probe_b = _probe_ledger_in_fresh_process(approvals_path)
            self.assertTrue(probe_b["chain_ok"], str(probe_b))
            self.assertEqual(probe_b["count"], 1, f"Failed revoke leaked record to disk: {probe_b}")
            self.assertEqual(probe_b["active_folders"], ["example-sma-cross"], f"Failed revoke took effect: {probe_b}")

            # 2c. When rollback itself fails (cannot confirm disk reverted) -> explicitly report unknown state
            orig_open = Path.open

            # Equivalent spelling to exercise path normalization on every runner.
            alias = root / "work" / ".."
            approvals_path = alias / "work" / "strategy-approvals" / "approvals.jsonl"
            broken_truncate = mock.Mock(side_effect=OSError("simulated truncate failure"))

            class _BrokenTruncateWrapper:
                def __init__(self, inner):
                    self._inner = inner

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return self._inner.__exit__(*args)

                def truncate(self, *args, **kwargs):
                    broken_truncate()

                def __getattr__(self, name):
                    return getattr(self._inner, name)

            def _wrapped_open(path_self, mode="r", *args, **kwargs):
                fh = orig_open(path_self, mode, *args, **kwargs)
                if path_self.resolve() == approvals_path.resolve() and any(ch in str(mode) for ch in ("a", "w", "+")):
                    return _BrokenTruncateWrapper(fh)
                return fh

            with (
                mock.patch.object(Path, "open", _wrapped_open),
                mock.patch.object(strategy_approval.os, "fsync", side_effect=OSError("simulated fsync error")),
            ):
                r_uncertain = client.post(
                    f"/api/portfolio/strategies/folder/{aid}/revoke",
                    json={"confirm_text": "撤銷核准", "reason": "fsync-and-rollback-fail"},
                )
            broken_truncate.assert_called_once_with()
            broken_truncate.reset_mock()
            self.assertEqual(r_uncertain.status_code, 500, r_uncertain.text)
            detail = r_uncertain.json().get("detail", "")
            self.assertIn("狀態未知，請重新整理確認", detail)
            self.assertNotIn("已復原", detail)
            self.assertNotIn("撤銷寫入失敗", detail)

            # 2d. Same uncertain-state guarantee on approve when fsync AND rollback both fail
            app2_path = alias / "work2" / "strategy-approvals" / "approvals.jsonl"
            app2 = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work2")
            client2 = TestClient(app2)

            def _wrapped_open2(path_self, mode="r", *args, **kwargs):
                fh = orig_open(path_self, mode, *args, **kwargs)
                if path_self.resolve() == app2_path.resolve() and any(ch in str(mode) for ch in ("a", "w", "+")):
                    return _BrokenTruncateWrapper(fh)
                return fh

            with (
                mock.patch.object(Path, "open", _wrapped_open2),
                mock.patch.object(strategy_approval.os, "fsync", side_effect=OSError("simulated fsync error")),
            ):
                r_uncertain_app = client2.post(
                    "/api/portfolio/strategies/folder/example-sma-cross/approve",
                    json=approve_payload,
                )
            broken_truncate.assert_called_once_with()
            self.assertEqual(r_uncertain_app.status_code, 500, r_uncertain_app.text)
            detail_app = r_uncertain_app.json().get("detail", "")
            self.assertIn("狀態未知，請重新整理確認", detail_app)
            self.assertNotIn("已復原", detail_app)
            self.assertNotIn("核准寫入失敗", detail_app)

    def test_legacy_duplicate_approval_id_revoke_rejected_and_reapprove_issues_fresh_id(self) -> None:
        """Round 4 #3: Legacy main-format ledger with reused approval_id refuses ambiguous revoke and allows re-approve."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_strategy(root, "example-sma-cross")
            app = create_lite_app(project_root=root, data_dir=self.archive, work_dir=root / "work")
            client = TestClient(app)
            approvals_path = root / "work" / "strategy-approvals" / "approvals.jsonl"
            approvals_path.parent.mkdir(parents=True, exist_ok=True)
            item = next(
                x for x in client.get("/api/portfolio/extensions").json()["folder_strategies"]
                if x["folder"] == "example-sma-cross"
            )

            # Construct exact origin/main format ledger where approve -> revoke -> approve happened in the same second
            ts = "2026-12-25T12:00:00Z"
            import hashlib

            legacy_aid = hashlib.sha256(
                f"example-sma-cross:{item['manifest_sha256']}:{item['source_sha256']}:{ts}".encode("utf-8")
            ).hexdigest()[:32]
            prev = "GENESIS"
            entries = [
                {
                    "approval_id": legacy_aid,
                    "action": "approve",
                    "ts_utc": ts,
                    "folder": "example-sma-cross",
                    "strategy_id": "example-sma-cross",
                    "version": item["version"],
                    "manifest_sha256": item["manifest_sha256"],
                    "source_sha256": item["source_sha256"],
                    "bars_compared": 20,
                    "operator_note": "first",
                },
                {
                    "approval_id": legacy_aid,
                    "action": "revoke",
                    "ts_utc": ts,
                    "folder": "example-sma-cross",
                    "strategy_id": "example-sma-cross",
                    "reason": "first-revoke",
                },
                {
                    "approval_id": legacy_aid,
                    "action": "approve",
                    "ts_utc": ts,
                    "folder": "example-sma-cross",
                    "strategy_id": "example-sma-cross",
                    "version": item["version"],
                    "manifest_sha256": item["manifest_sha256"],
                    "source_sha256": item["source_sha256"],
                    "bars_compared": 20,
                    "operator_note": "reapproved-same-second",
                },
            ]
            for e in entries:
                body = {**e, "prev_hash": prev}
                rec = {**body, "record_hash": strategy_approval._record_hash(body)}
                prev = rec["record_hash"]
                with approvals_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

            ledger = StrategyApprovalLedger(approvals_path)
            slot = FolderSlotSpec(
                slot_id="folder:example-sma-cross@4h",
                folder="example-sma-cross",
                timeframe="4h",
                quantity=D("1"),
                require_approval=True,
            )
            self.assertTrue(folder_adapter.verify_folder_slot_integrity(root, slot, approval_ledger=ledger).ok)

            # 1. Replayed revoke on ambiguous legacy duplicate ID -> MUST be rejected (409) without revoking
            r_ambig = client.post(
                f"/api/portfolio/strategies/folder/{legacy_aid}/revoke",
                json={"confirm_text": "撤銷核准", "reason": "stale-replay"},
            )
            self.assertEqual(r_ambig.status_code, 409, r_ambig.text)
            self.assertIn("重新核准", r_ambig.json().get("detail", ""))
            self.assertTrue(
                folder_adapter.verify_folder_slot_integrity(root, slot, approval_ledger=ledger).ok,
                "Ambiguous legacy ID revoke must NOT revoke the re-approved strategy",
            )

            # 2. Re-approving same version replaces the ambiguous ID with a brand-new unique ID
            r_fresh = client.post(
                "/api/portfolio/strategies/folder/example-sma-cross/approve",
                json={
                    "confirm_text": "核准策略",
                    "operator_note": "mint-unique-id",
                    "expected_source_sha256": item["source_sha256"],
                    "expected_manifest_sha256": item["manifest_sha256"],
                },
            )
            self.assertEqual(r_fresh.status_code, 200, r_fresh.text)
            fresh_aid = r_fresh.json()["approval"]["approval_id"]
            self.assertNotEqual(fresh_aid, legacy_aid)

            # 3. Revoking the fresh unique ID succeeds cleanly and invalidates slot
            r_rev_new = client.post(
                f"/api/portfolio/strategies/folder/{fresh_aid}/revoke",
                json={"confirm_text": "撤銷核准", "reason": "clean-revoke"},
            )
            self.assertEqual(r_rev_new.status_code, 200, r_rev_new.text)
            rep_after = folder_adapter.verify_folder_slot_integrity(root, slot, approval_ledger=ledger)
            self.assertFalse(rep_after.ok)
            self.assertEqual(rep_after.reason, "approval_missing_or_revoked")


if __name__ == "__main__":
    unittest.main()
