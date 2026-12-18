"""把修過的 bug 變成性質測試（從 git 的 fix commit 歷史挖）。

每支測試對應一個或一組 fix commit：原本的回歸測試只鎖當時那一個例子，這裡改成對整類輸入
都成立的性質。期望值來自獨立基準（暴力參考實作、守恆律、規格字面值）。亂數固定種子，
零網路、只寫暫存目錄。金鑰檔測試用的是測試自己產生的假字串，不讀任何真實金鑰檔。

對照表（fix commit → 測試）在狀態 repo 的
CatOS/reports/2026-12-09-全專案唯讀稽核與1218後提案.md；單策略風控、Kill-Switch、回測帳的
性質在 tests/test_single_strategy_money_invariants.py。
"""

from __future__ import annotations

import json
import random
import sys
import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
from itertools import pairwise
from pathlib import Path
from types import MappingProxyType

from catos import okx_demo
from catos_lite import demo_instances as di

_TOOLS = str(Path(__file__).resolve().parents[1] / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import fetch_okx_candles as fetch
import portfolio_soak_guard as guard

D = Decimal
ZERO = D(0)
SEED = 20261209
AUTHORIZED_REQUEST_CAP = 150  # AGENTS.md 授權紀錄 2026-11-04 的字面值
AUTHORIZED_MIN_INTERVAL_S = 0.25


class CredentialFileLayout(unittest.TestCase):
    """359bb8a7：金鑰檔每組三個欄位的順序不限，標籤寫法與雜訊行不影響結果。"""

    LABELS = MappingProxyType({
        "api_key": ("apikey", "API Key", "api_key", "OKX-API-KEY"),
        "secret": ("secretkey", "Secret Key", "secret", "api_secret", "OKX_SECRET_KEY"),
        "passphrase": ("passphrase", "Passphrase", "API passphrase"),
    })
    NOISE = ("", "# OKX demo keys", "IP: 1.2.3.4", "備註：模擬盤", "permissions = read,trade", "name: test-1")
    SEPARATORS = (":", "=", " : ", " = ", "：")

    def test_any_field_order_labels_and_noise_parse_to_the_same_sets(self):
        rng = random.Random(SEED)
        alphabet = [chr(code) for code in range(33, 127)]
        for _case in range(600):
            sets, lines = [], []
            for _ in range(rng.randrange(1, 4)):
                values = {}
                for field in self.LABELS:
                    body = "".join(rng.choice(alphabet) for _ in range(rng.randrange(1, 40)))
                    values[field] = "FAKE" + body  # 不是金鑰：測試自己產生的字串，且不以引號開頭
                sets.append(values)
                order = list(self.LABELS)
                rng.shuffle(order)
                for field in order:
                    while rng.random() < 0.3:
                        lines.append(rng.choice(self.NOISE))
                    quote = rng.choice(("", "", '"', "'"))
                    lines.append(f"{rng.choice(self.LABELS[field])}{rng.choice(self.SEPARATORS)}"
                                 f"{quote}{values[field]}{quote}")
            parsed = okx_demo._parse_text("\n".join(lines), Path("fake.txt"))
            self.assertEqual([(c.api_key, c.secret, c.passphrase) for c in parsed],
                             [(v["api_key"], v["secret"], v["passphrase"]) for v in sets])
            for credentials in parsed:  # 物件印出來不帶值
                self.assertEqual(repr(credentials), "Credentials(<redacted>)")

    def test_a_set_missing_a_field_is_rejected_and_the_error_never_quotes_values(self):
        rng = random.Random(SEED + 1)
        for _case in range(200):
            fields = list(self.LABELS)
            dropped = rng.choice(fields)
            rng.shuffle(fields)
            lines = [f"{self.LABELS[f][0]}: FAKEVALUE{index}" for index, f in enumerate(fields) if f != dropped]
            with self.assertRaises(okx_demo.DemoError) as caught:
                okx_demo._parse_text("\n".join(lines), Path("fake.txt"))
            self.assertNotIn("FAKEVALUE", str(caught.exception))


class PublicFetchBudget(unittest.TestCase):
    """ff7382db：抓取工具每次執行最多 150 次請求、每次間隔至少 0.25 秒，重試也算在內。"""

    def test_requests_stay_inside_the_authorized_cap_and_pacing_under_any_failures(self):
        rng = random.Random(SEED + 2)
        self.assertEqual(fetch.MAX_REQUESTS_CAP, AUTHORIZED_REQUEST_CAP)
        for bad in (0, AUTHORIZED_REQUEST_CAP + 1, 1_000, 150.0, True):
            with self.assertRaises(ValueError):
                fetch.Client(max_requests=bad)
        path = fetch.ALLOWED_PATHS[0]
        for _case in range(60):
            now, calls = [rng.random() * 100], []

            def opener(url, now=now, calls=calls, rng=rng):
                calls.append(now[0])
                now[0] += rng.random() * 0.4  # 連線本身花的時間
                kind = rng.random()
                if kind < 0.55:
                    return 200, b'{"code":"0","data":[]}'
                if kind < 0.7:
                    return 200, b'{"code":"50011","msg":"rate"}'
                if kind < 0.85:
                    return rng.choice((429, 500, 503)), b""
                raise OSError("connection reset")

            def sleep(seconds, now=now):
                self.assertGreaterEqual(seconds, 0)
                now[0] += seconds

            budget = rng.randrange(1, AUTHORIZED_REQUEST_CAP + 1)
            client = fetch.Client(max_requests=budget, opener=opener, clock=lambda now=now: now[0], sleep=sleep)
            exhausted = False
            for _ in range(400):
                try:
                    client.get(path, {"instId": "BTC-USDT-SWAP"})
                except fetch.FetchError as error:
                    exhausted = exhausted or "request_budget_exhausted" in str(error)
            self.assertTrue(exhausted)
            self.assertEqual(len(calls), budget)
            self.assertLessEqual(len(calls), AUTHORIZED_REQUEST_CAP)
            for earlier, later in pairwise(calls):
                self.assertGreaterEqual(later - earlier, AUTHORIZED_MIN_INTERVAL_S - 1e-9)
            with self.assertRaises(fetch.FetchError):
                client.get("/api/v5/account/balance", {})
            self.assertEqual(len(calls), budget)  # 清單外的端點連送都不送


class AttestationChain(unittest.TestCase):
    """42bd14ae：日結憑證鏈被改、少行、重複、壞行都必須驗不過（R7）。"""

    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))) / "soak.jsonl"

    def _write(self, rng, days, *, repeat=True):
        self.path.unlink(missing_ok=True)
        day = date(2026, 12, 4)
        for index in range(days):
            record = {"taipei_day": day.isoformat(), "all_passed": rng.random() < 0.8,
                      "active_multipliers": {"core_tsmom_1d": rng.choice(("1.0", "1.5"))}, "note": f"n{index}"}
            written, row = guard.append_attestation(self.path, record)
            self.assertTrue(written)
            if not repeat:
                day += timedelta(days=rng.choice((1, 1, 1, 2)))
                continue
            again, same = guard.append_attestation(self.path, dict(record, note="second write the same day"))
            self.assertFalse(again)  # 每個台北日只收第一筆
            self.assertEqual(same, row)
            day += timedelta(days=rng.choice((1, 1, 1, 2)))
        return self.path.read_text(encoding="utf-8").splitlines()

    def test_every_tampering_of_a_valid_chain_fails_verification(self):
        rng = random.Random(SEED + 3)
        tampered = 0
        for _case in range(12):
            lines = self._write(rng, rng.randrange(2, 9))
            self.assertEqual(guard.verify_attestation_chain(self.path, allow_empty=False), (True, []))
            for _mutation in range(60):
                kind = rng.choice(("field", "drop", "swap", "repeat", "garbage", "hash"))
                index = rng.randrange(len(lines))
                damaged = list(lines)
                if kind == "field":
                    row = json.loads(lines[index])
                    name = rng.choice(("all_passed", "note", "active_multipliers", "taipei_day", "prev_sha256"))
                    row[name] = {"all_passed": not row["all_passed"], "note": row["note"] + "x",
                                 "active_multipliers": {"core_tsmom_1d": "2.0"}, "taipei_day": "2027-01-01",
                                 "prev_sha256": "0" * 64}[name]
                    damaged[index] = json.dumps(row, ensure_ascii=False)
                elif kind == "drop":
                    if index == len(lines) - 1:
                        continue  # 尾端整行消失驗不出來（鏈沒有外部錨點，12-08 報告 R7 已記）
                    del damaged[index]
                elif kind == "swap":
                    if index == len(lines) - 1:
                        continue
                    damaged[index], damaged[index + 1] = damaged[index + 1], damaged[index]
                elif kind == "repeat":
                    damaged.insert(index, lines[index])
                elif kind == "garbage":
                    damaged.insert(index, rng.choice(("{not json", "[]", '"text"', "null", "{}")))
                else:
                    row = json.loads(lines[index])
                    row["sha256"] = "f" * 64
                    damaged[index] = json.dumps(row, ensure_ascii=False)
                self.path.write_text("\n".join(damaged) + "\n", encoding="utf-8")
                ok, errors = guard.verify_attestation_chain(self.path, allow_empty=False)
                self.assertFalse(ok, (kind, index))
                self.assertTrue(errors)
                tampered += 1
            self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertGreater(tampered, 500)

    def test_clean_streak_matches_a_brute_force_count(self):
        rng = random.Random(SEED + 4)
        streaks = set()
        for _case in range(40):
            self._write(rng, rng.randrange(1, 10), repeat=False)
            rows = guard.load_attestations(self.path)
            best = 0
            for length in range(1, len(rows) + 1):  # 最長的「全過、而且日期一天接一天」的尾段
                tail = rows[-length:]
                days = [date.fromisoformat(row["taipei_day"]) for row in tail]
                if all(row["all_passed"] for row in tail) and all(
                        (b - a).days == 1 for a, b in pairwise(days)):
                    best = length
                else:
                    break
            self.assertEqual(guard.compute_clean_streak(rows), best)
            streaks.add(best)
        self.assertGreaterEqual(len(streaks), 4)


class ShareConservation(unittest.TestCase):
    """e3578f8b、50626bee、e37e2dcd、27a4efa3：調倉後各策略份額加總等於引擎自己的持倉（R1）。"""

    SIDS = ("alpha", "beta", "gamma", "delta")
    INST = "BTC-USDT-SWAP"

    def test_shares_sum_to_owned_and_frozen_or_exiting_strategies_keep_their_bounds(self):
        rng = random.Random(SEED + 5)
        checked = partial = exiting = 0
        for _case in range(4_000):
            lot = D(rng.choice(("0.01", "0.1", "1")))
            price = D(rng.choice(("30000", "2500", "0.25")))
            instances, targets, previous = {}, {}, {}
            for sid in self.SIDS:
                kind = rng.choice(("running", "running", "paused", "keep", "flatten"))
                lots = rng.randrange(-30, 31) if rng.random() < 0.8 else 0
                record = {"state": kind if kind in ("running", "paused") else "stopped",
                          "last_qty": {self.INST: str(lots * lot)} if lots else {}}
                if kind in ("keep", "flatten"):
                    record["stop_mode"] = kind
                    record["pending_run"] = kind == "flatten"
                instances[sid] = record
                previous[sid] = lots * lot
                if kind == "running":
                    targets[sid] = D(rng.randrange(-3_000, 3_001)) / 100 * lot
            movers = [sid for sid, rec in instances.items() if rec["state"] == "running" or di.is_flattening(rec)]
            frozen = [sid for sid, rec in instances.items() if sid not in movers and di.is_active(rec)]
            if not any(instances[sid]["state"] == "running" for sid in movers):
                continue  # 沒有運行中的策略時沒有人能接殘差，另由平倉測試涵蓋
            frozen_total = sum((previous[sid] for sid in frozen), ZERO)
            start = sum((previous[sid] for sid in movers), ZERO)
            goal = frozen_total + sum((targets.get(sid, ZERO) for sid in movers), ZERO)
            goal_lots = int(goal / lot)  # 引擎的整口淨目標：往 0 截斷
            start_lots = int((frozen_total + start) / lot)
            low, high = sorted((start_lots, goal_lots))
            # 全成交、部分成交，或帳上本來就有偏差（超出起點與目標之間）
            owned = rng.choice((goal_lots, goal_lots, rng.randrange(low, high + 1),
                                rng.randrange(low - 3, high + 4))) * lot
            partial += owned != goal_lots * lot
            virtual = {sid: {self.INST: str(targets[sid] * price)} for sid in targets}
            before = json.dumps(instances, sort_keys=True)
            shares = di._shares_after_run(instances, virtual, {self.INST: price}, [], {self.INST: owned},
                                          lot_steps={self.INST: lot})
            self.assertEqual(json.dumps(instances, sort_keys=True), before)  # 純函式：不改輸入
            self.assertEqual(set(shares), set(movers))  # 凍結的策略不在重算範圍，份額一字不動
            total = frozen_total + sum((shares[sid].get(self.INST, ZERO) for sid in movers), ZERO)
            self.assertEqual(total, owned, (instances, virtual, owned, shares))
            for sid in movers:
                share = shares[sid].get(self.INST, ZERO)
                self.assertEqual(share % lot, 0, (sid, share, lot))  # 都是整口
                if di.is_flattening(instances[sid]):  # 平倉中的份額只會往 0 走，不變大、不翻向
                    exiting += 1
                    self.assertGreaterEqual(share * previous[sid], 0)
                    self.assertLessEqual(abs(share), abs(previous[sid]))
            again = di._shares_after_run(instances, virtual, {self.INST: price}, [], {self.INST: owned},
                                         lot_steps={self.INST: lot})
            self.assertEqual({sid: {k: D(v) for k, v in legs.items()} for sid, legs in again.items()},
                             {sid: {k: D(v) for k, v in legs.items()} for sid, legs in shares.items()})
            checked += 1
        self.assertGreater(checked, 2_500)
        self.assertGreater(partial, 500)
        self.assertGreater(exiting, 500)


if __name__ == "__main__":
    unittest.main()
