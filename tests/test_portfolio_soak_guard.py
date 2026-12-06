"""Unit tests for tools/portfolio_soak_guard.py and PersistentFakeOkxSender."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "tools"
for _p in (str(REPO), str(TOOLS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import catos_e2e_accept as e2e
import portfolio_soak_guard as guard

TPE = timezone(timedelta(hours=8))


def _healthy_payloads(
    *,
    day: str = "2026-12-06",
    run_ts: str = "2026-12-06T00:05:12Z",
    mon_ts: str = "2026-12-06T00:12:00Z",
    mult: str = "1.0",
    ok: bool = True,
    last_day: str | None = None,
    attempts_today: int = 0,
    fee_usdt: str = "1.50",
    order_px: str = "60000",
    order_qty: str = "0.1",
    mismatch: bool = False,
) -> tuple[dict, dict]:
    eff_last_day = day if last_day is None else last_day
    okx_btc = "-0.20" if mismatch else "-0.30"
    inst = {
        "scheduler": {
            "enabled": True,
            "thread_alive": True,
            "last_auto_run_day": eff_last_day,
            "last_result": {"ts": run_ts, "trigger": "daily", "ok": ok, "planned": 2, "executed": 4, "halt_reason": ""},
            "error": None if ok else "broker_down",
            "attempts_today": attempts_today,
            "max_attempts": 4,
            "last_monitor_at": mon_ts,
        },
        "account": {
            "ts": mon_ts,
            "equity_usdt": "65000.00",
            "avail_usdt": "47000.00",
            "positions": [{"inst_id": "BTC-USDT-SWAP", "qty": okx_btc}],
            "pending_orders": [],
            "marks": {"BTC-USDT-SWAP": "60000"},
        },
        "instances": [
            {"strategy_id": "core_tsmom_1d", "state": "running", "multiplier": mult, "last_qty": {"BTC-USDT-SWAP": "-0.20"}},
            {"strategy_id": "donchian_ens_9", "state": "running", "multiplier": mult, "last_qty": {}},
            {"strategy_id": "xsmom_14d_stagger7", "state": "running", "multiplier": mult, "last_qty": {"BTC-USDT-SWAP": "-0.10"}},
            {"strategy_id": "carry_3_spot_swap", "state": "stopped", "multiplier": "1", "last_qty": {}},
        ],
        "recent_orders": [
            {
                "cl_ord_id": "mkr001",
                "ts_utc": run_ts,
                "inst_id": "BTC-USDT-SWAP",
                "side": "sell",
                "order_type": "post_only",
                "filled_qty": "0",
                "avg_px": "0",
                "fee_usdt": "0",
                "state": "CANCELED",
            },
            {
                "cl_ord_id": "chs001",
                "ts_utc": run_ts,
                "inst_id": "BTC-USDT-SWAP",
                "side": "sell",
                "order_type": "market",
                "filled_qty": order_qty,
                "avg_px": order_px,
                "fee_usdt": fee_usdt,
                "state": "FILLED",
            },
        ],
        "kill_switch_engaged": False,
        "disaster_latched": False,
        "live_locked": True,
    }
    hist = {"owned_positions": {"BTC-USDT-SWAP": "-0.30"}, "orders": inst["recent_orders"]}
    return inst, hist


class PortfolioSoakGuardTests(unittest.TestCase):
    def _silent(self, title: str, body: str) -> dict:
        return {"ok": True, "detail": "mock"}

    def test_dev_pause_lock_prevents_autostart_and_alerts_until_expired(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pause_path = root / "dev-pause.lock"
            now = datetime(2026, 12, 6, 8, 15, tzinfo=TPE).astimezone(UTC)
            pause_path.write_text(
                json.dumps({"until_utc": (now + timedelta(minutes=20)).isoformat(), "note": "frontend_rebuild"}),
                encoding="utf-8",
            )
            autostart_called = []

            def broken_fetch(_url):
                raise ConnectionRefusedError("down")

            res = guard.run_once(
                state_dir=root / "state",
                attestations_path=root / "soak.jsonl",
                dev_pause_path=pause_path,
                now_utc=now,
                fetch_json=broken_fetch,
                autostart_fn=lambda: autostart_called.append(1) or {"ok": True},
                local_notify=self._silent,
                remote_notify=self._silent,
            )
            self.assertEqual(res["status"], "maintenance_paused")
            self.assertEqual(autostart_called, [])
            self.assertEqual(res["findings"], [])

    def test_retry_grace_window_does_not_false_alarm_before_0905(self):
        inst, hist = _healthy_payloads(
            day="2026-12-06",
            last_day="2026-12-05",
            mon_ts="2026-12-06T00:12:00Z",
            attempts_today=1,
            ok=False,
        )
        now = datetime(2026, 12, 6, 8, 15, tzinfo=TPE).astimezone(UTC)
        ev = guard.evaluate_invariants(inst, hist, now_utc=now)
        self.assertEqual(ev["window_state"], "retry_window_waiting")
        self.assertTrue(ev["invariants"]["1_daily_run_ok"]["passed"])

        # After 09:05 Taipei it must fail honestly
        late = datetime(2026, 12, 6, 9, 10, tzinfo=TPE).astimezone(UTC)
        inst["scheduler"]["last_monitor_at"] = late.strftime("%Y-%m-%dT%H:%M:%SZ")
        ev_late = guard.evaluate_invariants(inst, hist, now_utc=late)
        self.assertEqual(ev_late["window_state"], "daily_missed_or_failed")
        self.assertFalse(ev_late["invariants"]["1_daily_run_ok"]["passed"])

    def test_sleep_delayed_catchup_is_honestly_recorded(self):
        # PC woke from sleep at 09:35 Taipei (90 minutes after 08:05)
        run_dt = datetime(2026, 12, 6, 9, 35, tzinfo=TPE).astimezone(UTC)
        inst, hist = _healthy_payloads(
            day="2026-12-06",
            run_ts=run_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            mon_ts=(run_dt + timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        ev = guard.evaluate_invariants(inst, hist, now_utc=run_dt + timedelta(minutes=3))
        self.assertTrue(ev["all_passed"])
        self.assertTrue(ev["delayed_catchup"])
        self.assertAlmostEqual(ev["delay_minutes"], 90.0, delta=0.1)

    def test_three_way_mismatch_and_fee_anomaly_both_fail_invariants(self):
        inst, hist = _healthy_payloads(mismatch=True, fee_usdt="15.0")  # 15 / (0.1 * 60000) = 25 bps > 15 bps limit
        now = datetime(2026, 12, 6, 8, 15, tzinfo=TPE).astimezone(UTC)
        ev = guard.evaluate_invariants(inst, hist, now_utc=now)
        self.assertFalse(ev["all_passed"])
        self.assertFalse(ev["invariants"]["2_reconcile_exact"]["passed"])
        self.assertFalse(ev["invariants"]["6_implementation_shortfall"]["passed"])
        self.assertEqual(Decimal(ev["invariants"]["6_implementation_shortfall"]["avg_fee_bps"]), Decimal("25.00"))

    def test_hash_chained_attestations_and_one_time_1_5x_promotion_push(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            att_path = root / "soak_attestations.jsonl"
            state_dir = root / "state"
            sent: list[tuple[str, str]] = []

            def rec_notify(title: str, body: str) -> dict:
                sent.append((title, body))
                return {"ok": True, "detail": "mock"}

            # Simulate 3 clean daily runs: 2026-12-06, 2026-12-07, 2026-12-08 at 1.0x
            for day in ("2026-12-06", "2026-12-07", "2026-12-08"):
                run_dt = datetime.strptime(f"{day} 08:05:30", "%Y-%m-%d %H:%M:%S").replace(tzinfo=TPE).astimezone(UTC)
                now_dt = run_dt + timedelta(minutes=8)
                inst, hist = _healthy_payloads(
                    day=day,
                    run_ts=run_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    mon_ts=(now_dt - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    mult="1.0",
                )

                def _fetch(url: str, _inst=inst, _hist=hist):
                    if url.endswith("/version"):
                        return {"contract": "catos.workspace.v1"}
                    if url.endswith("/instances"):
                        return _inst
                    return _hist

                res = guard.run_once(
                    state_dir=state_dir,
                    attestations_path=att_path,
                    dev_pause_path=root / "none.lock",
                    now_utc=now_dt,
                    allow_autostart=False,
                    fetch_json=_fetch,
                    local_notify=self._silent,
                    remote_notify=rec_notify,
                )
                self.assertEqual(res["status"], "ok")
                self.assertTrue(res["attestation_written"])
                self.assertTrue(res["attestation_chain_ok"])

            ok_chain, errs = guard.verify_attestation_chain(att_path)
            self.assertTrue(ok_chain, errs)
            self.assertEqual(len(guard.load_attestations(att_path)), 3)
            # Promotion to 1.5x should fire exactly once on 2026-12-08
            promo_msgs = [b for t, b in sent if t == guard.PROMO_TITLE]
            self.assertEqual(len(promo_msgs), 1)
            self.assertIn("1.5x", promo_msgs[0])

            # Re-running same day is idempotent: no duplicate attestation, no duplicate promotion push
            res_dup = guard.run_once(
                state_dir=state_dir,
                attestations_path=att_path,
                dev_pause_path=root / "none.lock",
                now_utc=now_dt + timedelta(minutes=10),
                allow_autostart=False,
                fetch_json=_fetch,
                local_notify=self._silent,
                remote_notify=rec_notify,
            )
            self.assertFalse(res_dup["attestation_written"])
            self.assertEqual(len([b for t, b in sent if t == guard.PROMO_TITLE]), 1)

            # Tampering with a line must fail chain verification
            raw = att_path.read_text(encoding="utf-8").replace("65000.00", "99999.00", 1)
            att_path.write_text(raw, encoding="utf-8")
            ok_tamper, tamper_errs = guard.verify_attestation_chain(att_path)
            self.assertFalse(ok_tamper)
            self.assertTrue(tamper_errs)

    def test_autostart_recovers_down_server_and_enforces_24h_cap(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state_dir = root / "state"
            att_path = root / "soak.jsonl"
            now = datetime(2026, 12, 6, 8, 15, tzinfo=TPE).astimezone(UTC)
            inst, hist = _healthy_payloads(day="2026-12-06", mon_ts="2026-12-06T00:14:00Z")
            alive = {"up": False}
            starts = []

            def _fetch(url: str):
                if not alive["up"]:
                    raise ConnectionRefusedError("8770 down")
                if url.endswith("/version"):
                    return {"contract": "catos.workspace.v1"}
                if url.endswith("/instances"):
                    return inst
                return hist

            def _start():
                starts.append(1)
                alive["up"] = True
                return {"ok": True, "pid": 42424, "version": {"contract": "catos.workspace.v1"}}

            res = guard.run_once(
                state_dir=state_dir,
                attestations_path=att_path,
                dev_pause_path=root / "none.lock",
                now_utc=now,
                allow_autostart=True,
                fetch_json=_fetch,
                autostart_fn=_start,
                local_notify=self._silent,
                remote_notify=self._silent,
            )
            self.assertEqual(len(starts), 1)
            self.assertTrue(res["server_healthy"])
            self.assertEqual(res["status"], "ok")

            # Simulate 3 prior autostarts within 24h -> must refuse 4th and alert
            alive["up"] = False
            guard._record_autostart_attempt(state_dir, now - timedelta(hours=3), {"ok": True})
            guard._record_autostart_attempt(state_dir, now - timedelta(hours=2), {"ok": True})
            res_cap = guard.run_once(
                state_dir=state_dir,
                attestations_path=att_path,
                dev_pause_path=root / "none.lock",
                now_utc=now + timedelta(minutes=20),
                allow_autostart=True,
                fetch_json=_fetch,
                autostart_fn=_start,
                local_notify=self._silent,
                remote_notify=self._silent,
            )
            self.assertEqual(len(starts), 1)
            self.assertEqual(res_cap["status"], "problem")
            self.assertEqual(res_cap["findings"][0]["key"], "server_down_too_many_restarts")

    def test_persistent_fake_okx_sender_survives_reinstantiation(self):
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "fake_okx.json"
            s1 = e2e.PersistentFakeOkxSender(state_path)
            code, _ = s1.send(
                "POST",
                "/api/v5/trade/order",
                {"x-simulated-trading": "1"},
                json.dumps({"instId": "BTC-USDT-SWAP", "side": "buy", "sz": "5", "clOrdId": "ord1", "ordType": "market"}).encode(),
            )
            self.assertEqual(code, 200)
            # Brand-new instance reads persisted position back
            s2 = e2e.PersistentFakeOkxSender(state_path)
            code2, raw2 = s2.send("GET", "/api/v5/account/positions", {"x-simulated-trading": "1"}, b"")
            self.assertEqual(code2, 200)
            pos = json.loads(raw2.decode())["data"]
            self.assertEqual(len(pos), 1)
            self.assertEqual(pos[0]["instId"], "BTC-USDT-SWAP")
            self.assertEqual(pos[0]["pos"], "5")


if __name__ == "__main__":
    unittest.main()
