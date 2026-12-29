"""Windows viewer. Only the memory session and keep-position stop use the portfolio API."""
import json
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
import threading
import webbrowser
from decimal import Decimal

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles

from catos_lite.api import mount_portfolio_routes
from catos_lite.okx_demo_client import OkxDemoBroker

BASE = "/api/portfolio"
APP = Path(__file__).resolve().parent


class OfflineOKX:
    def send(self, method, target, headers, body):
        assert method == "GET" and headers["x-simulated-trading"] == "1"
        data = {
            "/api/v5/account/config": [{"uid": "99991234", "acctLv": "2", "posMode": "net_mode", "perm": "read_only"}],
            "/api/v5/account/positions?instType=SWAP": [
                {"instId": "DOGE-USDT-SWAP", "pos": "-2", "avgPx": "0.125"},
                {"instId": "BTC-USDT-SWAP", "pos": "3", "avgPx": "75000"},
            ],
        }
        return 200, json.dumps({"code": "0", "data": data[target]}).encode()


def create(root, host, offline=False):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    sender = OfflineOKX() if offline else None
    mount_portfolio_routes(
        app, project_root=root, work_dir=root / "work", data_dir=root / "market",
        external_kill_switch_path=root / "kill", approvals_path=root / "approvals",
        main_bot_accounts_dir=root / "accounts", memory_demo=True, demo_sender=sender,
        prefixes=(BASE,), scheduler_mode="off",
    )
    runtime = app.state.portfolio_runtime
    session = runtime.demo_session
    if offline:
        from catos_lite.demo_instances import save_instances
        import hashlib
        runtime.demo_store.kv_set(session.BINDING, hashlib.sha256(b"okx-demo:99991234").hexdigest()[:32])
        instances = runtime.peek_instances()
        instances["core_tsmom_1d"].update(state="running", pending_run=True, last_qty={"BTC-USDT-SWAP": "0.03"})
        save_instances(runtime.demo_store, instances)

    @app.middleware("http")
    async def restrict(request: Request, call_next):
        h, path = request.headers, request.url.path
        if h.get("host") != host or h.get("origin", "http://" + host) != "http://" + host:
            return Response(status_code=403)
        if request.method == "POST":
            if h.get("origin") != "http://" + host:
                return Response(status_code=403)
            allowed = path == BASE + "/demo/session" or (
                session.ready and re.fullmatch(BASE + r"/instances/[a-z0-9_]+/stop", path))
        else:
            allowed = request.method == "GET" and (
                path in ("/", "/viewer", BASE + "/demo/session") or path.startswith("/assets/"))
        if not allowed:
            return Response(status_code=404)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'")
        return response

    @app.get("/viewer")
    def viewer():
        result = {"offline": offline, "connected": session.ready, "suffix": session.suffix}
        if not session.ready:
            return result
        result["bots"] = [
            {"id": sid, "state": rec["state"], "keep": rec.get("stop_mode") == "keep"}
            for sid, rec in runtime.peek_instances().items()
        ]
        try:
            broker = OkxDemoBroker(session.require_credentials(), sender=sender, memory_session=True)
            session.verify(broker.get_account_config())
            positions = []
            for row in broker.get_raw_positions():
                size = Decimal(row["pos"])
                if not size.is_finite() or not row["instId"]:
                    raise ValueError
                if size:
                    positions.append([row["instId"], row["pos"], row.get("avgPx") or "—"])
            result["positions"] = positions
        except Exception:
            result["positions"] = None
        return result

    app.mount("/", StaticFiles(directory=APP / "ui", html=True))
    return app


if __name__ == "__main__":
    offline = sys.argv[1:] == ["--offline-test"]
    root = Path(tempfile.mkdtemp(prefix="catos-test-")) if offline else Path(os.environ["LOCALAPPDATA"]) / "CatOS-v1"
    root.mkdir(exist_ok=True, parents=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        host = "127.0.0.1:" + str(sock.getsockname()[1])
        app = create(root, host, offline)
        url = "http://" + host + "/"
        print(url, flush=True)
        if not offline:
            threading.Timer(1, webbrowser.open, args=(url,)).start()
        uvicorn.Server(uvicorn.Config(app, access_log=False, proxy_headers=False)).run(sockets=[sock])
