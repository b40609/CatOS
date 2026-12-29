"""Phase A (2026-12-07) falsification tests: pre-live engineering pack P0-1 / P0-2 / P0-3 / P1-1 / P1-3.

Every test runs on a fresh temp dir with the in-memory Fake OKX sender (no network, no real keys,
never the production work dir, port 8770 or the shared production Kill-Switch file).
"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import ClassVar
from unittest import mock

from catos import kill_switch as shared_ks
from catos_lite import okx_demo_broker as odb
from catos_lite.api import create_lite_app
from catos_lite.config import LitePortfolioConfig
from catos_lite.demo_instances import (
    XSMOM_KV,
    PortfolioScheduler,
    _blank_instance,
    build_instance_targets,
    emergency_flatten_instances,
    load_instances,
    rebalance_instances,
    save_instances,
)
from catos_lite.ledger import DAY_MS
from catos_lite.okx_demo_broker import (
    DemoCredentials,
    DemoExecutionStore,
    OkxDemoBroker,
    execute_demo_rebalance,
    preflight_demo_account,
)
from catos_lite.reconciler import _execute_maker_chase
from catos_lite.risk import (
    apply_total_short_cap,
    compute_virtual_and_net_targets,
    directional_short_total,
)
from catos_lite.strategies import ALL_10_SWAPS, compute_xsmom_14d_stagger7
from tests.test_catos_lite_cut2 import FakeOkxDemoSender

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "tools") not in sys.path:
    sys.path.insert(0, str(REPO / "tools"))
import portfolio_soak_guard as guard

D = Decimal
ZERO = D("0")
TPE = timezone(timedelta(hours=8))
SIDS = ("carry_3_spot_swap", "core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7")


def _creds() -> DemoCredentials:
    return DemoCredentials("K", "S", "P")


def _instances(**states: dict) -> dict[str, dict]:
    cfg = LitePortfolioConfig()
    out = {sid: _blank_instance(cfg, sid) for sid in SIDS}
    for sid, patch in states.items():
        out[sid].update(patch)
    return out


def _posted(sender: FakeOkxDemoSender) -> list[dict]:
    return [r["payload"] for r in sender.requests if r["target"] == "/api/v5/trade/order" and r["method"] == "POST"]


def _xs_market(day_index: int, *, flip: bool) -> dict:
    """10-coin daily closes: ``flip=False`` ranks BTC/ETH strongest and TRX/BNB weakest; ``flip=True`` reverses it."""
    closes: dict[str, list[Decimal]] = {}
    n = len(ALL_10_SWAPS)
    for i, sym in enumerate(ALL_10_SWAPS):
        rank = (n - 1 - i) if not flip else i
        drift = D("1") + D(rank) / D("1000")  # daily drift 1.000 .. 1.009
        wobble_amp = D("0.004") + D(i) / D("2000")
        px = D("100")
        seq = []
        for t in range(40):
            px = px * drift
            seq.append(round(px * (D("1") + (wobble_amp if t % 2 else -wobble_amp)), 8))
        closes[sym] = seq
    day_ms = (20000 + day_index) * DAY_MS
    return {
        "daily_closes": closes,
        "day_ms": day_ms,
        "day_slot": int(day_ms // DAY_MS) % 7,
        "source": "okx_live_refreshed",
        "as_of_utc": datetime.now(UTC).strftime("%Y-%m-%d"),
    }


def _tranche_w(market: dict) -> dict[str, Decimal]:
    """One day's own tranche weights (what a cold start seeds into all 7 tranches)."""
    _, tranches = compute_xsmom_14d_stagger7(
        market["daily_closes"], equity_usdt=D("1"), prev_tranches=None, day_slot=market["day_slot"]
    )
    return dict(tranches[0])


class XsmomTranchePersistenceTests(unittest.TestCase):
    """P0-1: the live XSMOM book keeps its 7 tranches across Taipei days (6/7 old + 1/7 new)."""

    def setUp(self) -> None:
        self.cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D("50"), max_total_short_pct=D("200"), alt_short_single_coin_cap_pct=D("100"))
        self.inst = _instances(xsmom_14d_stagger7={"state": "running", "alloc_pct": "100", "multiplier": "1"})
        self.eq = D("10000")

    def _targets(self, market: dict, state: dict | None, out: dict | None = None) -> dict[str, Decimal]:
        virtual, _, _ = build_instance_targets(
            self.cfg, market, equity_usdt=self.eq, marks={}, instances=self.inst, xsmom_state=state, xsmom_out=out
        )
        return virtual["xsmom_14d_stagger7"]

    def test_second_day_is_six_sevenths_old_plus_one_seventh_new(self):
        m1, m2 = _xs_market(0, flip=False), _xs_market(1, flip=True)
        w1, w2 = _tranche_w(m1), _tranche_w(m2)
        self.assertNotEqual({k for k, v in w1.items() if v > 0}, {k for k, v in w2.items() if v > 0})

        out1: dict = {}
        t1 = self._targets(m1, None, out1)
        for sym, w in w1.items():
            self.assertLessEqual(abs(t1[sym] - round(self.eq * w, 2)), D("0.02"), sym)
        state1 = out1["state"]
        self.assertEqual(state1["signal_day_ms"], m1["day_ms"])

        # same signal bar again (retry / manual run / preview): identical book, the slot does not advance twice
        out1b: dict = {}
        self.assertEqual(self._targets(m1, state1, out1b), t1)
        self.assertEqual(out1b["state"]["tranches"], state1["tranches"])
        self.assertEqual(out1b["state"]["base_tranches"], state1["base_tranches"])

        out2: dict = {}
        t2 = self._targets(m2, state1, out2)
        seven = D("7")
        for sym in set(w1) | set(w2):
            expect = round(self.eq * (w1.get(sym, ZERO) * D("6") / seven + w2.get(sym, ZERO) / seven), 2)
            self.assertLessEqual(abs(t2.get(sym, ZERO) - expect), D("0.02"), f"{sym}: {t2.get(sym)} vs {expect}")

        # Falsification of the old amnesia: without the saved book day 2 is 100% today's rank.
        amnesia = self._targets(m2, None)
        for sym, w in w2.items():
            self.assertLessEqual(abs(amnesia[sym] - round(self.eq * w, 2)), D("0.02"))
        self.assertNotEqual(amnesia, t2)

        # Same day-2 bar again keeps the day-2 book (base = day-1 tranches), never a 2nd advance.
        out2b: dict = {}
        self.assertEqual(self._targets(m2, out2["state"], out2b), t2)
        self.assertEqual(out2b["state"]["base_tranches"], state1["tranches"])

    def test_gap_of_seven_days_reseeds_cold(self):
        m1, m9 = _xs_market(0, flip=False), _xs_market(8, flip=True)
        out1: dict = {}
        self._targets(m1, None, out1)
        t9 = self._targets(m9, out1["state"])
        for sym, w in _tranche_w(m9).items():
            self.assertLessEqual(abs(t9[sym] - round(self.eq * w, 2)), D("0.02"))

    def test_real_runs_persist_dry_run_never_writes(self):
        m1, m2 = _xs_market(0, flip=False), _xs_market(1, flip=True)
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
        with tempfile.TemporaryDirectory() as td, mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
            store = DemoExecutionStore(Path(td))
            inst = load_instances(store, self.cfg)
            inst["xsmom_14d_stagger7"].update({"state": "running", "alloc_pct": "60", "multiplier": "1"})
            save_instances(store, inst)

            def run(market: dict, dry: bool) -> dict:
                instances = load_instances(store, self.cfg)
                return rebalance_instances(
                    broker, store, config=self.cfg, market_snap=market, instances=instances, trigger="t", dry_run=dry
                )

            run(m1, True)
            self.assertIsNone(store.kv_get(XSMOM_KV), "dry run must not write the tranche book")
            self.assertTrue(run(m1, False)["ok"])
            s1 = store.kv_get(XSMOM_KV)
            self.assertEqual(s1["signal_day_ms"], m1["day_ms"])
            self.assertIsNone(s1["base_tranches"])

            run(m2, True)
            self.assertEqual(store.kv_get(XSMOM_KV), s1, "dry run on a new day must not advance the book")
            self.assertTrue(run(m2, False)["ok"])
            s2 = store.kv_get(XSMOM_KV)
            self.assertEqual(s2["signal_day_ms"], m2["day_ms"])
            self.assertEqual(s2["base_tranches"], s1["tranches"])
            changed = [i for i in range(7) if s2["tranches"][i] != s1["tranches"][i]]
            self.assertEqual(changed, [m2["day_slot"] % 7], "exactly one tranche (today's slot) is replaced")

            n_orders = len(_posted(sender))
            self.assertTrue(run(m2, False)["ok"])
            s2b = store.kv_get(XSMOM_KV)
            self.assertEqual((s2b["tranches"], s2b["base_tranches"]), (s2["tranches"], s2["base_tranches"]))
            self.assertEqual(len(_posted(sender)), n_orders, "same-day re-run trades nothing new")

            run(m1, False)  # an older signal bar (stale snapshot) must never rewind the saved book
            self.assertEqual(store.kv_get(XSMOM_KV)["signal_day_ms"], m2["day_ms"])
            self.assertEqual(store.kv_get(XSMOM_KV)["tranches"], s2["tranches"])


class KillSwitchAndIntradayRiskTests(unittest.TestCase):
    """P0-2: Kill-Switch really flattens, the 5-minute monitor enforces the hard line, no midnight laundering."""

    def _owned_eth(self, store: DemoExecutionStore, sender: FakeOkxDemoSender) -> None:
        store.record_order(odb.OrderResult("own_eth_1", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED"))
        sender.positions_contracts["ETH-USDT-SWAP"] = D("10")

    def test_kill_switch_engaged_flattens_owned_positions_reduce_only(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = DemoExecutionStore(root / "work")
            self._owned_eth(store, sender)
            sender.positions_contracts["BTC-USDT-SWAP"] = D("5")  # foreign: must never be touched
            store.record_order(odb.OrderResult("own_btc_0", "BTC-USDT-SWAP", "buy", "market", D("0.05"), D("0.05"), D("60000"), ZERO, "FILLED"))
            sender.positions_contracts["BTC-USDT-SWAP"] = D("10")  # 5 owned + 5 foreign
            ks = root / "kill-switch.jsonl"
            shared_ks.engage(reason="phase-a test", actor="http", path=ks)
            cfg = LitePortfolioConfig()

            calls: list[tuple[str, bool]] = []

            def _flatten(reason: str, engage: bool) -> dict:
                calls.append((reason, engage))
                return emergency_flatten_instances(
                    broker, store, config=cfg, reason=reason, kill_switch_path=ks, engage_kill_switch=engage
                )

            sched = PortfolioScheduler(
                work_dir=root / "work",
                get_store=lambda: store,
                get_instances=lambda: load_instances(store, cfg),
                run_rebalance=lambda trigger: (_ for _ in ()).throw(AssertionError("no rebalance while locked")),
                refresh_account=dict,
                kill_switch_engaged=lambda: odb.is_kill_switch_engaged(ks),
                emergency_flatten=_flatten,
            )
            did = sched.tick(now_utc=datetime(2026, 12, 7, 6, 0, tzinfo=UTC))
            # The engine closed its share, but the same contract is still reported.
            self.assertEqual(did, "emergency:kill_switch_engaged:incomplete")
            self.assertFalse(sched.state()["last_emergency"]["ok"])
            self.assertEqual(calls, [("kill_switch_engaged", False)])
            posts = _posted(sender)
            self.assertTrue(posts)
            self.assertTrue(all(p.get("reduceOnly") is True and p["ordType"] == "market" for p in posts), posts)
            self.assertEqual(sender.positions_contracts["ETH-USDT-SWAP"], ZERO)
            self.assertEqual(sender.positions_contracts["BTC-USDT-SWAP"], D("5"), "foreign 5 contracts untouched")
            self.assertEqual(store.get_owned_positions_qty(), {})
            # flat + still engaged: no new trading, no further flatten
            n_posts = len(posts)
            self.assertIn(sched.tick(now_utc=datetime(2026, 12, 7, 6, 2, tzinfo=UTC)), (None, "monitor:ok"))
            self.assertEqual(len(_posted(sender)), n_posts)
            self.assertEqual(sched.state()["trading_locked"], "kill_switch_engaged")

    def _locked_sched(self, root: Path, store: DemoExecutionStore, flatten, notes: list) -> PortfolioScheduler:
        ks = root / "ks.jsonl"
        shared_ks.engage(reason="phase-a test", actor="http", path=ks)
        cfg = LitePortfolioConfig()
        return PortfolioScheduler(
            work_dir=root,
            get_store=lambda: store,
            get_instances=lambda: load_instances(store, cfg),
            run_rebalance=lambda t: (_ for _ in ()).throw(AssertionError("no rebalance while locked")),
            refresh_account=dict,
            notify=lambda title, body: notes.append(title),
            kill_switch_engaged=lambda: odb.is_kill_switch_engaged(ks),
            emergency_flatten=flatten,
        )

    def test_missing_position_is_rechecked_without_blind_orders_or_false_success(self):
        """An empty snapshot cannot distinguish a manual close from an omitted position."""
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = DemoExecutionStore(root / "w")
            store.record_order(odb.OrderResult("own_eth_g", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED"))
            calls: list[str] = []
            notes: list[str] = []

            def _flatten(reason: str, engage: bool) -> dict:
                calls.append(reason)
                return emergency_flatten_instances(
                    broker, store, config=LitePortfolioConfig(), reason=reason, kill_switch_path=root / "ks.jsonl",
                    engage_kill_switch=engage,
                )

            sched = self._locked_sched(root, store, _flatten, notes)
            t0 = datetime(2026, 12, 7, 6, 0, tzinfo=UTC)
            for minutes in (0, 2, 4, 30, 90):
                self.assertEqual(sched.tick(now_utc=t0 + timedelta(minutes=minutes)),
                                 "emergency:kill_switch_engaged:incomplete")
            self.assertEqual(calls, ["kill_switch_engaged"] * 5)
            self.assertEqual(len(notes), 3)
            self.assertTrue(all("未完成" in note for note in notes))
            self.assertEqual(store.get_owned_positions_qty(), {"ETH-USDT-SWAP": D("1")})
            self.assertEqual(_posted(sender), [])
            # A later snapshot shows the omitted position. Keep the original lock
            # and close it once, only after the exchange reports it.
            sender.positions_contracts["ETH-USDT-SWAP"] = D("10")
            self.assertEqual(sched.tick(now_utc=t0 + timedelta(minutes=91)), "emergency:kill_switch_engaged:ok")
            self.assertEqual(sender.positions_contracts["ETH-USDT-SWAP"], ZERO)
            self.assertEqual(store.get_owned_positions_qty(), {})
            sched.tick(now_utc=t0 + timedelta(minutes=92))
            self.assertEqual(len(_posted(sender)), 1)
            self.assertIs(_posted(sender)[0]["reduceOnly"], True)

    def test_unfinished_flatten_retries_every_minute_but_notifies_every_30_minutes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = DemoExecutionStore(root / "w")
            store.record_order(odb.OrderResult("own_eth_u", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED"))
            calls: list[str] = []
            notes: list[str] = []
            sched = self._locked_sched(root, store, lambda reason, engage: calls.append(reason) or {"ok": False}, notes)
            t0 = datetime(2026, 12, 7, 6, 0, tzinfo=UTC)
            for minute in range(35):
                sched.tick(now_utc=t0 + timedelta(minutes=minute))
            self.assertEqual(len(calls), 35, "retried every minute")
            self.assertEqual(len(notes), 2, "first failure + one 30-minute reminder")

    def test_mid_rebalance_hard_loss_verifies_missing_rejected_and_filled(self):
        from catos_lite import okx_demo_execution as execution
        from catos_lite.ledger import MarketSeriesStore
        from tests.test_catos_lite_cut2 import _fresh_real_snapshot

        for fault in ("missing", "rejected", "filled"):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                sender = FakeOkxDemoSender(equity_usdt="10000")
                broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _: None)
                store = DemoExecutionStore(root / "work")
                self._owned_eth(store, sender)
                original = execution.reconcile_targets
                send = sender.send

                def drop(*args, **kwargs):
                    sender.equity_usdt = "8000"
                    return original(*args, **kwargs)

                def inject(method, target, headers, body):
                    if sender.equity_usdt == "8000":
                        path = target.split("?")[0]
                        if fault == "missing" and path == "/api/v5/account/positions":
                            return 200, b'{"code":"0","data":[]}'
                        if fault == "rejected" and method == "POST" and path == "/api/v5/trade/order":
                            return 200, b'{"code":"1","msg":"failed","data":[{"sCode":"51008","sMsg":"reject"}]}'
                    return send(method, target, headers, body)

                market = _fresh_real_snapshot(MarketSeriesStore(data_dir=root / "synthetic"))
                with mock.patch.object(execution, "reconcile_targets", side_effect=drop), mock.patch.object(
                    sender, "send", side_effect=inject
                ):
                    result = execute_demo_rebalance(
                        broker, store, config=LitePortfolioConfig(), market_snap=market,
                        kill_switch_path=root / "ks.jsonl", main_bot_accounts_dir=root / "accounts",
                    )
                closed = fault == "filled"
                self.assertTrue(result["hard_latched"])
                self.assertTrue(result["kill_switch_engaged"])
                self.assertEqual(result["ok"], closed)
                self.assertEqual(result["emergency_flatten"]["ok"], closed)
                self.assertEqual(sender.positions_contracts["ETH-USDT-SWAP"], ZERO if closed else D(10))
                self.assertEqual(store.get_owned_positions_qty(), {} if closed else {"ETH-USDT-SWAP": D(1)})
                titles = [e["title"] for e in store.get_history()["events"]]
                final = next(t for t in titles if t.startswith("調倉中觸發"))
                self.assertIn("平倉完成" if closed else "平倉未完成", final)
                if not closed:
                    self.assertFalse(any("已只減倉全平" in t or "平倉完成" in t for t in titles))

    def test_execute_rebalance_with_kill_switch_no_longer_raises_and_flattens(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td) / "w")
            self._owned_eth(store, sender)
            ks = Path(td) / "ks.jsonl"
            shared_ks.engage(reason="phase-a test", actor="http", path=ks)
            dry = execute_demo_rebalance(broker, store, config=LitePortfolioConfig(), market_snap={}, kill_switch_path=ks, dry_run=True)
            self.assertEqual(dry["halt_reason"], "kill_switch_engaged")
            self.assertEqual(_posted(sender), [])
            self.assertTrue(all(p["is_reduce"] for p in dry["planned_orders"]))
            res = execute_demo_rebalance(broker, store, config=LitePortfolioConfig(), market_snap={}, kill_switch_path=ks)
            self.assertFalse(res["ok"])
            self.assertTrue(res["emergency_flatten"]["ok"])
            self.assertEqual(sender.positions_contracts["ETH-USDT-SWAP"], ZERO)

    def test_intraday_1400_hard_breach_flattens_and_engages_kill_switch(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
        cfg = LitePortfolioConfig()  # soft 10%, hard 15%
        self.assertEqual((cfg.disaster_daily_loss_pct, cfg.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = DemoExecutionStore(root / "w")
            self._owned_eth(store, sender)
            ks = root / "ks.jsonl"
            clock = {"now": datetime(2026, 12, 7, 0, 3, tzinfo=TPE).astimezone(UTC)}

            def refresh() -> dict:  # the api's _refresh_account risk step, with the test clock
                r = store.get_or_update_risk_state(
                    D(sender.equity_usdt),
                    disaster_daily_loss_pct=cfg.disaster_daily_loss_pct,
                    hard_daily_loss_pct=cfg.hard_daily_loss_pct,
                    now_utc=clock["now"],
                )
                return {"risk": {"hard_latched": r["hard_latched"], "newly_hard_latched": r["newly_hard_latched"]}}

            inst = _instances(core_tsmom_1d={"state": "running", "last_qty": {"ETH-USDT-SWAP": "1"}})
            sched = PortfolioScheduler(
                work_dir=root / "w",
                get_store=lambda: store,
                get_instances=lambda: inst,
                run_rebalance=lambda t: {"ok": True},
                refresh_account=refresh,
                kill_switch_engaged=lambda: odb.is_kill_switch_engaged(ks),
                emergency_flatten=lambda reason, engage: emergency_flatten_instances(
                    broker, store, config=cfg, reason=reason, kill_switch_path=ks, engage_kill_switch=engage
                ),
            )
            self.assertEqual(sched.tick(now_utc=clock["now"]), "monitor:ok")
            self.assertEqual(store.kv_get("taipei_day"), "2026-12-07")
            self.assertEqual(D(store.kv_get("day_baseline_equity")), D("10000"))

            clock["now"] = datetime(2026, 12, 7, 8, 5, tzinfo=TPE).astimezone(UTC)
            self.assertEqual(sched.tick(now_utc=clock["now"]), "rebalance:daily:ok")

            clock["now"] = datetime(2026, 12, 7, 14, 0, tzinfo=TPE).astimezone(UTC)
            sender.equity_usdt = "8500"  # exact -15.0% intraday, 14:00 Taipei, long after the 08:05 run
            did = sched.tick(now_utc=clock["now"])
            self.assertEqual(did, "emergency:hard_daily_loss_latched:ok")
            self.assertTrue(odb.is_kill_switch_engaged(ks), "hard line engages the shared Kill-Switch")
            self.assertEqual(sender.positions_contracts["ETH-USDT-SWAP"], ZERO)
            self.assertTrue(all(p.get("reduceOnly") for p in _posted(sender)))
            self.assertTrue(store.kv_get("hard_latched"))
            titles = [e["title"] for e in store.get_history(limit=20)["events"] if e["level"] == "error"]
            self.assertTrue(any("硬日損全平線" in t for t in titles), titles)
            rec = shared_ks.status(ks)
            self.assertTrue(rec["engaged"])

    def test_0003_baseline_and_2300_crash_not_laundered_across_midnight(self):
        cfg = LitePortfolioConfig()
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            kw = {"disaster_daily_loss_pct": cfg.disaster_daily_loss_pct, "hard_daily_loss_pct": cfg.hard_daily_loss_pct}
            d1_0805 = datetime(2026, 12, 7, 8, 5, tzinfo=TPE).astimezone(UTC)
            store.get_or_update_risk_state(D("10000"), now_utc=d1_0805, **kw)
            # 23:00 Taipei crash exact -10.0% (at soft boundary, below 15% hard): the 5-minute monitor latches the soft line right away
            r_2300 = store.get_or_update_risk_state(D("9000"), now_utc=datetime(2026, 12, 7, 23, 0, tzinfo=TPE).astimezone(UTC), **kw)
            self.assertTrue(r_2300["disaster_latched"])
            self.assertFalse(r_2300["hard_latched"])

            # 00:03 next day: new day baseline fixed now (not at 08:05) and the latch survives midnight
            store_calls = []
            sched = PortfolioScheduler(
                work_dir=Path(td),
                get_store=lambda: store,
                get_instances=lambda: _instances(core_tsmom_1d={"state": "running"}),
                run_rebalance=lambda t: {"ok": True},
                refresh_account=lambda: store_calls.append(
                    store.get_or_update_risk_state(D("9000"), now_utc=datetime(2026, 12, 8, 0, 3, tzinfo=TPE).astimezone(UTC), **kw)
                )
                or {},
            )
            self.assertEqual(sched.tick(now_utc=datetime(2026, 12, 8, 0, 3, tzinfo=TPE).astimezone(UTC)), "monitor:ok")
            self.assertEqual(store.kv_get("taipei_day"), "2026-12-08")
            self.assertEqual(D(store.kv_get("day_baseline_equity")), D("9000"))
            self.assertTrue(store.kv_get("disaster_latched"), "yesterday's 23:00 latch is not washed out by midnight")

            # 08:05 run: increases stay blocked (soft latch), only the user re-arm clears it
            sender = FakeOkxDemoSender(equity_usdt="9000")
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                inst = _instances(xsmom_14d_stagger7={"state": "running", "alloc_pct": "50", "multiplier": "1"})
                res = rebalance_instances(
                    broker, store, config=cfg, market_snap=_xs_market(0, flip=False), instances=inst, trigger="daily",
                    now_utc=datetime(2026, 12, 8, 8, 5, tzinfo=TPE).astimezone(UTC),
                )
            self.assertTrue(res["disaster_latched"])
            self.assertEqual([p for p in res["planned_orders"] if not p["is_reduce"]], [])
            self.assertEqual(_posted(sender), [])

    def test_hard_line_never_below_soft_line(self):
        self.assertTrue(LitePortfolioConfig(disaster_daily_loss_pct=D("25"), hard_daily_loss_pct=D("20")).validate())
        self.assertEqual(LitePortfolioConfig().validate(), [])
        old_saved = LitePortfolioConfig.from_dict({"disaster_daily_loss_pct": "40"})
        self.assertEqual(old_saved.hard_daily_loss_pct, D("40"), "pre-Phase-A config with soft 40% gets hard >= soft")
        self.assertEqual(old_saved.validate(), [])
        for pid in ("demo_first_1x", "demo_step_1_5x", "steady", "recommended", "aggressive"):
            c = LitePortfolioConfig.from_dict({"preset_id": pid}, base=LitePortfolioConfig(preset_id="x"))
            self.assertGreaterEqual(c.hard_daily_loss_pct, c.disaster_daily_loss_pct, pid)
            self.assertEqual(c.validate(), [], pid)


class TotalShortCapTests(unittest.TestCase):
    """P0-3: merged directional short book <= 35% of equity; single coin still <= 20%; longs untouched."""

    def test_three_alt_shorts_at_20pct_each_scaled_to_35pct_total(self):
        eq = D("10000")
        virtual = {
            "carry_3_spot_swap": {"BTC-USDT-SWAP": D("-1000"), "BTC-USDT": D("1000")},
            "core_tsmom_1d": {"BTC-USDT-SWAP": D("1500")},
            "donchian_ens_9": {"SOL-USDT-SWAP": D("-500")},
            "xsmom_14d_stagger7": {"SOL-USDT-SWAP": D("-1500"), "XRP-USDT-SWAP": D("-2000"), "DOGE-USDT-SWAP": D("-2000")},
        }
        self.assertEqual(directional_short_total(virtual), D("6000"))  # 60% of equity, every coin <= 20%
        scaled = apply_total_short_cap(virtual, eq * D("35") / D("100"))
        self.assertEqual(sorted(scaled), ["DOGE", "SOL", "XRP"])
        total = directional_short_total(virtual)
        self.assertLessEqual(total, D("3500"))
        self.assertGreater(total, D("3499.9"))
        for sym in ("SOL-USDT-SWAP", "XRP-USDT-SWAP", "DOGE-USDT-SWAP"):
            net = sum((virtual[s].get(sym, ZERO) for s in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7")), ZERO)
            self.assertLess(net, ZERO)
            self.assertLessEqual(abs(net), D("2000"))
        self.assertEqual(virtual["core_tsmom_1d"]["BTC-USDT-SWAP"], D("1500"), "long leg untouched")
        self.assertEqual(virtual["carry_3_spot_swap"]["BTC-USDT-SWAP"], D("-1000"), "carry hedge not part of the cap")

    def test_frozen_legs_are_never_scaled(self):
        virtual = {
            "core_tsmom_1d": {},
            "donchian_ens_9": {"SOL-USDT-SWAP": D("-2000")},  # paused (frozen)
            "xsmom_14d_stagger7": {"XRP-USDT-SWAP": D("-2000"), "DOGE-USDT-SWAP": D("-2000")},
        }
        apply_total_short_cap(virtual, D("3500"), scalable=frozenset({"xsmom_14d_stagger7"}))
        self.assertEqual(virtual["donchian_ens_9"]["SOL-USDT-SWAP"], D("-2000"))
        # the frozen 2000 uses part of the budget: the running legs absorb the whole excess (2 x 750)
        self.assertEqual(virtual["xsmom_14d_stagger7"], {"XRP-USDT-SWAP": D("-750.00"), "DOGE-USDT-SWAP": D("-750.00")})
        self.assertEqual(directional_short_total(virtual), D("3500"))

    def test_frozen_alone_over_cap_zeroes_running_shorts_but_keeps_running_longs(self):
        virtual = {
            "donchian_ens_9": {"SOL-USDT-SWAP": D("-4000")},  # paused, already over the 3500 cap alone
            "xsmom_14d_stagger7": {"XRP-USDT-SWAP": D("-1000"), "BTC-USDT-SWAP": D("1500")},
        }
        apply_total_short_cap(virtual, D("3500"), scalable=frozenset({"xsmom_14d_stagger7"}))
        self.assertEqual(virtual["donchian_ens_9"]["SOL-USDT-SWAP"], D("-4000"), "never trades a frozen leg")
        self.assertEqual(virtual["xsmom_14d_stagger7"]["XRP-USDT-SWAP"], ZERO)
        self.assertEqual(str(virtual["xsmom_14d_stagger7"]["XRP-USDT-SWAP"]), "0.00", "no negative zero")
        self.assertEqual(virtual["xsmom_14d_stagger7"]["BTC-USDT-SWAP"], D("1500"))

    def test_mixed_coin_only_short_legs_shrink(self):
        virtual = {
            "core_tsmom_1d": {"SOL-USDT-SWAP": D("500")},
            "xsmom_14d_stagger7": {"SOL-USDT-SWAP": D("-2500"), "XRP-USDT-SWAP": D("-2000")},
        }
        self.assertEqual(directional_short_total(virtual), D("4000"))
        apply_total_short_cap(virtual, D("3500"))
        self.assertEqual(virtual["core_tsmom_1d"]["SOL-USDT-SWAP"], D("500"), "long leg in a short-net coin untouched")
        self.assertLessEqual(directional_short_total(virtual), D("3500"))
        self.assertGreater(directional_short_total(virtual), D("3499.98"))

    def test_3x_merged_targets_respect_short_and_single_coin_caps(self):
        cfg = LitePortfolioConfig(
            carry_spot_pct=ZERO,
            directional_multiplier=D("3"),
            single_coin_dir_cap_pct=D("20"),
            max_total_short_pct=D("35"),
            alt_short_single_coin_cap_pct=D("100"),
            strategy_enabled={"carry_3_spot_swap": False, "core_tsmom_1d": False, "donchian_ens_9": False, "xsmom_14d_stagger7": True},
        )
        m = _xs_market(0, flip=False)
        virtual, net, _, _, _ = compute_virtual_and_net_targets(cfg, m, total_equity_usdt=D("10000"))
        self.assertLessEqual(directional_short_total(virtual), D("3500"))
        self.assertGreater(directional_short_total(virtual), D("3000"), "cap binds at 3x (2 shorts x 20% = 40%)")
        for sym, v in net.items():
            self.assertLessEqual(abs(v), D("2000"), sym)
        self.assertEqual(sum((v for v in net.values() if v > 0), ZERO), D("4000"), "longs keep the 20% coin cap only")


class _MakerSender(FakeOkxDemoSender):
    """Fake OKX where post-only orders rest; ``bbo_seq`` is consumed one quote per /market/ticker call."""

    def __init__(self, *, bbo_seq: list[tuple[str, str]], post_fills: list[list[str]], market_fill_px: str | None = None, **kw):
        super().__init__(**kw)
        self.bbo_seq = list(bbo_seq)
        self.post_fills = [list(x) for x in post_fills]
        self.market_fill_px = market_fill_px
        self.live: dict[str, dict] = {}
        self.n_post = 0

    def _ticker(self, iid: str) -> bytes:
        bid, ask = self.bbo_seq[0] if len(self.bbo_seq) == 1 else self.bbo_seq.pop(0)
        return json.dumps({"code": "0", "data": [{"instId": iid, "bidPx": bid, "askPx": ask, "last": bid}]}).encode()

    def _apply(self, row: dict, acc: Decimal) -> None:
        prev = D(row["accFillSz"])
        if acc > prev:
            delta = acc - prev
            iid = row["instId"]
            self.positions_contracts[iid] = self.positions_contracts.get(iid, ZERO) + (delta if row["side"] == "buy" else -delta)
            row["accFillSz"] = str(acc)
            row["avgPx"] = row["px"]

    def send(self, method, target, headers, body):
        path = target.split("?", 1)[0]
        payload = json.loads(body.decode("utf-8")) if body else {}
        if path == "/api/v5/market/ticker":
            self.requests.append({"method": method, "target": target, "headers": dict(headers), "payload": payload})
            return 200, self._ticker(target.split("instId=")[1].split("&")[0])
        if path == "/api/v5/trade/order" and method == "POST" and payload.get("ordType") == "post_only":
            self.requests.append({"method": method, "target": target, "headers": dict(headers), "payload": payload})
            script = self.post_fills[self.n_post] if self.n_post < len(self.post_fills) else ["0"]
            self.n_post += 1
            row = {
                "instId": payload["instId"], "clOrdId": payload["clOrdId"], "side": payload["side"], "state": "live",
                "accFillSz": "0", "avgPx": "0", "px": payload["px"], "sz": payload["sz"], "fee": "0", "feeCcy": "USDT",
                "_script": script,
            }
            self.live[payload["clOrdId"]] = row
            self.orders_by_cl[payload["clOrdId"]] = row
            return 200, json.dumps({"code": "0", "data": [{"clOrdId": payload["clOrdId"], "sCode": "0", "sMsg": ""}]}).encode()
        if path == "/api/v5/trade/order" and method == "GET":
            cl = target.split("clOrdId=")[1].split("&")[0]
            row = self.live.get(cl)
            if row is not None:
                self.requests.append({"method": method, "target": target, "headers": dict(headers), "payload": payload})
                if row["state"] in ("live", "partially_filled"):
                    script = row["_script"]
                    frac = D(script.pop(0) if len(script) > 1 else script[0])
                    self._apply(row, (D(row["sz"]) * frac))
                    acc = D(row["accFillSz"])
                    row["state"] = "filled" if acc >= D(row["sz"]) else ("partially_filled" if acc > 0 else "live")
                out = {k: v for k, v in row.items() if not k.startswith("_")}
                return 200, json.dumps({"code": "0", "data": [out]}).encode()
        if path == "/api/v5/trade/cancel-order":
            self.requests.append({"method": method, "target": target, "headers": dict(headers), "payload": payload})
            row = self.live.get(payload["clOrdId"])
            if row is not None and row["state"] in ("live", "partially_filled"):
                row["state"] = "canceled"
            return 200, json.dumps({"code": "0", "data": [{"sCode": "0"}]}).encode()
        code, raw = super().send(method, target, headers, body)
        if path == "/api/v5/trade/order" and method == "POST" and self.market_fill_px:
            self.orders_by_cl[payload["clOrdId"]]["avgPx"] = self.market_fill_px
        return code, raw


def _maker_posts(sender: _MakerSender) -> list[dict]:
    return [p for p in _posted(sender) if p["ordType"] == "post_only"]


def _market_posts(sender: _MakerSender) -> list[dict]:
    return [p for p in _posted(sender) if p["ordType"] == "market"]


class RefPxAndSegmentedMakerTests(unittest.TestCase):
    """P1-1: ref_px migration + measured slippage; post-only follows the BBO before any market chase."""

    def test_legacy_ledger_gets_ref_px_column_without_losing_rows(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "lite_demo.sqlite3"
            conn = sqlite3.connect(db)
            conn.execute(
                "CREATE TABLE demo_orders (cl_ord_id TEXT PRIMARY KEY, ts_utc TEXT NOT NULL, inst_id TEXT NOT NULL,"
                " side TEXT NOT NULL, order_type TEXT NOT NULL, requested_qty TEXT NOT NULL, filled_qty TEXT NOT NULL,"
                " avg_px TEXT NOT NULL, fee_usdt TEXT NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL, tag TEXT NOT NULL)"
            )
            legacy = ("old1", "2026-12-06T00:05:10Z", "BTC-USDT-SWAP", "buy", "market", "0.01", "0.01", "60000", "0.3", "FILLED", "filled", "41cb53c54d6dABDE")
            conn.execute("INSERT INTO demo_orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", legacy)
            conn.commit()
            conn.close()

            store = DemoExecutionStore(Path(td))
            DemoExecutionStore(Path(td))  # second open: migration is idempotent
            c2 = sqlite3.connect(db)
            try:
                cols = [r[1] for r in c2.execute("PRAGMA table_info(demo_orders)").fetchall()]
                row = c2.execute("SELECT * FROM demo_orders WHERE cl_ord_id='old1'").fetchone()
            finally:
                c2.close()
            self.assertEqual(cols.count("ref_px"), 1)
            self.assertEqual(tuple(row[:12]), legacy)
            self.assertEqual(row[12], "")
            self.assertEqual(store.get_owned_positions_qty(), {"BTC-USDT-SWAP": D("0.01")})

            sender = _MakerSender(bbo_seq=[("59990", "60010")], post_fills=[], market_fill_px="60030", equity_usdt="10000")
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
            broker.bind_store(store)
            res = broker.place_market(inst_id="BTC-USDT-SWAP", side="buy", qty=D("0.02"), cl_ord_id="newbuy1")
            store.record_order(res)
            orders = store.get_history(limit=10)["orders"]
            new = next(o for o in orders if o["cl_ord_id"] == "newbuy1")
            self.assertEqual(D(new["ref_px"]), D("60000"))
            today = datetime.strptime(new["ts_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).astimezone(TPE).strftime("%Y-%m-%d")
            shortfall = guard.compute_implementation_shortfall(orders, {}, today_taipei=today)
            self.assertIsNotNone(shortfall["exec_slippage_bps"])
            self.assertEqual(shortfall["exec_slippage_note"], "computed_from_order_ref_px")
            self.assertEqual(D(shortfall["exec_slippage_bps"]), D("5.00"))

    def _broker(self, sender: _MakerSender, store: DemoExecutionStore) -> OkxDemoBroker:
        b = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, post_only_rounds=3, sleep=lambda _s: None)
        b.bind_store(store)
        return b

    def _chase(self, broker: OkxDemoBroker, qty: str = "0.10"):
        return _execute_maker_chase(
            broker, inst_id="BTC-USDT-SWAP", side="buy", qty=D(qty), exec_mode="MAKER_CHASE",
            reduce_only=False, run_key="rk1", leg_tag="inc",
        )

    def test_round1_unfilled_bbo_moves_round2_fills_at_new_bbo_without_market(self):
        # ticker reads: decide (60000) -> after round 1 (moved to 60010) -> ...
        sender = _MakerSender(bbo_seq=[("60000", "60001"), ("60010", "60011")], post_fills=[["0"], ["1"]], equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            _ords, halted, reason = self._chase(self._broker(sender, store))
            self.assertFalse(halted, reason)
            posts = _maker_posts(sender)
            self.assertEqual([p["px"] for p in posts], ["60000", "60010"])
            self.assertEqual(len(_market_posts(sender)), 0, "no blind market chase when round 2 fills")
            self.assertEqual(sender.positions_contracts["BTC-USDT-SWAP"], D("10"))
            cancels = [r for r in sender.requests if r["target"] == "/api/v5/trade/cancel-order"]
            self.assertEqual(len(cancels), 1, "round 1 cancelled and confirmed before re-posting")
            self.assertEqual(len({p["clOrdId"] for p in posts}), 2)
            refs = {o["cl_ord_id"]: o["ref_px"] for o in store.get_history(limit=10)["orders"]}
            self.assertEqual({D(v) for v in refs.values()}, {D("60000.5")}, "every round keeps the decision-time mid")

    def test_partial_fill_then_bbo_moves_reposts_only_the_remainder(self):
        sender = _MakerSender(bbo_seq=[("60000", "60001"), ("60020", "60021")], post_fills=[["0.4"], ["1"]], equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            _ords, halted, reason = self._chase(self._broker(sender, DemoExecutionStore(Path(td))))
            self.assertFalse(halted, reason)
            posts = _maker_posts(sender)
            self.assertEqual([D(p["sz"]) for p in posts], [D("10"), D("6")], "re-post carries only the 60% remainder")
            self.assertEqual(len(_market_posts(sender)), 0)
            self.assertEqual(sender.positions_contracts["BTC-USDT-SWAP"], D("10"), "0 double fill")

    def test_unmoved_bbo_keeps_the_order_resting_without_cancel(self):
        sender = _MakerSender(bbo_seq=[("60000", "60001")], post_fills=[["0", "0", "1"]], equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            _ords, halted, reason = self._chase(self._broker(sender, DemoExecutionStore(Path(td))))
            self.assertFalse(halted, reason)
            self.assertEqual(len(_maker_posts(sender)), 1)
            self.assertEqual([r for r in sender.requests if r["target"] == "/api/v5/trade/cancel-order"], [])
            self.assertEqual(len(_market_posts(sender)), 0)
            self.assertEqual(sender.positions_contracts["BTC-USDT-SWAP"], D("10"))

    def test_all_rounds_unfilled_then_market_chases_only_the_residual(self):
        sender = _MakerSender(
            bbo_seq=[("60000", "60001"), ("60010", "60011"), ("60020", "60021"), ("60030", "60031")],
            post_fills=[["0.2"], ["0"], ["0"]],
            equity_usdt="10000",
        )
        with tempfile.TemporaryDirectory() as td:
            _ords, halted, reason = self._chase(self._broker(sender, DemoExecutionStore(Path(td))))
            self.assertFalse(halted, reason)
            posts = _maker_posts(sender)
            self.assertEqual(len(posts), 3)
            self.assertEqual([D(p["sz"]) for p in posts], [D("10"), D("8"), D("8")])
            mk = _market_posts(sender)
            self.assertEqual(len(mk), 1)
            self.assertEqual(D(mk[0]["sz"]), D("8"))
            self.assertEqual(sender.positions_contracts["BTC-USDT-SWAP"], D("10"), "exactly the target, never double")


class _AdlSender(FakeOkxDemoSender):
    def __init__(self, adl_rows: list[dict], **kw):
        super().__init__(**kw)
        self.adl_rows = adl_rows

    def send(self, method, target, headers, body):
        if target.startswith("/api/v5/account/bills") and "type=9" in target:
            self.requests.append({"method": method, "target": target, "headers": dict(headers), "payload": {}})
            return 200, json.dumps({"code": "0", "data": list(self.adl_rows)}).encode()
        return super().send(method, target, headers, body)


class AdlReconciliationTests(unittest.TestCase):
    """P1-3: an OKX ADL bill (type=9) is reconciled by billId instead of locking the whole book."""

    # 2026-12-08 R1 B5 fixture correction (input only, no assertion changed): the bill time used to be a fixed
    # 2024-12-05 stamp, i.e. BEFORE the engine's position in ``_setup`` existed. Since R1 B5 a bill older than
    # the current holding can no longer explain its gap, so the ADL now happens after the position opened
    # (module import time + 1 day, later than ``_setup``'s fill in any test run).
    ADL: ClassVar[dict[str, str]] = {
        "billId": "adl-20261205-1", "type": "9", "subType": "127", "instId": "BTC-USDT-SWAP",
        "sz": "2", "px": "61000", "ts": str(int(datetime.now(UTC).timestamp() * 1000) + 86_400_000),
        "balChg": "-1.2", "pnl": "-1.2", "fee": "0",
    }

    def _setup(self, td: str, adl_rows: list[dict]):
        sender = _AdlSender(adl_rows, equity_usdt="10000")
        broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
        store = DemoExecutionStore(Path(td))
        # engine owns a 5-contract BTC short (0.05 BTC): xsmom 0.03 + tsmom 0.02, both paused (frozen)
        store.record_order(odb.OrderResult("own_btc_s", "BTC-USDT-SWAP", "sell", "market", D("0.05"), D("0.05"), D("60000"), ZERO, "FILLED"))
        inst = _instances(
            xsmom_14d_stagger7={"state": "paused", "alloc_pct": "30", "last_qty": {"BTC-USDT-SWAP": "-0.03"}, "last_marks": {"BTC-USDT-SWAP": "60000"}},
            core_tsmom_1d={"state": "paused", "alloc_pct": "30", "last_qty": {"BTC-USDT-SWAP": "-0.02"}, "last_marks": {"BTC-USDT-SWAP": "60000"}},
        )
        save_instances(store, inst)
        sender.positions_contracts["BTC-USDT-SWAP"] = D("-3")  # OKX ADL bought back 2 contracts
        return sender, broker, store

    def _run(self, broker, store, dry: bool = False) -> dict:
        cfg = LitePortfolioConfig()
        with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
            return rebalance_instances(
                broker, store, config=cfg, market_snap=_xs_market(0, flip=False),
                instances=load_instances(store, cfg), trigger="daily", dry_run=dry,
            )

    def test_without_bill_the_gap_used_to_lock_everything(self):
        with tempfile.TemporaryDirectory() as td:
            _sender, broker, store = self._setup(td, [])
            pf = preflight_demo_account(broker, LitePortfolioConfig(), store=store)
            self.assertIn("BTC-USDT-SWAP", pf["foreign_swaps"])
            self.assertFalse(pf["ready_to_trade"])
            self.assertTrue(pf["isolatable_position_gap"])

    def test_adl_bill_reconciles_shares_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            sender, broker, store = self._setup(td, [dict(self.ADL)])
            pf_view = preflight_demo_account(broker, LitePortfolioConfig(), store=store)  # read-only status view
            self.assertEqual(pf_view["foreign_swaps"], [])
            self.assertEqual(store.get_external_adjustments(), [], "status view previews, never records")

            res = self._run(broker, store)
            self.assertTrue(res["ok"], res.get("halt_reason"))
            self.assertEqual(res["isolated_insts"], [])
            adj = store.get_external_adjustments()
            self.assertEqual([(a["bill_id"], a["side"], D(a["base_qty"]), a["status"], a["shares_applied"]) for a in adj],
                             [("adl-20261205-1", "buy", D("0.02"), "applied", 1)])
            self.assertEqual(store.get_owned_positions_qty(), {"BTC-USDT-SWAP": D("-0.03")})
            inst = load_instances(store, LitePortfolioConfig())
            xs = D(inst["xsmom_14d_stagger7"]["last_qty"]["BTC-USDT-SWAP"])
            ts = D(inst["core_tsmom_1d"]["last_qty"]["BTC-USDT-SWAP"])
            self.assertEqual((xs, ts), (D("-0.018"), D("-0.012")), "pro rata in whole 0.0001 BTC lots")
            self.assertEqual(xs + ts, D("-0.03"), "sum(shares) == owned_qty")
            self.assertEqual([p for p in _posted(sender)], [], "paused strategies: nothing re-bought")
            self.assertTrue(any("ADL" in e["title"] and e["level"] == "error" for e in store.get_history(limit=20)["events"]))

            res2 = self._run(broker, store)  # same bill again: never applied twice
            self.assertTrue(res2["ok"])
            self.assertEqual(len(store.get_external_adjustments()), 1)
            inst2 = load_instances(store, LitePortfolioConfig())
            self.assertEqual(inst2["xsmom_14d_stagger7"]["last_qty"], inst["xsmom_14d_stagger7"]["last_qty"])
            self.assertEqual(inst2["core_tsmom_1d"]["last_qty"], inst["core_tsmom_1d"]["last_qty"])
            self.assertEqual(store.get_owned_positions_qty(), {"BTC-USDT-SWAP": D("-0.03")})

    def test_bill_that_does_not_explain_the_gap_is_not_applied(self):
        wrong = dict(self.ADL, sz="1")  # 1 contract cannot explain a 2-contract gap
        with tempfile.TemporaryDirectory() as td:
            sender, broker, store = self._setup(td, [wrong])
            res = self._run(broker, store)
            self.assertEqual(res["isolated_insts"], ["BTC-USDT-SWAP"])
            self.assertEqual(store.get_external_adjustments(), [])
            self.assertFalse([p for p in _posted(sender) if p["instId"] == "BTC-USDT-SWAP"], "isolated: no BTC order at all")

    def test_unexplained_gap_isolates_one_coin_and_still_lets_other_exits_through(self):
        with tempfile.TemporaryDirectory() as td:
            sender, broker, store = self._setup(td, [])
            # a stopped-flatten strategy holds SOL: its exit must not be blocked by the BTC anomaly
            store.record_order(odb.OrderResult("own_sol", "SOL-USDT-SWAP", "buy", "market", D("2"), D("2"), D("200"), ZERO, "FILLED"))
            sender.positions_contracts["SOL-USDT-SWAP"] = D("2")
            inst = load_instances(store, LitePortfolioConfig())
            inst["donchian_ens_9"].update({"state": "stopped", "stop_mode": "flatten", "pending_run": True,
                                           "last_qty": {"SOL-USDT-SWAP": "2"}, "last_marks": {"SOL-USDT-SWAP": "200"}})
            save_instances(store, inst)
            res = self._run(broker, store)
            self.assertEqual(res["isolated_insts"], ["BTC-USDT-SWAP"])
            posts = _posted(sender)
            self.assertFalse([p for p in posts if p["instId"] == "BTC-USDT-SWAP"])
            sol = [p for p in posts if p["instId"] == "SOL-USDT-SWAP"]
            self.assertTrue(sol and all(p["side"] == "sell" and p.get("reduceOnly") for p in sol), posts)
            self.assertEqual(sender.positions_contracts["SOL-USDT-SWAP"], ZERO)
            self.assertFalse([p for p in posts if p["side"] == "buy"], "no increase anywhere while a coin is isolated")


class AccountRefreshApiTests(unittest.TestCase):
    """P0-2: the real ``/account/refresh`` (the 5-minute monitor's call) fixes the day baseline and latches."""

    def test_refresh_endpoint_builds_baseline_and_latches_hard_line(self):
        from fastapi.testclient import TestClient

        sender = FakeOkxDemoSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cred = root / "creds.json"
            cred.write_text(json.dumps({"api_key": "K1", "secret": "S1", "passphrase": "P1"}), encoding="utf-8")
            app = create_lite_app(
                project_root=Path.cwd(),
                data_dir=Path("__nonexistent__"),
                work_dir=root / "work",
                dist_dir=root / "no-dist",
                external_kill_switch_path=root / "no-ks.jsonl",
                demo_credentials_path=cred,
                demo_sender=sender,
            )
            client = TestClient(app, base_url="http://127.0.0.1:8770")
            r = client.post("/api/portfolio/account/refresh")
            self.assertEqual(r.status_code, 200, r.text)
            risk = r.json()["account"]["risk"]
            self.assertEqual(D(risk["day_baseline_usdt"]), D("10000"))
            self.assertFalse(risk["hard_latched"])

            sender.equity_usdt = "6500"  # -35%: past the 30% hard line
            risk2 = client.post("/api/portfolio/account/refresh").json()["account"]["risk"]
            self.assertEqual(D(risk2["day_baseline_usdt"]), D("10000"), "baseline fixed, not replaced by the drop")
            self.assertTrue(risk2["hard_latched"] and risk2["newly_hard_latched"] and risk2["disaster_latched"])
            risk3 = client.post("/api/portfolio/account/refresh").json()["account"]["risk"]
            self.assertTrue(risk3["hard_latched"])
            self.assertFalse(risk3["newly_hard_latched"], "the newly flag fires once")

            body = client.get("/api/portfolio/instances").json()
            flat = json.dumps(body)
            self.assertIn('"hard_latched": true', flat)
            self.assertIn('"hard_daily_loss_pct": "15.0"', flat)
            self.assertIn('"max_total_short_pct": "35.0"', flat)


class SoakGuardTimeoutTests(unittest.TestCase):
    """P1-4 prerequisite: a busy portfolio API is a structured finding, not a guard crash."""

    def test_instances_timeout_becomes_a_finding(self):
        for exc in (TimeoutError("timed out"), guard.urllib.error.URLError("busy"), ValueError("bad json"), OSError("reset")):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)

                def _fetch(url: str, _exc=exc):
                    if url.endswith("/version"):
                        return {"contract": "catos.workspace.v1"}
                    raise _exc

                res = guard.run_once(
                    state_dir=root / "state",
                    attestations_path=root / "att.jsonl",
                    dev_pause_path=root / "none.lock",
                    now_utc=datetime(2026, 12, 7, 0, 20, tzinfo=UTC),
                    allow_autostart=False,
                    fetch_json=_fetch,
                    local_notify=lambda *a, **k: {"ok": True},
                    remote_notify=lambda *a, **k: {"ok": True},
                )
                keys = [f["key"] for f in res["findings"]]
                self.assertIn("portfolio_api_unavailable", keys, type(exc).__name__)
                self.assertEqual(res["status"], "problem")


if __name__ == "__main__":
    unittest.main()
