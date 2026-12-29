"""Offline checks for the Windows entry point. Never use a user profile or network."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from fastapi.testclient import TestClient

from tools.windows import launch


class TrialTests(TestCase):
    def test_view_and_stop(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        host = "127.0.0.1:19492"
        origin = "http://" + host
        with mock.patch.object(launch, "APP", root):
            (root / "ui").mkdir()
            app = launch.create(root, host, offline=True)
        client = self.enterContext(TestClient(app, base_url=origin, headers={"origin": origin}))
        base = "/api/portfolio"
        stop = base + "/instances/core_tsmom_1d/stop"
        self.assertEqual(client.post(stop, json={"mode": "keep"}).status_code, 404)
        self.assertEqual(client.get("/viewer", headers={"host": "other"}).status_code, 403)
        self.assertEqual(client.get("/viewer", headers={"origin": "http://localhost"}).status_code, 403)
        keys = dict(api_key="demo-api-test", secret="demo-secret-test", passphrase="demo-pass-test")
        self.assertEqual(client.post(base + "/demo/session", json=keys).status_code, 200)
        before = client.get("/viewer").json()
        self.assertEqual([p[1] for p in before["positions"]], ["-2", "3"])
        self.assertEqual(client.post(base + "/demo/flatten").status_code, 404)
        self.assertEqual(client.post(stop, json={"mode": "flatten"}).status_code, 409)
        self.assertEqual(client.post(stop, json={"mode": "keep"}).status_code, 200)
        after = client.get("/viewer").json()
        self.assertEqual(after["positions"], before["positions"])
        self.assertIn(dict(id="core_tsmom_1d", state="stopped", keep=True), after["bots"])
        with mock.patch.object(launch.OfflineOKX, "send", side_effect=OSError):
            self.assertIsNone(client.get("/viewer").json()["positions"])
