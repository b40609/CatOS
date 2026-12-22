"""Kill-Switch engaged while the 4H tail guard is scanning (2026-12-22).

The scan is a chain of paced GETs and repeats every tick while a 4H bar is missing, so an engage usually lands
inside one. It must be abandoned at the next GET, order nothing, save nothing, and the same tick must flatten.
Offline: in-memory fake OKX, temp dirs, fake credentials.
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

from catos import kill_switch as shared_ks
from catos_lite import okx_demo_client
from catos_lite.broker import OrderResult
from catos_lite.demo_instances import _blank_instance, save_instances
from catos_lite.portfolio_runtime import PortfolioRuntime
from catos_lite.tail_guard import ALT_SHORT_ENTRIES_KV, TAIL_GUARD_STATUS_KV
from tests.test_catos_lite_cut2 import FakeOkxDemoSender

D = Decimal
ZERO = D("0")
FAR = datetime(2999, 1, 1, tzinfo=timezone(timedelta(hours=8)))
COINS = ("ADA-USDT-SWAP", "AVAX-USDT-SWAP", "SOL-USDT-SWAP")
SIDS = ("carry_3_spot_swap", "core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7")


class _EngagingSender:
    """Fake OKX that runs ``hook`` once, right after answering the first GET whose target contains ``at``."""

    def __init__(self, inner: FakeOkxDemoSender):
        self.inner = inner
        self.at: str | None = None
        self.hook = lambda: None
        self.sent_after: list[tuple[str, str]] | None = None

    def send(self, method, target, headers, body):
        if self.sent_after is not None:
            self.sent_after.append((method, target))
        out = self.inner.send(method, target, headers, body)
        if self.at and self.at in target and self.sent_after is None:
            self.sent_after = []
            self.hook()
        return out


class TailGuardKillSwitchPreemptTests(unittest.TestCase):
    def setUp(self) -> None:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        self.ks = root / "ks.jsonl"
        creds = root / "creds.json"
        creds.write_text('{"api_key":"k1","secret":"s1","passphrase":"p1"}', encoding="utf-8")
        self.okx = FakeOkxDemoSender(equity_usdt="50000")
        self.sender = _EngagingSender(self.okx)
        self.sender.hook = lambda: shared_ks.engage(reason="mid-scan", actor="http", path=self.ks)
        self.rt = PortfolioRuntime(
            project_root=root, work_dir=root / "work", kill_switch_path=self.ks,
            demo_credentials_path=creds, demo_sender=self.sender,
        )
        self.store = self.rt.demo_store
        for i, inst in enumerate(COINS):
            # ADA is 100 coins per contract, the others 1: ten contracts short each
            qty = D("1000") if inst.startswith("ADA") else D("10")
            self.okx.positions_contracts[inst] = D("-10")
            self.store.record_order(OrderResult(f"seed{i}", inst, "sell", "market", qty, qty, D("10"), ZERO, "FILLED"))
        cfg = self.rt.config()
        instances = {sid: _blank_instance(cfg, sid) for sid in SIDS}
        instances["xsmom_14d_stagger7"].update(
            state="running", last_qty={k: str(q) for k, q in self.store.get_owned_positions_qty().items()}
        )
        save_instances(self.store, instances)
        for p in (
            mock.patch.object(okx_demo_client, "MIN_INTERVAL_S", 0.0),
            mock.patch("catos_lite.demo_instances.daily_run_at", lambda _day: FAR),
        ):
            p.start()
            self.addCleanup(p.stop)

    def _orders(self) -> list[dict]:
        return [r["payload"] for r in self.okx.requests if r["method"] == "POST" and r["target"] == "/api/v5/trade/order"]

    def _assert_scan_abandoned(self, at: str) -> None:
        self.sender.at = at
        before = {k: self.store.kv_get(k) for k in (ALT_SHORT_ENTRIES_KV, TAIL_GUARD_STATUS_KV)}
        res = self.rt.check_tail_guard()
        self.assertTrue(res.get("preempted"), res)
        self.assertFalse(res["all_boundary_ready"], "the 4H check is still owed after the switch is cleared")
        self.assertEqual(self.sender.sent_after, [], "nothing reaches OKX after the engage")
        self.assertEqual(self._orders(), [])
        self.assertEqual({k: self.store.kv_get(k) for k in before}, before)

    def test_engage_during_the_account_snapshot(self):
        self._assert_scan_abandoned("/market/tickers?instType=SWAP")

    def test_engage_between_coins(self):
        self._assert_scan_abandoned("/public/funding-rate")

    def test_unreadable_switch_stops_the_scan_too(self):
        self.sender.at = "/public/funding-rate"
        self.sender.hook = lambda: self.ks.write_text("not json\n", encoding="utf-8")
        self.assertTrue(self.rt.check_tail_guard().get("preempted"))
        self.assertEqual(self.sender.sent_after, [])

    def test_no_engage_scans_every_coin(self):
        res = self.rt.check_tail_guard()
        self.assertNotIn("preempted", res)
        self.assertEqual(sorted(res["inst_states"]), sorted(COINS))

    def test_same_tick_flattens_reduce_only(self):
        sched = self.rt.build_scheduler(mode="external", tick_seconds=5)
        self.sender.at = "/public/funding-rate"
        did = sched.tick()
        self.assertIsNotNone(self.sender.sent_after, "the engage landed inside the scan")
        self.assertEqual(did, "emergency:kill_switch_engaged:ok")
        self.assertTrue(self._orders())
        self.assertTrue(all(o.get("reduceOnly") is True and o["side"] == "buy" for o in self._orders()), self._orders())
        self.assertEqual([k for k, v in self.okx.positions_contracts.items() if v != ZERO], [])
        self.assertEqual(self.store.get_owned_positions_qty(), {})


if __name__ == "__main__":
    unittest.main()
