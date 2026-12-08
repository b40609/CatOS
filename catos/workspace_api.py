"""CatOS localhost app: research and local-sim APIs plus the built React UI on one port."""

import argparse
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import os
import socket

from fastapi import HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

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


def mount_workspace(app, *, evidence_root=None, ui_dist=None):
    reader = LocalSimReader(evidence_root or ROOT / "outputs" / "local-sim-r4")
    dist = Path(ui_dist) if ui_dist is not None else UI_DIST
    loaded_build = workspace_build()

    @app.middleware("http")
    async def workspace_headers(request, call_next):
        if request.url.hostname != "127.0.0.1":
            return JSONResponse({"detail": "workspace_requires_127_0_0_1"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store, max-age=0"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path == "/":
            response.headers["Content-Security-Policy"] = UI_CSP
        return response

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
                "runtime_controls": [], "observed_at": datetime.now(timezone.utc).isoformat()}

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
               portfolio_demo_credentials_path=None, ops_soak_state_dir=None,
               ops_owner_alert_path=None, ops_intel_db_path=None):
    import os
    from catos.research_api import create_app as create_research_app
    from catos.local_sim_control_api import mount_simulation
    from catos.replay_api import mount_replay
    app = mount_workspace(create_research_app(output_dir=output_dir),
                          evidence_root=evidence_root, ui_dist=ui_dist)
    # Read-only approvals and Bot replay progress (step 2); UI approval/launch lives under /api/workspace/demo-bot.
    mount_replay(app, root=replay_root)
    # OKX Demo Bot runs + localhost UI approval/preflight/launch/stop controls (user authorised 2026-12-02).
    from catos.demo_bot_view import mount_demo_bot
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

    resolved_portfolio_creds = portfolio_demo_credentials_path
    if (
        resolved_portfolio_creds is None
        and is_isolated
        and not os.environ.get("CATOS_PORTFOLIO_DEMO_CREDENTIALS")
    ):
        resolved_portfolio_creds = Path(resolved_portfolio_root) / "isolated-no-demo-creds.json"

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
        demo_credentials_path=Path(resolved_portfolio_creds) if resolved_portfolio_creds is not None else None,
        main_bot_accounts_dir=Path(resolved_main_accounts) if resolved_main_accounts is not None else None,
        demo_sender=portfolio_demo_sender,
        prefixes=("/api/portfolio", "/api/lite"),
        lazy=True,
        pro_modules_loaded=True,
        # 2026-12-03: strategies run on their own daily schedule until the user stops them (production root only).
        auto_scheduler=not is_isolated and os.environ.get("CATOS_PORTFOLIO_SCHEDULER", "1") != "0",
        notifier=_portfolio_owner_alert,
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
    return mount_simulation(app, simulation_root or ROOT / "outputs" / "local-sim-control")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="CatOS localhost app (UI, research and local-sim) on 127.0.0.1:8770")
    parser.parse_args(argv)
    port = 8770
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        listener.bind(("127.0.0.1", port))
    except OSError:
        listener.close()
        print(f"Port {port} already in use; no owner stopped or alternate port selected.")
        return 2
    try:
        import uvicorn
        print(f"CatOS http://127.0.0.1:{port}/")
        if not (UI_DIST / "index.html").is_file():
            print("UI is not built yet: run start.bat, or `npm ci && npm run build` "
                  "in frontend/cat-os-vite.")
        uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port)).run(
            sockets=[listener])
    finally:
        listener.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
