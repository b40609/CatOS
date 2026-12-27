"""Architecture A guardrail tests: shared OKX Demo primitives and okx_demo_broker split facade."""

from __future__ import annotations

from tests.legacy_exchange import setUpModule  # noqa: F401
import ast
import contextlib
import importlib
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from catos import okx_demo, okx_shared
from catos_lite import (
    okx_demo_broker as odb,
)
from catos_lite import (
    okx_demo_client,
    okx_demo_execution,
    okx_demo_reconcile,
    okx_demo_store,
    okx_demo_types,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

# Complete 100 top-level definitions from catos_lite/okx_demo_broker.py at baseline 866652e6.
BASELINE_866652E6_TOP_LEVEL_DEFS: tuple[str, ...] = (
    "D",
    "ZERO",
    "ONE",
    "TWO",
    "HUNDRED",
    "TAIPEI_TZ",
    "ACCOUNTING_CTX",
    "DEMO_HOST",
    "PORTFOLIO_CREDENTIALS_ENV",
    "CREDENTIALS_ENV",
    "MIN_INTERVAL_S",
    "TIMEOUT_S",
    "MAX_BODY",
    "ALGO_ORDER_TYPES",
    "_GET_PATHS",
    "_POST_PATHS",
    "_PUBLIC_PREFIXES",
    "_INST_RE",
    "_CL_ORD_RE",
    "_CRED_LABELS",
    "_CRED_LINE_RE",
    "PERMISSION_REJECT_CODE",
    "ORDER_NOT_FOUND_CODE",
    "FILLS_PAGE_LIMIT",
    "FILLS_CONFIRM_MIN_AGE_S",
    "FILLS_CONFIRM_MAX_AGE_S",
    "SUBMITTING_NOT_FOUND_MIN_AGE_S",
    "SUBMIT_FILLS_CHECKS",
    "SUBMIT_FILLS_WAIT_S",
    "CANDLE_FIRST_PAGE_LIMIT",
    "CANDLE_NEXT_PAGE_LIMIT",
    "MAX_CANDLE_BACKFILL_PAGES",
    "MIN_CONTIGUOUS_SIGNAL_DAYS",
    "MAX_SIGNAL_LOOKBACK_DAYS",
    "DEFAULT_POST_ONLY_ROUNDS",
    "DEFAULT_POST_ONLY_WAIT_S",
    "POSITION_ADJUSTMENT_BILL_TYPES",
    "ADL_SUBTYPE_SIDE",
    "ACCOUNT_REV_KV",
    "SQLITE_BUSY_TIMEOUT_MS",
    "BillList",
    "KILL_SWITCH_ACTOR",
    "DemoBrokerError",
    "OkxDemoApiError",
    "DemoCredentials",
    "InstrumentSpec",
    "QuantizedOrder",
    "HttpSender",
    "DirectHttpsSender",
    "_RUN_KEY_SEQ",
    "_RUN_KEY_LOCK",
    "_next_run_key",
    "_taipei_today",
    "taipei_day_start_utc",
    "resolve_credentials_path",
    "_main_bot_lock_held",
    "resolve_main_bot_accounts_dir",
    "_parse_text_credentials",
    "load_demo_credential_sets",
    "_iso_stamp",
    "_sign_okx",
    "_dec",
    "_fmt_dec",
    "floor_to_step",
    "align_price_to_tick",
    "quantize_single_order",
    "align_carry_pair_orders",
    "OkxDemoBroker",
    "_trailing_contiguous_days",
    "_fmt_day_ms",
    "_backfill_closed_daily_bars",
    "check_market_signal_freshness",
    "refresh_market_snapshot_from_okx",
    "connect_okx_demo",
    "DemoExecutionStore",
    "audit_demo_ownership",
    "sync_position_adjustments",
    "_is_order_not_found_error",
    "_resolve_not_found_order",
    "_record_from_fills",
    "reconcile_unresolved_demo_orders",
    "_sum_qty_maps",
    "preflight_demo_account",
    "run_demo_min_roundtrip_test",
    "_find_proportional_stress_scale",
    "engine_visible_positions",
    "directional_short_book",
    "project_planned_positions",
    "execute_demo_rebalance",
    "_engage_shared_kill_switch_record",
    "_engage_shared_kill_switch",
    "HARD_KS_PENDING_KV",
    "HARD_KS_RECORD_KV",
    "_note_hard_ks",
    "ensure_hard_kill_switch",
    "hard_latch_rearm_block",
    "emergency_flatten_and_lock",
    "_project_dry_owned",
    "_emergency_rebalance_result",
    "flatten_demo_account",
)

BASELINE_REEXPORTED_DOMAIN_SYMBOLS: tuple[str, ...] = (
    "BBO",
    "CATOS_ORDER_TAG",
    "AccountSnapshot",
    "OrderResult",
    "assert_mode_authorized",
    "make_cl_ord_id",
    "STRATEGY_IDS",
    "LitePortfolioConfig",
    "DAY_MS",
    "MarketSeriesStore",
    "ReconcileConfig",
    "RiskState",
    "_execute_maker_chase",
    "is_kill_switch_engaged",
    "reconcile_targets",
    "evaluate_config_and_stress",
    "ALL_10_SWAPS",
    "CARRY_3_COINS",
    "DailyBar",
    "TargetAllocation",
)

SPLIT_SUBMODULE_NAMES: tuple[str, ...] = (
    "okx_demo_types",
    "okx_demo_store",
    "okx_demo_client",
    "okx_demo_reconcile",
    "okx_demo_execution",
)


class ArchAOkxSharedAndFacadeTests(unittest.TestCase):
    def test_okx_shared_zero_reverse_dependency_and_acyclic_submodule_dag(self) -> None:
        shared_path = REPO_ROOT / "catos" / "okx_shared.py"
        tree = ast.parse(shared_path.read_text(encoding="utf-8"))
        imported_roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported_roots.add(alias.name.split(".", 1)[0])
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0, "okx_shared.py must not use relative imports")
                if node.module:
                    imported_roots.add(node.module.split(".", 1)[0])

        self.assertNotIn("catos_lite", imported_roots)
        self.assertNotIn("catos", imported_roots)
        self.assertTrue(
            imported_roots <= sys.stdlib_module_names,
            f"okx_shared.py must depend only on Python stdlib, got: {sorted(imported_roots - sys.stdlib_module_names)}",
        )

        # Fresh subprocess import check: importing catos.okx_shared loads neither catos_lite nor other catos.* modules.
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                (
                    "import sys, catos.okx_shared; "
                    "loaded = [m for m in sys.modules if m == 'catos_lite' or m.startswith('catos_lite.') "
                    "or (m.startswith('catos.') and m != 'catos.okx_shared')]; "
                    "assert not loaded, loaded"
                ),
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

        # Verify the 5 split submodules form a strict DAG and never import the facade okx_demo_broker.
        edges: dict[str, set[str]] = {name: set() for name in SPLIT_SUBMODULE_NAMES}
        for mod_name in SPLIT_SUBMODULE_NAMES:
            mod_tree = ast.parse((REPO_ROOT / "catos_lite" / f"{mod_name}.py").read_text(encoding="utf-8"))
            for node in ast.walk(mod_tree):
                if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
                    target = node.module.split(".", 1)[0]
                    self.assertNotEqual(target, "okx_demo_broker", f"{mod_name} must not import facade okx_demo_broker")
                    if target in edges:
                        edges[mod_name].add(target)
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotEqual(alias.name, "catos_lite.okx_demo_broker")

        # Topological cycle check via DFS coloring (0=unvisited, 1=visiting, 2=visited).
        state: dict[str, int] = {k: 0 for k in edges}

        def visit(n: str) -> None:
            self.assertNotEqual(state[n], 1, f"Cyclic dependency detected at {n}: {edges}")
            if state[n] == 2:
                return
            state[n] = 1
            for dep in edges[n]:
                visit(dep)
            state[n] = 2

        for name in edges:
            visit(name)

    def test_both_engines_share_credential_parsers_and_signature_without_leaking_secrets(self) -> None:
        self.assertIs(okx_demo.sign, okx_shared.sign_okx)
        self.assertIs(odb._sign_okx, okx_shared.sign_okx)
        self.assertIs(okx_demo._timestamp, okx_shared.iso_stamp)
        self.assertIs(odb._iso_stamp, okx_shared.iso_stamp)
        self.assertIs(okx_demo._LABELS, okx_shared._CRED_LABELS)
        self.assertIs(odb._CRED_LABELS, okx_shared._CRED_LABELS)
        self.assertIs(okx_demo._LINE, okx_shared._CRED_LINE_RE)
        self.assertIs(odb._CRED_LINE_RE, okx_shared._CRED_LINE_RE)
        self.assertTrue(issubclass(okx_demo.HttpsSender, okx_shared.DirectHttpsSender))
        self.assertTrue(issubclass(odb.DirectHttpsSender, okx_shared.DirectHttpsSender))

        ts = okx_shared.iso_stamp(1_700_000_000_123)
        self.assertEqual(ts, "2023-11-14T22:13:20.123Z")
        sig = okx_shared.sign_okx("demo-sec", ts, "POST", "/api/v5/trade/order", '{"instId":"BTC-USDT-SWAP"}')
        self.assertEqual(okx_demo.sign("demo-sec", ts, "POST", "/api/v5/trade/order", '{"instId":"BTC-USDT-SWAP"}'), sig)
        self.assertEqual(odb._sign_okx("demo-sec", ts, "POST", "/api/v5/trade/order", '{"instId":"BTC-USDT-SWAP"}'), sig)
        # Keyword argument `target=` backward compatibility across shared, main, and lite engines.
        kw = {
            "secret": "demo-sec",
            "timestamp": ts,
            "method": "POST",
            "target": "/api/v5/trade/order",
            "body": '{"instId":"BTC-USDT-SWAP"}',
        }
        self.assertEqual(okx_shared.sign_okx(**kw), sig)
        self.assertEqual(okx_demo.sign(**kw), sig)
        self.assertEqual(odb._sign_okx(**kw), sig)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            txt_file = root / "multi.txt"
            txt_file.write_text(
                'DemoSet1\npassphrase = "p-1"\napikey = "k-1"\nsecretkey = "s-1"\n\n'
                "DemoSet2\nokxapikey: k-2\nokxsecretkey: s-2\nokxpassphrase: p-2\n",
                encoding="utf-8",
            )
            c_main = okx_demo.load_credential_sets(txt_file)
            c_lite, resolved = odb.load_demo_credential_sets(txt_file)
            self.assertEqual(resolved, txt_file)
            self.assertEqual(
                [(c.api_key, c.secret, c.passphrase) for c in c_main],
                [("k-1", "s-1", "p-1"), ("k-2", "s-2", "p-2")],
            )
            self.assertEqual(
                [(c.api_key, c.secret, c.passphrase) for c in c_lite],
                [("k-1", "s-1", "p-1"), ("k-2", "s-2", "p-2")],
            )

            # Secret non-leakage across malformed JSON, incomplete sets, oversize files, and invalid characters.
            canary = "CANARY_SECRET_TOKEN_DO_NOT_LEAK_9911"
            bad_payloads: list[bytes] = [
                f'{{"api_key": "{canary}", "secret": "s"}}'.encode(),
                f'{{"api_key": "{canary}", "secret": "s", "passphrase": "p", "extra": 1}}'.encode(),
                f'{{"api_key": "{canary} WITH SPACE", "secret": "s", "passphrase": "p"}}'.encode(),
                f'{{"api_key": "{canary}"'.encode(),
                f"apikey = {canary}\npassphrase = p\n".encode(),
                f"note = {canary}\n".encode(),
                (f"apikey = {canary}\n" * 2000).encode(),
                b"\x80\x81\xfe" + canary.encode(),
            ]
            for idx, payload in enumerate(bad_payloads):
                bad_path = root / f"bad_{idx}.dat"
                bad_path.write_bytes(payload)

                with self.assertRaises(ValueError) as shared_ctx:
                    parsed = okx_shared.parse_credential_bytes(payload, bad_path)
                    for item in parsed:
                        okx_shared.validate_credential_fields(item["api_key"], item["secret"], item["passphrase"])
                self.assertNotIn("CANARY_SECRET", str(shared_ctx.exception))

                with self.assertRaises(okx_demo.DemoError) as main_ctx:
                    okx_demo.load_credential_sets(bad_path)
                self.assertNotIn("CANARY_SECRET", str(main_ctx.exception))

                with self.assertRaises(odb.DemoBrokerError) as lite_ctx:
                    odb.load_demo_credential_sets(bad_path)
                self.assertNotIn("CANARY_SECRET", str(lite_ctx.exception))

    def test_facade_exports_all_baseline_866652e6_symbols_propagates_patches_and_line_caps(self) -> None:
        self.assertEqual(len(BASELINE_866652E6_TOP_LEVEL_DEFS), 100)
        missing_defs = [name for name in BASELINE_866652E6_TOP_LEVEL_DEFS if not hasattr(odb, name)]
        self.assertEqual(missing_defs, [], f"Missing baseline top-level definitions on facade: {missing_defs}")

        missing_all = [name for name in BASELINE_866652E6_TOP_LEVEL_DEFS if name not in odb.__all__]
        self.assertEqual(missing_all, [], f"Missing baseline definitions in facade __all__: {missing_all}")

        missing_domain = [name for name in BASELINE_REEXPORTED_DOMAIN_SYMBOLS if not hasattr(odb, name)]
        self.assertEqual(missing_domain, [], f"Missing re-exported domain symbols on facade: {missing_domain}")

        # Verify monkeypatch / mock.patch on facade propagates to owning submodules and restores cleanly.
        orig_fresh = okx_demo_execution.check_market_signal_freshness
        orig_ks = okx_demo_execution._engage_shared_kill_switch_record
        with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "patched_ok")) as m_fresh:
            self.assertIs(okx_demo_client.check_market_signal_freshness, m_fresh)
            self.assertIs(okx_demo_execution.check_market_signal_freshness, m_fresh)
        self.assertIs(okx_demo_execution.check_market_signal_freshness, orig_fresh)
        self.assertIs(okx_demo_client.check_market_signal_freshness, orig_fresh)

        with mock.patch.object(odb, "_engage_shared_kill_switch_record", return_value=("patched", None)) as m_ks:
            self.assertIs(okx_demo_execution._engage_shared_kill_switch_record, m_ks)
        self.assertIs(okx_demo_execution._engage_shared_kill_switch_record, orig_ks)

        # Verify live-delegated _RUN_KEY_SEQ does not rewind across mock.patch.object restore.
        orig_seq = odb._RUN_KEY_SEQ
        try:
            odb._RUN_KEY_SEQ = 0
            with mock.patch.object(okx_demo_types.time, "time_ns", return_value=1_700_000_000_000_000_000):
                first_key = odb._next_run_key("dm")
                with mock.patch.object(odb, "_RUN_KEY_SEQ", 90):
                    self.assertEqual(odb._RUN_KEY_SEQ, 90)
                second_key = odb._next_run_key("dm")
            self.assertNotEqual(first_key, second_key)
            self.assertTrue(first_key.endswith("_1"))
            self.assertTrue(second_key.endswith("_2"))

            # Verify delattr + create=True and 33-level nested patch on _RUN_KEY_SEQ.
            seq_before = odb._RUN_KEY_SEQ
            delattr(odb, "_RUN_KEY_SEQ")
            with mock.patch.object(odb, "_RUN_KEY_SEQ", 90, create=True):
                self.assertEqual(odb._RUN_KEY_SEQ, 90)
            self.assertFalse(hasattr(odb, "_RUN_KEY_SEQ"))

            # Verify reload recovers after delattr + create=True restore (R3 P2).
            importlib.reload(odb)
            self.assertEqual(odb._RUN_KEY_SEQ, seq_before)
            with mock.patch.object(okx_demo_types.time, "time_ns", return_value=1_700_000_000_000_000_000):
                self.assertTrue(odb._next_run_key("dm").endswith(f"_{(seq_before + 1) % 10000}"))

            okx_demo_types._RUN_KEY_SEQ = 7
            with contextlib.ExitStack() as stack:
                for idx in range(33):
                    stack.enter_context(mock.patch.object(odb, "_RUN_KEY_SEQ", 1000 + idx))
            self.assertEqual(odb._RUN_KEY_SEQ, 7)
            self.assertEqual(okx_demo_types._RUN_KEY_SEQ, 7)
        finally:
            odb._RUN_KEY_SEQ = orig_seq

        # Verify delattr + mock.patch.object(..., create=True) cleanly restores submodules on exit.
        orig_lock_fn = odb._main_bot_lock_held
        delattr(odb, "_main_bot_lock_held")
        try:
            with mock.patch.object(odb, "_main_bot_lock_held", lambda: False, create=True):
                self.assertIs(okx_demo_reconcile._main_bot_lock_held, odb._main_bot_lock_held)
            self.assertFalse(hasattr(odb, "_main_bot_lock_held"))
            self.assertIs(okx_demo_reconcile._main_bot_lock_held, orig_lock_fn)
        finally:
            odb._main_bot_lock_held = orig_lock_fn

        # Verify every split module, facade, and okx_shared stays <= 1,100 lines and uses LF only (CR == 0).
        checked_modules = [
            REPO_ROOT / "catos" / "okx_shared.py",
            REPO_ROOT / "catos_lite" / "okx_demo_broker.py",
            *(REPO_ROOT / "catos_lite" / f"{name}.py" for name in SPLIT_SUBMODULE_NAMES),
        ]
        # Keep explicit references to imported submodules so static analyzers confirm all five are loaded.
        self.assertEqual(
            (
                okx_demo_types.DEMO_HOST,
                okx_demo_client.OkxDemoBroker.mode,
                okx_demo_store.DemoExecutionStore.__name__,
                okx_demo_reconcile.audit_demo_ownership.__name__,
                okx_demo_execution.execute_demo_rebalance.__name__,
            ),
            ("openapi.okx.com", "demo", "DemoExecutionStore", "audit_demo_ownership", "execute_demo_rebalance"),
        )
        for path in checked_modules:
            raw = path.read_bytes()
            line_count = raw.count(b"\n")
            self.assertEqual(raw.count(b"\r"), 0, f"{path.name} contains CR bytes")
            self.assertLessEqual(line_count, 1100, f"{path.name} exceeded 1,100 lines: {line_count}")

    def test_simulated_trading_hard_lock_unconditional_on_both_engines_and_shared_sender(self) -> None:
        self.assertEqual(okx_shared.SIMULATED_HEADER, ("x-simulated-trading", "1"))
        self.assertEqual(okx_shared.DEMO_HOST, "openapi.okx.com")

        seen_main: list[dict[str, str]] = []

        class MainRecorder:
            def send(self, method: str, target: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
                seen_main.append(dict(headers))
                if target.startswith("/api/v5/public/time"):
                    return 200, json.dumps({"code": "0", "data": [{"ts": "1700000000000"}]}).encode()
                return 200, json.dumps({"code": "0", "data": [{"acctLv": "2", "posMode": "net_mode", "perm": "trade"}]}).encode()

        main_client = okx_demo.DemoClient(
            okx_demo.Credentials("k1", "s1", "p1"),
            MainRecorder(),
            clock_ms=lambda: 1_700_000_000_000,
            sleep=lambda _s: None,
        )
        main_client.server_time_ms()
        main_client.account_config()
        self.assertEqual(len(seen_main), 2)
        for hdrs in seen_main:
            self.assertEqual(hdrs.get("x-simulated-trading"), "1")

        seen_lite: list[dict[str, str]] = []

        class LiteRecorder:
            def send(self, method: str, target: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
                seen_lite.append(dict(headers))
                if target.startswith("/api/v5/market/ticker"):
                    return 200, json.dumps(
                        {"code": "0", "data": [{"instId": "BTC-USDT-SWAP", "bidPx": "60000", "askPx": "60001", "last": "60000"}]}
                    ).encode()
                return 200, json.dumps(
                    {"code": "0", "data": [{"label": "d", "acctLv": "2", "posMode": "net_mode", "perm": "trade", "uid": "1234"}]}
                ).encode()

        lite_broker = odb.OkxDemoBroker(
            odb.DemoCredentials("k1", "s1", "p1"),
            sender=LiteRecorder(),
            clock_ms=lambda: 1_700_000_000_000,
            sleep=lambda _s: None,
            post_only_wait_s=0.0,
        )
        bbo = lite_broker.get_bbo("BTC-USDT-SWAP")
        self.assertEqual(bbo.bid, Decimal(60000))
        lite_broker.get_account_config()
        self.assertEqual(len(seen_lite), 2)
        for hdrs in seen_lite:
            self.assertEqual(hdrs.get("x-simulated-trading"), "1")

        # Transport-level hard lock: real HTTP wire serialization must emit exactly one x-simulated-trading: 1
        # to openapi.okx.com:443 even when callers pass mixed-case conflicting headers, must redact invalid
        # header values on error, and must preserve the size-limit error even if close() also raises.
        sent_chunks: list[bytes] = []
        captured_peers: list[tuple[str, int]] = []

        class WireConn(okx_shared.http.client.HTTPConnection):
            def __init__(self, host: str, port: int, *, timeout: float, context: object) -> None:
                _ = context
                captured_peers.append((host, port))
                super().__init__(host, port, timeout=timeout)

            def send(self, data: bytes) -> None:
                sent_chunks.append(bytes(data))

            def getresponse(self) -> object:
                class _Resp:
                    status = 200

                    @staticmethod
                    def read(_n: int) -> bytes:
                        return b'{"code":"0","data":[]}'

                return _Resp()

        with mock.patch.object(okx_shared.http.client, "HTTPSConnection", WireConn):
            for sender_cls in (okx_shared.DirectHttpsSender, okx_demo.HttpsSender, odb.DirectHttpsSender):
                for incoming in ({}, {"x-simulated-trading": "0"}, {"X-Simulated-Trading": "0"}):
                    sent_chunks.clear()
                    captured_peers.clear()
                    sender_cls().send("GET", "/api/v5/public/time", incoming, b"")
                    self.assertEqual(captured_peers, [("openapi.okx.com", 443)])
                    sim_lines = [
                        line
                        for chunk in sent_chunks
                        for line in chunk.splitlines()
                        if line.partition(b":")[0].lower() == b"x-simulated-trading"
                    ]
                    self.assertEqual(sim_lines, [b"x-simulated-trading: 1"])

                canary = "CANARY_HEADER_SECRET_5295"
                with self.assertRaises(Exception) as err_ctx:
                    sender_cls().send("GET", "/api/v5/public/time", {"OK-ACCESS-KEY": f"{canary}\ninvalid"}, b"")
                self.assertNotIn(canary, str(err_ctx.exception))

        class CloseFailsOnOversize:
            def __init__(self, *_args: object, **_kwargs: object) -> None:
                pass

            def request(self, *_args: object, **_kwargs: object) -> None:
                pass

            def getresponse(self) -> object:
                class _BigResp:
                    status = 200

                    @staticmethod
                    def read(limit: int) -> bytes:
                        return b"x" * limit

                return _BigResp()

            def close(self) -> None:
                raise OSError("OFFLINE_FIXTURE_CLOSE")

        oversize_cases = (
            (okx_shared.DirectHttpsSender, ValueError, "OKX Demo 回應超過大小上限，已中止"),
            (okx_demo.HttpsSender, okx_demo.DemoError, "OKX 回應太大，已中止"),
            (odb.DirectHttpsSender, odb.DemoBrokerError, "OKX Demo 回應超過大小上限，已中止"),
        )
        with mock.patch.object(okx_shared.http.client, "HTTPSConnection", CloseFailsOnOversize):
            for sender_cls, expected_err, expected_msg in oversize_cases:
                sender = sender_cls()
                sender.max_body = 8
                with self.assertRaises(expected_err) as oversize_ctx:
                    sender.send("GET", "/api/v5/public/time", {}, b"")
                self.assertEqual(str(oversize_ctx.exception), expected_msg)


if __name__ == "__main__":
    unittest.main()
