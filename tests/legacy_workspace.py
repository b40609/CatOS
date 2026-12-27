"""Former full workspace used only by isolated regression fixtures."""
import os
from pathlib import Path
from catos.workspace_api import ROOT, UI_DIST, mount_workspace


def create_app(*, output_dir, evidence_root=None, simulation_root=None, ui_dist=None, replay_root=None,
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
        notifier=None,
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


def serve_isolated(work_dir: Path, port: int) -> int:
    """Internal worker: serves an isolated CatOS workspace_api backed by PersistentFakeOkxSender."""
    import uvicorn

    work_dir = work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    from datetime import UTC, datetime
    import json
    from tools.catos_e2e_accept import PersistentFakeOkxSender
    from catos_lite.api import _get_cached_market_store
    from unittest.mock import patch
    patch("catos_lite.okx_demo_client.check_public_request", return_value=None).start()

    synth_data_dir = work_dir / "nonexistent-synth-market"
    ms = _get_cached_market_store(synth_data_dir)
    ms.source = "okx_local_archive"
    ms.source_label = "isolated_e2e_fresh_archive"
    if ms.common_days:
        today_mid = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        today_ms = int(today_mid.timestamp() * 1000)
        shift_ms = today_ms - int(ms.common_days[-1])
        ms.common_days = [int(d) + shift_ms for d in ms.common_days]

    creds = work_dir / "fake-demo-creds.json"
    if not creds.exists():
        creds.write_text(
            json.dumps({"api_key": "k_e2e_mock", "secret": "s_e2e_mock", "passphrase": "p_e2e_mock"}),
            encoding="utf-8",
        )
    sender = PersistentFakeOkxSender(work_dir / "fake_okx_state.json")
    app = create_app(
        output_dir=work_dir / "research",
        simulation_root=work_dir / "sim",
        replay_root=work_dir / "replay",
        demo_bot_root=work_dir / "demo-bot",
        demo_bot_accounts_dir=work_dir / "main-accounts",
        portfolio_root=work_dir / "core-portfolio",
        portfolio_data_dir=synth_data_dir,
        portfolio_kill_switch_path=work_dir / "kill-switch.jsonl",
        portfolio_demo_credentials_path=creds,
        portfolio_demo_sender=sender,
    )

    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(serve_isolated(Path(sys.argv[1]), int(sys.argv[2])))
