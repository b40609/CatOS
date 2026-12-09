"""單策略錢路徑的隱含不變量（catos/ 的 risk、kill_switch、protection、research）。

12-08 的「錢路徑不變量測試」只看了組合引擎（catos_lite），單策略 Supervisor 這條線沒看。
這裡每支測試鎖一條不變量，期望值來自獨立基準：AGENTS.md INVARIANTS 的字面規定、
用 Fraction 重算的參考模型、守恆律或變形關係，不抄被測程式的算式。亂數固定種子。
零網路、只寫暫存目錄、不讀任何金鑰檔。

找到反例的條目標成 expectedFailure 並帶缺陷代號，凍結期只記錄、不改正式程式：
  CatOS-C1-reversal-initial-margin  回測的反手成交不檢查初始保證金
  CatOS-C2-kill-switch-tail         已觸發的總開關紀錄刪掉尾端整行後讀成未觸發
稽核報告：狀態 repo 的 CatOS/reports/2026-12-09-全專案唯讀稽核與1218後提案.md
"""

from __future__ import annotations

import random
import tempfile
import unittest
from decimal import Context, Decimal, localcontext
from fractions import Fraction
from pathlib import Path

from catos import ipc, kill_switch, protection, research, research_costs, risk

D = Decimal
F = Fraction
ZERO = D(0)
MARK = D("30000")
SEED = 20261209
WIDE = Context(prec=60)
SPEC = research.ContractSpec("BTC-USDT-SWAP", D("0.01"), D("0.1"), D("1"), D("1"))
DAY = 20_800  # 台北日序號
TF = 900_000
T0 = 1_700_000_100_000 - 1_700_000_100_000 % TF
# AGENTS.md INVARIANTS 的字面值（2026-11-14 工作包 B 起），不從程式常數取
SPEC_LEVERAGE, SPEC_SYMBOL_SHARE, SPEC_SOFT, SPEC_HARD = F(1), F(1, 2), F(5, 100), F(10, 100)


def _day_start(day: int) -> int:
    return day * 86_400_000 - 28_800_000  # 台北 00:00 的 UTC 毫秒


def _snapshot(seq, time_ms, equity, *, position=ZERO, mark=MARK, basis=None, ok=True,
              verified=True, **extra):
    return risk.Snapshot(seq, time_ms, time_ms + 60_000, equity, extra.pop("risk_equity", equity),
                         position, mark, basis=basis, valuation_known=ok, flows_known=ok, margin_ok=ok,
                         position_verified=verified, **extra)


class RiskLatch(unittest.TestCase):
    """Soft／Hard 日損與手動 Kill 一律鎖存；同日基準不得替換；只有人工恢復能解除。"""

    def test_reasons_follow_the_reference_model_across_taipei_days(self):
        rng = random.Random(SEED)
        limits = risk.Limits()
        self.assertEqual((F(limits.soft_loss), F(limits.hard_loss)), (SPEC_SOFT, SPEC_HARD))
        seen = set()
        rearmed = refused = 0
        for _case in range(150):
            state = risk.State()
            seq, now = 0, _day_start(DAY) + rng.randrange(1, 3_600_000)
            reference: set[str] = set()
            first: dict[int, Decimal] = {}  # 台北日 -> 當天第一筆觀測的權益
            for _step in range(40):
                now += rng.choice((60_000, 600_000, 7_200_000, 30_000_000))
                day = risk.taipei_day(now)
                self.assertEqual(day, (now + 28_800_000) // 86_400_000)
                if rng.random() < 0.06:
                    state = risk.halt(risk.expire(state, now), {"manual_kill"})
                    reference.add("manual_kill")
                    continue
                seq += 1
                if day not in first:
                    equity, ok = D(rng.randrange(5_000, 20_000)), True
                    first[day] = equity
                    basis = risk.DayBasis(day, equity, f"ev-{day}")
                else:
                    cut = rng.choice((-50, 0, 10, 49, 50, 51, 99, 100, 101, 300))
                    equity = first[day] * (1000 - cut) / 1000
                    ok = rng.random() < 0.9
                    basis = rng.choice((None, risk.DayBasis(day, first[day], f"ev-{day}")))
                    if rng.random() < 0.15:  # 同日換基準（虧損後想洗掉）一律拒絕
                        other = risk.DayBasis(day, equity, f"ev-{day}")
                        if other != risk.DayBasis(day, first[day], f"ev-{day}"):
                            with self.assertRaises(ipc.ProtocolError):
                                risk.observe(state, _snapshot(seq, now, equity, basis=other, ok=ok), limits)
                state = risk.observe(state, _snapshot(seq, now, equity, basis=basis, ok=ok), limits)
                loss = (F(equity) - F(first[day])) / F(first[day])
                if ok:
                    if loss <= -SPEC_SOFT:
                        reference.add("soft_loss")
                    if loss <= -SPEC_HARD:
                        reference.add("hard_loss")
                self.assertEqual(state.reasons, frozenset(reference))
                self.assertEqual(state.basis.equity, first[day])
                expected_mode = ("FLAT" if reference & {"hard_loss", "manual_kill"}
                                 else "NO_INCREASE" if reference else "RUN")
                self.assertEqual(state.mode, expected_mode)
                seen |= reference
                if not reference or rng.random() < 0.6:
                    continue
                # 人工恢復：沒對帳、手動原因沒排除、清倉沒完成、虧損還在線下、狀態降級，都不能解除
                with self.assertRaises(ipc.ProtocolError):
                    risk.rearm(state, limits, now, reconciled=False, manual_cause_cleared=True)
                recoverable = reference == {"soft_loss"} and ok and loss > -SPEC_SOFT
                if recoverable:
                    state = risk.rearm(state, limits, now, reconciled=True, manual_cause_cleared=False)
                    self.assertEqual((state.mode, state.reasons), ("RUN", frozenset()))
                    reference.clear()
                    rearmed += 1
                else:
                    with self.assertRaises(ipc.ProtocolError):
                        risk.rearm(state, limits, now, reconciled=True,
                                   manual_cause_cleared="manual_kill" not in reference or rng.random() < 0.5)
                    refused += 1
        self.assertEqual(seen, {"soft_loss", "hard_loss", "manual_kill"})
        self.assertGreater(rearmed, 10)
        self.assertGreater(refused, 50)

    def test_snapshot_facts_default_to_unknown_and_block_increases(self):
        """f809f5ad：沒明講的事實當作未知。少宣告任何一項，就不能加倉。"""
        now = _day_start(DAY) + 3_600_000
        basis = risk.DayBasis(DAY, D(10_000), "ev")
        flags = ("valuation_known", "flows_known", "margin_ok", "position_verified")
        for missing in (None, *flags):
            given = {name: True for name in flags if name != missing}
            snapshot = risk.Snapshot(1, now, now + 60_000, D(10_000), D(10_000), D(0), D("30000"),
                                     basis=basis, **given)
            state = risk.observe(risk.State(), snapshot)
            verdict = risk.evaluate(state, risk.Limits(), SPEC, D(1), D(0), now, reconciled=True)
            self.assertEqual(verdict.accepted, missing is None, missing)
        bare = risk.Snapshot(1, now, now + 60_000, D(10_000), D(10_000), D(0), D("30000"), basis=basis)
        self.assertEqual(risk.observe(risk.State(), bare).health, "DEGRADED")


class RiskExposure(unittest.TestCase):
    """事前曝險檢查含在途與本機保留；閘門關閉時只放行只減倉；合法減倉不被擋。"""

    def test_every_verdict_respects_the_gates_budget_and_reduce_only_rules(self):
        rng = random.Random(SEED + 1)
        limits = risk.Limits()
        self.assertEqual((F(limits.leverage), F(limits.symbol_share)), (SPEC_LEVERAGE, SPEC_SYMBOL_SHARE))
        now = _day_start(DAY) + 3_600_000
        per_contract = F(SPEC.base_per_contract)
        reasons_seen: dict[str, int] = {}
        for _case in range(6_000):
            position = D(rng.randrange(-40, 41))
            mark = D(rng.choice(("100", "2500.5", "30000")))
            risk_equity = D(rng.choice((500, 5_000, 20_000)))
            pending_buy, pending_sell = (D(rng.choice((0, 0, 0, 1, 5))) for _ in range(2))
            other = D(rng.choice((0, 0, 100, 4_000)))
            ok = rng.random() < 0.8
            conflict_flag = rng.random() < 0.1
            basis = risk.DayBasis(DAY, D(10_000), "ev") if rng.random() < 0.9 else None
            snapshot = _snapshot(1, now, D(10_000), position=position, mark=mark, basis=basis, ok=ok,
                                 risk_equity=risk_equity, pending_buy=pending_buy, pending_sell=pending_sell,
                                 other_notional=other, reduction_conflict=conflict_flag)
            state = risk.halt(risk.observe(risk.State(), snapshot, limits),
                              rng.choice(((), (), (), ("soft_loss",), ("hard_loss",), ("manual_kill",))))
            target = D(rng.randrange(-60, 61))
            held_buy, held_sell = (D(rng.choice((0, 0, 0, 2))) for _ in range(2))
            held_reduction = rng.random() < 0.1
            allow_reversal = rng.random() < 0.5
            refuse = rng.choice((None, None, None, "protection_gate_closed"))
            verdict = risk.evaluate(state, limits, SPEC, target, position, now, held_buy=held_buy,
                                    held_sell=held_sell, held_reduction=held_reduction, reconciled=True,
                                    allow_reversal=allow_reversal, refuse_increase=refuse)
            reasons_seen[verdict.reason] = reasons_seen.get(verdict.reason, 0) + 1
            delta = target - position
            gate_open = (state.mode == "RUN" and ok and basis is not None and refuse is None)
            conflict = (conflict_flag or held_reduction
                        or (pending_sell > 0 if position > 0 else pending_buy > 0))
            if verdict.accepted and not verdict.reduce_only:
                self.assertTrue(gate_open, verdict)
                buys = F(pending_buy) + F(held_buy) + max(F(delta), 0)
                sells = F(pending_sell) + F(held_sell) + max(-F(delta), 0)
                worst = max(abs(F(position) - sells), abs(F(position) + buys)) * per_contract * F(mark)
                budget = SPEC_LEVERAGE * F(risk_equity)
                self.assertLessEqual(worst + F(other), budget, verdict)
                self.assertLessEqual(worst, budget * SPEC_SYMBOL_SHARE, verdict)
                self.assertEqual(F(verdict.reservation), abs(F(verdict.quantity)) * per_contract * F(mark))
                if position * target < 0:  # 反手：只保留從 0 開出去的那一腿
                    self.assertTrue(allow_reversal)
                    self.assertFalse(conflict)
                    self.assertEqual(verdict.quantity, target)
                else:
                    self.assertEqual(verdict.quantity, delta)
            elif verdict.accepted:
                after = position + verdict.quantity
                self.assertNotEqual(position, 0)
                self.assertLess(abs(after), abs(position))
                self.assertGreaterEqual(after * position, 0)  # 只減倉單不越過 0
                self.assertEqual(verdict.reservation, 0)
                self.assertFalse(conflict)
            else:
                strict_reduction = position != 0 and (
                    target == 0 or (target * position > 0 and abs(target) < abs(position)))
                if strict_reduction:  # 合法減倉始終允許：被擋只可能是和在途的減倉單衝突
                    self.assertTrue(conflict, (verdict, state.mode, ok))
            if not gate_open:
                self.assertTrue(not verdict.accepted or verdict.reduce_only, verdict)
        for reason in ("exposure_reserved", "legal_reduction", "reversal_reserved", "reversal_close_only",
                       "account_exposure_limit", "symbol_exposure_limit", "increase_gate_closed",
                       "cross_zero_forbidden", "reduction_conflict", "protection_gate_closed"):
            self.assertIn(reason, reasons_seen)

    def test_nothing_is_accepted_on_stale_or_unverified_evidence(self):
        """快照過期、部位沒核對或和快照不符時，連減倉也不放行（無法證明它是減倉）。"""
        rng = random.Random(SEED + 2)
        now = _day_start(DAY) + 3_600_000
        basis = risk.DayBasis(DAY, D(10_000), "ev")
        for _case in range(500):
            position = D(rng.randrange(-10, 11))
            target = D(rng.randrange(-10, 11))
            snapshot = _snapshot(1, now, D(10_000), position=position, basis=basis)
            state = risk.observe(risk.State(), snapshot)
            for kwargs, when, claimed in (
                    ({"reconciled": True}, now + 60_000, position),
                    ({"reconciled": False}, now, position),
                    ({"reconciled": True}, now, position + 1)):
                self.assertFalse(risk.evaluate(state, risk.Limits(), SPEC, target, claimed, when,
                                               allow_reversal=True, **kwargs).accepted)
            unverified = risk.observe(risk.State(), _snapshot(1, now, D(10_000), position=position,
                                                              basis=basis, verified=False))
            self.assertFalse(risk.evaluate(unverified, risk.Limits(), SPEC, target, position, now,
                                           reconciled=True, allow_reversal=True).accepted)


class KillSwitchFile(unittest.TestCase):
    """紀錄檔有任何疑問都視同已觸發（6508994a、b08090b8、85b8cbf7）。"""

    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))) / "ks.jsonl"

    def _chain(self, rng, *, end_engaged):
        """隨機長度的觸發／解除交替紀錄。"""
        rounds = rng.randrange(0, 3)
        for index in range(rounds):
            kill_switch.engage(reason=f"engage {index}", actor=rng.choice(("cli", "http", "demo-bot")), path=self.path)
            kill_switch.clear(reason=f"clear {index}", actor="cli", confirm="解除", path=self.path)
        if end_engaged:
            kill_switch.engage(reason="final", actor="cli", path=self.path)
        return self.path.read_bytes() if self.path.exists() else b""

    def _reads_engaged(self):
        if kill_switch.status(self.path)["engaged"] is not True:
            return False
        with self.assertRaises(kill_switch.KillSwitchError):
            kill_switch.require_clear(self.path)
        return True

    def test_any_byte_level_damage_to_an_engaged_file_still_reads_engaged(self):
        rng = random.Random(SEED + 3)
        checked = 0
        for _case in range(4):
            for leftover in (self.path, kill_switch.lock_path(self.path)):
                leftover.unlink(missing_ok=True)
            raw = self._chain(rng, end_engaged=True)
            self.assertTrue(self._reads_engaged())
            for _mutation in range(80):
                kind = rng.choice(("flip", "delete", "insert", "truncate", "remove"))
                index = rng.randrange(len(raw))
                if kind == "flip":
                    damaged = raw[:index] + bytes([(raw[index] + rng.randrange(1, 256)) % 256]) + raw[index + 1:]
                elif kind == "delete":
                    damaged = raw[:index] + raw[index + 1:]
                elif kind == "insert":
                    damaged = raw[:index] + bytes([rng.randrange(256)]) + raw[index:]
                elif kind == "truncate":
                    damaged = raw[:index]
                    if damaged.endswith(b"\n"):
                        continue  # 整行整行從尾端消失：見 test_dropping_whole_trailing_records...
                else:
                    damaged = None
                if damaged is None:
                    self.path.unlink(missing_ok=True)
                else:
                    self.path.write_bytes(damaged)
                self.assertTrue(self._reads_engaged(), (kind, index))
                checked += 1
            self.path.write_bytes(raw)
        self.assertGreater(checked, 250)

    def test_a_run_stops_on_any_engage_written_after_it_started(self):
        """執行中的 run：開始之後只要有人觸發過（即使已解除），或檔案變得可疑，就停。"""
        rng = random.Random(SEED + 4)
        for case in range(40):
            for leftover in (self.path, kill_switch.lock_path(self.path)):
                leftover.unlink(missing_ok=True)
            self._chain(rng, end_engaged=False)
            watch = kill_switch.Watch(self.path)
            self.assertIsNone(watch.check())
            action = case % 4
            if action == 0:
                kill_switch.engage(reason="stop", actor="http", path=self.path)
            elif action == 1:
                kill_switch.engage(reason="stop", actor="http", path=self.path)
                kill_switch.clear(reason="resume", actor="cli", confirm="解除", path=self.path)
            elif action == 2:
                if not self.path.exists():
                    continue
                self.path.write_bytes(b"")
            else:
                if not self.path.exists():
                    continue
                self.path.unlink()
            self.assertIsNotNone(watch.check(), action)
            self.assertIsNotNone(watch.check())  # 觸發後不會自己恢復

    @unittest.expectedFailure  # CatOS-C2-kill-switch-tail：雜湊鏈沒有外部錨點，尾端整行消失驗不出來
    def test_dropping_whole_trailing_records_cannot_turn_an_engaged_switch_clear(self):
        kill_switch.engage(reason="first", actor="cli", path=self.path)
        kill_switch.clear(reason="resume", actor="cli", confirm="解除", path=self.path)
        kill_switch.engage(reason="second", actor="cli", path=self.path)
        lines = self.path.read_bytes().split(b"\n")[:-1]
        self.path.write_bytes(b"\n".join(lines[:-1]) + b"\n")
        self.assertTrue(kill_switch.status(self.path)["engaged"])


class DisasterStopPrice(unittest.TestCase):
    """P6：保底停損價向提早觸發的方向取整（多倉向上、空倉向下），而且一定在保護的那一側。"""

    def test_stop_is_on_the_tick_grid_at_or_before_the_requested_distance(self):
        rng = random.Random(SEED + 5)
        priced = refused = 0
        for _case in range(4_000):
            tick = D(rng.choice(("0.1", "0.01", "0.5", "1", "0.00001")))
            average = D(rng.randrange(1, 4_000_000)) * D(rng.choice(("0.01", "0.001", "0.0000001")))
            ratio = D(rng.randrange(1, 4_999)) / D(10_000)
            position = D(rng.choice((-7, -1, 1, 3)))
            config = protection.Config(ratio, "mark", "earlier", "cancel_confirm")
            raw = F(average) * (1 - F(ratio) if position > 0 else 1 + F(ratio))
            steps = raw / F(tick)
            ceil_steps = -((-steps.numerator) // steps.denominator)
            expected = F(tick) * (ceil_steps if position > 0 else steps.numerator // steps.denominator)
            protective = 0 < expected < F(average) if position > 0 else expected > F(average)
            if not protective:
                with self.assertRaises(ipc.ProtocolError):
                    protection.stop_price(average, position, tick, config)
                refused += 1
                continue
            price = protection.stop_price(average, position, tick, config)
            self.assertEqual(F(price), expected)
            self.assertEqual(F(price) % F(tick), 0)
            if position > 0:  # 多倉：停損價不低於要求的距離（提早觸發）、仍低於均價
                self.assertTrue(raw <= F(price) < F(average))
            else:
                self.assertTrue(F(average) < F(price) <= raw)
            self.assertLess(abs(F(price) - raw), F(tick))
            priced += 1
        self.assertGreater(priced, 3_000)
        self.assertGreater(refused, 10)
        off = protection.Config(D("0"), "mark", "earlier", "cancel_confirm")
        self.assertIsNone(protection.stop_price(D("100"), D("1"), D("0.1"), off))
        self.assertIsNone(protection.stop_price(D("100"), D("0"), D("0.1"),
                                                protection.Config(D("0.1"), "mark", "earlier", "cancel_confirm")))


class _Script(research.Strategy):
    """照固定劇本出目標張數，不看帳戶（所以成本怎麼變，部位路徑都一樣）。"""

    def __init__(self, targets):
        self.targets = targets
        self.index = 0

    def update_indicators(self, bar):
        return None

    def on_bar(self, bar, account):
        target = self.targets[self.index] if self.index < len(self.targets) else None
        self.index += 1
        return target


def _bars(rng, count, *, swing, start=MARK):
    tick, price, out = D("0.1"), start, []
    for index in range(count):
        open_ = price
        close = max(tick, open_ + D(rng.randrange(-swing, swing + 1)) / 10)
        high = max(open_, close) + D(rng.randrange(0, swing // 2 + 1)) / 10
        low = max(tick, min(open_, close) - D(rng.randrange(0, swing // 2 + 1)) / 10)
        out.append(research.Candle(T0 + index * TF, open_, high, low, close))
        price = close
        if rng.random() < 0.15:  # 開盤跳空
            price = max(tick, price + D(rng.randrange(-swing, swing + 1)) / 10)
    return tuple(out)


def _targets(rng, count, limit):
    return [rng.choice((None, None, D(0), D(rng.randrange(-limit, limit + 1)))) for _ in range(count)]


def _funding(rng, bars):
    events = []
    for bar in bars[1:]:
        if rng.random() < 0.3:
            events.append(research.FundingEvent(bar.open_time_ms, D(rng.randrange(-30, 31)) / D(100_000), bar.open))
    if rng.random() < 0.5:  # 最後一根收盤那一刻也可能有一筆
        events.append(research.FundingEvent(bars[-1].open_time_ms + TF, D(rng.randrange(-30, 31)) / D(100_000),
                                            bars[-1].close))
    return tuple(events)


MARGIN = research.MarginModel((research.MarginTier(1, D(20), D("0.02"), D("0.05")),
                               research.MarginTier(2, D(100), D("0.04"), D("0.10"))), "a" * 64)


class _Replay:
    """用 Fraction 重放成交紀錄的平均成本帳，和引擎的 Decimal 帳互相獨立。"""

    def __init__(self):
        self.position = self.average = self.realized = F(0)

    def apply(self, quantity, price):
        quantity, price = F(quantity), F(price)
        if self.position == 0 or self.position * quantity > 0:
            total = abs(self.position) + abs(quantity)
            self.average = (abs(self.position) * self.average + abs(quantity) * price) / total
        else:
            closed = min(abs(self.position), abs(quantity))
            side = 1 if self.position > 0 else -1
            self.realized += closed * F(SPEC.base_per_contract) * (price - self.average) * side
            if abs(quantity) > abs(self.position):
                self.average = price
            elif abs(quantity) == abs(self.position):
                self.average = F(0)
        self.position += quantity


class ResearchLedger(unittest.TestCase):
    """回測帳：守恆、下一根開盤成交、成本方向、資金費照舊部位、強平後停止、權益不為負。"""

    def setUp(self):
        self.enterContext(localcontext(WIDE))

    def _run(self, rng, *, margin):
        warmup = rng.randrange(0, 4)
        bars = _bars(rng, rng.randrange(12, 40) + warmup, swing=24_000 if margin else 6_000)
        config = research.BacktestConfig(
            SPEC, TF, D(600) if margin else D(100_000), D(rng.choice(("0", "0.0005"))),
            D(rng.choice(("0", "2", "5"))), _funding(rng, bars[warmup:]), MARGIN if margin else None)
        targets = _targets(rng, len(bars), 30 if margin else 50)
        result = research.backtest(strategy=lambda: _Script(list(targets)), candles=bars, config=config,
                                   warmup_bars=warmup)
        return bars, config, targets, result

    def _check(self, bars, config, result):
        by_open = {bar.open_time_ms: bar for bar in bars}
        views = {view.time_ms: view for view in result.equity_curve}
        per_contract, tolerance = F(SPEC.base_per_contract), F(1, 10**30)
        replay = _Replay()
        first_close = result.evaluation_start_ms + TF
        regular = result.trades[:-1] if result.liquidation is not None else result.trades
        for trade in regular:
            bar = by_open[trade.time_ms]
            self.assertGreaterEqual(trade.decision_time_ms, first_close)  # 預熱與第一根不下單
            self.assertEqual(trade.decision_time_ms, trade.time_ms)  # 收盤決策、下一根開盤成交
            self.assertEqual(trade.price % SPEC.tick_size, 0)
            slip = F(bar.open) * F(config.slippage_bps) / 10_000
            if trade.quantity > 0:  # 買貴、賣便宜，最多差明示滑價再加一個 tick
                self.assertTrue(F(bar.open) + slip <= F(trade.price) < F(bar.open) + slip + F(SPEC.tick_size))
            else:
                self.assertTrue(F(bar.open) - slip - F(SPEC.tick_size) < F(trade.price) <= F(bar.open) - slip)
            self.assertEqual(F(trade.fee), abs(F(trade.quantity)) * per_contract * F(trade.price) * F(config.fee_rate))
            before = replay.position
            realized_before = replay.realized
            replay.apply(trade.quantity, trade.price)
            self.assertEqual(F(trade.position_after), replay.position)
            self.assertLess(abs(F(trade.realized_pnl) - (replay.realized - realized_before)), tolerance)
            if config.margin is not None and abs(replay.position) > abs(before):
                # 讓部位變大的成交：成交後權益（以開盤價估值）不低於該檔位的初始保證金
                tier = next(t for t in config.margin.tiers if abs(replay.position) <= F(t.max_contracts))
                equity = (F(views[trade.time_ms].balance) + F(trade.realized_pnl) - F(trade.fee)
                          + replay.position * per_contract * (F(bar.open) - replay.average))
                required = abs(replay.position) * per_contract * F(bar.open) * F(tier.initial_rate)
                self.assertGreaterEqual(equity + tolerance, required)
        liquidation = result.liquidation
        if liquidation is not None:
            fill = result.trades[-1]
            bar = by_open[liquidation.bar_open_time_ms]
            self.assertEqual(F(fill.quantity), -replay.position)
            self.assertTrue(bar.low <= fill.price <= bar.high)
            self.assertGreaterEqual(liquidation.balance_after, 0)
            if liquidation.trigger != "after_funding":  # 多倉的強平價不會比開盤好，空倉相反
                self.assertTrue(fill.price <= bar.open if liquidation.position > 0 else fill.price >= bar.open)
            replay.apply(fill.quantity, fill.price)
            self.assertIsNone(result.pending_intent)
            if liquidation.trigger == "open":  # 6cdb9115：開盤就跳過強平價，先強平，掛著的意圖作廢
                self.assertFalse([t for t in regular if t.time_ms == liquidation.time_ms])
            self.assertFalse([t for t in regular if t.time_ms > liquidation.time_ms])
            self.assertEqual(result.equity_curve[-1].position, 0)
        # 資金費：照結算當下、同一時間成交之前的部位算
        self.assertEqual({p.time_ms for p in result.funding},
                         {e.time_ms for e in config.funding_events if e.time_ms >= result.evaluation_start_ms})
        paid_total = F(0)
        for payment in result.funding:
            held = sum((F(t.quantity) for t in result.trades if t.time_ms < payment.time_ms), F(0))
            self.assertEqual(F(payment.position), held)
            self.assertEqual(F(payment.amount_paid), held * per_contract * F(payment.mark_price) * F(payment.rate))
            paid_total += F(payment.amount_paid)
        # 守恆：淨損益 = 已實現 - 手續費 - 資金費 - 強平清算費 + 未實現
        performance, last = result.performance, result.equity_curve[-1]
        self.assertEqual(F(performance.funding_paid), paid_total)
        self.assertEqual(F(performance.fees), sum((F(t.fee) for t in result.trades), F(0)))
        self.assertLess(abs(F(performance.realized_pnl) - replay.realized), tolerance * len(result.trades) + tolerance)
        unrealized = replay.position * per_contract * (F(bars[-1].close) - replay.average)
        self.assertLess(abs(F(performance.unrealized_pnl) - unrealized), tolerance)
        parts = (F(performance.realized_pnl) - F(performance.fees) - F(performance.funding_paid)
                 - F(performance.liquidation_cost) + F(performance.unrealized_pnl))
        self.assertLess(abs(F(performance.net_pnl) - parts), tolerance)  # 引擎精度 50 位，差在第 48 位以後
        self.assertLess(abs(F(performance.final_equity) - F(performance.initial_equity) - parts), tolerance)
        for view in result.equity_curve:
            self.assertLess(abs(F(view.equity) - F(view.balance) - F(view.unrealized_pnl)), tolerance)
            if config.margin is not None:
                self.assertGreaterEqual(view.equity, 0)
        self.assertEqual(last.time_ms, bars[-1].open_time_ms + TF)

    def test_plain_runs_conserve_money_and_fill_at_the_next_open_against_the_trader(self):
        rng = random.Random(SEED + 6)
        fills = 0
        for _case in range(120):
            bars, config, _, result = self._run(rng, margin=False)
            self._check(bars, config, result)
            fills += len(result.trades)
        self.assertGreater(fills, 500)

    def test_margin_runs_keep_initial_margin_stop_at_liquidation_and_never_go_negative(self):
        rng = random.Random(SEED + 7)
        liquidated = rejected = fills = 0
        triggers = set()
        for _case in range(300):
            bars, config, _, result = self._run(rng, margin=True)
            self._check(bars, config, result)
            fills += len(result.trades)
            rejected += result.margin_rejection_count
            if result.liquidation is not None:
                liquidated += 1
                triggers.add(result.liquidation.trigger)
        self.assertGreater(liquidated, 20)
        self.assertGreater(rejected, 20)
        self.assertGreater(fills, 500)
        self.assertLessEqual({"open", "adverse_extreme"}, triggers)

    def test_costs_never_change_the_path_and_price_pnl_equals_the_free_rerun(self):
        """成本拆解的獨立基準：價格損益 = 同一劇本在零手續費、零滑價、無資金費下重跑的淨損益。"""
        rng = random.Random(SEED + 8)
        for _case in range(60):
            bars, config, targets, result = self._run(rng, margin=False)
            free = research.BacktestConfig(SPEC, TF, config.initial_balance, D(0), D(0), ())
            rerun = research.backtest(strategy=lambda targets=targets: _Script(list(targets)), candles=bars,
                                      config=free, warmup_bars=result.warmup_bars)
            self.assertEqual([t.position_after for t in rerun.trades], [t.position_after for t in result.trades])
            breakdown = research_costs.cost_breakdown(result, bars, D(1))
            self.assertLess(abs(F(breakdown.price_pnl) - F(rerun.performance.net_pnl)), F(1, 10**30))
            self.assertLess(abs(F(breakdown.net_pnl) - (F(breakdown.price_pnl) - F(breakdown.fees)
                            - F(breakdown.slippage) - F(breakdown.funding_paid) - F(breakdown.liquidation_cost))),
                            F(1, 10**30))
            self.assertGreaterEqual(breakdown.fees, 0)
            self.assertGreaterEqual(breakdown.slippage, 0)

    @unittest.expectedFailure  # CatOS-C1-reversal-initial-margin
    def test_a_reversal_needs_the_same_initial_margin_as_opening_from_flat(self):
        """同一個結果部位、同樣的成交後權益，從空手開出去會被拒，反手過去也應該被拒。

        10 張多單（均價 100、餘額 100）跌到 96 後權益剩 60，還沒到強平線（48）。這時反手成
        10 張空單需要初始保證金 96；空手帶 60 開同一筆會被拒（對照組），反手卻直接成交。
        """
        spec = research.ContractSpec("TEST-USDT-SWAP", D(1), D(1), D(1), D(1))
        margin = research.MarginModel((research.MarginTier(1, D(1_000), D("0.05"), D("0.10")),), "b" * 64)

        def flat(index, price):
            return research.Candle(T0 + index * TF, D(price), D(price), D(price), D(price))

        control = research.backtest(
            strategy=lambda: _Script([D(-10)]), candles=[flat(0, 96), flat(1, 96), flat(2, 96)],
            config=research.BacktestConfig(spec, TF, D(60), D(0), D(0), (), margin))
        self.assertEqual((control.margin_rejection_count, len(control.trades)), (1, 0))
        self.assertEqual(control.margin_rejections[0].required_initial_margin, D(96))

        bars = [flat(0, 100), research.Candle(T0 + TF, D(100), D(100), D(96), D(96)), flat(2, 96), flat(3, 96)]
        reversal = research.backtest(
            strategy=lambda: _Script([D(10), D(-10)]), candles=bars,
            config=research.BacktestConfig(spec, TF, D(100), D(0), D(0), (), margin))
        self.assertIsNone(reversal.liquidation)
        final = reversal.equity_curve[-1]
        required = abs(final.position) * D(96) * D("0.10")
        self.assertGreaterEqual(final.equity, required)  # 現況：權益 60、空 10 張、需要 96


if __name__ == "__main__":
    unittest.main()
