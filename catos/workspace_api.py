"""CatOS localhost app: research and local-sim APIs plus the built React UI on one port."""

import argparse
import hashlib
import json
import os
import socket
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from fastapi import HTTPException, Query
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request

from catos.workspace_snapshot import LocalSimReader, SnapshotError


def _portfolio_owner_alert(title: str, body: str) -> dict:
    """Phone alert through OmniKeep (tools/demo_bot_notify.external); this computer's toast when that fails."""
    import sys

    tools_dir = str(Path(__file__).resolve().parents[1] / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import demo_bot_notify

    res = demo_bot_notify.external(title, body)
    if not res.get("ok"):
        demo_bot_notify.toast(title, body)
    return res

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PORT = 8770
UI_DIST = ROOT / "frontend" / "cat-os-vite" / "dist"
# Explicit types: Windows registry MIME lookups can label .js as text/plain, which
# browsers refuse to run as a module script. Unlisted suffixes are not served.
UI_TYPES = {
    ".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript",
    ".css": "text/css", ".json": "application/json", ".map": "application/json",
    ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg", ".webp": "image/webp", ".ico": "image/x-icon",
    ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf",
    ".txt": "text/plain", ".webmanifest": "application/manifest+json",
}
UI_CSP = (
    "default-src 'self'; script-src 'self'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob:; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'self'")
UI_NOT_BUILT = """<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8"><title>CatOS</title></head>
<body style="font-family:system-ui,sans-serif;max-width:42rem;margin:4rem auto;line-height:1.7">
<h1>CatOS 介面尚未建置</h1>
<p>後端 API 已在執行，但找不到 <code>frontend/cat-os-vite/dist/index.html</code>。</p>
<p>在專案根目錄執行 <code>start.bat</code>，或手動建置後重新整理此頁：</p>
<pre>cd frontend\\cat-os-vite
npm ci
npm run build</pre>
</body></html>
"""


def workspace_build():
    digest = hashlib.sha256()
    for folder in ("catos", "catos_lite"):
        pkg_dir = ROOT / folder
        if pkg_dir.is_dir():
            for path in sorted(pkg_dir.glob("*.py")):
                digest.update(f"{folder}/{path.name}".encode())
                digest.update(path.read_bytes())
    return digest.hexdigest()


def ui_file(dist, relative):
    """Resolve one built UI file; anything outside dist or of an unlisted type is 404."""
    root = dist.resolve()
    try:
        path = (root / relative).resolve()
    except (OSError, ValueError):
        raise HTTPException(404, "ui_file_not_found") from None
    if root not in path.parents or path.suffix.lower() not in UI_TYPES or not path.is_file():
        raise HTTPException(404, "ui_file_not_found")
    return FileResponse(path, media_type=UI_TYPES[path.suffix.lower()])


_ETAG_PATHS = frozenset({"/api/portfolio/instances", "/api/lite/instances"})


def _normalize_weak_etag(raw_token: str) -> str:
    token = raw_token.strip()
    if token.startswith(("W/", "w/")):
        token = token[2:].strip()
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        return token[1:-1].removesuffix("-gzip")
    return ""


def _if_none_match_hit(header_value: str | None, current_etag: str) -> bool:
    """RFC 9110 Section 8.8.3.2 weak comparison for GET/HEAD If-None-Match."""
    if not header_value:
        return False
    stripped = header_value.strip()
    if stripped == "*":
        return True
    target = _normalize_weak_etag(current_etag)
    if not target:
        return False
    for part in stripped.split(","):
        if _normalize_weak_etag(part) == target:
            return True
    return False


class _WorkspaceOuterAsgiMiddleware:
    """Pure ASGI outer transport middleware for CatOS workspace:
    1. Enforces 127.0.0.1 host boundary before touching inner routes.
    2. Computes weak ETag on GET/HEAD /api/portfolio/instances (/api/lite/instances) and short-circuits
       matching If-None-Match with 304 Not Modified BEFORE outer GZip compression (0 compression CPU).
    3. Coalesces <512-byte two-frame responses emitted by inner BaseHTTPMiddleware so Starlette's
       GZipMiddleware(minimum_size=512) accurately skips tiny payloads while streaming large files.
    4. Splits Cache-Control: 1-year immutable on 200 /assets/* vs no-store on /, root files and /api/*.
    """

    def __init__(self, app, *, minimum_gzip_size: int = 512):
        self.app = app
        self.minimum_gzip_size = minimum_gzip_size

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        req = Request(scope)
        if req.url.hostname != "127.0.0.1":
            body = b'{"detail":"workspace_requires_127_0_0_1"}'
            await send({
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"cache-control", b"no-store, max-age=0"),
                    (b"x-content-type-options", b"nosniff"),
                ],
            })
            await send({"type": "http.response.body", "body": body, "more_body": False})
            return

        path = req.url.path
        method = req.method
        inm_header = Headers(scope=scope).get("if-none-match")
        want_etag = method in ("GET", "HEAD") and path in _ETAG_PATHS

        start_msg = None
        buffered_chunks: list[bytes] = []
        streaming_started = False

        def apply_standard_headers(msg, status_code: int):
            headers = MutableHeaders(raw=msg["headers"])
            if method in ("GET", "HEAD") and path.startswith("/assets/") and status_code == 200:
                headers["Cache-Control"] = "public, max-age=31536000, immutable"
            else:
                headers["Cache-Control"] = "no-store, max-age=0"
            headers["X-Content-Type-Options"] = "nosniff"
            if path == "/":
                headers["Content-Security-Policy"] = UI_CSP

        async def send_wrapper(message):
            nonlocal start_msg, streaming_started
            msg_type = message["type"]

            if msg_type == "http.response.start":
                start_msg = {
                    "type": "http.response.start",
                    "status": message["status"],
                    "headers": list(message.get("headers", [])),
                }
                apply_standard_headers(start_msg, start_msg["status"])
                return

            if msg_type != "http.response.body" or start_msg is None:
                await send(message)
                return

            chunk = message.get("body", b"") or b""
            more_body = bool(message.get("more_body", False))
            status_code = start_msg["status"]

            # Path A: Weak ETag aggregation on read-only portfolio instances (200 OK)
            if want_etag and status_code == 200:
                if chunk:
                    buffered_chunks.append(chunk)
                if more_body:
                    return
                full_body = b"".join(buffered_chunks)
                etag = f'W/"{hashlib.sha256(full_body).hexdigest()[:32]}"'
                headers = MutableHeaders(raw=start_msg["headers"])
                headers["ETag"] = etag
                if _if_none_match_hit(inm_header, etag):
                    start_msg["status"] = 304
                    for h in ("content-length", "content-type", "content-encoding"):
                        if h in headers:
                            del headers[h]
                    await send(start_msg)
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
                else:
                    out_body = full_body if method == "GET" else b""
                    headers["content-length"] = str(len(out_body))
                    await send(start_msg)
                    await send({"type": "http.response.body", "body": out_body, "more_body": False})
                return

            # Path B: Coalesce small responses (< minimum_gzip_size) split by inner BaseHTTPMiddleware
            if not streaming_started:
                if chunk:
                    buffered_chunks.append(chunk)
                total_buffered = sum(len(c) for c in buffered_chunks)
                if more_body and total_buffered < self.minimum_gzip_size:
                    return
                streaming_started = True
                combined = b"".join(buffered_chunks)
                buffered_chunks.clear()
                if not more_body:
                    headers = MutableHeaders(raw=start_msg["headers"])
                    if "content-encoding" not in headers and status_code not in (204, 304) and method != "HEAD":
                        headers["content-length"] = str(len(combined))
                await send(start_msg)
                await send({"type": "http.response.body", "body": combined, "more_body": more_body})
                return

            await send(message)

        await self.app(scope, receive, send_wrapper)


def mount_workspace(app, *, evidence_root=None, ui_dist=None):
    reader = LocalSimReader(evidence_root or ROOT / "outputs" / "local-sim-r4")
    dist = Path(ui_dist) if ui_dist is not None else UI_DIST
    loaded_build = workspace_build()

    app.add_middleware(_WorkspaceOuterAsgiMiddleware, minimum_gzip_size=512)
    app.add_middleware(GZipMiddleware, minimum_size=512)

    @app.get("/", response_class=HTMLResponse)
    def ui_index():
        if not (dist / "index.html").is_file():
            return HTMLResponse(UI_NOT_BUILT, status_code=503)
        return ui_file(dist, "index.html")

    @app.get("/assets/{asset:path}")
    def ui_asset(asset: str):
        return ui_file(dist, "assets/" + asset)

    @app.get("/api/workspace/version")
    def version():
        current = workspace_build()
        return {"contract": "catos.workspace.v1", "build_id": loaded_build,
                "current_build_id": current, "restart_required": loaded_build != current,
                "ui": "ready" if (dist / "index.html").is_file() else "not_built",
                "runtime_controls": [], "observed_at": datetime.now(UTC).isoformat()}

    @app.get("/api/workspace/local-sim/runs")
    def runs():
        try:
            return reader.list_runs()
        except (SnapshotError, OSError) as error:
            return {"state": "error", "items": [], "issues": [
                str(error) if isinstance(error, SnapshotError) else "evidence_unavailable"]}

    @app.get("/api/workspace/local-sim/runs/{run_id}")
    def snapshot(run_id: str, limit: int = Query(200, ge=1, le=200)):
        try:
            return reader.snapshot(run_id, limit=limit)
        except SnapshotError as error:
            raise HTTPException(422, str(error)) from None
        except FileNotFoundError:
            raise HTTPException(404, "run_not_found") from None
        except OSError:
            raise HTTPException(503, "evidence_unavailable") from None

    # Files Vite copies from public/ to the dist root (logo, favicon). Single path
    # segment only, so it never shadows /api/... or /assets/... routes.
    @app.get("/{name}")
    def ui_root_file(name: str):
        if name.startswith(".") or "\\" in name:
            raise HTTPException(404, "ui_file_not_found")
        return ui_file(dist, name)

    return app


def create_app(*, output_dir=None, evidence_root=None, simulation_root=None, ui_dist=None, replay_root=None,
               demo_bot_root=None, demo_bot_accounts_dir=None, demo_bot_client_factory=None,
               demo_bot_launcher=None, portfolio_root=None, portfolio_data_dir=None,
               portfolio_demo_sender=None, portfolio_kill_switch_path=None,
               portfolio_demo_credentials_path=None, portfolio_scheduler_mode=None,
               ops_soak_state_dir=None, ops_owner_alert_path=None, ops_intel_db_path=None):
    from catos.local_sim_control_api import mount_simulation
    from catos.replay_api import mount_replay
    from catos.research_api import create_app as create_research_app
    app = mount_workspace(create_research_app(output_dir=output_dir),
                          evidence_root=evidence_root, ui_dist=ui_dist)
    # Read-only approvals and Bot replay progress (step 2); UI approval/launch lives under /api/workspace/demo-bot.
    mount_replay(app, root=replay_root)
    # OKX Demo Bot runs + localhost UI approval/preflight/launch/stop controls (user authorised 2026-12-02).
    from catos.demo_bot_view import mount_demo_bot
    memory_demo = portfolio_demo_credentials_path is None
    if memory_demo and demo_bot_client_factory is None:
        def _no_shared_bot():
            from catos.okx_demo import DemoError
            raise DemoError("本次連線只供四策略組合使用，不讀取單幣 Bot 金鑰。")
        demo_bot_client_factory = _no_shared_bot
    mount_demo_bot(
        app,
        root=demo_bot_root or ROOT / "outputs" / "okx-demo-bot",
        accounts_dir=demo_bot_accounts_dir,
        client_factory=demo_bot_client_factory,
        launcher=demo_bot_launcher,
    )
    # Out-of-the-box 4-engine v3 cross-margin portfolio (Paper + OKX Demo + 3x3 plateau + folder approval).
    from catos_lite.api import mount_portfolio_routes
    iso_hint = portfolio_root or demo_bot_root or simulation_root or output_dir
    is_isolated = iso_hint is not None
    if portfolio_root is not None:
        resolved_portfolio_root = Path(portfolio_root)
    elif iso_hint is not None:
        resolved_portfolio_root = Path(iso_hint).resolve().parent / "core-portfolio"
    else:
        resolved_portfolio_root = ROOT / "outputs" / "core-portfolio"

    resolved_portfolio_ks = portfolio_kill_switch_path
    if resolved_portfolio_ks is None and is_isolated and not os.environ.get("CATOS_KILL_SWITCH"):
        resolved_portfolio_ks = Path(resolved_portfolio_root) / "kill-switch.jsonl"

    resolved_main_accounts = demo_bot_accounts_dir
    if resolved_main_accounts is None and is_isolated and not os.environ.get("CATOS_OKX_DEMO_ACCOUNTS"):
        resolved_main_accounts = Path(resolved_portfolio_root) / "isolated-main-accounts"

    mount_portfolio_routes(
        app,
        project_root=ROOT,
        data_dir=portfolio_data_dir,
        work_dir=Path(resolved_portfolio_root),
        dist_dir=Path(ui_dist) if ui_dist is not None else UI_DIST,
        external_kill_switch_path=Path(resolved_portfolio_ks) if resolved_portfolio_ks is not None else None,
        demo_credentials_path=Path(portfolio_demo_credentials_path) if not memory_demo else None,
        memory_demo=memory_demo,
        main_bot_accounts_dir=Path(resolved_main_accounts) if resolved_main_accounts is not None else None,
        demo_sender=portfolio_demo_sender,
        prefixes=("/api/portfolio", "/api/lite"),
        lazy=True,
        pro_modules_loaded=True,
        # 2026-12-03: strategies run on their own daily schedule until the user stops them (production root only).
        auto_scheduler=not is_isolated and os.environ.get("CATOS_PORTFOLIO_SCHEDULER", "1") != "0",
        notifier=_portfolio_owner_alert,
        # 2026-12-07 Phase B: "external" = the standalone catos_lite.portfolio_daemon trades, this web process
        # only reads (lock-free) and queues start/resume/stop for it; "embedded" = the old in-process thread;
        # "off" = no scheduler. Unset keeps the auto_scheduler behaviour above. Isolated roots (tests) never
        # read the environment variable, only the explicit argument.
        scheduler_mode=(
            portfolio_scheduler_mode
            if portfolio_scheduler_mode is not None or is_isolated
            else (os.environ.get("CATOS_PORTFOLIO_SCHEDULER_MODE") or None)
        ),
    )
    # Read-only CatOS Pro local analytics & simulation endpoints (no external network).
    from catos.pro_analytics import mount_pro_analytics
    mount_pro_analytics(app)
    # Read-only CatOS Pro live public-market & macro intel endpoints (user authorised 2026-12-02).
    from catos.live_intel import mount_live_intel
    mount_live_intel(app)
    # Yaozi replacement engine: radar / options lab / Mountain Capital sources, read-only, own SQLite
    # (data/intel_radar.sqlite3) written by a separate scanner process; never shares the portfolio lock.
    from catos.intel_v2_api import mount_intel_v2
    mount_intel_v2(app)
    # Read-only operations & watchdog status (SoakGuard, attestations, owner-alert readiness, scanner).
    from catos.ops_status import mount_ops_status
    resolved_soak_state = (
        Path(ops_soak_state_dir)
        if ops_soak_state_dir is not None
        else (Path(resolved_portfolio_root).parent / "portfolio-soak-guard" if is_isolated else ROOT / "outputs" / "portfolio-soak-guard")
    )
    resolved_demo_watch = (
        Path(demo_bot_root).parent / "demo-bot-guardian"
        if demo_bot_root is not None
        else (Path(resolved_portfolio_root).parent / "demo-bot-guardian" if is_isolated else ROOT / "outputs" / "demo-bot-guardian")
    )
    resolved_intel_db = (
        Path(ops_intel_db_path)
        if ops_intel_db_path is not None
        else (Path(resolved_portfolio_root).parent / "intel_radar.sqlite3" if is_isolated else ROOT / "data" / "intel_radar.sqlite3")
    )
    mount_ops_status(
        app,
        soak_state_dir=resolved_soak_state,
        portfolio_dir=Path(resolved_portfolio_root),
        demo_watch_dir=resolved_demo_watch,
        owner_alert_path=Path(ops_owner_alert_path) if ops_owner_alert_path is not None else None,
        intel_db_path=resolved_intel_db,
        use_default_owner_alert=not is_isolated,
    )
    # CatOS V2 Declarative Backtest Engine & Unified Multi-Strategy Portfolio Workbench (read-only).
    from catos.backtest_os_api import mount_backtest_os
    mount_backtest_os(app, data_dir=portfolio_data_dir)
    return mount_simulation(app, simulation_root or ROOT / "outputs" / "local-sim-control")


def _port(value):
    if not value.isascii() or not value.isdigit() or not 1024 <= int(value) <= 65535:
        raise argparse.ArgumentTypeError("must be a whole number from 1024 to 65535")
    return int(value)


def service_lock_path():
    """One CatOS service per Windows user, whatever its port or folder.

    The ledger and scheduler locks are per checkout. While 8770 was the only port it
    also kept a second checkout from trading the same OKX account; with ``--port`` this
    lock does. The environment variable is for isolated tests only.
    """
    override = os.environ.get("CATOS_SERVICE_LOCK")
    return Path(override) if override else Path.home() / ".catos" / "workspace-service.lock"


def catos_on(port):
    """Does a CatOS already answer there? One GET to this computer, never through a proxy."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/api/workspace/version", timeout=5) as response:
            return json.loads(response.read(65536)).get("contract") == "catos.workspace.v1"
    except (OSError, ValueError, AttributeError):
        return False


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="CatOS localhost app (UI, research and local-sim) on 127.0.0.1")
    parser.add_argument("--port", type=_port, default=DEFAULT_PORT,
                        help=f"port on 127.0.0.1, 1024-65535 (default {DEFAULT_PORT})")
    parser.add_argument("--legacy-demo-file", type=Path, help="Existing installation only: explicit portfolio Demo key file")
    args = parser.parse_args(argv)
    port = args.port
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        listener.bind(("127.0.0.1", port))
    except OSError:
        listener.close()
        print(f"Port {port} already in use; no owner stopped or alternate port selected.")
        return 2
    from catos_lite.process_lock import SingleInstanceLock, read_owner
    lock = SingleInstanceLock(service_lock_path())
    try:
        # An older CatOS on the default port does not hold the lock, so ask that port too.
        if port != DEFAULT_PORT and catos_on(DEFAULT_PORT):
            print(f"CatOS is already running on port {DEFAULT_PORT}; one per computer. It was not stopped.")
            return 2
        try:
            acquired = lock.acquire(purpose=f"port {port}, {ROOT}")
        except OSError as error:
            print(f"Cannot open {lock.path} ({type(error).__name__}); CatOS was not started.")
            return 2
        if not acquired:
            print("CatOS is already running "
                  f"({read_owner(lock.path).get('purpose') or 'owner unknown'}); one per computer. It was not stopped.")
            return 2
        import uvicorn
        print(f"CatOS http://127.0.0.1:{port}/")
        if not (UI_DIST / "index.html").is_file():
            print("UI is not built yet: run start.bat, or `npm ci && npm run build` "
                  "in frontend/cat-os-vite.")
        app = create_app(portfolio_demo_credentials_path=args.legacy_demo_file) if args.legacy_demo_file else create_app()
        uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port)).run(
            sockets=[listener])
    finally:
        listener.close()
        lock.release()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
