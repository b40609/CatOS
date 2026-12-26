"""實盤前錢路徑性質測試（prelive，基底 0984ec96）。

每支測試鎖一條「違反就會賠錢或帳對不上」的不變量。期望值一律來自獨立基準：守恆律、
變形關係、參考模型或規格字面值，不抄被測程式的算式。亂數固定種子，比較的是數值不是字串。
假物件只放在交易所邊界（HttpSender 的假交易所）；零網路、只寫暫存目錄。

風險編號對應狀態 repo 的 CatOS/reports/2026-12-08-錢路徑不變量測試-fable.md：
  R3 下單量化與單位換算、R2 ADL 帳單入帳、R5 總開關只減倉全平、R6 日損基準與鎖存、
  R8 單幣與總空頭上限、R4 現貨手續費以幣計（CatOS-R4-carry-spot-fee）。
每支測試都做過突變驗證（弄壞正式程式一處，測試必須轉紅），紀錄在同一份報告。
"""

from __future__ import annotations

import json
import random
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Context, Decimal, localcontext
from pathlib import Path

from catos import kill_switch as shared_ks
from catos_lite import ReconcileConfig, RiskState, TargetAllocation, reconcile_targets
from catos_lite import demo_instances as di
from catos_lite import okx_demo_broker as odb
from catos_lite import risk
from catos_lite.broker import OrderResult
from catos_lite.config import (
    DIRECTIONAL_STRATEGY_IDS,
    STRATEGY_IDS,
    LitePortfolioConfig,
)
from catos_lite.ledger import MarketSeriesStore
from catos_lite.okx_demo_reconcile import _resolve_not_found_order
from tests.test_catos_lite_cut2 import FakeOkxDemoSender

D = Decimal
ZERO = D(0)
CENT = D("0.01")
SEED = 20261208
SPEC_TAG = "41cb53c54d6dABDE"  # AGENTS.md INVARIANTS 第 1 條的字面值，不從程式常數取
COINS = ("BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "LINK", "AVAX", "TRX", "BNB")
SWAPS = tuple(f"{c}-USDT-SWAP" for c in COINS)
WIDE = Context(prec=60)  # 測試端算術用比正式程式（prec 50）更寬的精度，避免測試自己捨入


def _broker(sender: FakeOkxDemoSender, store: odb.DemoExecutionStore | None = None) -> odb.OkxDemoBroker:
    broker = odb.OkxDemoBroker(
        odb.DemoCredentials("K", "S", "P"), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None
    )
    if store is not None:
        broker.bind_store(store)
    return broker


def _tmp(case: unittest.TestCase) -> Path:
    """暫存目錄與寬精度算術，測試結束自動收掉（後登記的先收，所以資料庫連線會比目錄早關）。"""
    case.enterContext(localcontext(WIDE))
    return Path(case.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))


def _open_store(case: unittest.TestCase, work_dir: Path) -> odb.DemoExecutionStore:
    """開一個只寫暫存目錄的帳本，並多留一條閒置連線到測試結束。

    正式環境本來就是網頁與排程兩個行程同時開著同一個資料庫；少了這條連線，Windows 上每次關掉
    最後一條連線都要做一次 WAL 收尾（每次約 7 毫秒），這個檔的耗時會變成三倍。
    """
    store = odb.DemoExecutionStore(work_dir)
    keeper = sqlite3.connect(str(store.db_path))
    keeper.execute("SELECT count(*) FROM demo_kv").fetchone()
    case.addCleanup(keeper.close)
    return store


def _posted(sender: FakeOkxDemoSender) -> list[dict]:
    return [r["payload"] for r in sender.requests if r["target"] == "/api/v5/trade/order" and r["method"] == "POST"]


def _step(spec: odb.InstrumentSpec) -> Decimal:
    """一個最小下單單位換成幣的數量。"""
    return spec.lot_sz * spec.ct_val if spec.inst_type == "SWAP" else spec.lot_sz


def _held(sender: FakeOkxDemoSender, specs: dict[str, odb.InstrumentSpec], iid: str) -> Decimal:
    """假交易所端的實倉（幣的數量）：永續是張數乘合約面值，現貨是餘額。"""
    if iid.endswith("-SWAP"):
        return sender.positions_contracts.get(iid, ZERO) * specs[iid].ct_val
    return sender.spot_balances.get(iid.split("-")[0], ZERO)


def _set_held(sender: FakeOkxDemoSender, specs: dict[str, odb.InstrumentSpec], iid: str, base: Decimal) -> None:
    if iid.endswith("-SWAP"):
        sender.positions_contracts[iid] = base / specs[iid].ct_val
    else:
        sender.spot_balances[iid.split("-")[0]] = base


def _seed_owned(store: odb.DemoExecutionStore, iid: str, qty: Decimal, tag: str) -> None:
    """在歸屬帳記一筆本引擎自己的成交（正數買、負數賣）。"""
    side = "buy" if qty > ZERO else "sell"
    store.record_order(OrderResult(tag, iid, side, "market", abs(qty), abs(qty), D(100), ZERO, "FILLED"))


def _short_total(book: dict[str, dict[str, Decimal]]) -> Decimal:
    """方向策略合併後，淨部位為空的幣的空頭名目加總（收租不算）。"""
    nets: dict[str, Decimal] = {}
    for sid in DIRECTIONAL_STRATEGY_IDS:
        for sym, v in (book.get(sid) or {}).items():
            nets[sym] = nets.get(sym, ZERO) + v
    return sum((-n for n in nets.values() if n < ZERO), ZERO)


class QuantizationInvariantTests(unittest.TestCase):
    """R3：下單量只能往下取整到整數單位，永遠不超過要求；幣與張數的換算來回一致。"""

    def test_r3_quantized_size_is_whole_lots_never_above_the_request(self):
        rnd = random.Random(SEED + 31)
        ct_vals = ["0.0001", "0.001", "0.01", "0.1", "1", "10", "100", "1000"]
        lot_szs = ["0.00001", "0.0001", "0.001", "0.01", "0.1", "1", "10"]
        hit = {"feasible": 0, "at_min": 0, "below_min": 0}
        with localcontext(WIDE):
            for case in range(1500):
                swap = rnd.random() < 0.6
                lot = D(rnd.choice(lot_szs))
                min_lots = rnd.choice([1, 1, 1, 2, 5, 10])
                spec = odb.InstrumentSpec(
                    "XRP-USDT-SWAP" if swap else "BTC-USDT",
                    "SWAP" if swap else "SPOT",
                    D(rnd.choice(ct_vals)) if swap else D(1),
                    lot,
                    lot * min_lots,
                    D("0.0001"),
                )
                # 參考模型用整數：要求量 = (n 個整數單位 + 不滿一單位的零頭)，答案只能是 n 個單位
                n = rnd.choice([0, min_lots - 1, min_lots, min_lots + 1, rnd.randint(0, 5000)])
                dust = rnd.choice([ZERO, D(rnd.randint(1, 99)) / D(100)])
                px = D(rnd.randint(1, 9_999_999)) / D(rnd.choice([1, 100, 10_000]))
                request = (D(n) + dust) * _step(spec)
                q = odb.quantize_single_order(spec, request, px)
                with self.subTest(case=case, spec=spec, n=n, dust=dust):
                    self.assertEqual(q.feasible, n >= min_lots, "低於最小下單量必須判不可行，達到就必須可行")
                    if not q.feasible:
                        hit["below_min"] += 1
                        self.assertEqual((q.okx_sz, q.base_qty, q.exact_notional_usdt), (ZERO, ZERO, ZERO))
                        continue
                    hit["feasible"] += 1
                    hit["at_min"] += n == min_lots
                    self.assertEqual(q.okx_sz, D(n) * lot, "送單量必須剛好是 n 個最小單位")
                    self.assertEqual(q.base_qty, D(n) * _step(spec), "幣的數量 = 張數 x 合約面值")
                    self.assertLessEqual(q.base_qty, request, "永遠不能下得比要求多")
                    self.assertLess(request - q.base_qty, _step(spec), "少下的量不到一個最小單位")
                    self.assertEqual(q.exact_notional_usdt, q.base_qty * px)
                    wire = odb._fmt_dec(q.okx_sz)
                    self.assertNotIn("E", wire.upper(), "送給交易所的數量不能是科學記號")
                    self.assertEqual(D(wire), q.okx_sz)
                    # 變形關係：名目換回數量再量化一次（對帳器的算法，用正式程式的精度）不能掉單位
                    with localcontext(odb.ACCOUNTING_CTX):
                        back = q.exact_notional_usdt / px
                    self.assertEqual(odb.quantize_single_order(spec, back, px).okx_sz, q.okx_sz)
        self.assertGreater(hit["feasible"], 500)
        self.assertGreater(hit["at_min"], 50)
        self.assertGreater(hit["below_min"], 100)

    def test_r3_carry_pair_is_hedged_within_one_contract_step_and_inside_budget(self):
        rnd = random.Random(SEED + 32)
        hit = {"ok": 0, "spot_coarser": 0, "two_budgets": 0}
        with localcontext(WIDE):
            for case in range(1200):
                sp_lot = D(rnd.choice(["0.00001", "0.0001", "0.01", "1", "10"]))
                ct = D(rnd.choice(["0.001", "0.01", "1", "10", "1000"]))
                sw_lot = D(rnd.choice(["0.01", "0.1", "1"]))
                spot = odb.InstrumentSpec("DOGE-USDT", "SPOT", D(1), sp_lot, sp_lot * rnd.choice([1, 1, 5]), CENT)
                swap = odb.InstrumentSpec("DOGE-USDT-SWAP", "SWAP", ct, sw_lot, sw_lot * rnd.choice([1, 1, 3]), CENT)
                spot_px = D(rnd.randint(1, 999_999)) / D(rnd.choice([1, 100, 10_000]))
                swap_px = spot_px * D(10_000 + rnd.randint(-300, 300)) / D(10_000)
                target = swap_px * _step(swap) * D(rnd.randint(0, 400)) * D(rnd.randint(90, 110)) / D(100)
                two = rnd.random() < 0.5
                swap_budget = target * D(10_000 + rnd.randint(-200, 200)) / D(10_000) if two else None
                q_sp, q_sw, ok, _why = odb.align_carry_pair_orders(
                    spot, swap, target_notional_usdt=target, spot_px=spot_px, swap_px=swap_px,
                    target_swap_notional_usdt=swap_budget,
                )
                if not ok:
                    continue
                hit["ok"] += 1
                hit["two_budgets"] += two
                hit["spot_coarser"] += sp_lot > _step(swap)
                with self.subTest(case=case, spot=spot, swap=swap, spot_px=spot_px, swap_px=swap_px, target=target):
                    self.assertTrue(q_sp.feasible and q_sw.feasible)
                    gap = q_sp.base_qty - q_sw.base_qty
                    self.assertGreaterEqual(gap, ZERO, "空腿不能比現貨多：多出來的就是裸空")
                    self.assertLess(gap, _step(swap), "沒對沖到的現貨不到一個合約單位")
                    self.assertEqual(q_sw.okx_sz % sw_lot, ZERO)
                    self.assertEqual(q_sp.okx_sz % sp_lot, ZERO)
                    self.assertEqual(q_sw.base_qty, q_sw.okx_sz * ct)
                    spot_n, swap_n = q_sp.base_qty * spot_px, q_sw.base_qty * swap_px
                    self.assertLessEqual(swap_n, swap_budget if two else target, "空腿名目不能超過預算")
                    if two:
                        self.assertLessEqual(spot_n, target, "兩腿各有預算時，現貨也不能超過自己的預算")
                    self.assertLessEqual(abs(spot_n - swap_n) * 100, D(5) * max(spot_n, swap_n), "兩腿名目差在 5% 內")
        self.assertGreater(hit["ok"], 300)
        self.assertGreater(hit["two_budgets"], 100)
        self.assertGreater(hit["spot_coarser"], 30)

    def test_r3_base_quantity_survives_the_contract_unit_round_trip_at_the_exchange(self):
        """守恆：要求的幣量（整數單位）== 交易所收到的張數 x 面值 == 歸屬帳記的幣量，13 個商品都要成立。"""
        rnd = random.Random(SEED + 33)
        sender = FakeOkxDemoSender(equity_usdt="1000000")
        store = _open_store(self, _tmp(self))
        broker = _broker(sender, store)
        specs = broker.load_instruments()
        self.assertEqual(len(specs), 13)
        want: dict[str, Decimal] = {}
        for i, iid in enumerate(sorted(specs)):
            spec = specs[iid]
            buy_lots = rnd.randint(50, 400)
            sell_lots = rnd.randint(1, 800) if spec.inst_type == "SWAP" else rnd.randint(1, buy_lots - 1)
            dust = D(rnd.randint(1, 99)) / D(100)
            for side, lots in (("buy", buy_lots), ("sell", sell_lots)):
                res = broker.place_market(
                    inst_id=iid, side=side, qty=(D(lots) + dust) * _step(spec), cl_ord_id=f"rt{i}{side}"
                )
                self.assertEqual(res.state, "FILLED", (iid, res.reason))
            want[iid] = D(buy_lots - sell_lots) * _step(spec)
        owned = store.get_owned_positions_qty()
        for iid, qty in want.items():
            with self.subTest(inst=iid):
                self.assertEqual(_held(sender, specs, iid), qty, "交易所端實倉")
                self.assertEqual(owned.get(iid, ZERO), qty, "歸屬帳")
        posts = _posted(sender)
        self.assertEqual(len(posts), 26)
        for p in posts:
            self.assertEqual(p["tag"], SPEC_TAG)
            self.assertNotIn("E", p["sz"].upper())


class _AdlFeedSender(FakeOkxDemoSender):
    """假交易所再加一條 ADL（type=9）帳單流；其餘沿用既有假交易所。"""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.adl_rows: list[dict] = []

    def send(self, method, target, headers, body):
        if target.startswith("/api/v5/account/bills") and "type=9" in target:
            assert headers.get("x-simulated-trading") == "1"
            return 200, json.dumps({"code": "0", "data": list(self.adl_rows)}).encode()
        return super().send(method, target, headers, body)


class AdlLedgerInvariantTests(unittest.TestCase):
    """R2：ADL 帳單只在剛好解釋倉差時入帳；入帳後三方相等；同一張帳單重複出現不會再扣一次。

    只鎖沒有爭議的不變量，不鎖份額怎麼分給各策略（歸因方式另案）。
    """

    # OKX 帳單 subType：125 ADL 平多、128 ADL 賣出（只會縮小多倉）；126 ADL 平空、127 ADL 買入（只會縮小空倉）
    SHRINKS_LONG = ("125", "128")
    SHRINKS_SHORT = ("126", "127")

    def _reconcile(self, broker, store, specs, instances) -> dict:
        """正式流程的同一串公開函式：讀帳單入歸屬帳，再把未分攤的帳單從份額扣掉並同筆標記。"""
        out = odb.sync_position_adjustments(broker, store, snap=broker.get_snapshot(), specs=specs, record=True)
        rows = store.get_external_adjustments(pending_shares_only=True)
        lots = {str(r["inst_id"]): _step(specs[str(r["inst_id"])]) for r in rows}
        done = di.apply_position_adjustments(instances, rows, lots)
        store.kv_set_marking_adjustments(di.INSTANCE_KV, instances, done)
        return out

    @staticmethod
    def _shares(instances: dict, iid: str) -> dict[str, Decimal]:
        return {sid: D(str((rec.get("last_qty") or {}).get(iid, "0"))) for sid, rec in instances.items()}

    def _assert_three_way(self, store, sender, specs, instances, iid: str) -> None:
        owned = store.get_owned_positions_qty().get(iid, ZERO)
        self.assertEqual(owned, _held(sender, specs, iid), "歸屬帳（含已入帳帳單）必須等於交易所實倉")
        self.assertEqual(sum(self._shares(instances, iid).values(), ZERO), owned, "份額總和必須等於歸屬帳")

    def test_r2_adl_bills_move_the_ledger_only_when_they_explain_the_gap_and_never_twice(self):
        rnd = random.Random(SEED + 2)
        cfg = LitePortfolioConfig()
        td = _tmp(self)
        ts0 = int(datetime.now(UTC).timestamp() * 1000) + 86_400_000  # 帳單時間一定晚於開倉
        # 每回合 6 個商品：4 個帳單剛好解釋倉差（其中 2 個之後再被 ADL 一次），2 個解釋不了
        wrong_kinds = (("amount", "direction"), ("unknown", "amount"))
        for rnd_round in range(2):
            sender = _AdlFeedSender(equity_usdt="100000")
            store = _open_store(self, td / f"r{rnd_round}")
            broker = _broker(sender, store)
            specs = broker.load_instruments()
            instances = {sid: di._blank_instance(cfg, sid) for sid in STRATEGY_IDS}
            settled: dict[str, Decimal] = {}  # 每個商品最後應有的歸屬帳（測試自己記的）
            isolated: set[str] = set()
            recorded = 0  # 應該落帳的帳單張數（測試自己數的）
            seq = iter(range(1, 10_000))

            def bills(iid, lots, sub_types, lot_sz, *, prefix=f"adl{rnd_round}x", rnd=rnd, seq=seq):
                parts, left = [], lots
                while left > 0:
                    take = left if len(parts) == 2 else rnd.randint(1, left)
                    parts.append(take)
                    left -= take
                rows = []
                for n in parts:
                    k = next(seq)
                    rows.append(
                        {
                            "billId": f"{prefix}{k}", "type": "9", "subType": rnd.choice(sub_types),
                            "instId": iid, "sz": str(D(n) * lot_sz), "px": "100", "ts": str(ts0 + k),
                            "balChg": "-1", "pnl": "-1", "fee": "0",
                        }
                    )
                return rows

            kinds = ["once", "once", "twice", "twice", *wrong_kinds[rnd_round]]
            rnd.shuffle(kinds)
            for iid, kind in zip(rnd.sample(SWAPS, len(kinds)), kinds):
                spec, step = specs[iid], _step(specs[iid])
                sign = rnd.choice([1, -1])
                sids = rnd.sample(STRATEGY_IDS, rnd.randint(1, 3))
                lots = {sid: sign * rnd.randint(2, 40) for sid in sids}
                if len(sids) > 1 and rnd.random() < 0.5:  # 一個反向持有者，淨部位方向不變
                    rest = sum(abs(v) for s, v in lots.items() if s != sids[-1])
                    lots[sids[-1]] = -sign * rnd.randint(1, rest - 2)
                owned_lots = sum(lots.values())
                for sid, n in lots.items():
                    instances[sid]["state"] = rnd.choice(["running", "paused"])
                    instances[sid]["last_qty"] = {**instances[sid]["last_qty"], iid: str(D(n) * step)}
                _seed_owned(store, iid, D(owned_lots) * step, tag=f"seed{rnd_round}{iid}")
                shrink = self.SHRINKS_LONG if owned_lots > 0 else self.SHRINKS_SHORT
                grow = self.SHRINKS_SHORT if owned_lots > 0 else self.SHRINKS_LONG
                unit = D(1 if owned_lots > 0 else -1) * step
                cut = rnd.randint(1, abs(owned_lots) - (kind == "twice"))
                before = self._shares(instances, iid)
                _set_held(sender, specs, iid, D(owned_lots) * step - D(cut) * unit)

                with self.subTest(round=rnd_round, inst=iid, kind=kind, lots=lots, cut=cut):
                    if kind in ("amount", "direction", "unknown"):  # 數量不對、方向不對、認不得的類型
                        if kind == "amount":
                            wrong = cut + rnd.choice([d for d in (-2, -1, 1, 2) if cut + d >= 1])
                            sender.adl_rows += bills(iid, wrong, shrink, spec.lot_sz)
                        else:
                            sender.adl_rows += bills(iid, cut, grow if kind == "direction" else ("999",), spec.lot_sz)
                        out = self._reconcile(broker, store, specs, instances)
                        isolated.add(iid)
                        settled[iid] = D(owned_lots) * step
                        self.assertIn(iid, [u["inst_id"] for u in out["unexplained"]])
                        self.assertEqual(store.get_owned_positions_qty().get(iid, ZERO), settled[iid], "歸屬帳不能動")
                        self.assertEqual(self._shares(instances, iid), before, "份額不能動")
                        audit = odb.audit_demo_ownership(
                            snap=broker.get_snapshot(), pending_orders=[], algo_orders=[], specs=specs, store=store
                        )
                        self.assertIn(iid, audit["foreign_swaps"], "解釋不了的倉差必須繼續隔離")
                        continue

                    new_bills = bills(iid, cut, shrink, spec.lot_sz)
                    sender.adl_rows += new_bills
                    preview = odb.sync_position_adjustments(
                        broker, store, snap=broker.get_snapshot(), specs=specs, record=False
                    )
                    self.assertEqual(len(store.get_external_adjustments()), recorded, "預覽不能落帳")
                    self.assertEqual(
                        D(owned_lots) * step + preview["owned_extra"].get(iid, ZERO), _held(sender, specs, iid),
                        "預覽的結果要和真的入帳後一樣",
                    )
                    self._reconcile(broker, store, specs, instances)
                    recorded += len(new_bills)
                    self._assert_three_way(store, sender, specs, instances, iid)
                    after = self._shares(instances, iid)
                    for sid, old in before.items():
                        self.assertGreaterEqual(after[sid] * old, ZERO, "份額不能被扣到反向")
                        self.assertLessEqual(abs(after[sid]), abs(old), "ADL 只會縮小份額")
                        if old * unit <= ZERO:
                            self.assertEqual(after[sid], old, "反向持有者不受這張帳單影響")
                    self.assertEqual(sum(before.values(), ZERO) - sum(after.values(), ZERO), D(cut) * unit)

                    if kind == "twice":  # 舊帳單還在帳單流裡時又被 ADL 一次
                        more = bills(iid, rnd.randint(1, abs(owned_lots) - cut), shrink, spec.lot_sz)
                        sender.adl_rows += more
                        rnd.shuffle(sender.adl_rows)
                        gone = sum((D(b["sz"]) for b in more), ZERO) * spec.ct_val
                        _set_held(sender, specs, iid, _held(sender, specs, iid) - gone * (1 if owned_lots > 0 else -1))
                        self._reconcile(broker, store, specs, instances)
                        recorded += len(more)
                        self._assert_three_way(store, sender, specs, instances, iid)
                    settled[iid] = _held(sender, specs, iid)

                    # 冪等：交易所每次輪詢都會再回同一批帳單，重跑結果不能變
                    shares = {s: dict(r["last_qty"]) for s, r in instances.items()}
                    self._reconcile(broker, store, specs, instances)
                    self.assertEqual({s: dict(r["last_qty"]) for s, r in instances.items()}, shares)
                    self._assert_three_way(store, sender, specs, instances, iid)
                    self.assertEqual(len(store.get_external_adjustments()), recorded, "同一張帳單不能入帳兩次")

            # 回合收尾：其他商品後來的帳單不能回頭改到已經結清的商品
            owned = store.get_owned_positions_qty()
            self.assertEqual(len(settled), len(kinds))
            for iid, qty in settled.items():
                self.assertEqual(owned.get(iid, ZERO), qty, iid)
                if iid not in isolated:
                    self.assertEqual(sum(self._shares(instances, iid).values(), ZERO), qty, iid)


class EmergencyFlattenInvariantTests(unittest.TestCase):
    """R5：總開關／硬日損全平只平本引擎歸屬的量，永續一律只減倉，外部部位一張都不能動。"""

    def test_r5_emergency_flatten_closes_exactly_the_owned_size_and_never_touches_foreign(self):
        rnd = random.Random(SEED + 5)
        td = _tmp(self)
        # 4 個案例合起來，每種情境都至少出現一次；數量與方向隨機
        swap_kinds = ["exact", "foreign_extra", "ghost", "foreign_only", "opposite"] * 3 + ["exact"]
        rnd.shuffle(swap_kinds)
        for case in range(4):
            sender = FakeOkxDemoSender(equity_usdt="100000")
            store = _open_store(self, td / f"c{case}")
            broker = _broker(sender, store)
            specs = broker.load_instruments()
            ks = td / f"ks{case}.jsonl"
            kinds = dict(zip(rnd.sample(SWAPS, 4), swap_kinds[case * 4 : case * 4 + 4]))
            kinds[rnd.choice(["BTC-USDT", "DOGE-USDT", "LINK-USDT"])] = "exact" if case % 2 == 0 else "foreign_only"
            plan: dict[str, tuple[Decimal, Decimal, Decimal]] = {}  # 實倉、歸屬、應平掉的量（幣）
            for iid, kind in kinds.items():
                step = _step(specs[iid])
                sign = rnd.choice([1, -1]) if iid.endswith("-SWAP") else 1
                own = sign * rnd.randint(1, 60)
                act = own
                if kind == "foreign_extra":  # 同方向多出來的是別人的
                    act = own + sign * rnd.randint(1, 30)
                elif kind == "ghost":  # 帳上有、交易所比較少（被手動平掉一部分或全部）
                    act = own - sign * rnd.randint(1, abs(own))
                elif kind == "foreign_only":
                    own = 0
                elif kind == "opposite":  # 帳上做多、交易所卻是空倉：不是我們的
                    act = -sign * rnd.randint(1, 30)
                if own:
                    _seed_owned(store, iid, D(own) * step, tag=f"own{case}{iid}")
                _set_held(sender, specs, iid, D(act) * step)
                close = min(abs(act), abs(own)) if act * own > 0 else 0
                plan[iid] = (D(act) * step, D(own) * step, D(close) * step)

            res = odb.emergency_flatten_and_lock(
                broker, store, reason="kill_switch_engaged", kill_switch_path=ks, engage_kill_switch=True
            )
            posts = _posted(sender)
            sent: dict[str, Decimal] = {}
            for p in posts:
                iid = p["instId"]
                act = plan[iid][0]
                with self.subTest(case=case, order=p):
                    self.assertEqual(p["ordType"], "market")
                    self.assertEqual(p["tag"], SPEC_TAG)
                    self.assertEqual(p["side"], "sell" if act > ZERO else "buy", "只能往平倉方向下")
                    if iid.endswith("-SWAP"):
                        self.assertIs(p.get("reduceOnly"), True, "緊急路徑的永續單一律只減倉")
                sent[iid] = sent.get(iid, ZERO) + D(p["sz"]) * (specs[iid].ct_val if iid.endswith("-SWAP") else D(1))
            owned_after = store.get_owned_positions_qty()
            stuck = False
            for iid, (act, own, close) in plan.items():
                toward_zero = close if act > ZERO else -close
                with self.subTest(case=case, inst=iid, kind=kinds[iid], act=act, own=own):
                    self.assertEqual(sent.get(iid, ZERO), close, "送出的量 = 本引擎歸屬且交易所真的有的量")
                    self.assertEqual(_held(sender, specs, iid), act - toward_zero, "外部部位原封不動、不會平過頭")
                    self.assertEqual(owned_after.get(iid, ZERO), own - toward_zero, "歸屬帳同步扣掉平掉的量")
                stuck = stuck or (own - toward_zero != ZERO and act - toward_zero != ZERO)
            self.assertEqual(res["ok"], not stuck)
            status = shared_ks.status(ks)
            self.assertTrue(status["engaged"], "全平時共用總開關必須拉起")
            self.assertEqual(status["engaged_record"]["actor"], odb.KILL_SWITCH_ACTOR)

            held = {iid: _held(sender, specs, iid) for iid in plan}
            odb.emergency_flatten_and_lock(
                broker, store, reason="kill_switch_engaged", kill_switch_path=ks, engage_kill_switch=True
            )
            self.assertEqual(len(_posted(sender)), len(posts), "已經平完再跑一次不能再送單")
            self.assertEqual({iid: _held(sender, specs, iid) for iid in plan}, held)


class _RefDailyLoss:
    """日損的獨立參考模型，照 AGENTS.md 的 R1 與鎖存條文寫，不看正式程式：
    台北日（UTC+8）當天第一筆觀測定基準、同日不換；虧損比例達線就鎖存；鎖存不因跨日、反彈或重啟解除。"""

    def __init__(self, soft: Decimal, hard: Decimal):
        self.soft, self.hard = soft, hard
        self.day: str | None = None
        self.base = ZERO
        self.soft_latched = self.hard_latched = False

    @staticmethod
    def day_of(now_utc: datetime) -> str:
        return (now_utc.replace(tzinfo=None) + timedelta(hours=8)).strftime("%Y-%m-%d")

    def observe(self, equity: Decimal, now_utc: datetime) -> dict:
        day = self.day_of(now_utc)
        if day != self.day:
            self.day, self.base = day, equity
        loss = (self.base - equity) * 100 / self.base
        newly_soft = loss >= self.soft and not self.soft_latched
        newly_hard = loss >= self.hard and not self.hard_latched
        self.soft_latched = self.soft_latched or newly_soft or newly_hard
        self.hard_latched = self.hard_latched or newly_hard
        return {
            "taipei_day": day, "day_baseline_equity": self.base, "dd_pct": loss,
            "disaster_latched": self.soft_latched, "newly_latched": newly_soft,
            "hard_latched": self.hard_latched, "newly_hard_latched": newly_hard,
        }


class DailyLossInvariantTests(unittest.TestCase):
    """R6：日損基準綁台北日、同日不換；軟硬兩條線鎖存後不自動解除；解鎖不能重設當日虧損額度。"""

    # 每個 UTC 日的觀測時刻：台北換日是 UTC 16:00（前一秒與整點都打），UTC 的午夜不是換日
    CLOCK = ((0, 0, 0), (15, 59, 59), (16, 0, 0), (20, 30, 0), (23, 59, 59))
    FLAGS = ("disaster_latched", "newly_latched", "hard_latched", "newly_hard_latched")
    # 每條路徑先照劇本走，之後才隨機：差一點不能鎖、剛好踩線就要鎖；另一條一次跌穿兩條線
    SCRIPTS = (
        ("calm", "soft-", "calm", "soft", "calm", "hard-", "calm", "hard", "calm", "deep"),
        ("calm", "calm", "hard+"),
    )

    def test_r6_baseline_and_latches_follow_the_reference_model_across_taipei_midnights(self):
        rnd = random.Random(SEED + 61)
        td = _tmp(self)
        fired = {"soft": 0, "hard": 0, "restart": 0, "peek": 0}
        for path, (soft, hard) in enumerate(((D(20), D(30)), (D(10), D(15)))):
            store = _open_store(self, td / f"p{path}")
            ref = _RefDailyLoss(soft, hard)
            eps = D("0.0001")
            levels = {
                "soft-": soft / 100 - eps, "soft": soft / 100, "soft+": soft / 100 + eps,
                "hard-": hard / 100 - eps, "hard": hard / 100, "hard+": hard / 100 + eps, "deep": D("0.5"),
            }
            script = list(self.SCRIPTS[path])
            calm = [D("-0.04"), D("-0.01"), ZERO, D("0.01"), D("0.03"), D("0.05")]
            step = 0
            for day in range(5):
                for h, m, s in self.CLOCK:
                    now = datetime(2026, 12, 7 + day, h, m, s, tzinfo=UTC)
                    step += 1
                    scripted = False
                    if ref.day_of(now) != ref.day:
                        equity = D(rnd.randint(50, 300) * 100)  # 新的一天第一筆：整百，之後的跌幅才能剛好踩線
                    else:
                        scripted = bool(script)
                        token = script.pop(0) if script else rnd.choice(["calm", "calm", *levels])
                        drop = rnd.choice(calm) if token == "calm" else levels[token]
                        equity = ref.base * (D(1) - drop)
                    if rnd.random() < 0.25:  # 重啟：鎖存與基準都要從磁碟接回來
                        store = odb.DemoExecutionStore(td / f"p{path}")
                        fired["restart"] += 1
                    kw = {"disaster_daily_loss_pct": soft, "now_utc": now, "hard_daily_loss_pct": hard}
                    peek = store.peek_risk_state(equity, **kw) if scripted or step % 5 == 0 else None
                    got = store.get_or_update_risk_state(equity, **kw)
                    want = ref.observe(equity, now)
                    fired["soft"] += want["newly_latched"]
                    fired["hard"] += want["newly_hard_latched"]
                    with self.subTest(path=path, step=step, now=now.isoformat(), equity=equity):
                        self.assertEqual(got["taipei_day"], want["taipei_day"])
                        self.assertEqual(got["day_baseline_equity"], want["day_baseline_equity"], "同日基準不能換")
                        self.assertLess(abs(got["dd_pct"] - want["dd_pct"]), D("1e-30"))
                        for flag in self.FLAGS:
                            self.assertEqual(got[flag], want[flag], flag)
                        if peek is not None:  # 唯讀預覽要和真的落盤結果一樣，而且自己不能落盤
                            fired["peek"] += 1
                            self.assertEqual(peek["dd_pct"], got["dd_pct"])
                            for flag in self.FLAGS:
                                self.assertEqual(peek[flag], got[flag], f"peek {flag}")
        self.assertEqual((fired["soft"], fired["hard"]), (2, 2), "兩條路徑各鎖一次軟線、一次硬線，之後不再重複觸發")
        self.assertGreater(fired["restart"], 5)
        self.assertGreater(fired["peek"], 10)

    def test_r6_rearm_is_refused_while_over_the_line_and_never_resets_the_day_budget(self):
        rnd = random.Random(SEED + 62)
        soft = D(20)
        kw = {"disaster_daily_loss_pct": soft}
        store = _open_store(self, _tmp(self))
        # 解除當下的跌幅：前 4 個還在線上（要被拒絕），後 5 個已回到線內（允許解除）
        now_drops = [D("0.2"), D("0.2001"), D("0.35"), D("0.2"), D("-0.05"), ZERO, D("0.1"), D("0.1999"), D("0.1999")]
        # 解除之後同一天的跌幅：線內不再鎖、踩線與越線要重新鎖上
        later_drops = [D("0.1999"), D("0.2"), D("0.2001"), ZERO, D("0.35")]
        for case, now_drop in enumerate(now_drops):
            t0 = datetime(2026, 12, 8, 16, 0, tzinfo=UTC) + timedelta(days=case)  # 台北日 00:00
            base = D(rnd.randint(50, 300) * 100)
            # 新的一天還沒有基準：解除允許，並以當下權益建立今天的基準
            store.clear_disaster_latch(base, now_utc=t0, **kw)
            crash = base * (D(1) - rnd.choice([D("0.2"), D("0.2001"), D("0.25"), D("0.4")]))
            got = store.get_or_update_risk_state(crash, now_utc=t0 + timedelta(hours=2), **kw)
            self.assertEqual(got["day_baseline_equity"], base)
            self.assertTrue(got["disaster_latched"] and got["newly_latched"])

            now_eq = base * (D(1) - now_drop)
            still_over = (base - now_eq) * 100 >= soft * base  # 交叉相乘判斷，不抄除法式子
            rev = store.account_rev()
            with self.subTest(case=case, base=base, crash=crash, now_eq=now_eq):
                self.assertEqual(still_over, case < 4)
                if still_over:
                    with self.assertRaises(odb.DemoBrokerError):
                        store.clear_disaster_latch(now_eq, now_utc=t0 + timedelta(hours=3), **kw)
                    self.assertEqual(store.account_rev(), rev, "被拒絕的解除不能留下任何寫入")
                    state = store.peek_risk_state(None, now_utc=t0 + timedelta(hours=3), **kw)
                    self.assertTrue(state["disaster_latched"])
                    self.assertEqual(state["day_baseline_equity"], base)
                    continue
                store.clear_disaster_latch(now_eq, now_utc=t0 + timedelta(hours=3), **kw)
                self.assertGreater(store.account_rev(), rev, "解除要推進帳戶版號，舊快照才會作廢")
                later = base * (D(1) - later_drops[case - 4])
                again = (base - later) * 100 >= soft * base
                self.assertEqual(again, case - 4 in (1, 2, 4))
                got = store.get_or_update_risk_state(later, now_utc=t0 + timedelta(hours=4), **kw)
                self.assertEqual(got["day_baseline_equity"], base, "解除不能把同日基準換成解除當下的權益")
                self.assertEqual((got["disaster_latched"], got["newly_latched"]), (again, again))


class ExposureCapInvariantTests(unittest.TestCase):
    """R8：總空頭上限只縮可調的空腿、同一個比例、不超過上限也不多縮；凍結腿與多腿一毛都不動。"""

    def test_r8_total_short_cap_scales_only_scalable_short_legs_by_one_factor_up_to_the_cap(self):
        rnd = random.Random(SEED + 81)
        hit = {"noop": 0, "scaled": 0, "unavoidable": 0}
        with localcontext(WIDE):
            for case in range(600):
                coins = rnd.sample(SWAPS, rnd.randint(2, 6))
                book: dict[str, dict[str, Decimal]] = {sid: {} for sid in STRATEGY_IDS}
                for sid in STRATEGY_IDS:
                    for sym in coins:
                        cents = rnd.randint(-300_000, 300_000)
                        if cents and rnd.random() < 0.7:
                            book[sid][sym] = D(cents) / 100
                scalable = None if rnd.random() < 0.25 else frozenset(rnd.sample(DIRECTIONAL_STRATEGY_IDS, rnd.randint(0, 3)))
                can = set(DIRECTIONAL_STRATEGY_IDS) if scalable is None else set(scalable)
                nets = {s: sum((book[sid].get(s, ZERO) for sid in DIRECTIONAL_STRATEGY_IDS), ZERO) for s in coins}
                movable = [(sid, s) for sid in sorted(can) for s in coins if nets[s] < ZERO and book[sid].get(s, ZERO) < ZERO]
                before_total = _short_total(book)
                emptied = {sid: {s: (ZERO if (sid, s) in movable else v) for s, v in legs.items()} for sid, legs in book.items()}
                floor_total = _short_total(emptied)  # 可調空腿全縮到 0 之後還剩的空頭（凍結腿造成的）
                mode = rnd.choice(["roomy", "between", "between", "below_floor"])
                if mode == "roomy" or before_total == ZERO:
                    cap = before_total + D(rnd.randint(0, 5000)) + CENT
                elif mode == "between" or floor_total < D(1):
                    cap = (floor_total + (before_total - floor_total) * D(rnd.randint(0, 99)) / 100).quantize(CENT) + CENT
                else:
                    cap = (floor_total * D(rnd.randint(10, 95)) / 100).quantize(CENT) + CENT
                before = {sid: dict(legs) for sid, legs in book.items()}
                scaled = risk.apply_total_short_cap(book, cap, scalable=scalable)
                after_total = _short_total(book)
                with self.subTest(case=case, cap=cap, scalable=scalable, before=before):
                    if before_total <= cap:
                        hit["noop"] += 1
                        self.assertEqual(book, before, "沒超過上限就一個數字都不能動")
                        self.assertEqual(scaled, [])
                        continue
                    lo, hi = ZERO, D(2)
                    for sid, legs in before.items():
                        for sym, old in legs.items():
                            new = book[sid][sym]
                            if (sid, sym) not in movable:
                                self.assertEqual(new, old, "凍結腿、多腿、收租腿、淨多的幣都不能動")
                                continue
                            self.assertLessEqual(new, ZERO, "空腿不能被縮成多")
                            self.assertGreaterEqual(new, old, "空腿只會變小")
                            self.assertEqual(new % CENT, ZERO)
                            lo, hi = max(lo, new / old), min(hi, (abs(new) + CENT) / abs(old))
                    if floor_total > cap:
                        hit["unavoidable"] += 1
                        self.assertTrue(all(book[sid][sym] == ZERO for sid, sym in movable), "壓不下去時可調空腿要全縮")
                        self.assertEqual(after_total, floor_total)
                        continue
                    hit["scaled"] += 1
                    self.assertLessEqual(after_total, cap, "壓完不能超過上限")
                    self.assertGreater(after_total, cap - CENT * (len(movable) + 1), "也不能多縮：離上限最多差每腿一分錢")
                    self.assertLess(lo, hi, "所有被縮的空腿必須是同一個比例（各腿往零截到分）")
        self.assertGreater(hit["noop"], 50)
        self.assertGreater(hit["scaled"], 100)
        self.assertGreater(hit["unavoidable"], 30)

    def test_r8_instance_targets_never_scale_frozen_legs_and_capped_legs_never_flip_or_grow(self):
        """走真的目標產生器：一邊照預設上限、一邊把上限放到極大，兩份結果互相比（變形關係）。"""
        rnd = random.Random(SEED + 82)
        market_store = MarketSeriesStore(data_dir=Path("__nonexistent_dir_for_synth__"))
        market = market_store.snapshot_at(market_store.default_paper_start_index())
        cfg = LitePortfolioConfig()
        loose = replace(cfg, single_coin_dir_cap_pct=D(100_000), max_total_short_pct=D(100_000))
        marks = {iid: D(rnd.randint(100, 900_000)) / 100 for iid in SWAPS}
        hit = {"coin_capped": 0, "frozen_over": 0}
        with localcontext(WIDE):
            for case in range(6):
                equity = D(rnd.choice([5000, 20_000, 100_000]))
                running = rnd.sample(("donchian_ens_9", "xsmom_14d_stagger7"), rnd.randint(1, 2))
                instances = {sid: di._blank_instance(cfg, sid) for sid in STRATEGY_IDS}
                frozen: dict[tuple[str, str], Decimal] = {}
                for sid in DIRECTIONAL_STRATEGY_IDS:
                    if sid in running:
                        instances[sid].update(
                            {"state": "running", "alloc_pct": str(rnd.choice([30, 40, 50])), "multiplier": str(rnd.choice([2, 3]))}
                        )
                        continue
                    qty = {}
                    for iid in rnd.sample(SWAPS, rnd.randint(3, 6)):
                        pct = D(rnd.choice([-45, -30, -12, -5, 5, 12, 30, 45]))
                        qty[iid] = (equity * pct / 100 / marks[iid]).quantize(D("0.000001"))
                        frozen[(sid, iid)] = qty[iid] * marks[iid]
                    instances[sid].update({"state": "paused", "last_qty": {k: str(v) for k, v in qty.items()}})
                capped, _m, _n = di.build_instance_targets(cfg, market, equity_usdt=equity, marks=marks, instances=instances)
                free, _m, _n = di.build_instance_targets(loose, market, equity_usdt=equity, marks=marks, instances=instances)
                coin_cap = equity * cfg.single_coin_dir_cap_pct / 100
                short_cap = equity * cfg.max_total_short_pct / 100
                with self.subTest(case=case, equity=equity, running=running):
                    for (sid, iid), notional in frozen.items():
                        self.assertEqual(capped[sid].get(iid, ZERO), notional, "凍結腿 = 數量 x 標記價，上限不能去縮它")
                    for sid in running:
                        self.assertTrue(free[sid], "放寬上限時運行中的策略要有目標，否則這個案例沒有檢查力")
                        self.assertLessEqual(set(capped[sid]), set(free[sid]), "上限不能憑空生出新的腿")
                        for iid, raw in free[sid].items():
                            cut = capped[sid].get(iid, ZERO)
                            self.assertGreaterEqual(cut * raw, ZERO, "上限不能把腿壓到反向")
                            self.assertLessEqual(abs(cut), abs(raw) + CENT, "上限不能把腿放大")
                    for iid in SWAPS:
                        held = sum((v for (_s, i), v in frozen.items() if i == iid), ZERO)
                        legs = [capped[sid][iid] for sid in running if iid in capped[sid]]
                        net = held + sum(legs, ZERO)
                        raw_net = held + sum((free[sid].get(iid, ZERO) for sid in running), ZERO)
                        hit["coin_capped"] += abs(raw_net) > coin_cap >= abs(held)
                        hit["frozen_over"] += abs(held) > coin_cap
                        self.assertLessEqual(
                            abs(net), max(coin_cap, abs(held)) + CENT * len(legs),
                            f"{iid} 合併淨部位超過單幣上限（凍結部位自己就超過時，至少不能再往外加）",
                        )
                    if _short_total(capped) > short_cap + CENT:
                        nets = {i: sum((capped[s].get(i, ZERO) for s in DIRECTIONAL_STRATEGY_IDS), ZERO) for i in SWAPS}
                        for sid in running:
                            for iid, v in capped[sid].items():
                                self.assertFalse(nets[iid] < ZERO and v < ZERO, "總空頭還超限時，運行中的空腿必須已經縮到 0")
        self.assertGreater(hit["coin_capped"], 0)
        self.assertGreater(hit["frozen_over"], 0)


class _CoinFeeSpotSender(FakeOkxDemoSender):
    """現貨買單的手續費從買到的幣裡扣（OKX 現貨預設行為）：買 q 顆、實拿 q x (1 - 費率)，feeCcy 是幣。"""

    FEE_RATE = D("0.001")

    def send(self, method, target, headers, body):
        out = super().send(method, target, headers, body)
        if method == "POST" and target.split("?", 1)[0] == "/api/v5/trade/order" and body:
            payload = json.loads(body.decode("utf-8"))
            if not payload["instId"].endswith("-SWAP") and payload["side"] == "buy":
                coin = payload["instId"].split("-")[0]
                fee = D(payload["sz"]) * self.FEE_RATE
                self.spot_balances[coin] -= fee
                self.orders_by_cl[payload["clOrdId"]].update({"fee": str(-fee), "feeCcy": coin})
        return out


class CarrySpotFeeDefectTests(unittest.TestCase):
    """R4：成交量保留毛額，只有實拿的現貨能歸屬、配對或賣回。"""

    def setUp(self) -> None:
        self.sender = _CoinFeeSpotSender(equity_usdt="50000")
        self.store = _open_store(self, _tmp(self))
        self.broker = _broker(self.sender, self.store)
        self.specs = self.broker.load_instruments()

    def test_r4_flatten_after_coin_fee_spot_buy_leaves_no_phantom_ownership(self):
        bought = self.broker.place_market(inst_id="BTC-USDT", side="buy", qty=D("0.5"), cl_ord_id="carrybuy1")
        self.assertEqual((bought.state, bought.filled_qty, bought.fee_usdt), ("FILLED", D("0.5"), D("30")))
        self.assertEqual(self.store.get_owned_positions_qty(), {"BTC-USDT": D("0.4995")})
        self.assertEqual(self.sender.spot_balances["BTC"], D("0.4995"), "假交易所：手續費 0.1% 從幣裡扣")
        self.assertEqual(self._audit()["blockers"], [], "持有期間稽核不會報（差距在容許範圍內）")
        flat = odb.flatten_demo_account(self.broker, self.store)
        self.assertTrue(flat["ok"], flat)
        self.assertEqual([D(o["sz"]) for o in _posted(self.sender)], [D("0.5"), D("0.4995")])
        self.assertEqual(self.sender.spot_balances["BTC"], ZERO, "交易所端已經全部賣光")
        self.assertEqual(self.store.get_owned_positions_qty(), {}, "交易所已經空了，歸屬帳不該還留著手續費那一點")
        self.assertEqual(self._audit()["blockers"], [], "全平成功之後，歸屬稽核不該再擋調倉")
        self.assertEqual(self.store.position_starts_ms(), {})

    def test_foreign_coin_is_not_sold_for_the_fee(self):
        self.sender.spot_balances["BTC"] = D("0.0005")
        self.broker.place_market(inst_id="BTC-USDT", side="buy", qty=D("0.5"), cl_ord_id="foreign1")
        odb.flatten_demo_account(self.broker, self.store)
        self.assertEqual(self.sender.spot_balances["BTC"], D("0.0005"))
        self.assertEqual(self.store.get_owned_positions_qty(), {})

    def test_usdt_fee_does_not_reduce_spot_or_swap(self):
        broker = _broker(FakeOkxDemoSender(equity_usdt="50000"), self.store)
        broker.load_instruments()
        for inst, cid in (("BTC-USDT", "spot1"), ("BTC-USDT-SWAP", "swap1")):
            result = broker.place_market(inst_id=inst, side="buy", qty=D("0.5"), cl_ord_id=cid)
            self.assertEqual((result.spot_buy_fee, result.fee_usdt), (ZERO, D("0.05")))
        self.assertEqual(self.store.get_owned_positions_qty(), {"BTC-USDT": D("0.5"), "BTC-USDT-SWAP": D("0.5")})

    def test_lot_dust_is_real_and_not_written_off_as_a_fee(self):
        self.broker.place_market(inst_id="BTC-USDT", side="buy", qty=D("0.50001"), cl_ord_id="dust1")
        result = odb.flatten_demo_account(self.broker, self.store)
        self.assertFalse(result["ok"])
        self.assertEqual(self.sender.spot_balances["BTC"], D("0.00000999"))
        self.assertEqual(self.store.get_owned_positions_qty(), {"BTC-USDT": D("0.00000999")})

    def test_carry_and_directional_overlap_hedge_only_received_spot(self):
        for overlap in (False, True):
            with self.subTest(overlap=overlap):
                sender = _CoinFeeSpotSender(equity_usdt="50000")
                broker = _broker(sender)
                broker.load_instruments()
                targets = [
                    TargetAllocation("BTC-USDT", D("30000"), "TAKER", "carry"),
                    TargetAllocation("BTC-USDT-SWAP", D("-30000"), "TAKER", "carry"),
                ]
                if overlap:
                    targets.append(TargetAllocation("BTC-USDT-SWAP", D("6000"), "TAKER", "trend"))
                out = reconcile_targets(broker, targets, config=ReconcileConfig(run_key="fee"),
                                        risk_state=RiskState("2026-12-02", D("50000")))
                self.assertFalse(out.halted, out)
                self.assertEqual(sender.spot_balances["BTC"], D("0.4995"))
                self.assertEqual(sender.positions_contracts["BTC-USDT-SWAP"], D("-39.95" if overlap else "-49.95"))

    def test_fills_recovery_and_partial_cancel_separate_fee_from_execution(self):
        self.sender.fills = [
            {"clOrdId": "fee1", "side": "buy", "fillSz": "0.2", "fillPx": "60000", "fee": "-0.0002", "feeCcy": "BTC"},
            {"clOrdId": "fee1", "side": "buy", "fillSz": "0.3", "fillPx": "60000", "fee": "-0.1", "feeCcy": "USDT"},
        ]
        item = dict(inst_id="BTC-USDT", cl_ord_id="fee1", side="buy", order_type="market")
        for requested, state in (("0.5", "FILLED"), ("0.6", "CANCELED")):
            a = self.broker.confirm_order_from_fills(**item, requested_qty=D(requested), age_s=3600)
            b = _resolve_not_found_order(
                self.broker, dict(item, requested_qty=requested, ts_utc="2024-01-01T00:00:00Z"),
                min_age_s=0, not_found_reason="test",
            )
            for res in (a, b):
                self.assertEqual((res.state, res.filled_qty, res.spot_buy_fee), (state, D("0.5"), D("0.0002")))
                self.assertEqual(res.fee_usdt, D("12.1"))
            self.assertEqual(a, b)
        self.assertEqual(self.store.projected_fill_delta([a, b]), {"BTC-USDT": D("0.4998")})
        self.assertEqual(self.store.get_owned_positions_qty(), {})
        self.store.record_order(a)
        self.store.record_order(b)
        self.store.record_order(replace(a, state="UNKNOWN", filled_qty=ZERO, spot_buy_fee=ZERO))
        reopened = odb.DemoExecutionStore(self.store.work_dir)
        self.assertEqual(reopened.get_owned_positions_qty(), {"BTC-USDT": D("0.4998")})
        self.assertEqual(reopened.projected_fill_delta([a]), {})
        self.assertEqual(D(reopened.get_orders_since("")[0]["filled_qty"]), D("0.5"))

    def test_late_coin_fee_corrects_projection_without_rewriting_gross(self):
        gross = OrderResult("late1", "BTC-USDT", "buy", "market", D("1"), D("1"), D("1"), ZERO, "PARTIAL")
        self.store.record_order(gross)
        final = replace(gross, state="FILLED", spot_buy_fee=D("0.000000012345"), fee_usdt=D("0.000001"))
        self.assertEqual(self.store.projected_fill_delta([final, final]), {"BTC-USDT": -final.spot_buy_fee})
        self.store.record_order(final)
        self.store.record_order(gross)
        self.assertEqual(self.store.get_owned_positions_qty(), {"BTC-USDT": D("0.999999987655")})
        self.assertEqual(D(self.store.get_orders_since("")[0]["fee_usdt"]), final.fee_usdt)

    def test_coin_fee_and_order_roll_back_together(self):
        invalid = OrderResult("rollback", "BTC-USDT", "buy", "market", D("1"), D("1"), D("1"), ZERO,
                              "FILLED", reason=None, spot_buy_fee=D("0.001"))
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.record_order(invalid)
        self.assertIsNone(self.store.kv_get("spot_buy_fee:rollback"))
        self.assertFalse(self.store.owns_order("rollback"))

    def _audit(self) -> dict:
        return odb.audit_demo_ownership(
            snap=self.broker.get_snapshot(), pending_orders=[], algo_orders=[], specs=self.specs, store=self.store
        )


if __name__ == "__main__":
    unittest.main()
