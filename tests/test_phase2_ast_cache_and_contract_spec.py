"""Tests for Phase 2 (P1-1 AST/chain raw-bytes SHA-256 caching + P1-3 ContractSpec & quantity cap)."""

from __future__ import annotations

import ast
from decimal import Decimal
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from catos import demo_bot, ipc, research, research_catalog, strategy_approvals, strategy_folder, strategy_registry

D = Decimal

CONTRACT_SPEC_STRATEGY = '''from decimal import Decimal
from catos import research

class ContractAwareStrategy(research.Strategy):
    def __init__(self, quantity=Decimal("1"), window=3):
        self.quantity = quantity
        self.window = window
        self.count = 0
        self.seen_base = None

    def update_indicators(self, bar):
        self.count += 1

    @property
    def ready(self):
        return self.count >= self.window

    def on_bar(self, bar, account):
        if self.contract_spec is not None:
            self.seen_base = self.contract_spec.base_per_contract
            if self.contract_spec.base_per_contract > Decimal("0"):
                return self.quantity
        return None
'''


def _write_strategy(home: Path, sid: str, source: str = CONTRACT_SPEC_STRATEGY) -> tuple[Path, Path]:
    folder = home / "strategies" / sid
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema": "catos.user-strategy",
        "schema_version": 1,
        "strategy_id": sid,
        "name": "Contract Aware",
        "version": "v1",
        "entry": "ContractAwareStrategy",
        "description": "Phase 2 test strategy reading contract_spec.base_per_contract",
        "lookback": "window",
        "parameters": [
            {"name": "window", "min": 2, "max": 20, "default": 3},
        ],
        "constraints": [],
    }
    mpath = folder / "strategy.json"
    spath = folder / "strategy.py"
    mpath.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    spath.write_text(source, encoding="utf-8")
    return mpath, spath


def _make_profile(sid: str, *, quantity: str = "1") -> dict:
    return {
        "schema": "catos.strategy-deployment",
        "schema_version": 1,
        "strategy_id": sid,
        "version": "v1",
        "parameters": {"window": 3},
        "quantity": quantity,
        "inst_id": "BTC-USDT-SWAP",
        "timeframe_ms": 3_600_000,
        "warmup_bars": 3,
        "initial_balance": "5000",
        "fee_rate": "0.0005",
        "slippage_bps": "2",
    }


def _make_worker_config(profile: dict, record: dict) -> ipc.WorkerConfig:
    dep = ipc.Deployment(
        approval_id=record["record_id"],
        source_sha256=record["source_sha256"],
        manifest_sha256=record["manifest_sha256"],
        parameters=(("window", 3),),
        quantity=D(profile["quantity"]),
        lookback=3,
    )
    contract = research.ContractSpec("BTC-USDT-SWAP", D("0.01"), D("0.1"), D("1"), D("1"))
    return ipc.WorkerConfig(
        strategy_id=profile["strategy_id"],
        strategy_artifact=profile["version"],
        contract=contract,
        timeframe_ms=profile["timeframe_ms"],
        warmup_bars=profile["warmup_bars"],
        deployment=dep,
    )


class Phase2AstCacheAndSecurityTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        patcher = patch.dict(os.environ, {strategy_folder.HOME_ENV: str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        strategy_folder._LOAD_CACHE.clear()
        strategy_approvals._CHAIN_CACHE.clear()

    def test_p11_load_and_chain_caches_avoid_redundant_ast_parse_and_speed_up_400_bars(self):
        sid = "phase2-perf-strategy"
        _write_strategy(self.home, sid)
        approvals_path = self.home / "approvals.jsonl"
        spec = strategy_folder.load(sid)
        profile = _make_profile(sid)
        record = strategy_approvals.approve(
            strategy_id=sid,
            version="v1",
            sha256=spec.sha256,
            profile=profile,
            confirm=lambda _prompt, _word: True,
            path=approvals_path,
        )
        cfg = _make_worker_config(profile, record)

        # Warm the cache once, then measure 400 resolve_deployment() calls (400-bar workload).
        strategy_registry.resolve_deployment(cfg, approvals_path=approvals_path)

        with (
            patch.object(ast, "parse", wraps=ast.parse) as mock_parse,
            patch.object(strategy_approvals, "_check_record", wraps=strategy_approvals._check_record) as mock_check,
        ):
            t0 = time.perf_counter()
            for _ in range(400):
                strategy_registry.resolve_deployment(cfg, approvals_path=approvals_path)
            elapsed = time.perf_counter() - t0

        self.assertEqual(mock_parse.call_count, 0, "Cached raw-bytes SHA-256 must skip redundant ast.parse")
        self.assertEqual(mock_check.call_count, 0, "Cached approvals.jsonl raw-bytes SHA-256 must skip full chain re-scan")
        self.assertLess(elapsed, 15.0, f"400 resolve_deployment calls took too long: {elapsed:.2f}s")

    def test_p11_redteam_one_byte_edit_in_source_manifest_or_revoke_fails_closed_immediately(self):
        sid = "phase2-redteam-strategy"
        mpath, spath = _write_strategy(self.home, sid)
        approvals_path = self.home / "approvals.jsonl"
        spec = strategy_folder.load(sid)
        profile = _make_profile(sid)
        record = strategy_approvals.approve(
            strategy_id=sid,
            version="v1",
            sha256=spec.sha256,
            profile=profile,
            confirm=lambda _prompt, _word: True,
            path=approvals_path,
        )
        cfg = _make_worker_config(profile, record)

        # Baseline succeeds and populates caches.
        strategy_registry.resolve_deployment(cfg, approvals_path=approvals_path)

        # 1. Mutate strategy.py by 1 byte -> immediate fail-closed.
        orig_source = spath.read_bytes()
        spath.write_bytes(orig_source + b" ")
        with self.assertRaises(strategy_registry.RegistryError):
            strategy_registry.resolve_deployment(cfg, approvals_path=approvals_path)
        spath.write_bytes(orig_source)
        strategy_registry.resolve_deployment(cfg, approvals_path=approvals_path)

        # 2. Mutate strategy.json by 1 byte -> immediate fail-closed.
        orig_manifest = mpath.read_bytes()
        mpath.write_bytes(orig_manifest + b" ")
        with self.assertRaises(strategy_registry.RegistryError):
            strategy_registry.resolve_deployment(cfg, approvals_path=approvals_path)
        mpath.write_bytes(orig_manifest)
        strategy_registry.resolve_deployment(cfg, approvals_path=approvals_path)

        # 3. Append revoke to approvals.jsonl -> immediate fail-closed.
        strategy_approvals.revoke(
            approval_id=record["record_id"],
            confirm=lambda _prompt, _word: True,
            path=approvals_path,
        )
        with self.assertRaisesRegex(strategy_registry.RegistryError, "approval_revoked"):
            strategy_registry.resolve_deployment(cfg, approvals_path=approvals_path)

    def test_p11_cache_cloning_prevents_caller_mutation_poisoning(self):
        sid = "phase2-clone-safety"
        _write_strategy(self.home, sid)
        spec1 = strategy_folder.load(sid)
        spec1.defaults["window"] = 999
        spec1.preset["parameters"]["window"] = 999
        spec2 = strategy_folder.load(sid)
        self.assertEqual(spec2.defaults["window"], 3)
        self.assertEqual(spec2.preset["parameters"]["window"], 3)


class Phase2ContractSpecAndQuantityTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        patcher = patch.dict(os.environ, {strategy_folder.HOME_ENV: str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_p13_contract_spec_injected_in_backtest_and_folder_check_without_breaking_init(self):
        sid = "phase2-contract-spec"
        _write_strategy(self.home, sid)
        spec = strategy_folder.load(sid)
        cls = research_catalog.verified_strategy_class(spec)

        # 1. Research backtest injects config.contract.
        contract = research.ContractSpec("ETH-USDT-SWAP", D("0.1"), D("0.01"), D("1"), D("1"))
        cfg = research.BacktestConfig(contract, 3_600_000, D("10000"), D("0.0005"), D("2"), ())
        bars = strategy_folder.synthetic_bars(10, timeframe_ms=3_600_000)
        seen = []

        def factory():
            inst = cls(quantity=D("2"), window=3)
            seen.append(inst)
            return inst

        res = research.backtest(strategy=factory, candles=bars, config=cfg, warmup_bars=3)
        self.assertEqual(seen[0].contract_spec, contract)
        self.assertIsNot(seen[0].contract_spec, contract, "Strategy must receive an isolated copy of ContractSpec")
        self.assertEqual(seen[0].seen_base, D("0.1"))
        self.assertGreater(len(res.trades), 0)

        # R1 P1 negative test: even if malicious strategy code mutates vars(self.contract_spec),
        # the engine's config.contract and PnL/fee ledger remain completely untouched.
        vars(seen[0].contract_spec)["base_per_contract"] = D("987")
        self.assertEqual(contract.base_per_contract, D("0.1"))
        self.assertEqual(cfg.contract.base_per_contract, D("0.1"))

        # 2. strategy_folder.check injects config.contract into both reference & restarted instances.
        report = strategy_folder.check(spec, cls, {"window": 3}, D("2"), timeframe_ms=3_600_000)
        self.assertTrue(report["ok"], report)
        self.assertTrue(report["bot_eligible"], report)
        self.assertGreater(report["trades"], 0)

    def test_p13_quantity_cap_raised_to_1m_across_approval_and_catalog(self):
        sid = "phase2-qty-cap"
        _write_strategy(self.home, sid)

        # 1. Approval profile validation accepts 1,000,000 and rejects 1,000,001.
        strategy_approvals.validate_profile(_make_profile(sid, quantity="1000000"))
        with self.assertRaises(strategy_approvals.ApprovalError):
            strategy_approvals.validate_profile(_make_profile(sid, quantity="1000001"))

        # 2. research_catalog check request accepts 1,000,000 and rejects 1,000,001.
        snap, _, _, qty = research_catalog.validate_check_request({"strategy_id": sid, "quantity": "1000000"})
        self.assertEqual(qty, D("1000000"))
        self.assertEqual(snap["quantity"], "1000000")
        with self.assertRaises(ValueError):
            research_catalog.validate_check_request({"strategy_id": sid, "quantity": "1000001"})

    def test_p13_demo_bot_authorized_instruments_covers_10_swaps_and_rejects_others(self):
        expected_10 = {
            "BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP", "XRP-USDT-SWAP", "DOGE-USDT-SWAP",
            "ADA-USDT-SWAP", "LINK-USDT-SWAP", "AVAX-USDT-SWAP", "BNB-USDT-SWAP", "TRX-USDT-SWAP",
        }
        self.assertEqual(demo_bot.AUTHORIZED_INSTRUMENTS, expected_10)
        self.assertNotIn("PEPE-USDT-SWAP", demo_bot.AUTHORIZED_INSTRUMENTS)


if __name__ == "__main__":
    unittest.main()
