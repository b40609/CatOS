"""研究工具自測，不需要行情檔：python -m unittest tools.low_risk_study.selftest"""

from __future__ import annotations

import json
import tempfile
import unittest
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

from tools.low_risk_study import crypto as C
from tools.low_risk_study import lib
from tools.low_risk_study import options_parity as O


def _write(args) -> None:
    folder, k = args
    lib.TRIALS, lib.DATA = Path(folder) / "t.jsonl", Path(folder)
    with mock.patch.object(lib, "head_commit", return_value="x"):
        for i in range(25):
            lib.log_trial("X", {"k": k, "i": i}, "dev", {"pad": "字" * 200})


class LockedBasis(unittest.TestCase):
    """幣本位 1 倍：不管現貨怎麼走，到期拿回的都是進場時鎖住的美元金額。"""

    def _run(self, end_price: float):
        t = pd.date_range("2025-01-01 00:00", "2025-04-15 00:00", freq="4h", tz="UTC")
        exp = pd.Timestamp("2025-03-28 08:00", tz="UTC")
        spot = pd.Series(np.linspace(100.0, end_price, len(t)), index=t)
        left = np.clip((exp - t).total_seconds() / 86400, 0, None)
        fut = (spot * (1 + 0.20 * left / 365))[t <= exp]
        lend = pd.DataFrame({"lend_rate": 0.0}, index=pd.date_range("2024-12-01", "2025-05-01", freq="1h", tz="UTC"))
        with mock.patch.object(C, "spot_close", return_value=spot), \
                mock.patch.object(C, "dated", return_value={exp: fut}), \
                mock.patch.object(lib, "lending", return_value=lend):
            e, x = C.run_c4({"mode": "cm", "h": 0.02}, "2025-01-01", "2025-04-15", coins=("BTC",))
        return e, x

    def test_payoff_is_locked_including_exit_fees(self):
        fs, ff = C.SPOT_FEE + C.slip("BTC"), C.PERP_FEE + C.slip("BTC")
        for p in (50.0, 100.0, 300.0):
            e = self._run(p)[0]
            w = 1 - 0.98 * (fs + ff)
            n = 0.98 * w
            out = n * (1 + 0.20 * 86 / 365)  # 到期手上的幣固定值這麼多美元，出場費也按它計
            want = w - n + out * (1 - C.DELIV_FEE - fs)
            self.assertAlmostEqual(float(e.iloc[-1]), want, places=6, msg=f"到期價 {p}")

    def test_entry_is_logged(self):
        x = self._run(120.0)[1]
        self.assertEqual([r[:3] for r in x["entries"]], [("BTC", "2025-01-01", "2025-03-28")])


class StalePrint(unittest.TestCase):
    """冷門合約單一根假價差：原規則會進場，保守成交不會。"""

    def test_confirm_ignores_one_bar_spike(self):
        t = pd.date_range("2025-01-01 00:00", "2025-02-01 00:00", freq="4h", tz="UTC")
        exp = pd.Timestamp("2025-03-28 08:00", tz="UTC")
        spot = pd.Series(100.0, index=t)
        fut = spot.copy()
        fut[pd.Timestamp("2025-01-10 08:00", tz="UTC")] = 103.0
        lend = pd.DataFrame({"lend_rate": 0.0}, index=pd.date_range("2024-12-01", "2025-05-01", freq="1h", tz="UTC"))
        with mock.patch.object(C, "spot_close", return_value=spot), \
                mock.patch.object(C, "dated", return_value={exp: fut}), \
                mock.patch.object(lib, "lending", return_value=lend):
            n = [C.run_c4({"mode": "cm", "h": 0.02}, "2025-01-01", "2025-02-01", coins=("BTC",), confirm=c)[1]["trades"]
                 for c in (False, True)]
        self.assertEqual(n, [1, 0])


class Carry(unittest.TestCase):
    """單幣種保證金：現貨不能替空單補保證金，漲過強平線就真的斷倉。"""

    def _run(self, lev: float, top: float):
        t = pd.date_range("2025-01-01", periods=60, freq="4h", tz="UTC")
        px = pd.Series(np.r_[np.full(10, 100.0), np.linspace(100, top, 40), np.full(10, top)], index=t)
        d = pd.DataFrame({"s": px, "p": px, "ph": px, "pl": px, "f": 0.0, "idle": 0.0})
        lend = pd.DataFrame({"lend_rate": 0.0}, index=pd.date_range("2024-12-01", "2025-02-01", freq="1h", tz="UTC"))
        with mock.patch.object(C, "pair", return_value=d), mock.patch.object(lib, "lending", return_value=lend):
            return C.carry_leg("BTC", "2025-01-01", "2025-02-01", n_days=1, hurdle=0.0, lev=lev, always=True)

    def test_high_leverage_is_liquidated_and_costs_money(self):
        e, x = self._run(0.90, 115.0)
        self.assertGreaterEqual(x["liquidations"], 1)
        self.assertLess(float(e.iloc[-1]), 0.99)

    def test_catos_sizing_survives_the_same_move(self):
        self.assertEqual(self._run(0.60, 115.0)[1]["liquidations"], 0)


class Metrics(unittest.TestCase):
    def test_flat_deposit_has_no_excess(self):
        i = pd.date_range("2020-01-01", "2022-01-01", freq="D")
        m = lib.metrics(lib.flat_bench(i, 0.017), lib.flat_bench(i, 0.017))
        self.assertEqual((m["excess_pct"], m["sharpe_excess"]), (0.0, 0.0))

    def test_bar_drawdown_sees_what_daily_misses(self):
        t = pd.date_range("2025-01-01", periods=12, freq="4h", tz="UTC")
        e = pd.Series([1, 1, .9, 1, 1, 1, 1, 1, 1, 1, 1, 1], index=t, dtype=float)
        self.assertEqual((lib.max_dd_pct(C.daily(e)), lib.max_dd_pct(e)), (0.0, 10.0))


class Parity(unittest.TestCase):
    def test_parse_both_venues(self):
        self.assertEqual(O.parse("BTC-USD-270326-50000-C"), O.parse("BTC-26MAR27-50000-C"))

    def test_fair_quotes_have_no_edge_and_mispricing_is_found(self):
        exp, f, k = pd.Timestamp("2027-03-26 08:00", tz="UTC"), 100.0, 100.0
        fair = pd.DataFrame({"Cb": [0.05], "Ca": [0.05], "Pb": [0.05], "Pa": [0.05]},
                            index=pd.MultiIndex.from_tuples([(exp, k)]))
        self.assertTrue((O.parity(fair, {exp: (f, f)})["edge"] < 0).all())
        cheap = fair.assign(Ca=0.04, Cb=0.04)  # 買權便宜 1%：A 方向應該賺 1% 減成本
        e = O.parity(cheap, {exp: (f, f)}).set_index("side")["edge"]
        self.assertAlmostEqual(e["A"], 0.01 - 2 * O.OPT_FEE - O.FUT_FEE, places=9)


class TrialLog(unittest.TestCase):
    def test_parallel_writes_keep_every_line(self):
        with tempfile.TemporaryDirectory() as d:
            with ProcessPoolExecutor(4) as ex:
                list(ex.map(_write, [(d, k) for k in range(4)]))
            rows = [json.loads(x) for x in (Path(d) / "t.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len({(r["params"]["k"], r["params"]["i"]) for r in rows}), 100)


if __name__ == "__main__":
    unittest.main()
