"""Isolated tests for localhost Demo Bot UI approval, preflight, launch, stop and revoke."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from catos import kill_switch, strategy_approvals
from catos.demo_bot_control import (
    REVOKE_CONFIRM_WORD,
    START_CONFIRM_WORD,
    next_decision_ms,
)
from catos.demo_bot_view import mount_demo_bot
from catos.okx_demo import DemoError

D = Decimal
BUILD = "b" * 64
REQ1 = "1" * 32
REQ2 = "2" * 32
REQ3 = "3" * 32


class FakeOkxClient:
    def __init__(
        self,
        *,
        uid="uid-test-1",
        acct_lv="2",
        pos_mode="net_mode",
        equity="5000",
        mark="90000",
        positions=None,
        pending_orders=None,
        pending_algos=None,
        inst_state="live",
        ct_val="0.01",
    ):
        self._uid = uid
        self._acct_lv = acct_lv
        self._pos_mode = pos_mode
        self._equity = D(equity)
        self._mark = D(mark)
        self._positions = positions or []
        self._pending_orders = pending_orders or []
        self._pending_algos = pending_algos or []
        self._inst_state = inst_state
        self._ct_val = D(ct_val)

    def account_config(self):
        return {
            "uid": self._uid,
            "acct_lv": self._acct_lv,
            "pos_mode": self._pos_mode,
            "role_type": "0",
            "perm": "read_only,trade",
            "label": "demo-test",
        }

    def instrument(self, inst_id):
        return {
            "inst_id": inst_id,
            "state": self._inst_state,
            "ct_val": self._ct_val,
            "tick_sz": D("0.1"),
            "lot_sz": D("1"),
            "min_sz": D("1"),
        }

    def account_snapshot(self):
        return {"usdt_eq": self._equity, "mgn_ratio": None}

    def positions(self):
        return list(self._positions)

    def pending_orders(self):
        return list(self._pending_orders)

    def pending_algos(self):
        return list(self._pending_algos)

    def mark_price(self, inst_id):
        return self._mark


class FakeProcess:
    def __init__(self, *, pid=99999, exit_code=None):
        self.pid = pid
        self._exit_code = exit_code

    def poll(self):
        return self._exit_code


def _write_run(
    root: Path,
    run_id: str,
    *,
    profile: dict,
    state="running",
    position="0",
    updated_ago_s=10,
    heartbeat_ago_s=10,
    stop_reason=None,
    approval_id="c" * 32,
):
    now = datetime.now(timezone.utc)
    d = root / run_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "created_at": (now - timedelta(minutes=10)).isoformat(),
                "mode": "okx-demo-bot",
                "approval_id": approval_id,
                "disaster_stop": "0.1",
                "starting_equity": "5000",
                "resumes": [],
                "profile": profile,
            }
        ),
        encoding="utf-8",
    )
    (d / "status.json").write_text(
        json.dumps(
            {
                "state": state,
                "bars": 366,
                "fills": 0,
                "last_bar_open_ms": 1796083200000,
                "position": position,
                "stop_reason": stop_reason,
                "updated_at": (now - timedelta(seconds=updated_ago_s)).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    if heartbeat_ago_s is not None:
        (d / "heartbeat.json").write_text(
            json.dumps({"time": (now - timedelta(seconds=heartbeat_ago_s)).isoformat(), "pid": 12345}),
            encoding="utf-8",
        )
    (d / "events.jsonl").write_text("", encoding="utf-8")
    return d


class DemoBotControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "demo-bot"
        self.root.mkdir(parents=True)
        self.approvals = self.base / "approvals.jsonl"
        self.kill = self.base / "kill-switch.jsonl"
        self.accounts = self.base / "accounts"
        self.fake_client = FakeOkxClient()
        self.current_build = BUILD
        self.launched: list[dict] = []
        self.launcher_behavior = "running"  # "running" | "starting" | "crash"
        self._build_app()

    def tearDown(self):
        self.temp.cleanup()

    def _build_app(self):
        self.app = FastAPI()

        def fake_launcher(**kwargs):
            self.launched.append(kwargs)
            if self.launcher_behavior == "crash":
                kwargs["log_path"].parent.mkdir(parents=True, exist_ok=True)
                kwargs["log_path"].write_text("沒有啟動：account_busy\n", encoding="utf-8")
                return FakeProcess(exit_code=1)
            if self.launcher_behavior == "running":
                profile = json.loads(Path(kwargs["profile_path"]).read_text(encoding="utf-8"))
                _write_run(self.root, "f" * 32, profile=profile, state="running", position="0")
                return FakeProcess(exit_code=None)
            return FakeProcess(exit_code=None)

        mount_demo_bot(
            self.app,
            root=self.root,
            loaded_build=BUILD,
            build_fn=lambda: self.current_build,
            approvals_path=self.approvals,
            kill_path=self.kill,
            accounts_dir=self.accounts,
            client_factory=lambda: (self.fake_client, "測試金鑰"),
            launcher=fake_launcher,
            handshake_timeout_s=0.35,
            poll_interval_s=0.05,
        )
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8770")

    def _headers(self, *, instance=None, build=None, origin="http://127.0.0.1:8770"):
        deployable = self.client.get("/api/workspace/demo-bot/deployable").json()
        hdrs = {
            "Content-Type": "application/json",
            "X-CatOS-Instance": instance if instance is not None else deployable["instance_id"],
            "X-CatOS-Build": build if build is not None else deployable["build_id"],
        }
        if origin is not None:
            hdrs["Origin"] = origin
        return hdrs

    def _donchian_profile(self):
        return strategy_approvals.load_profile(
            Path(__file__).resolve().parents[1] / "catos" / "deployment_profiles" / "donchian-breakout-15m-192-48.json"
        )

    def _core_tsmom_profile(self):
        return strategy_approvals.load_profile(
            Path(__file__).resolve().parents[1] / "catos" / "deployment_profiles" / "core-tsmom-1d-btc-5k.json"
        )

    def test_next_decision_ms_aligns_to_closed_bar_boundary(self):
        tf = 86_400_000
        last_open = 1_796_083_200_000  # 2026-12-01 00:00 UTC
        now = last_open + tf + 10_000_000  # inside 2026-12-02 UTC
        self.assertEqual(next_decision_ms("running", False, tf, last_open, now), last_open + 2 * tf)
        self.assertIsNone(next_decision_ms("running", True, tf, last_open, now))
        self.assertIsNone(next_decision_ms("stopped", False, tf, last_open, now))

    def test_deployable_lists_core_tsmom_and_donchian_without_touching_okx(self):
        def boom():
            raise AssertionError("deployable must never contact OKX")

        app = FastAPI()
        mount_demo_bot(
            app,
            root=self.root,
            loaded_build=BUILD,
            build_fn=lambda: BUILD,
            approvals_path=self.approvals,
            kill_path=self.kill,
            accounts_dir=self.accounts,
            client_factory=boom,
        )
        res = TestClient(app, base_url="http://127.0.0.1:8770").get("/api/workspace/demo-bot/deployable")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["contract"], "catos.demo-bot.v1")
        self.assertEqual(data["confirm_word"], START_CONFIRM_WORD)
        ids = [s["strategy_id"] for s in data["strategies"]]
        self.assertEqual(ids[0], "core-tsmom-1d")
        self.assertIn("donchian-breakout", ids)
        self.assertNotIn("tsmom-multi", ids)  # research-only EWMA strategy stays excluded

    def test_preflight_ready_then_approve_and_start_writes_chain_and_launches(self):
        profile = self._donchian_profile()
        pre = self.client.post(
            "/api/workspace/demo-bot/preflight",
            headers={"Content-Type": "application/json", "Origin": "http://127.0.0.1:8770"},
            json={"profile": profile, "disaster_stop_pct": "10"},
        )
        self.assertEqual(pre.status_code, 200, pre.text)
        body = pre.json()
        self.assertTrue(body["ready"])
        self.assertIsNotNone(body["preflight_token"])
        self.assertTrue(body["plan"]["approval_needed"])
        self.assertEqual(body["account"]["equity_usdt"], "5000")
        self.assertEqual(body["account"]["estimated_max_notional_usdt"], "900.00")
        # Read-only preflight must not create account lock/state files or approvals file.
        self.assertFalse(self.accounts.exists())
        self.assertFalse(self.approvals.exists())

        # Wrong confirmation word is rejected without consuming the token.
        bad = self.client.post(
            "/api/workspace/demo-bot/approve-and-start",
            headers=self._headers(),
            json={"request_id": REQ1, "preflight_token": body["preflight_token"], "confirm": "錯字"},
        )
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(bad.json()["detail"], "confirmation_required")
        self.assertEqual(self.launched, [])

        # Correct confirmation approves and launches.
        ok = self.client.post(
            "/api/workspace/demo-bot/approve-and-start",
            headers=self._headers(),
            json={"request_id": REQ1, "preflight_token": body["preflight_token"], "confirm": START_CONFIRM_WORD},
        )
        self.assertEqual(ok.status_code, 202, ok.text)
        started = ok.json()
        self.assertEqual(started["status"], "started")
        self.assertTrue(started["approval_created"])
        self.assertEqual(started["run_id"], "f" * 32)
        self.assertEqual(started["run_state"], "running")
        self.assertEqual(len(self.launched), 1)
        self.assertEqual(self.launched[0]["disaster_stop"], "10%")

        # Hash chain in approvals.jsonl is valid and contains the new approval.
        records = strategy_approvals.read_records(self.approvals)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["record_id"], started["approval_id"])

        # Same request_id is idempotent; different request_id with spent token is rejected.
        replay = self.client.post(
            "/api/workspace/demo-bot/approve-and-start",
            headers=self._headers(),
            json={"request_id": REQ1, "preflight_token": body["preflight_token"], "confirm": START_CONFIRM_WORD},
        )
        self.assertEqual(replay.status_code, 202)
        self.assertEqual(replay.json()["approval_id"], started["approval_id"])
        self.assertEqual(len(self.launched), 1)

        reused = self.client.post(
            "/api/workspace/demo-bot/approve-and-start",
            headers=self._headers(),
            json={"request_id": REQ2, "preflight_token": body["preflight_token"], "confirm": START_CONFIRM_WORD},
        )
        self.assertEqual(reused.status_code, 409)
        self.assertEqual(reused.json()["detail"], "preflight_expired_or_invalid")

    def test_preflight_before_stop_and_reenable_cannot_launch(self):
        from catos.demo_trial import Switch
        switch = Switch(self.accounts)
        self.fake_client.version = switch.change(False, "initial")["version"]
        pre = self.client.post("/api/workspace/demo-bot/preflight", headers=self._headers(),
                               json={"profile": self._donchian_profile(), "disaster_stop_pct": "10"})
        self.assertTrue(pre.json()["ready"])
        switch.change(False, switch.change(True)["version"])
        start = self.client.post("/api/workspace/demo-bot/approve-and-start", headers=self._headers(),
                                 json={"request_id": REQ1, "preflight_token": pre.json()["preflight_token"],
                                       "confirm": START_CONFIRM_WORD})
        self.assertEqual(start.status_code, 409)
        self.assertFalse(self.approvals.exists())
        self.assertFalse(self.launched)

    def test_existing_valid_approval_is_reused_without_duplicate_record(self):
        profile = self._donchian_profile()
        artifact, _ = strategy_approvals.deployment_identity(profile)
        existing = strategy_approvals.approve(
            strategy_id=profile["strategy_id"],
            version=profile["version"],
            sha256=artifact["sha256"],
            profile=profile,
            confirm=lambda _t, _w: True,
            path=self.approvals,
        )
        pre = self.client.post(
            "/api/workspace/demo-bot/preflight",
            headers={"Content-Type": "application/json"},
            json={"profile": profile, "disaster_stop_pct": "10"},
        ).json()
        self.assertTrue(pre["ready"])
        self.assertFalse(pre["plan"]["approval_needed"])
        self.assertEqual(pre["plan"]["existing_approval_id"], existing["record_id"])

        res = self.client.post(
            "/api/workspace/demo-bot/approve-and-start",
            headers=self._headers(),
            json={"request_id": REQ1, "preflight_token": pre["preflight_token"], "confirm": START_CONFIRM_WORD},
        )
        self.assertEqual(res.status_code, 202)
        self.assertFalse(res.json()["approval_created"])
        self.assertEqual(res.json()["approval_id"], existing["record_id"])
        self.assertEqual(len(strategy_approvals.read_records(self.approvals)), 1)

    def test_preflight_blocks_kill_switch_foreign_orders_running_bot_and_okx_error(self):
        profile = self._donchian_profile()

        # 1. Kill-Switch engaged
        kill_switch.engage(reason="test", actor="cli", path=self.kill)
        pre = self.client.post(
            "/api/workspace/demo-bot/preflight",
            headers={"Content-Type": "application/json"},
            json={"profile": profile, "disaster_stop_pct": "10"},
        ).json()
        self.assertFalse(pre["ready"])
        self.assertIsNone(pre["preflight_token"])
        self.assertTrue(any(c["id"] == "kill_switch" and c["status"] == "block" for c in pre["checks"]))
        kill_switch.clear(reason="ok", actor="cli", confirm=kill_switch.CONFIRM_WORD, path=self.kill)

        # 2. Foreign instrument position
        self.fake_client = FakeOkxClient(
            positions=[{"inst_id": "ETH-USDT-SWAP", "pos": D("1"), "mgn_mode": "cross", "avg_px": D("3000")}]
        )
        pre = self.client.post(
            "/api/workspace/demo-bot/preflight",
            headers={"Content-Type": "application/json"},
            json={"profile": profile, "disaster_stop_pct": "10"},
        ).json()
        self.assertFalse(pre["ready"])
        self.assertTrue(any(c["code"] == "foreign_positions_or_orders_in_account" for c in pre["blockers"]))

        # 3. Another running Bot
        self.fake_client = FakeOkxClient()
        _write_run(self.root, "a" * 32, profile=self._core_tsmom_profile(), state="running", position="0")
        pre = self.client.post(
            "/api/workspace/demo-bot/preflight",
            headers={"Content-Type": "application/json"},
            json={"profile": profile, "disaster_stop_pct": "10"},
        ).json()
        self.assertFalse(pre["ready"])
        self.assertEqual(pre["blocking_run_id"], "a" * 32)
        self.assertTrue(any(c["code"] == "another_bot_running" for c in pre["blockers"]))

        # 4. OKX connection error
        def failing_connect():
            raise DemoError("找不到金鑰檔")

        app = FastAPI()
        mount_demo_bot(
            app,
            root=self.base / "empty-runs",
            loaded_build=BUILD,
            build_fn=lambda: BUILD,
            approvals_path=self.approvals,
            kill_path=self.kill,
            accounts_dir=self.accounts,
            client_factory=failing_connect,
        )
        pre = TestClient(app, base_url="http://127.0.0.1:8770").post(
            "/api/workspace/demo-bot/preflight",
            headers={"Content-Type": "application/json"},
            json={"profile": profile, "disaster_stop_pct": "10"},
        ).json()
        self.assertFalse(pre["ready"])
        self.assertTrue(any(c["code"] == "okx_demo_unavailable" for c in pre["blockers"]))

    def test_security_guards_origin_instance_build_and_source_change(self):
        profile = self._donchian_profile()
        pre = self.client.post(
            "/api/workspace/demo-bot/preflight",
            headers={"Content-Type": "application/json"},
            json={"profile": profile, "disaster_stop_pct": "10"},
        ).json()
        token = pre["preflight_token"]

        # Cross-origin rejected
        r1 = self.client.post(
            "/api/workspace/demo-bot/approve-and-start",
            headers=self._headers(origin="https://evil.example"),
            json={"request_id": REQ1, "preflight_token": token, "confirm": START_CONFIRM_WORD},
        )
        self.assertEqual(r1.status_code, 403)

        # Wrong instance rejected
        r2 = self.client.post(
            "/api/workspace/demo-bot/approve-and-start",
            headers=self._headers(instance="0" * 32),
            json={"request_id": REQ1, "preflight_token": token, "confirm": START_CONFIRM_WORD},
        )
        self.assertEqual(r2.status_code, 409)
        self.assertEqual(r2.json()["detail"], "service_instance_mismatch")

        # Source changed on disk before commit
        self.current_build = "e" * 64
        r3 = self.client.post(
            "/api/workspace/demo-bot/approve-and-start",
            headers=self._headers(),
            json={"request_id": REQ1, "preflight_token": token, "confirm": START_CONFIRM_WORD},
        )
        self.assertEqual(r3.status_code, 409)
        self.assertEqual(r3.json()["detail"], "source_changed_restart_required")

    def test_crash_during_handshake_surfaces_reason_and_log_tail(self):
        self.launcher_behavior = "crash"
        profile = self._donchian_profile()
        pre = self.client.post(
            "/api/workspace/demo-bot/preflight",
            headers={"Content-Type": "application/json"},
            json={"profile": profile, "disaster_stop_pct": "10"},
        ).json()
        res = self.client.post(
            "/api/workspace/demo-bot/approve-and-start",
            headers=self._headers(),
            json={"request_id": REQ1, "preflight_token": pre["preflight_token"], "confirm": START_CONFIRM_WORD},
        )
        self.assertEqual(res.status_code, 409)
        body = res.json()
        self.assertEqual(body["detail"], "demo_bot_start_failed")
        self.assertIn("account_busy", body["log_tail"])

    def test_stop_run_creates_stop_request_and_revoke_appends_to_chain(self):
        profile = self._donchian_profile()
        run_dir = _write_run(self.root, "d" * 32, profile=profile, state="running", position="0")

        stop_res = self.client.post(
            f"/api/workspace/demo-bot/runs/{'d' * 32}/stop",
            headers=self._headers(),
            json={"request_id": REQ1},
        )
        self.assertEqual(stop_res.status_code, 200)
        self.assertTrue((run_dir / "stop.request").is_file())
        self.assertEqual(stop_res.json()["status"], "stop_requested")

        # Approve then revoke via UI endpoint
        artifact, _ = strategy_approvals.deployment_identity(profile)
        rec = strategy_approvals.approve(
            strategy_id=profile["strategy_id"],
            version=profile["version"],
            sha256=artifact["sha256"],
            profile=profile,
            confirm=lambda _t, _w: True,
            path=self.approvals,
        )
        bad_rev = self.client.post(
            f"/api/workspace/demo-bot/approvals/{rec['record_id']}/revoke",
            headers=self._headers(),
            json={"request_id": REQ2, "confirm": "wrong"},
        )
        self.assertEqual(bad_rev.status_code, 422)

        ok_rev = self.client.post(
            f"/api/workspace/demo-bot/approvals/{rec['record_id']}/revoke",
            headers=self._headers(),
            json={"request_id": REQ3, "confirm": REVOKE_CONFIRM_WORD},
        )
        self.assertEqual(ok_rev.status_code, 200)
        self.assertEqual(ok_rev.json()["status"], "revoked")
        self.assertEqual(strategy_approvals.active_approvals(self.approvals), [])

    def test_folder_strategy_preflight_runs_restart_consistency_check(self):
        profile = self._core_tsmom_profile()
        pre = self.client.post(
            "/api/workspace/demo-bot/preflight",
            headers={"Content-Type": "application/json"},
            json={"profile": profile, "disaster_stop_pct": "10"},
        )
        self.assertEqual(pre.status_code, 200, pre.text)
        body = pre.json()
        self.assertTrue(body["ready"], body["blockers"])
        self.assertTrue(any(c["id"] == "restart_consistency" and c["status"] == "pass" for c in body["checks"]))

    def test_source_hash_drift_between_preflight_and_commit_is_blocked(self):
        profile = self._donchian_profile()
        pre = self.client.post(
            "/api/workspace/demo-bot/preflight",
            headers={"Content-Type": "application/json"},
            json={"profile": profile, "disaster_stop_pct": "10"},
        ).json()
        self.assertTrue(pre["ready"])

        with patch(
            "catos.strategy_approvals.deployment_identity",
            return_value=({"sha256": "9" * 64, "entry": "x", "source_files": ["x.py"]}, "8" * 64),
        ):
            res = self.client.post(
                "/api/workspace/demo-bot/approve-and-start",
                headers=self._headers(),
                json={"request_id": REQ1, "preflight_token": pre["preflight_token"], "confirm": START_CONFIRM_WORD},
            )
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.json()["detail"], "strategy_source_changed_recheck_required")
        self.assertFalse(self.approvals.exists())
        self.assertEqual(self.launched, [])

    def test_soft_latched_account_warns_and_foreign_position_blocks_resume(self):
        import hashlib

        profile = self._donchian_profile()
        uid_sha = hashlib.sha256(b"okx-demo:uid-test-1").hexdigest()
        self.accounts.mkdir(parents=True, exist_ok=True)
        (self.accounts / f"{uid_sha[:32]}.lock").write_bytes(b"\0")
        (self.accounts / f"{uid_sha[:32]}.json").write_text(
            json.dumps(
                {
                    "schema": "catos.okx-demo-account",
                    "uid_sha256": uid_sha,
                    "day": None,
                    "basis": None,
                    "soft_latched": True,
                    "soft_reason": "soft_loss test",
                    "rearms": [],
                }
            ),
            encoding="utf-8",
        )
        # Flat + soft_latched => ready with warn
        pre = self.client.post(
            "/api/workspace/demo-bot/preflight",
            headers={"Content-Type": "application/json"},
            json={"profile": profile, "disaster_stop_pct": "10"},
        ).json()
        self.assertTrue(pre["ready"])
        self.assertTrue(pre["account"]["soft_latched"])
        self.assertTrue(any(c["id"] == "account_soft_latch" and c["status"] == "warn" for c in pre["checks"]))

        # Open position with no matching prior run => blocked
        self.fake_client = FakeOkxClient(
            positions=[{"inst_id": "BTC-USDT-SWAP", "pos": D("1"), "mgn_mode": "cross", "avg_px": D("90000")}]
        )
        pre2 = self.client.post(
            "/api/workspace/demo-bot/preflight",
            headers={"Content-Type": "application/json"},
            json={"profile": profile, "disaster_stop_pct": "10"},
        ).json()
        self.assertFalse(pre2["ready"])
        self.assertTrue(any(c["code"] == "contract_not_flat_at_start" for c in pre2["blockers"]))

    def test_revoking_reused_approval_between_preflight_and_start_refuses_silently_reapproving(self):
        profile = self._donchian_profile()
        artifact, _ = strategy_approvals.deployment_identity(profile)
        existing = strategy_approvals.approve(
            strategy_id=profile["strategy_id"],
            version=profile["version"],
            sha256=artifact["sha256"],
            profile=profile,
            confirm=lambda _t, _w: True,
            path=self.approvals,
        )
        pre = self.client.post(
            "/api/workspace/demo-bot/preflight",
            headers={"Content-Type": "application/json"},
            json={"profile": profile, "disaster_stop_pct": "10"},
        ).json()
        self.assertTrue(pre["ready"])
        self.assertEqual(pre["plan"]["existing_approval_id"], existing["record_id"])

        # Revoke the reused approval before clicking launch
        strategy_approvals.revoke(
            approval_id=existing["record_id"],
            confirm=lambda _t, _w: True,
            path=self.approvals,
        )
        res = self.client.post(
            "/api/workspace/demo-bot/approve-and-start",
            headers=self._headers(),
            json={"request_id": REQ1, "preflight_token": pre["preflight_token"], "confirm": START_CONFIRM_WORD},
        )
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.json()["detail"], "approval_changed_recheck_required")
        self.assertEqual(strategy_approvals.active_approvals(self.approvals), [])
        self.assertEqual(self.launched, [])


if __name__ == "__main__":
    unittest.main()
