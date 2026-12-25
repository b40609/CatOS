"""Regression tests for the 2026-12-22 shadow-follow review (high findings 1-6)."""

from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from shadow_archive_fixture import DAY, END_MS, H4, H8, drop_rows, rows, write_archive

from catos.v2_shadow_bridge import V2ShadowSignalProvider
from catos_lite import shadow_follow as sf
from catos_lite.shadow_follow import (
    ShadowFollowEngine,
    ShadowSlotConfig,
    assert_not_fail_blacklisted,
    evaluate_objective_and_kill_criteria,
)
from catos_lite.strategies import ALL_10_SWAPS
from catos_lite.strategy_approval import StrategyApprovalLedger, verify_folder_strategy

REPO = Path(__file__).resolve().parents[1]
D = Decimal
SOL = "SOL-USDT-SWAP"
DOGE = "DOGE-USDT-SWAP"
BTC = "BTC-USDT-SWAP"
CROWDING = "crowding_short_only"
PANIC = "v2_funding_panic_long"
CORE4 = "v2_4core_carver_idm"
FOLDER = "folder:example-sma-cross@4h"
MINUTE = 60_000


def slot(slot_id: str = CROWDING, **kw) -> ShadowSlotConfig:
    base = {
        "slot_id": slot_id,
        "strategy_kind": CROWDING,
        "gate_tier": "weak",
        "label": "測試槽",
        "alloc_pct": D("5"),
        "initial_equity_usdt": D("1000"),
    }
    return ShadowSlotConfig(**{**base, **kw})


def folder_slot(slot_id: str = FOLDER, *, folder: str = "example-sma-cross", params: dict | None = None, **kw):
    base = {
        "strategy_kind": "folder_adapter",
        "gate_tier": "probe",
        "timeframe": "4h",
        "max_leverage": D("1"),
        "params": {"folder": folder, "strategy_params": {"fast": 20, "slow": 50}, "quantity": "1", **(params or {})},
    }
    return slot(slot_id, **{**base, **kw})


class Feed:
    """Injected OKX public tickers at ``price`` x the archive close; ``down`` simulates an outage."""

    def __init__(self, archive: Path, now_ms: int) -> None:
        self.last = {
            s: D(rows(archive, s, "candles_4h.csv")[END_MS - H4]["close"]) for s in ALL_10_SWAPS
        }
        self.now_ms = now_ms
        self.price = D("1")
        self.half_spread = D("0.0001")
        self.down = False
        self.omit: set[str] = set()
        self.age_ms = 0

    def __call__(self, url: str) -> dict:
        if self.down or "tickers" not in url:
            raise OSError("feed down")
        data = []
        for sym, close in self.last.items():
            if sym in self.omit:
                continue
            px = close * self.price
            data.append(
                {
                    "instId": sym,
                    "last": str(px),
                    "bidPx": str(px * (1 - self.half_spread)),
                    "askPx": str(px * (1 + self.half_spread)),
                    "ts": str(self.now_ms - self.age_ms),
                }
            )
        return {"data": data}


class ShadowCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.archive = write_archive(Path(cls._tmp.name) / "archive")
        cls.default_approvals = Path(cls._tmp.name) / "approvals.jsonl"
        ledger = StrategyApprovalLedger(cls.default_approvals)
        ver = verify_folder_strategy(REPO, "example-sma-cross", sf.MarketSeriesStore(None))
        assert ver["static_ok"] and ver["restart_consistent"], str(ver)
        ledger.append_approval(verification=ver, confirm_text="核准策略", operator_note="shadow-suite")

    def setUp(self) -> None:
        # The K5 reference book takes about 5 s to build and only feeds a review flag; K5 has its own tests below.
        patcher = mock.patch.object(V2ShadowSignalProvider, "core3_daily_returns", return_value={}, create=True)
        self.core3 = patcher.start()
        self.addCleanup(patcher.stop)

    def tmp(self) -> Path:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        return Path(d.name)

    def archive_copy(self) -> Path:
        return Path(shutil.copytree(self.archive, self.tmp() / "archive"))

    def engine(self, data_dir: Path | None = None, root: Path = REPO, **kw) -> ShadowFollowEngine:
        kw.setdefault("approval_ledger", StrategyApprovalLedger(self.default_approvals))
        return ShadowFollowEngine(project_root=root, work_dir=self.tmp(), data_dir=data_dir or self.archive, **kw)

    def strategy_root(self, folder: str = "example-sma-cross") -> tuple[Path, Path]:
        root = self.tmp()
        dst = root / "strategies" / folder
        shutil.copytree(REPO / "strategies" / "example-sma-cross", dst, ignore=shutil.ignore_patterns("__pycache__"))
        if folder != "example-sma-cross":
            manifest = json.loads((dst / "strategy.json").read_text("utf-8"))
            manifest["strategy_id"] = folder
            (dst / "strategy.json").write_text(json.dumps(manifest), "utf-8")
        return root, dst

    def panic_engine(self, feed: Feed) -> ShadowFollowEngine:
        eng = self.engine(fetcher=feed)
        eng.register_slot(slot(PANIC, strategy_kind=PANIC, initial_equity_usdt=D("3000"), baseline_mdd_pct=D("12.54")))
        return eng


class Finding1MaturityTests(ShadowCase):
    def verdict(self, *, days: int, trades: int, equity: str, max_dd: str = "1", **kw) -> str:
        return evaluate_objective_and_kill_criteria(
            gate_tier="weak",
            initial_equity=D("1000"),
            current_equity=D(equity),
            max_dd_pct=D(max_dd),
            baseline_mdd_pct=D("12"),
            cumulative_turnover=D("1"),
            total_fees_usdt=D("0.7"),
            signal_switches=4,
            trade_count=trades,
            days_observed=days,
            **kw,
        )[1]

    def test_verdict_needs_both_60_days_and_30_trades(self) -> None:
        for days, trades in ((3, 30), (59, 300), (60, 1), (600, 29)):
            with self.subTest(days=days, trades=trades):
                self.assertEqual(self.verdict(days=days, trades=trades, equity="999"), "watching")
                self.assertEqual(self.verdict(days=days, trades=trades, equity="1001"), "watching")
        self.assertEqual(self.verdict(days=60, trades=30, equity="999"), "killed")
        self.assertEqual(self.verdict(days=60, trades=30, equity="1001"), "ready_for_review")

    def test_too_few_trades_at_the_extension_limit_goes_to_the_owner(self) -> None:
        for equity in ("999", "1001"):
            for days, trades in ((120, 29), (45, 40)):
                with self.subTest(equity=equity, days=days, trades=trades):
                    got = self.verdict(days=days, trades=trades, equity=equity, extension_expired=True)
                    self.assertEqual(got, "manual_review")
        # Enough data is judged as usual, also after day 120; funding that is still due only delays the verdict.
        self.assertEqual(self.verdict(days=120, trades=30, equity="999", extension_expired=True), "killed")
        self.assertEqual(self.verdict(days=120, trades=30, equity="1001", extension_expired=True), "ready_for_review")
        self.assertEqual(
            self.verdict(days=120, trades=30, equity="999", extension_expired=True, funding_settled=False), "watching"
        )

    def test_a_slot_handed_to_the_owner_is_not_killed_by_k2_but_still_by_risk(self) -> None:
        self.assertEqual(self.verdict(days=121, trades=30, equity="999", awaiting_owner=True), "manual_review")
        self.assertEqual(self.verdict(days=121, trades=5, equity="999", max_dd="18.01", awaiting_owner=True), "killed")
        self.assertEqual(self.verdict(days=121, trades=5, equity="999", integrity_blocked=True, awaiting_owner=True), "killed")

    def test_extension_limit_is_120_calendar_days_after_registration(self) -> None:
        now = END_MS + MINUTE  # 2026-12-01
        for registered, expected in (("2026-08-04", "watching"), ("2026-08-03", "manual_review")):
            with self.subTest(registered=registered):
                eng = self.engine()
                with mock.patch.object(sf, "_now_utc_iso", return_value=f"{registered}T23:59:59Z"):
                    eng.register_slot(slot())
                self.assertEqual(eng.tick_slot(CROWDING, now_ms=now)["kill_status"], expected)
        self.assertEqual(eng.public_status()["summary"]["slots_awaiting_owner_verdict"], [CROWDING])
        # The 30th trade arriving afterwards does not hand the decision back to the automatic K2 rule.
        with eng._conn() as con:
            con.execute("UPDATE shadow_state SET days_observed=60, trade_count=30, equity_usdt='990'")
        res = eng.tick_slot(CROWDING, now_ms=now + MINUTE)
        self.assertEqual((res["kill_status"], res["kill_reasons"]), ("manual_review", []))
        got = eng.get_slot(CROWDING)
        self.assertEqual((got["state"], got["objective"]["kill_checks"]["K2"]), ("running", "not_evaluated:owner_verdict"))

    def test_repeated_ticks_on_one_daily_bar_trade_once_and_never_mature(self) -> None:
        now = END_MS + H4
        feed = Feed(self.archive, now)
        eng = self.engine(fetcher=feed)
        eng.register_slot(
            slot(CORE4, strategy_kind=CORE4, gate_tier="pass_candidate", alloc_pct=D("100"),
                 initial_equity_usdt=D("10000"), baseline_mdd_pct=D("11.61"))
        )
        first = eng.tick_slot(CORE4, source="live_okx", now_ms=now)
        self.assertEqual(first["status"], "ok")
        self.assertTrue(first["positions"])
        for i in range(1, 9):
            feed.price = D("1") + D(i % 2) * D("0.02")
            feed.now_ms = now + i * MINUTE
            res = eng.tick_slot(CORE4, source="live_okx", now_ms=feed.now_ms)
            self.assertEqual(res.get("positions"), first["positions"])
            self.assertEqual(D(res["turnover"]), 0)
        got = eng.get_slot(CORE4)
        self.assertEqual((got["state"], got["kill_status"]), ("running", "watching"))
        self.assertEqual((got["days_observed"], got["trade_count"]), (0, 0))

    def test_4h_slot_counts_utc_days_not_bars(self) -> None:
        eng = self.engine()
        eng.register_slot(folder_slot())
        for i in range(13):  # bars closing 00:00 on day 0 ... 00:00 on day 2
            res = eng.tick_slot(FOLDER, now_ms=END_MS - 2 * DAY + i * H4 + MINUTE)
            self.assertTrue(res["ok"], res)
        self.assertEqual(eng.get_slot(FOLDER)["days_observed"], 2)

    def test_trade_count_is_completed_round_trips(self) -> None:
        eng = self.engine()
        eng.register_slot(slot())
        plan = iter([{SOL: "-50"}, {SOL: "-70"}, {SOL: "-40"}, {}, {SOL: "-50"}])
        with mock.patch.object(
            sf, "compute_crowding_short_only_targets",
            side_effect=lambda *a, **k: (True, "ok", {s: D(v) for s, v in next(plan).items()}),
        ):
            for k in range(5):
                eng.tick_slot(CROWDING, now_ms=END_MS - (4 - k) * DAY + MINUTE)
        got = eng.get_slot(CROWDING)
        self.assertEqual(got["trade_count"], 1)
        self.assertEqual(got["days_observed"], 4)


class Finding2StaleDataTests(ShadowCase):
    def test_every_slot_blocks_on_a_stale_archive(self) -> None:
        eng = self.engine()
        eng.bootstrap_default_roster()
        for sid in (CROWDING, PANIC, CORE4, FOLDER):
            with self.subTest(slot=sid):
                res = eng.tick_slot(sid, now_ms=END_MS + DAY + MINUTE)
                self.assertFalse(res["ok"])
                self.assertTrue(res["status"].startswith("blocked:stale_bar"), res["status"])
                got = eng.get_slot(sid)
                self.assertEqual((got["positions"], got["days_observed"], got["last_bar_ms"]), ({}, 0, None))

    def test_live_prices_do_not_excuse_a_stale_signal(self) -> None:
        now = END_MS + 20 * DAY
        eng = self.panic_engine(Feed(self.archive, now))
        res = eng.tick_slot(PANIC, source="live_okx", now_ms=now)
        self.assertTrue(res["status"].startswith("blocked:stale_bar"), res["status"])
        self.assertEqual(res["positions"], {})

    def test_same_process_sees_a_refreshed_archive(self) -> None:
        data = self.archive_copy()
        full = {(s, n): (data / s / n).read_bytes() for s in ALL_10_SWAPS for n in ("candles_4h.csv", "funding_full.csv")}
        for sym, name in full:
            drop_rows(data, sym, name, lambda ts: ts >= END_MS - DAY)
        eng = self.engine(data)
        eng.bootstrap_default_roster()
        for sid in (CROWDING, PANIC):
            eng.tick_slot(sid, now_ms=END_MS - DAY - H4)
        for (sym, name), raw in full.items():
            (data / sym / name).write_bytes(raw)
        for sid in (CROWDING, PANIC):
            with self.subTest(slot=sid):
                eng.tick_slot(sid, now_ms=END_MS + MINUTE)
                self.assertEqual(eng.get_slot(sid)["last_bar_ms"], END_MS)

    def test_bars_after_now_are_never_used(self) -> None:
        eng = self.engine()
        eng.bootstrap_default_roster()
        for sid in (CROWDING, PANIC):
            with self.subTest(slot=sid):
                eng.tick_slot(sid, now_ms=END_MS - 3 * DAY + H4)
                self.assertEqual(eng.get_slot(sid)["last_bar_ms"], END_MS - 3 * DAY)


class Finding3MissingDataTests(ShadowCase):
    def test_missing_funding_blocks_and_keeps_the_open_short(self) -> None:
        data = self.archive_copy()
        eng = self.engine(data)
        eng.register_slot(slot())
        opened = eng.tick_slot(CROWDING, now_ms=END_MS - DAY + MINUTE)
        self.assertLess(D(opened["positions"][SOL]), 0)
        for sym in ALL_10_SWAPS:
            (data / sym / "funding_full.csv").unlink()
        fresh = ShadowFollowEngine(project_root=REPO, work_dir=eng.work_dir, data_dir=data)
        res = fresh.tick_slot(CROWDING, now_ms=END_MS + MINUTE)
        self.assertFalse(res["ok"])
        self.assertTrue(res["status"].startswith("blocked:missing_funding"), res["status"])
        self.assertEqual(res["positions"], opened["positions"])

    def test_partly_missing_baseline_never_creates_a_signal(self) -> None:
        for name, drop in (
            ("11 baseline days", lambda ts: END_MS - 14 * DAY <= ts < END_MS - 3 * DAY),
            ("one settlement", lambda ts: ts == END_MS - 9 * DAY + H8),
        ):
            with self.subTest(name):
                data = self.archive_copy()
                drop_rows(data, SOL, "funding_full.csv", drop)
                eng = self.engine(data)
                eng.register_slot(slot())
                res = eng.tick_slot(CROWDING, now_ms=END_MS + MINUTE)
                self.assertTrue(res["status"].startswith(f"blocked:missing_funding:{SOL}"), res["status"])
                self.assertEqual(res["positions"], {})

    def test_v2_slots_block_on_one_missing_settlement(self) -> None:
        data = self.archive_copy()
        drop_rows(data, DOGE, "funding_full.csv", lambda ts: ts == END_MS - 30 * DAY)
        eng = self.engine(data)
        eng.bootstrap_default_roster()
        for sid in (PANIC, CORE4):
            with self.subTest(slot=sid):
                res = eng.tick_slot(sid, now_ms=END_MS + MINUTE)
                self.assertTrue(res["status"].startswith(f"blocked:missing_funding:{DOGE}"), res["status"])
                self.assertEqual(res["positions"], {})

    def test_missing_archive_never_falls_back_to_synthetic_or_another_archive(self) -> None:
        eng = self.engine(self.tmp())
        eng.bootstrap_default_roster()
        for sid in (CROWDING, PANIC, CORE4, FOLDER):
            with self.subTest(slot=sid):
                res = eng.tick_slot(sid, now_ms=END_MS + MINUTE)
                self.assertTrue(res["status"].startswith("blocked:"), res["status"])
                self.assertEqual(res["positions"], {})

    def test_missing_symbol_blocks_instead_of_shrinking_the_universe(self) -> None:
        data = self.archive_copy()
        shutil.rmtree(data / "BNB-USDT-SWAP")
        eng = self.engine(data)
        eng.bootstrap_default_roster()
        for sid in (CROWDING, PANIC, CORE4):
            with self.subTest(slot=sid):
                res = eng.tick_slot(sid, now_ms=END_MS + MINUTE)
                self.assertEqual(res["status"], "blocked:missing_candles:BNB-USDT-SWAP")


class Finding4LivePriceOutageTests(ShadowCase):
    def test_outage_changes_neither_equity_nor_position(self) -> None:
        t0 = END_MS + H4
        feed = Feed(self.archive, t0)
        eng = self.panic_engine(feed)
        eng.tick_slot(PANIC, source="live_okx", now_ms=t0)
        feed.price, feed.now_ms = D("1.5"), t0 + MINUTE
        before = eng.tick_slot(PANIC, source="live_okx", now_ms=feed.now_ms)
        self.assertGreater(D(before["positions"][DOGE]), 0)
        dd = eng.get_slot(PANIC)["max_dd_pct"]

        feed.down = True
        down = eng.tick_slot(PANIC, source="live_okx", now_ms=t0 + 2 * MINUTE)
        self.assertEqual(down["status"], "blocked:live_quote_unavailable:OSError")
        feed.down, feed.now_ms = False, t0 + 3 * MINUTE
        after = eng.tick_slot(PANIC, source="live_okx", now_ms=feed.now_ms)
        for res in (down, after):
            self.assertEqual(res["equity_usdt"], before["equity_usdt"])
            self.assertEqual(res["positions"], before["positions"])
        self.assertEqual(eng.get_slot(PANIC)["max_dd_pct"], dd)

    def test_partial_or_old_tickers_are_not_live_prices(self) -> None:
        now = END_MS + H4
        for name, change in (("partial", {"omit": {"BNB-USDT-SWAP"}}), ("old", {"age_ms": 10 * MINUTE})):
            with self.subTest(name):
                feed = Feed(self.archive, now)
                for key, value in change.items():
                    setattr(feed, key, value)
                res = self.panic_engine(feed).tick_slot(PANIC, source="live_okx", now_ms=now)
                self.assertTrue(res["status"].startswith("blocked:live_quote_unavailable"), res["status"])
                self.assertEqual(res["positions"], {})

    def test_archive_tick_after_a_live_tick_cannot_move_the_price_back(self) -> None:
        now = END_MS + H4
        feed = Feed(self.archive, now)
        feed.price = D("1.5")
        eng = self.panic_engine(feed)
        live = eng.tick_slot(PANIC, source="live_okx", now_ms=now)
        res = eng.tick_slot(PANIC, source="local_archive", now_ms=now + MINUTE)
        self.assertTrue(res["status"].startswith("blocked:price_older_than_ledger"), res["status"])
        self.assertEqual((res["equity_usdt"], res["positions"]), (live["equity_usdt"], live["positions"]))

    def test_folder_slot_does_not_swap_live_candles_for_the_archive(self) -> None:
        feed = Feed(self.archive, END_MS + MINUTE)
        feed.down = True
        eng = self.engine(fetcher=feed)
        eng.register_slot(folder_slot())
        res = eng.tick_slot(FOLDER, source="live_okx", now_ms=END_MS + MINUTE)
        self.assertEqual(res["status"], "blocked:live_candles_unavailable:OSError")
        self.assertEqual(res["positions"], {})


class Finding5GateBypassTests(ShadowCase):
    def test_caps_cannot_be_escaped_by_tier_sign_or_size(self) -> None:
        bad = {
            "probe tier for a WEAK strategy": {"gate_tier": "probe"},
            "pass_candidate tier for a WEAK strategy": {"gate_tier": "pass_candidate"},
            "negative allocation": {"alloc_pct": D("-50")},
            "zero allocation": {"alloc_pct": D("0")},
            "NaN allocation": {"alloc_pct": D("NaN")},
            "equity above 5% of NAV": {"initial_equity_usdt": D("9999999")},
            "unknown strategy": {"strategy_kind": "mystery"},
        }
        for name, change in bad.items():
            with self.subTest(name), self.assertRaises(ValueError):
                self.engine().register_slot(slot("candidate-a", **change))
        with self.assertRaises(ValueError):
            self.engine().register_slot(folder_slot(alloc_pct=D("50")))
        with self.assertRaises(ValueError):
            self.engine().register_slot(folder_slot(gate_tier="pass_candidate"))
        with self.assertRaises(ValueError):
            self.engine().register_slot(
                slot(CORE4, strategy_kind=CORE4, gate_tier="pass_candidate", alloc_pct=D("500"),
                     initial_equity_usdt=D("1000000"))
            )

    def test_probes_are_not_a_second_weak_budget(self) -> None:
        eng = self.engine()
        eng.register_slot(folder_slot("folder:probe-a@4h"))
        with self.assertRaises(ValueError):
            eng.register_slot(folder_slot("folder:probe-b@4h"))

    def test_blacklist_reads_the_folder_and_ignores_spelling(self) -> None:
        root, _ = self.strategy_root("ibs-uptrend-1d")
        with self.assertRaises(ValueError):
            self.engine(root=root).register_slot(folder_slot("folder:probe-7@4h", folder="ibs-uptrend-1d"))
        for name in ("TOP3S2", "top3 s2 breakout", "Top3-S1", "vb ma5", "VBMA5", "dip basket h1", "delist_short",
                     "DelistingShort", "short-delisted", "listing short", "LIQ_4H", "IbsUptrend", "KOL distill v2",
                     "下架公告做空", "上新幣做空", "ＩＢＳ"):
            with self.subTest(blocked=name), self.assertRaises(ValueError):
                assert_not_fail_blacklisted(name)
        for name in ("liquidity_vacuum_v9", "ribs", "calibs-1d", "top3_momentum", "short_basket", CROWDING, PANIC,
                     CORE4, FOLDER):
            with self.subTest(allowed=name):
                assert_not_fail_blacklisted(name)

    def killed(self) -> ShadowFollowEngine:
        eng = self.engine()
        eng.register_slot(slot())
        with eng._conn() as con:
            con.execute("UPDATE shadow_slots SET state='killed'")
            con.execute("UPDATE shadow_state SET kill_status='killed', max_dd_pct='52'")
        return eng

    def test_killed_strategy_cannot_return(self) -> None:
        eng = self.killed()
        with self.assertRaises(ValueError):
            eng.register_slot(slot(), overwrite=True)
        with self.assertRaises(ValueError):
            eng.register_slot(slot("crowd_v2"))
        got = eng.get_slot(CROWDING)
        self.assertEqual((got["state"], got["max_dd_pct"]), ("killed", "52"))
        eng.bootstrap_default_roster()
        self.assertEqual(eng.get_slot(CROWDING)["state"], "killed")

    def test_killed_folder_strategy_cannot_return_under_a_new_folder_name(self) -> None:
        root, dst = self.strategy_root()
        ledger = StrategyApprovalLedger(root / "approvals.jsonl")
        ver_orig = verify_folder_strategy(root, "example-sma-cross", sf.MarketSeriesStore(None))
        ledger.append_approval(verification=ver_orig, confirm_text="核准策略", operator_note="lineage-orig")
        eng = self.engine(root=root, approval_ledger=ledger)
        eng.register_slot(folder_slot())
        with eng._conn() as con:
            con.execute("UPDATE shadow_slots SET state='killed'")
        renamed = root / "strategies" / "fresh-idea"
        shutil.copytree(dst, renamed)
        manifest = json.loads((renamed / "strategy.json").read_text("utf-8"))
        manifest["strategy_id"] = "fresh-idea"
        (renamed / "strategy.json").write_text(json.dumps(manifest), "utf-8")
        ver_renamed = verify_folder_strategy(root, "fresh-idea", sf.MarketSeriesStore(None))
        ledger.append_approval(verification=ver_renamed, confirm_text="核准策略", operator_note="lineage-renamed")
        for name, cfg in (
            ("new slot id", folder_slot("folder:other@4h", params={"strategy_params": {"fast": 10, "slow": 30}})),
            ("same source, new folder", folder_slot("folder:fresh-idea@4h", folder="fresh-idea")),
        ):
            with self.subTest(name), self.assertRaisesRegex(ValueError, "同一策略已在槽位"):
                eng.register_slot(cfg)

    def test_running_track_record_cannot_be_overwritten(self) -> None:
        eng = self.engine()
        eng.register_slot(slot())
        eng.tick_slot(CROWDING, now_ms=END_MS + MINUTE)
        with self.assertRaises(ValueError):
            eng.register_slot(slot(), overwrite=True)

    def test_weak_parameters_are_frozen(self) -> None:
        with self.assertRaises(ValueError):
            self.engine().register_slot(slot("crowd_v2", params={"top_short_k": 5}))
        got = self.engine().register_slot(slot(params={"min_daily_funding_rate": "0.00030"}))
        self.assertEqual(got["config"]["top_short_k"], 2)

    def test_bootstrap_keeps_5_percent_for_small_nav_and_rejects_bad_nav(self) -> None:
        eng = self.engine()
        eng.bootstrap_default_roster(base_nav_usdt=D("4000"))
        self.assertEqual({s["slot_id"]: D(s["initial_equity_usdt"]) for s in eng.list_slots()},
                         {CORE4: D("10000"), PANIC: D("200"), CROWDING: D("200"), FOLDER: D("200")})
        for nav in ("NaN", "Infinity", "0", "-1", "1000"):
            with self.subTest(nav=nav):
                eng = self.engine()
                with self.assertRaises(ValueError):
                    eng.bootstrap_default_roster(base_nav_usdt=D(nav))
                self.assertEqual(eng.list_slots(), [])


class Finding6KillCriteriaAndFundingTests(ShadowCase):
    def test_realized_funding_is_booked_to_the_cent(self) -> None:
        eng = self.engine()
        eng.register_slot(slot())
        first = eng.tick_slot(CROWDING, now_ms=END_MS - DAY + MINUTE)
        second = eng.tick_slot(CROWDING, now_ms=END_MS + MINUTE)
        bars, rates = rows(self.archive, SOL, "candles_4h.csv"), rows(self.archive, SOL, "funding_full.csv")
        close = {ts + H4: D(r["close"]) for ts, r in bars.items()}
        qty = D(first["positions"][SOL])
        self.assertEqual(list(first["positions"]), [SOL])
        # Held from END-1d (after that day's 00:00 settlement) to END: settlements at 08:00, 16:00 and 00:00.
        paid = sum(qty * close[t] * D(rates[t]["funding_rate"]) for t in (END_MS - 2 * H8, END_MS - H8, END_MS))
        self.assertLess(paid, 0)  # crowded longs pay the short
        got = eng.get_slot(CROWDING)
        self.assertAlmostEqual(D(got["total_funding_usdt"]), paid, places=3)
        expect = D(first["equity_usdt"]) + qty * (close[END_MS] - close[END_MS - DAY]) - paid - D(second["fee_usdt"])
        self.assertAlmostEqual(D(second["equity_usdt"]), expect, places=3)

    def test_unknown_funding_stays_pending_then_blocks_the_next_rebalance(self) -> None:
        data = self.archive_copy()
        drop_rows(data, SOL, "funding_full.csv", lambda ts: ts == END_MS)
        eng = self.engine(data)
        eng.register_slot(slot())
        first = eng.tick_slot(CROWDING, now_ms=END_MS - DAY + MINUTE)
        res = eng.tick_slot(CROWDING, now_ms=END_MS + MINUTE)
        self.assertEqual(res["status"], "blocked:funding_unsettled")
        self.assertEqual(res["positions"], first["positions"])
        self.assertFalse(eng.get_slot(CROWDING)["objective"]["funding_settled"])
        shutil.copy(self.archive / SOL / "funding_full.csv", data / SOL / "funding_full.csv")
        done = eng.tick_slot(CROWDING, now_ms=END_MS + 2 * MINUTE)
        self.assertEqual(done["status"], "ok")
        self.assertLess(D(done["funding_paid_usdt"]), 0)

    def test_k3_uses_measured_spread(self) -> None:
        for spread, killed in (("0.0001", False), ("0.0040", True)):
            with self.subTest(spread=spread):
                now = END_MS + H4
                feed = Feed(self.archive, now)
                feed.half_spread = D(spread)
                eng = self.panic_engine(feed)
                eng.tick_slot(PANIC, source="live_okx", now_ms=now)
                with eng._conn() as con:
                    con.execute("UPDATE shadow_state SET trade_count=5")
                feed.now_ms = now + MINUTE
                res = eng.tick_slot(PANIC, source="live_okx", now_ms=feed.now_ms)
                self.assertEqual([r.split(":")[0] for r in res["kill_reasons"]], ["K3_COST_DRIFT"] if killed else [])
                self.assertEqual(eng.get_slot(PANIC)["objective"]["kill_checks"]["K3"], "evaluated")

    def test_k4_kills_on_every_integrity_failure_and_keeps_positions(self) -> None:
        def append(name: str, raw: bytes):
            return lambda d: (d / name).write_bytes((d / name).read_bytes() + raw)

        def edit(change):
            def tamper(d: Path) -> None:
                manifest = json.loads((d / "strategy.json").read_text("utf-8"))
                change(manifest)
                (d / "strategy.json").write_text(json.dumps(manifest), "utf-8")

            return tamper

        for name, tamper in (
            ("source changed", append("strategy.py", b"\n")),
            ("forbidden import", append("strategy.py", b"\nimport os\n")),
            ("manifest changed", append("strategy.json", b"\n")),
            ("manifest unreadable", append("strategy.json", b"{")),
            ("manifest not an object", lambda d: (d / "strategy.json").write_text("[]", "utf-8")),
            ("lookback too long", edit(lambda m: m.update(lookback=9999))),
            ("lookback zero", edit(lambda m: m.update(lookback=0))),
            ("default not a number", edit(lambda m: m["parameters"][0].update(default="x"))),
            ("source not text", append("strategy.py", b"\xff")),
            ("source deleted", lambda d: (d / "strategy.py").unlink()),
            ("folder deleted", shutil.rmtree),
        ):
            with self.subTest(name):
                root, dst = self.strategy_root()
                eng = self.engine(root=root)
                eng.register_slot(folder_slot())
                before = eng.tick_slot(FOLDER, now_ms=END_MS + MINUTE)["positions"]
                self.assertTrue(before)
                tamper(dst)
                res = eng.tick_slot(FOLDER, now_ms=END_MS + 2 * MINUTE)
                self.assertTrue(res["status"].startswith("blocked:"), res["status"])
                self.assertTrue(res["kill_reasons"][0].startswith("K4_RISK_OR_INTEGRITY:"), res["kill_reasons"])
                got = eng.get_slot(FOLDER)
                self.assertEqual((got["state"], got["positions"]), ("killed", before))

    def test_k4_kills_when_the_lookback_no_longer_fits_the_contract(self) -> None:
        eng = self.engine()
        eng.register_slot(folder_slot())
        with mock.patch("catos_lite.folder_adapter.MAX_LOOKBACK_BARS", 10):  # files unchanged, so the hashes match
            res = eng.tick_slot(FOLDER, now_ms=END_MS + MINUTE)
        self.assertEqual(res["kill_reasons"], ["K4_RISK_OR_INTEGRITY:lookback_out_of_range"])

    def approved_engine(self) -> tuple[ShadowFollowEngine, StrategyApprovalLedger, dict]:
        root, _ = self.strategy_root()
        ledger = StrategyApprovalLedger(root / "approvals.jsonl")
        ver = verify_folder_strategy(root, "example-sma-cross", sf.MarketSeriesStore(None))
        rec = ledger.append_approval(verification=ver, confirm_text="核准策略", operator_note="test")
        eng = self.engine(root=root, approval_ledger=ledger)
        eng.register_slot(folder_slot(params={"require_approval": True}))
        self.assertTrue(eng.tick_slot(FOLDER, now_ms=END_MS + MINUTE)["ok"])
        return eng, ledger, rec

    def test_k4_kills_when_the_approval_file_is_corrupt(self) -> None:
        for name, damage in (
            ("torn last line", lambda raw: raw + raw[:40]),
            ("cut short", lambda raw: raw[:-20]),
            ("not text", lambda raw: raw + b"\xff\xfe\n"),
            ("not an object", lambda raw: raw + b"[]\n"),
            ("empty object", lambda raw: raw + b"{}\n"),
            ("lone surrogate", lambda raw: raw + b'{"folder": "\\ud800"}\n'),
            ("nested too deep", lambda raw: raw + b"[" * 200_000 + b"\n"),
            ("edited", lambda raw: raw.replace(b'"approve"', b'"Approve"')),
        ):
            with self.subTest(name):
                eng, ledger, rec = self.approved_engine()
                before = eng.get_slot(FOLDER)["positions"]
                self.assertTrue(before)
                broken = damage(ledger.path.read_bytes())
                ledger.path.write_bytes(broken)
                res = eng.tick_slot(FOLDER, now_ms=END_MS + 2 * MINUTE)
                self.assertEqual(res["kill_reasons"], ["K4_RISK_OR_INTEGRITY:approval_chain_corrupt"])
                got = eng.get_slot(FOLDER)
                self.assertEqual((got["state"], got["positions"]), ("killed", before))
                self.assertEqual(ledger.active_approvals(), ({}, False))  # nothing in a broken file counts as approved
                with self.assertRaisesRegex(RuntimeError, "雜湊鏈異常"):
                    ledger.append_revoke(approval_id=rec["approval_id"], confirm_text="撤銷核准")
                self.assertEqual(ledger.path.read_bytes(), broken)

    def test_k4_kills_when_the_approval_is_revoked(self) -> None:
        eng, ledger, rec = self.approved_engine()
        ledger.append_revoke(approval_id=rec["approval_id"], confirm_text="撤銷核准", reason="test")
        res = eng.tick_slot(FOLDER, now_ms=END_MS + 2 * MINUTE)
        self.assertEqual(res["kill_reasons"], ["K4_RISK_OR_INTEGRITY:approval_missing_or_revoked"])

    def test_a_tick_that_overlaps_another_process_writes_nothing(self) -> None:
        eng, ledger, rec = self.approved_engine()
        other = ShadowFollowEngine(
            project_root=eng.project_root, work_dir=eng.work_dir, data_dir=self.archive, approval_ledger=ledger
        )
        real = eng._slot_market

        def overtaken(*args, **kw):
            market = real(*args, **kw)  # this engine still saw the approval
            ledger.append_revoke(approval_id=rec["approval_id"], confirm_text="撤銷核准", reason="test")
            self.assertEqual(other.tick_slot(FOLDER, now_ms=END_MS + 2 * MINUTE)["kill_status"], "killed")
            return market

        with mock.patch.object(eng, "_slot_market", overtaken):
            res = eng.tick_slot(FOLDER, now_ms=END_MS + 2 * MINUTE)
        self.assertEqual(res["status"], "skipped_concurrent_tick")
        got = eng.get_slot(FOLDER)
        self.assertEqual((got["state"], got["kill_status"], len(got["recent_runs"])), ("killed", "killed", 2))

    def test_k4_kills_when_an_alt_short_gets_past_the_cap(self) -> None:
        eng = self.engine()
        eng.register_slot(slot())
        with (
            mock.patch.object(sf, "compute_crowding_short_only_targets", return_value=(True, "ok", {SOL: D("-95")})),
            mock.patch.object(sf, "apply_folder_risk_boundary", side_effect=lambda t, **k: (t, [])),
        ):
            res = eng.tick_slot(CROWDING, now_ms=END_MS + MINUTE)
        self.assertEqual(res["kill_status"], "killed")
        self.assertTrue(res["kill_reasons"][0].startswith("K4_RISK_OR_INTEGRITY:alt_short_cap:SOL"), res["kill_reasons"])

    def test_price_drift_above_the_cap_is_not_a_k4_breach(self) -> None:
        now = END_MS + H4
        feed = Feed(self.archive, now)
        eng = self.engine(fetcher=feed)
        eng.register_slot(slot())
        opened = eng.tick_slot(CROWDING, source="live_okx", now_ms=now)
        self.assertAlmostEqual(D(opened["positions"][SOL]) * feed.last[SOL], D("-80"), places=2)
        feed.price, feed.now_ms = D("1.10"), now + MINUTE
        res = eng.tick_slot(CROWDING, source="live_okx", now_ms=feed.now_ms)
        self.assertEqual((res["status"], res["kill_reasons"]), ("mark_only", []))

    def test_k5_is_a_review_flag_measured_on_core_drawdown_days(self) -> None:
        eng = self.engine()
        eng.register_slot(slot())
        days = [END_MS - k * DAY for k in range(40, -1, -1)]
        core = {d: D("-0.01") * (1 + i % 3) for i, d in enumerate(days)}
        self.core3.return_value = core
        equity = D("1000")
        with eng._conn() as con:
            for d in days[:-1]:
                equity *= 1 + core[d] / 10
                con.execute(
                    "INSERT INTO shadow_runs (slot_id, ts_utc, bar_close_ms, trigger, status, equity_after, turnover,"
                    " fee_usdt, notes_json, targets_json) VALUES (?, '', ?, 'test', 'ok', ?, '0', '0', '[]', '{}')",
                    (CROWDING, d, str(equity)),
                )
            con.execute("UPDATE shadow_state SET equity_usdt=?", (str(equity),))
        res = eng.tick_slot(CROWDING, now_ms=END_MS + MINUTE)
        self.assertEqual([f.split(":")[0] for f in res["review_flags"]], ["K5_CORR_BREAKDOWN"])
        self.assertEqual((res["kill_status"], res["kill_reasons"]), ("watching", []))

    def test_k5_flag_is_kept_until_the_review(self) -> None:
        eng = self.engine()
        eng.register_slot(slot())
        with mock.patch.object(ShadowFollowEngine, "_stress_correlation", return_value=(D("0.75"), 25)):
            first = eng.tick_slot(CROWDING, now_ms=END_MS - DAY + MINUTE)
        self.assertEqual(first["review_flags"], ["K5_CORR_BREAKDOWN:corr=0.750>0.60,days=25"])
        for later in ((D("0.40"), 26), (None, 0)):
            with self.subTest(later=later), mock.patch.object(
                ShadowFollowEngine, "_stress_correlation", return_value=later
            ):
                with eng._conn() as con:
                    con.execute("UPDATE shadow_state SET last_bar_ms=?", (END_MS - DAY,))
                res = eng.tick_slot(CROWDING, now_ms=END_MS + MINUTE)
                self.assertEqual(res["review_flags"], first["review_flags"])
                self.assertEqual((res["kill_status"], res["kill_reasons"]), ("watching", []))

    def test_k5_reference_book_comes_from_the_three_live_cores(self) -> None:
        mock.patch.stopall()
        core = V2ShadowSignalProvider(self.archive).core3_daily_returns(END_MS - DAY + H4)
        days = sorted(core)
        self.assertEqual(days[-1], END_MS - DAY)  # nothing after "now"
        self.assertEqual(days, list(range(days[0], END_MS, DAY)))
        self.assertGreater(len(days), 200)
        self.assertTrue(any(core.values()))

    def test_unevaluated_criteria_say_so(self) -> None:
        eng = self.engine()
        eng.register_slot(slot())
        eng.tick_slot(CROWDING, now_ms=END_MS + MINUTE)
        checks = eng.get_slot(CROWDING)["objective"]["kill_checks"]
        self.assertEqual((checks["K1"], checks["K4"]), ("evaluated", "evaluated"))
        for key in ("K2", "K3", "K5"):
            self.assertTrue(checks[key].startswith("not_evaluated:"), checks)

    def test_pre_fix_ledger_is_refused_and_left_untouched(self) -> None:
        eng = self.engine()
        eng.register_slot(slot())
        with eng._conn() as con:
            con.execute("UPDATE shadow_slots SET config_json='{\"top_short_k\": 2}'")
        before = eng.get_slot(CROWDING)
        res = eng.tick_slot(CROWDING, now_ms=END_MS + MINUTE)
        self.assertEqual(res["status"], "blocked:legacy_ledger_requires_reset")
        self.assertEqual(eng.get_slot(CROWDING), before)
        self.assertEqual(eng.public_status()["summary"]["legacy_slots_requiring_reset"], [CROWDING])

    def test_review_dates_count_from_registration(self) -> None:
        with mock.patch.object(sf, "_now_utc_iso", return_value="2027-01-05T01:02:03Z"):
            got = self.engine().register_slot(slot())
        self.assertEqual((got["review_date_mid"], got["review_date_final"]), ("2027-02-04", "2027-03-06"))
        self.assertEqual(got["review_date_extended"], "2027-05-05")

    def test_policy_document_and_program_state_the_same_rules(self) -> None:
        doc = (REPO / "docs" / "research" / "weak-follow-gate-policy.md").read_text("utf-8")
        policy = sf.WEAK_GATE_POLICY
        window = policy["follow_window"]
        self.assertIn(f"**制度版本**：`{policy['policy_version']}`", doc)
        self.assertEqual((window["min_days"], window["min_trades"], window["max_days"]), (60, 30, 120))
        k2 = next(line for line in doc.splitlines() if line.startswith("| **K2**"))
        self.assertIn("`>= 60` 天 **且** `>= 30` 筆", k2)
        self.assertNotIn("待 KAI 定案", doc + json.dumps(policy, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
