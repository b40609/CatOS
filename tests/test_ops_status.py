"""Tests for read-only `/api/workspace/ops-status` endpoint and disk inspectors."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from catos.ops_status import (
    CONTRACT,
    collect_ops_status,
    inspect_attestations,
    inspect_dev_pause,
    inspect_owner_alert,
)


def _signed_row(body: dict) -> dict:
    payload = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return {**body, "sha256": digest}


class OpsStatusUnitTests(unittest.TestCase):
    def test_empty_root_degrades_gracefully(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            res = collect_ops_status(
                soak_state_dir=root / "soak",
                portfolio_dir=root / "portfolio",
                demo_watch_dir=root / "demo-watch",
                owner_alert_path=root / "owner-alert.json",
                intel_db_path=root / "intel.sqlite3",
                now_utc=datetime(2026, 12, 8, 12, 0, tzinfo=UTC),
            )
            self.assertEqual(res["contract"], CONTRACT)
            self.assertFalse(res["soak_guard"]["last_check"]["available"])
            self.assertTrue(res["soak_guard"]["last_check"]["stale"])
            self.assertFalse(res["soak_guard"]["attestations"]["exists"])
            self.assertFalse(res["soak_guard"]["attestations"]["chain_ok"])
            self.assertFalse(res["soak_guard"]["dev_pause"]["active"])
            self.assertFalse(res["owner_alert"]["configured"])
            self.assertEqual(res["owner_alert"]["status"], "not_configured")
            self.assertFalse(res["demo_bot_watch"]["guardian"]["available"])
            self.assertFalse(res["intel_scanner"]["available"])

    def test_valid_and_tampered_attestation_chains(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "soak_attestations.jsonl"
            r1 = _signed_row({"taipei_day": "2026-12-06", "soak_day": 3, "all_passed": True, "prev_sha256": "GENESIS"})
            r2 = _signed_row({"taipei_day": "2026-12-07", "soak_day": 4, "all_passed": True, "prev_sha256": r1["sha256"]})
            p.write_text(json.dumps(r1) + "\n" + json.dumps(r2) + "\n", encoding="utf-8")

            ok = inspect_attestations(p)
            self.assertTrue(ok["chain_ok"])
            self.assertEqual(ok["rows"], 2)
            self.assertEqual(ok["latest_day"], "2026-12-07")
            self.assertEqual(ok["latest_soak_day"], 4)
            self.assertTrue(ok["latest_all_passed"])

            # Tamper second row without updating hash
            tampered = dict(r2, soak_day=99)
            p.write_text(json.dumps(r1) + "\n" + json.dumps(tampered) + "\n", encoding="utf-8")
            bad = inspect_attestations(p)
            self.assertFalse(bad["chain_ok"])
            self.assertTrue(any("sha256" in e for e in bad["errors"]))

            # Truncated/corrupt JSON line at end
            p.write_text(json.dumps(r1) + "\n{broken\n", encoding="utf-8")
            broken = inspect_attestations(p)
            self.assertFalse(broken["chain_ok"])
            self.assertEqual(broken["unparseable_lines"], 1)

    def test_dev_pause_active_and_expired(self):
        with tempfile.TemporaryDirectory() as td:
            lock = Path(td) / "dev-pause.lock"
            now = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
            lock.write_text(
                json.dumps({"until_utc": (now + timedelta(minutes=15)).isoformat(), "note": "ui_build"}),
                encoding="utf-8",
            )
            active = inspect_dev_pause(lock, now)
            self.assertTrue(active["active"])
            self.assertEqual(active["reason"], "ui_build")

            expired = inspect_dev_pause(lock, now + timedelta(minutes=20))
            self.assertFalse(expired["active"])
            self.assertTrue(expired["expired"])

    def test_owner_alert_checks_existence_without_leaking_paths_or_secrets(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            om_root = root / "OmniKeep"
            (om_root / "app").mkdir(parents=True)
            (om_root / "app" / "owner_alert.py").write_text("# stub\n", encoding="utf-8")
            fake_py = root / "python.exe"
            fake_py.write_text("", encoding="utf-8")
            cfg = root / "owner-alert.json"
            cfg.write_text(
                json.dumps({"omnikeep_root": str(om_root), "python": str(fake_py), "secret": "NEVER_EXPOSE"}),
                encoding="utf-8",
            )

            res = inspect_owner_alert(cfg)
            self.assertTrue(res["configured"])
            self.assertTrue(res["omnikeep_ready"])
            self.assertEqual(res["status"], "ready")
            serialized = json.dumps(res)
            self.assertNotIn("NEVER_EXPOSE", serialized)
            self.assertNotIn(str(om_root), serialized)

    def test_populated_soak_and_intel_sqlite_and_http_route(self):
        from fastapi.testclient import TestClient

        from tests.legacy_workspace import create_app

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            soak_dir = root / "portfolio-soak-guard"
            soak_dir.mkdir()
            pf_dir = root / "core-portfolio"
            pf_dir.mkdir()
            now = datetime.now(UTC)
            (soak_dir / "last_check.json").write_text(
                json.dumps(
                    {
                        "checked_at_utc": now.isoformat(),
                        "taipei_day": "2026-12-08",
                        "soak_day": 5,
                        "clean_streak_days": 3,
                        "status": "ok",
                        "server_healthy": True,
                        "evaluation": {
                            "window_state": "attested_ready",
                            "equity_usdt": "65171.42",
                            "invariants": {
                                "1_daily_run_ok": {"passed": True},
                                "2_reconcile_exact": {"passed": True},
                            },
                        },
                        "problems": [],
                    }
                ),
                encoding="utf-8",
            )
            r1 = _signed_row({"taipei_day": "2026-12-08", "soak_day": 5, "all_passed": True, "prev_sha256": "GENESIS"})
            (pf_dir / "soak_attestations.jsonl").write_text(json.dumps(r1) + "\n", encoding="utf-8")

            intel_db = root / "intel_radar.sqlite3"
            conn = sqlite3.connect(intel_db)
            conn.execute("CREATE TABLE scans (ts_ms INTEGER, universe_n INTEGER, deep_n INTEGER, latency_ms INTEGER, errors_json TEXT)")
            conn.execute("CREATE TABLE cards (id TEXT, state TEXT)")
            conn.execute("INSERT INTO scans VALUES (?, 1068, 80, 12000, '[]')", (int(now.timestamp() * 1000),))
            conn.execute("INSERT INTO cards VALUES ('c1', 'open'), ('c2', 'closed')")
            conn.commit()
            conn.close()

            app = create_app(
                output_dir=root / "research",
                evidence_root=root / "local-sim-r4",
                simulation_root=root / "local-sim-control",
                replay_root=root / "replay",
                demo_bot_root=root / "okx-demo-bot",
                portfolio_root=pf_dir,
                ops_soak_state_dir=soak_dir,
                ops_owner_alert_path=root / "no-owner-alert.json",
                ops_intel_db_path=intel_db,
            )
            client = TestClient(app, base_url="http://127.0.0.1:8770")
            resp = client.get("/api/workspace/ops-status")
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertEqual(data["contract"], CONTRACT)
            self.assertEqual(data["soak_guard"]["last_check"]["invariants_passed"], 2)
            self.assertEqual(data["soak_guard"]["last_check"]["invariants_total"], 2)
            self.assertFalse(data["soak_guard"]["last_check"]["stale"])
            self.assertTrue(data["soak_guard"]["attestations"]["chain_ok"])
            self.assertEqual(data["intel_scanner"]["universe_n"], 1068)
            self.assertEqual(data["intel_scanner"]["open_cards_count"], 1)

            # Non-127.0.0.1 host blocked by workspace middleware
            bad_client = TestClient(app, base_url="http://example.com")
            self.assertEqual(bad_client.get("/api/workspace/ops-status").status_code, 403)


if __name__ == "__main__":
    unittest.main()
