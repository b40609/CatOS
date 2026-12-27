"""Starting the CatOS service: chosen port, one service per computer, visible CLI commands.

Every case uses a free port and a lock file in a temporary folder; port 8876 is never
contacted (the probe of it is replaced) and no real server runs.
"""
import contextlib
import io
import re
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from catos import okx_demo, workspace_api
from catos_lite.process_lock import SingleInstanceLock

REPO = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class LaunchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lock_path = Path(temp.name) / "service.lock"
        self.served, self.asked = [], []
        for item in (
                patch.object(workspace_api, "service_lock_path", return_value=self.lock_path),
                patch.object(workspace_api, "create_app", lambda: "app"),
                patch.object(workspace_api, "catos_on", lambda port: self.asked.append(port) or False),
                patch("uvicorn.Server.run", self.serve), patch("uvicorn.Config", lambda app, host, port: (host, port))):
            item.start()
            self.addCleanup(item.stop)

    def serve(self, sockets):
        other = SingleInstanceLock(self.lock_path)
        self.served.append((sockets[0].getsockname(), other.acquire()))
        other.release()

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = workspace_api.main(list(argv))
        return code, out.getvalue()

    def test_custom_port_is_served_on_loopback_and_the_lock_is_held_only_while_running(self):
        port = free_port()
        code, text = self.run_main("--port", str(port))
        self.assertEqual((code, self.served), (0, [(("127.0.0.1", port), False)]))
        self.assertEqual(self.asked, [])
        self.assertIn(f"http://127.0.0.1:{port}/", text)
        after = SingleInstanceLock(self.lock_path)
        self.assertTrue(after.acquire())
        after.release()

    def test_default_port_stays_8876(self):
        self.assertEqual(workspace_api.DEFAULT_PORT, 8876)
        self.assertIn("[int]$Port = 8876", (REPO / "scripts" / "start.ps1").read_text(encoding="utf-8"))

    def test_second_service_is_refused_on_any_port(self):
        holder = SingleInstanceLock(self.lock_path)
        self.assertTrue(holder.acquire(purpose="port 8876, C:/somewhere"))
        self.addCleanup(holder.release)
        code, text = self.run_main("--port", str(free_port()))
        self.assertEqual((code, self.served), (2, []))
        self.assertIn("port 8876, C:/somewhere", text)

    def test_older_catos_is_identified_only_on_the_requested_port(self):
        with socket.socket() as owner, patch.object(workspace_api, "catos_on", return_value=True) as probe:
            owner.bind(("127.0.0.1", 0))
            owner.listen()
            port = owner.getsockname()[1]
            code, text = self.run_main("--port", str(port))
            probe.assert_called_once_with(port)
        self.assertEqual((code, self.served), (2, []))
        self.assertIn(f"already running on port {port}", text)

    def test_occupied_port_is_refused_without_touching_its_owner(self):
        with socket.socket() as owner:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                owner.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            owner.bind(("127.0.0.1", 0))
            owner.listen()
            code, _ = self.run_main("--port", str(owner.getsockname()[1]))
        self.assertEqual((code, self.served, self.lock_path.exists()), (2, [], False))

    def test_invalid_ports_are_refused(self):
        for value in ("80", "65536", "0", "-1", "abc", "8876.0"):
            with self.subTest(value=value), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as caught:
                workspace_api.main([f"--port={value}"])
            self.assertEqual(caught.exception.code, 2)


class ProbeTests(unittest.TestCase):
    def answer(self, body):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server.server_address[1]

    def test_only_a_catos_answer_counts(self):
        self.assertTrue(workspace_api.catos_on(self.answer(b'{"contract": "catos.workspace.v1"}')))
        for body in (b"<html>", b"[]", b'{"contract": "other"}', b"\xff"):
            with self.subTest(body=body):
                self.assertFalse(workspace_api.catos_on(self.answer(body)))
        self.assertFalse(workspace_api.catos_on(free_port()))


class DemoHelpTests(unittest.TestCase):
    def test_help_lists_every_command_the_dispatcher_accepts(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as caught:
            okx_demo.cli_main(["--help"])
        self.assertEqual(caught.exception.code, 0)
        source = (REPO / "catos" / "okx_demo.py").read_text(encoding="utf-8")
        dispatched = set(re.findall(r'argv\[0\] == "([a-z-]+)"', source)) | {"status", "first-order"}
        self.assertLessEqual({"bot", "rearm", "protection-check"}, dispatched)
        for name in dispatched:
            self.assertRegex(out.getvalue(), rf"(?m)^    {name} ")

    def test_listed_commands_still_reach_their_own_parser(self):
        for name in ("bot", "rearm", "protection-check"):
            out = io.StringIO()
            with self.subTest(name=name), contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as caught:
                okx_demo.cli_main([name, "--help"])
            self.assertEqual(caught.exception.code, 0)
            self.assertIn(f"usage: catos.cli demo {name}", out.getvalue())


if __name__ == "__main__":
    unittest.main()
