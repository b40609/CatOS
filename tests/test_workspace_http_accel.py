"""Outer HTTP transport acceleration tests for catos.workspace_api:
- GZipMiddleware(minimum_size=512) compression and security-header compatibility
- Split Cache-Control: immutable 1-year cache on 200 /assets/* vs no-store on /, root files, 404s and /api/*
- Weak ETag + If-None-Match -> 304 Not Modified on GET /api/portfolio/instances (and 200 on payload mutation)
- Live ephemeral localhost socket test proving real wire Content-Encoding: gzip and HTTP 304 Not Modified
"""

import gzip
import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from fastapi.testclient import TestClient
from kill_isolation import setUpModule, tearDownModule  # noqa: F401

from catos.workspace_api import UI_CSP, create_app


def _write_test_dist(root: Path) -> Path:
    dist = root / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        '<!doctype html><html><body><div id="root"></div>'
        '<script type="module" src="/assets/index-Ab12Cd34.js"></script></body></html>',
        encoding="utf-8",
    )
    # > 512 bytes compressible JS bundle
    js_body = "export const payload = " + json.dumps(["catos-asset-line"] * 80) + ";\n"
    (dist / "assets" / "index-Ab12Cd34.js").write_text(js_body, encoding="utf-8")
    (dist / "assets" / "tiny-12345678.css").write_text("body{margin:0}", encoding="utf-8")
    (dist / "favicon.ico").write_bytes(b"ico-bytes")
    return dist


class WorkspaceHttpAccelerationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        _write_test_dist(self.root)

    def tearDown(self):
        self.temporary.cleanup()

    def make_app(self):
        return create_app(
            output_dir=self.root / "research",
            evidence_root=self.root / "evidence",
            simulation_root=self.root / "simulation",
            replay_root=self.root / "replay",
            demo_bot_root=self.root / "demo-bot",
            portfolio_root=self.root / "portfolio",
            # The ETag test edits saved parameters offline using explicit file mode.
            portfolio_demo_credentials_path=self.root / "no-credentials.json",
            ui_dist=self.root / "dist",
        )

    def test_split_cache_control_and_security_headers_intact(self):
        with TestClient(self.make_app(), base_url="http://127.0.0.1") as client:
            # 1. HTML entry (/) must stay no-store + CSP + nosniff
            index_res = client.get("/")
            self.assertEqual(index_res.status_code, 200)
            self.assertEqual(index_res.headers.get("Cache-Control"), "no-store, max-age=0")
            self.assertEqual(index_res.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(index_res.headers.get("Content-Security-Policy"), UI_CSP)

            # 2. Hashed /assets/* (200 OK) gets 1-year immutable public cache + nosniff
            asset_res = client.get("/assets/index-Ab12Cd34.js", headers={"Accept-Encoding": "gzip"})
            self.assertEqual(asset_res.status_code, 200)
            self.assertEqual(
                asset_res.headers.get("Cache-Control"),
                "public, max-age=31536000, immutable",
            )
            self.assertEqual(asset_res.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(asset_res.headers.get("Content-Encoding"), "gzip")

            # 3. Missing /assets/* (404) must NOT be cached immutable
            missing_asset = client.get("/assets/missing-99999999.js")
            self.assertEqual(missing_asset.status_code, 404)
            self.assertEqual(missing_asset.headers.get("Cache-Control"), "no-store, max-age=0")

            # 4. Unhashed root file (/favicon.ico) and all /api/* must stay no-store
            fav_res = client.get("/favicon.ico")
            self.assertEqual(fav_res.status_code, 200)
            self.assertEqual(fav_res.headers.get("Cache-Control"), "no-store, max-age=0")

            ver_res = client.get("/api/workspace/version")
            self.assertEqual(ver_res.status_code, 200)
            self.assertEqual(ver_res.headers.get("Cache-Control"), "no-store, max-age=0")
            self.assertEqual(ver_res.headers.get("X-Content-Type-Options"), "nosniff")

            # 5. Host guard still rejects non-127.0.0.1
            forbidden = client.get("/assets/index-Ab12Cd34.js", headers={"Host": "evil.example"})
            self.assertEqual(forbidden.status_code, 403)

    def test_gzip_threshold_and_portfolio_instances_weak_etag_304(self):
        with TestClient(self.make_app(), base_url="http://127.0.0.1") as client:
            # Small JSON response (< 512B) stays uncompressed per GZipMiddleware(minimum_size=512)
            small_json = client.get("/api/workspace/version", headers={"Accept-Encoding": "gzip"})
            self.assertEqual(small_json.status_code, 200)
            self.assertLess(len(small_json.content), 512)
            self.assertIsNone(small_json.headers.get("Content-Encoding"))
            self.assertEqual(small_json.headers.get("Cache-Control"), "no-store, max-age=0")

            # Initial GET /api/portfolio/instances (>= 512B) is gzipped and carries weak ETag + no-store
            r1 = client.get("/api/portfolio/instances", headers={"Accept-Encoding": "gzip"})
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r1.headers.get("Content-Encoding"), "gzip")
            self.assertEqual(r1.headers.get("Cache-Control"), "no-store, max-age=0")
            self.assertEqual(r1.headers.get("X-Content-Type-Options"), "nosniff")
            etag1 = r1.headers.get("ETag")
            self.assertIsNotNone(etag1)
            self.assertTrue(etag1.startswith('W/"') and etag1.endswith('"'), etag1)
            payload1 = r1.json()
            self.assertIn("instances", payload1)

            # Matching If-None-Match returns 304 Not Modified with 0-byte body and same ETag
            r304 = client.get(
                "/api/portfolio/instances",
                headers={"Accept-Encoding": "gzip", "If-None-Match": etag1},
            )
            self.assertEqual(r304.status_code, 304)
            self.assertEqual(r304.content, b"")
            self.assertEqual(r304.headers.get("ETag"), etag1)
            self.assertEqual(r304.headers.get("Cache-Control"), "no-store, max-age=0")
            self.assertEqual(r304.headers.get("X-Content-Type-Options"), "nosniff")

            # Multi-tag If-None-Match and proxy -gzip suffix also match under RFC 9110 weak comparison
            etag_gzip_variant = etag1[:-1] + '-gzip"'
            r304_multi = client.get(
                "/api/portfolio/instances",
                headers={"If-None-Match": f'W/"stale000", {etag_gzip_variant}'},
            )
            self.assertEqual(r304_multi.status_code, 304)

            # Mutate one strategy parameter via portfolio API -> ETag changes and stale If-None-Match returns 200
            first_sid = payload1["instances"][0]["strategy_id"]
            mut = client.post(
                f"/api/portfolio/instances/{first_sid}/params",
                json={"alloc_pct": "22", "multiplier": "1"},
                headers={"Origin": "http://127.0.0.1"},
            )
            self.assertEqual(mut.status_code, 200, mut.text)

            r2 = client.get(
                "/api/portfolio/instances",
                headers={"Accept-Encoding": "gzip", "If-None-Match": etag1},
            )
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r2.headers.get("Content-Encoding"), "gzip")
            etag2 = r2.headers.get("ETag")
            self.assertIsNotNone(etag2)
            self.assertNotEqual(etag2, etag1)
            self.assertEqual(r2.json()["instances"][0]["alloc_pct"], "22")

    def test_live_ephemeral_port_wire_gzip_and_304(self):
        import uvicorn

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

        config = uvicorn.Config(self.make_app(), host="127.0.0.1", port=port, log_level="error")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{port}"
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                try:
                    with urllib.request.urlopen(f"{base}/api/workspace/version", timeout=1.0) as resp:
                        if resp.status == 200:
                            break
                except (OSError, urllib.error.URLError):
                    time.sleep(0.05)

            # 1. Raw wire request to /assets/index-Ab12Cd34.js with Accept-Encoding: gzip
            req_asset = urllib.request.Request(
                f"{base}/assets/index-Ab12Cd34.js",
                headers={"Accept-Encoding": "gzip"},
            )
            with urllib.request.urlopen(req_asset, timeout=3.0) as resp_asset:
                raw_asset = resp_asset.read()
                self.assertEqual(resp_asset.status, 200)
                self.assertEqual(resp_asset.headers.get("Content-Encoding"), "gzip")
                self.assertEqual(
                    resp_asset.headers.get("Cache-Control"),
                    "public, max-age=31536000, immutable",
                )
                decompressed_js = gzip.decompress(raw_asset).decode("utf-8")
                self.assertIn("catos-asset-line", decompressed_js)

            # 2. Raw wire request to /api/portfolio/instances -> gzip + ETag -> 304 Not Modified
            req_inst = urllib.request.Request(
                f"{base}/api/portfolio/instances",
                headers={"Accept-Encoding": "gzip"},
            )
            with urllib.request.urlopen(req_inst, timeout=3.0) as resp_inst:
                raw_inst = resp_inst.read()
                self.assertEqual(resp_inst.status, 200)
                self.assertEqual(resp_inst.headers.get("Content-Encoding"), "gzip")
                self.assertEqual(resp_inst.headers.get("Cache-Control"), "no-store, max-age=0")
                etag = resp_inst.headers.get("ETag")
                self.assertTrue(etag and etag.startswith('W/"'))
                parsed = json.loads(gzip.decompress(raw_inst).decode("utf-8"))
                self.assertIn("instances", parsed)

            req_304 = urllib.request.Request(
                f"{base}/api/portfolio/instances",
                headers={"Accept-Encoding": "gzip", "If-None-Match": etag},
            )
            try:
                urllib.request.urlopen(req_304, timeout=3.0)
                self.fail("Expected HTTP 304 Not Modified")
            except urllib.error.HTTPError as err_304:
                try:
                    self.assertEqual(err_304.code, 304)
                    self.assertEqual(err_304.read(), b"")
                    self.assertEqual(err_304.headers.get("ETag"), etag)
                    self.assertEqual(err_304.headers.get("Cache-Control"), "no-store, max-age=0")
                finally:
                    err_304.close()
        finally:
            server.should_exit = True
            thread.join(timeout=5.0)
            sock.close()


if __name__ == "__main__":
    unittest.main()
