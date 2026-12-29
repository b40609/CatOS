"""Local Windows entry point for one OKX Demo strategy."""
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import webbrowser
from decimal import Decimal

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles

from catos_lite.api import mount_portfolio_routes
from catos_lite.okx_demo_client import OkxDemoBroker
from catos_lite.process_lock import SingleInstanceLock
from catos_lite.reconciler import is_kill_switch_engaged
from tools.windows.trial_market import prepare

BASE = "/api/portfolio"
APP = Path(__file__).resolve().parent

SID = "core_tsmom_1d"
BOT = BASE + "/instances/" + SID


def offline_sender():
    if __package__:
        from tests.test_catos_lite_cut2 import FakeOkxDemoSender
    else:
        from offline_fixture import FakeOkxDemoSender

    class OfflineOKX(FakeOkxDemoSender):
        def send(self, method, target, headers, body):
            if target.startswith(("/api/v5/market/candles?", "/api/v5/public/funding-rate-history?")):
                assert method == "GET" and headers["x-simulated-trading"] == "1"
                return 200, b'{"code":"0","data":[]}'
            status, raw = super().send(method, target, headers, body)
            if target.startswith("/api/v5/public/instruments?instType=SWAP"):
                info = json.loads(raw)
                for row in info["data"]:
                    row["ctValCcy"] = row["instId"].split("-")[0]
                raw = json.dumps(info).encode()
            return status, raw

    return OfflineOKX(equity_usdt="10000")


def create(root, host, offline=False):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    sender = offline_sender() if offline else None

    def check_start(runtime):
        try:
            broker, info = runtime.connect_demo()
            if "trade" not in info["account_config"]["perm"].lower().split(","):
                raise HTTPException(409, "啟動需要專用模擬盤金鑰的交易權限。")
            if (is_kill_switch_engaged(runtime.resolve_ks())
                    or runtime.demo_store.kv_get("disaster_latched", False)
                    or runtime.demo_store.kv_get("hard_latched", False)):
                raise HTTPException(409, "日損已鎖定，無法啟動。")
            if not runtime.demo_store.get_owned_positions_qty() and (
                    any(Decimal(p["pos"]) for p in broker.get_raw_positions())
                    or broker.get_pending_orders() or broker.get_pending_algo_orders()):
                raise HTTPException(409, "請使用無陌生部位、無掛單的專用模擬帳戶。")
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(409, "無法核對帳戶，未啟動。") from None


    mount_portfolio_routes(
        app, project_root=root, work_dir=root / "work", data_dir=root / "market",
        external_kill_switch_path=root / "kill", approvals_path=root / "approvals",
        main_bot_accounts_dir=root / "accounts", memory_demo=True, demo_sender=sender,
        prefixes=(BASE,), scheduler_mode="embedded", trial_prepare=check_start,
    )
    runtime = app.state.portfolio_runtime
    session = runtime.demo_session

    @app.post(BASE + "/prepare")
    def prepare_archive():
        check_start(runtime)
        with runtime.exec_section("prepare", wait=0):
            if any(r["state"] != "stopped" for r in runtime.peek_instances().values()):
                raise HTTPException(409, "請先停止策略。")
            try:
                prepare(runtime, offline)
            except Exception:
                raise HTTPException(409, "歷史行情下載或驗證失敗，未啟動。請確認網路後重試。") from None
        return {"ok": True}

    @app.middleware("http")
    async def restrict(request: Request, call_next):
        h, path = request.headers, request.url.path
        if h.get("host") != host or h.get("origin", "http://" + host) != "http://" + host:
            return Response(status_code=403)
        if request.method == "POST":
            if h.get("origin") != "http://" + host:
                return Response(status_code=403)
            allowed = path == BASE + "/demo/session" or (
                session.ready and (path == BOT + "/stop" or (
                    path in (BASE + "/prepare", BOT + "/start") and h.get("x-catos-demo") == "confirm")))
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
        scheduler = app.state.portfolio_scheduler
        instances = runtime.peek_instances()
        status = scheduler.public_status(instances)
        result["active"] = session.trading and scheduler.owner and status["thread_alive"]
        result["fault"] = bool(status["tick_error"] or status["monitor_error"] or status["error"]
                               or status.get("trading_locked") or runtime.demo_store.kv_get("disaster_latched", False)
                               or runtime.demo_store.kv_get("hard_latched", False))
        result["locked"] = ("硬日損或總開關鎖定，請核對持倉和委託" if (
            runtime.demo_store.kv_get("hard_latched", False) or is_kill_switch_engaged(runtime.resolve_ks())
        ) else "日損鎖定，停止新增" if runtime.demo_store.kv_get("disaster_latched", False) else "")
        result["bots"] = [
            {"id": sid, "state": rec["state"], "keep": rec.get("stop_mode") == "keep",
             "ok": bool((rec.get("last_run") or {}).get("ok") and not rec.get("pending_run")
                        and not rec["last_run"].get("rejected"))}
            for sid, rec in instances.items() if sid == SID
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
    lock = SingleInstanceLock(root / "viewer.lock")
    if not lock.acquire(purpose="CatOS Windows"):
        sys.exit("CatOS 已開啟，請回到原視窗。")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        host = "127.0.0.1:" + str(sock.getsockname()[1])
        app = create(root, host, offline)
        url = "http://" + host + "/"
        print(url, flush=True)
        if not offline:
            threading.Timer(1, webbrowser.open, args=(url,)).start()
        uvicorn.Server(uvicorn.Config(app, access_log=False, proxy_headers=False)).run(sockets=[sock])
