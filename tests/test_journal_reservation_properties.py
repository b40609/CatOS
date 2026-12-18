"""單策略帳本的不變量：額度保留不超預算、重送冪等、內容不符就隔離、重啟後先對帳。

只用暫存 SQLite 與合成證據（沿用 test_journal 的建置函式）。期望值來自一個幾行的參考模型：
保留額只在「有目標、沒過期、閘門開著、目標不等於部位、總額放得下」時增加，其餘不動。
"""

import random
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from test_ipc import STEP, config
from test_journal import input_for, prepare_and_commit, proof, result_for

from catos.journal import FixtureDecision, Journal, ReplayConflict

D = Decimal
SEED = 20261209
BUDGET = D("100")


class ReservationBudget(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))) / "state.sqlite3"
        self.journal = None

    def tearDown(self):
        if self.journal is not None:
            self.journal.close()

    def _open(self):
        if self.journal is not None:
            self.journal.close()
        self.journal = Journal(self.path, "fake-account", BUDGET)
        self.journal.register("bot", config())

    def test_reserved_total_follows_the_reference_model_and_never_exceeds_the_budget(self):
        rng = random.Random(SEED)
        reserved_cases = refused_cases = restarts = 0
        for case in range(8):
            self.path = self.path.with_name(f"state-{case}.sqlite3")
            self.journal = None
            self._open()
            self.journal.reconcile("bot", proof(0))
            prepare_and_commit(self.journal, 0)
            prepare_and_commit(self.journal, 1)
            reference, ready, receipts = D("0"), True, {}
            for index in range(2, 2 + rng.randrange(6, 14)):
                if rng.random() < 0.15:  # 重啟：帳還在，但新程序要先對帳才放行
                    self._open()
                    ready = False
                    restarts += 1
                    self.assertEqual(self.journal.total_reserved(), reference)
                if not ready and rng.random() < 0.5:
                    self.journal.reconcile("bot", proof(self.journal.snapshot("bot")["revision"]))
                    ready = True
                target = rng.choice((None, D("0"), D("1"), D("2"), D("3")))
                amount = D(rng.randrange(0, 6_000)) / 100
                fixture = FixtureDecision(True, amount, "fixture_ok") if rng.random() < 0.8 else FixtureDecision()
                expired = rng.random() < 0.1
                checkpoint = self.journal.snapshot("bot")["checkpoint"]
                receipt = prepare_and_commit(self.journal, index, target=target, fixture=fixture,
                                             now_ms=(index + 2) * STEP if expired else None)
                if target is None:
                    expected = ("NO_INTENT", D("0"))
                elif expired:
                    expected = ("EXPIRED", D("0"))
                elif not ready:
                    expected = ("REJECTED", D("0"))
                elif target == 0:  # 合成帳戶的部位固定是 0
                    expected = ("NO_CHANGE", D("0"))
                elif not fixture.reserve or reference + amount > BUDGET:
                    expected = ("REJECTED", D("0"))
                else:
                    expected = ("RESERVED_SIMULATION", amount)
                    reference += amount
                self.assertEqual((receipt.disposition, receipt.reservation), expected, (case, index))
                self.assertEqual(self.journal.total_reserved(), reference)
                self.assertLessEqual(self.journal.total_reserved(), BUDGET)
                reserved_cases += expected[0] == "RESERVED_SIMULATION"
                refused_cases += expected[0] == "REJECTED"
                receipts[index] = (checkpoint, target, receipt)
                # 同一筆再送一次：回同一張回執、標成重送，帳上一分不動
                before = self.journal.snapshot("bot")["revision"]
                again = self.journal.commit_result("bot", result_for(checkpoint, index, target=target), FixtureDecision(),
                                                   (index + 1) * STEP)
                self.assertTrue(again.replayed)
                self.assertEqual((again.disposition, again.reservation, again.intent_key),
                                 (receipt.disposition, receipt.reservation, receipt.intent_key))
                self.assertEqual(self.journal.snapshot("bot")["revision"], before)
                self.assertEqual(self.journal.total_reserved(), reference)
            # 同一個序號換了內容：整個 Bot 隔離，之後什麼都不收
            index, (checkpoint, target, _receipt) = rng.choice(sorted(receipts.items()))
            other = D("7") if target != D("7") else D("8")
            with self.assertRaises(ReplayConflict):
                self.journal.commit_result("bot", result_for(checkpoint, index, target=other), FixtureDecision(),
                                           (index + 1) * STEP)
            self.assertTrue(self.journal.snapshot("bot")["isolated"])
            last = max(receipts) + 1
            with self.assertRaises(ReplayConflict):
                self.journal.prepare("bot", last + 1, input_for(last), (last + 2) * STEP)
            self.assertEqual(self.journal.total_reserved(), reference)
            self.journal.close()
            self.journal = None
        self.assertGreater(reserved_cases, 8)
        self.assertGreater(refused_cases, 8)
        self.assertGreater(restarts, 3)


if __name__ == "__main__":
    unittest.main()
