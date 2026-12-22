"""Unit tests for tools/portfolio_soak_guard.py and PersistentFakeOkxSender."""

from __future__ import annotations

import contextlib
import http.server
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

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

    def test_implementation_shortfall_tracks_fill_window_and_ref_slippage(self):
        fill_dt = datetime(2026, 12, 6, 8, 5, 30, tzinfo=TPE).astimezone(UTC)
        inst, _ = _healthy_payloads(day="2026-12-06", run_ts=fill_dt.strftime("%Y-%m-%dT%H:%M:%SZ"))
        orders = inst["recent_orders"]
        marks = {"BTC-USDT-SWAP": "60300"}  # 50 bps away from 60000

        near = guard.compute_implementation_shortfall(
            orders, marks, today_taipei="2026-12-06", now_utc=fill_dt + timedelta(minutes=8)
        )
        self.assertEqual(near["measured_after_fill_minutes"], 8.0)
        self.assertTrue(near["is_near_fill_window"])
        self.assertEqual(near["mark_gap_note"], "near_fill_window")
        self.assertIsNone(near["exec_slippage_bps"])
        self.assertEqual(near["exec_slippage_note"], "ledger_has_no_decision_ref_px")

        late = guard.compute_implementation_shortfall(
            orders, marks, today_taipei="2026-12-06", now_utc=fill_dt + timedelta(minutes=60)
        )
        self.assertEqual(late["measured_after_fill_minutes"], 60.0)
        self.assertFalse(late["is_near_fill_window"])
        self.assertEqual(late["mark_gap_note"], "measured_after_15m_includes_intraday_drift")
        self.assertEqual(late["time_invariant_metrics"], near["time_invariant_metrics"])

        # Order with ref_px reports true signed execution slippage independent of later marks
        orders_with_ref = [dict(o) for o in orders]
        orders_with_ref[1]["ref_px"] = "60060"  # sell at 60000 vs ref 60060 -> ~9.99 bps unfavorable slippage
        with_ref = guard.compute_implementation_shortfall(
            orders_with_ref, marks, today_taipei="2026-12-06", now_utc=fill_dt + timedelta(minutes=60)
        )
        self.assertIsNotNone(with_ref["exec_slippage_bps"])
        self.assertAlmostEqual(float(with_ref["exec_slippage_bps"]), 9.99, delta=0.05)

    def test_autostart_refuses_to_kill_non_catos_port_owner(self):
        class _DummyHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = b'{"hello":"other_service"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):
                return

        server = http.server.HTTPServer(("127.0.0.1", 0), _DummyHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                res = guard._autostart_server(REPO, Path(td), f"http://127.0.0.1:{port}", wait_timeout_s=3.0)
                self.assertFalse(res["ok"])
                self.assertEqual(res["reason"], "port_occupied_by_non_catos")
            # Confirm the non-CatOS server is still alive and serving
            alive = guard._http_get_json(f"http://127.0.0.1:{port}/ping", timeout=2.0)
            self.assertEqual(alive, {"hello": "other_service"})
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)

    def test_autostart_real_pythonw_launches_isolated_catos_server(self):
        pythonw = REPO / ".venv" / "Scripts" / "pythonw.exe"
        exe = pythonw if pythonw.is_file() else Path(sys.executable)
        port = e2e._pick_free_port()
        base_url = f"http://127.0.0.1:{port}"
        pid: int | None = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work_dir = root / "isolated_work"
            work_dir.mkdir(parents=True, exist_ok=True)
            cmd = [str(exe), "-B", str(TOOLS / "catos_e2e_accept.py"), "--serve-isolated", str(work_dir), str(port)]
            try:
                res = guard._autostart_server(
                    REPO,
                    root / "state",
                    base_url,
                    launch_cmd=cmd,
                    wait_timeout_s=25.0,
                )
                pid = res.get("pid")
                self.assertTrue(res["ok"], f"real pythonw autostart failed: {res}")
                self.assertIsInstance(pid, int)
                self.assertGreater(pid, 0)
                self.assertEqual(res["version"].get("contract"), "catos.workspace.v1")
                if pythonw.is_file():
                    self.assertTrue(str(res.get("exe", "")).lower().endswith("pythonw.exe"))
            finally:
                if pid:
                    if sys.platform == "win32":
                        subprocess.run(
                            ["taskkill", "/PID", str(pid), "/T", "/F"],
                            capture_output=True,
                            check=False,
                        )
                    else:
                        with contextlib.suppress(OSError):
                            os.kill(pid, signal.SIGTERM)

    def test_task_install_command_and_verify_chain_cli(self):
        fixed_utc = datetime(2026, 12, 10, 18, 30, tzinfo=UTC)  # 2026-12-11 02:30 Taipei
        cmd_i = guard.build_task_install_command(
            repo=REPO,
            logon_type="interactive",
            interval_minutes=10,
            now_utc=fixed_utc,
        )
        self.assertIn("LogonType Interactive", cmd_i)
        self.assertIn("AtLogOn -User $env:USERNAME", cmd_i)
        self.assertIn("pythonw.exe", cmd_i)
        self.assertIn("--once --soak-start-day 2026-12-11'", cmd_i)

        cmd_s = guard.build_task_install_command(
            repo=REPO,
            logon_type="s4u",
            interval_minutes=10,
            soak_start_day="2026-12-20",
        )
        self.assertIn("LogonType S4U", cmd_s)
        self.assertIn("AtStartup", cmd_s)
        self.assertIn("-RunLevel Limited", cmd_s)
        self.assertNotIn("Highest", cmd_s)
        self.assertIn("--once --soak-start-day 2026-12-20'", cmd_s)

        with tempfile.TemporaryDirectory() as td:
            att = Path(td) / "soak.jsonl"
            guard.append_attestation(att, {"taipei_day": "2026-12-06", "all_passed": True})
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = guard.main(["--verify-chain", "--attestations", str(att)])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["rows"], 1)

            att.write_text(att.read_text(encoding="utf-8").replace("true", "false", 1), encoding="utf-8")
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = guard.main(["--verify-chain", "--attestations", str(att)])
            self.assertEqual(rc2, 2)
            self.assertFalse(json.loads(buf2.getvalue())["ok"])

    def test_verify_chain_rejects_corrupted_truncated_garbage_and_empty_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            # 1. Missing file -> CLI fails honestly as empty_no_evidence (while allow_empty=True stays ok for day-0)
            missing = root / "missing.jsonl"
            ok_day0, errs_day0 = guard.verify_attestation_chain(missing, allow_empty=True)
            self.assertTrue(ok_day0, errs_day0)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = guard.main(["--verify-chain", "--attestations", str(missing)])
            self.assertEqual(rc, 2)
            out = json.loads(buf.getvalue())
            self.assertFalse(out["ok"])
            self.assertTrue(out["empty"])
            self.assertEqual(out["status"], "empty_no_evidence")

            # 2. Empty file -> CLI fails as empty_no_evidence
            empty_f = root / "empty.jsonl"
            empty_f.write_text("\n   \n", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = guard.main(["--verify-chain", "--attestations", str(empty_f)])
            self.assertEqual(rc, 2)
            self.assertEqual(json.loads(buf.getvalue())["status"], "empty_no_evidence")

            # 3. Truncated last line (B1 reproduction) -> MUST fail in both verify_attestation_chain & CLI
            trunc = root / "trunc.jsonl"
            guard.append_attestation(trunc, {"taipei_day": "2026-12-06", "all_passed": True})
            guard.append_attestation(trunc, {"taipei_day": "2026-12-07", "all_passed": True})
            with trunc.open("a", encoding="utf-8") as fh:
                fh.write('{"taipei_day": "2026-12-08", "all_pass')
            ok_t, errs_t = guard.verify_attestation_chain(trunc, allow_empty=True)
            self.assertFalse(ok_t)
            self.assertTrue(any("line 3: unparseable JSON" in e for e in errs_t), errs_t)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = guard.main(["--verify-chain", "--attestations", str(trunc)])
            self.assertEqual(rc, 2)
            out = json.loads(buf.getvalue())
            self.assertFalse(out["ok"])
            self.assertEqual(out["status"], "corrupted")
            self.assertEqual(out["unparseable_lines"], 1)

            # 4. All-garbage file & non-object JSON line -> MUST fail
            garbage = root / "garbage.jsonl"
            garbage.write_text("not json at all\n[1, 2, 3]\n", encoding="utf-8")
            ok_g, errs_g = guard.verify_attestation_chain(garbage, allow_empty=True)
            self.assertFalse(ok_g)
            self.assertEqual(len(errs_g), 2)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = guard.main(["--verify-chain", "--attestations", str(garbage)])
            self.assertEqual(rc, 2)
            out = json.loads(buf.getvalue())
            self.assertFalse(out["ok"])
            self.assertEqual(out["unparseable_lines"], 2)

            # 5. Also verify limit_px alone is NOT treated as decision ref_px slippage
            fill_dt = datetime(2026, 12, 6, 8, 5, 30, tzinfo=TPE).astimezone(UTC)
            inst, _ = _healthy_payloads(day="2026-12-06", run_ts=fill_dt.strftime("%Y-%m-%dT%H:%M:%SZ"))
            orders_limit_only = [dict(o) for o in inst["recent_orders"]]
            orders_limit_only[1]["limit_px"] = "60500"
            sf = guard.compute_implementation_shortfall(
                orders_limit_only, {"BTC-USDT-SWAP": "60000"}, today_taipei="2026-12-06", now_utc=fill_dt + timedelta(minutes=5)
            )
            self.assertIsNone(sf["exec_slippage_bps"])

    def test_install_task_soak_start_day_defaults_to_taipei_today_and_never_touches_real_scheduler(self):
        recorded_cmds: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            recorded_cmds.append(list(cmd))
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=f"{guard.TASK_NAME}|Interactive|Ready\n",
                stderr="",
            )

        # 1) install_scheduled_task 未傳 soak_start_day 時，寫入執行當下台北日期（跨 UTC 午夜亦準確換算）
        fixed_utc = datetime(2026, 12, 14, 17, 0, tzinfo=UTC)  # 台北 2026-12-15 01:00
        res_default = guard.install_scheduled_task(
            repo=REPO,
            logon_type="interactive",
            interval_minutes=10,
            now_utc=fixed_utc,
            run_cmd=fake_run,
        )
        self.assertTrue(res_default["ok"])
        self.assertEqual(res_default["soak_start_day"], "2026-12-15")
        self.assertEqual(len(recorded_cmds), 1)
        self.assertIn("--once --soak-start-day 2026-12-15'", recorded_cmds[0][-1])
        self.assertIn("--once --soak-start-day 2026-12-15'", res_default["admin_s4u_upgrade_command"])

        # 2) CLI --install-task --soak-start-day 明確指定日期（全程 mock subprocess.run，絕不註冊真實排程）
        recorded_cmds.clear()
        with mock.patch.object(guard.subprocess, "run", side_effect=fake_run):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = guard.main(["--install-task", "--soak-start-day", "2026-12-19"])
        self.assertEqual(rc, 0)
        cli_out = json.loads(buf.getvalue())
        self.assertTrue(cli_out["ok"])
        self.assertEqual(cli_out["soak_start_day"], "2026-12-19")
        self.assertEqual(len(recorded_cmds), 1)
        self.assertIn("--once --soak-start-day 2026-12-19'", recorded_cmds[0][-1])

        # 3) 非法日期與注入字串一律拒絕，且不會呼叫 PowerShell
        recorded_cmds.clear()
        for bad in ("", "2026-2-3", "2026-13-01", "2026/12/10", "2026-12-10'; whoami"):
            with self.assertRaises(ValueError):
                guard.build_task_install_command(repo=REPO, soak_start_day=bad)
            with (
                mock.patch.object(guard.subprocess, "run", side_effect=fake_run),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as ctx,
            ):
                guard.main(["--install-task", "--soak-start-day", bad])
            self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(recorded_cmds, [])


if __name__ == "__main__":
    unittest.main()
