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
        return e, x, spot[pd.Timestamp("2025-01-01 08:00", tz="UTC")], spot[exp]

    def test_payoff_is_locked_except_exit_fees(self):
        fs, ff = C.SPOT_FEE + C.slip("BTC"), C.PERP_FEE + C.slip("BTC")
        for p in (50.0, 100.0, 300.0):
            e, _, s0, s1 = self._run(p)
            w = 1 - 0.98 * (fs + ff)
            n = 0.98 * w
            # 只有「到期賣現貨與交割費」按到期價計，會隨價格變動
            want = w + n * 0.20 * 86 / 365 - n * s1 / s0 * (C.DELIV_FEE + fs)
            self.assertAlmostEqual(float(e.iloc[-1]), want, places=6, msg=f"到期價 {p}")

    def test_entry_is_logged(self):
        x = self._run(120.0)[1]
        self.assertEqual([r[:3] for r in x["entries"]], [("BTC", "2025-01-01", "2025-03-28")])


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
