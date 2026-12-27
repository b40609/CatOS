"""Test-only launcher for the Phase B dual-process E2E (tests/test_catos_lite_phase_b.py).

Starts the REAL standalone daemon (``catos_lite.portfolio_daemon.run_daemon``) or the REAL 8770 app factory
(``catos.workspace_api.create_app`` with ``portfolio_scheduler_mode="external"``) in its own process, with
two test-only substitutions that production code deliberately has no switch for:

  - the OKX sender is a loopback HTTP client to the test's local Fake OKX server (127.0.0.1, zero internet,
    fake credentials K1/S1/P1);
  - the synthetic market series is accepted as fresh, and the 08:05 daily run is moved out of the test
    window so only the queued runs under test trade.

Never point this at production paths: the test passes fresh temp dirs and random free ports only.
"""

from __future__ import annotations

import argparse
import http.client
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


class LoopbackSender:
    """OKX HttpSender that talks plain HTTP to the local Fake OKX test server."""

    def __init__(self, port: int):
        self.port = int(port)

    def send(self, method: str, target: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            conn.request(method, target, body=body or None, headers=headers)
            resp = conn.getresponse()
            return resp.status, resp.read()
        finally:
            conn.close()


def _patches():
    from catos_lite import demo_instances
    from catos_lite import okx_demo_broker as odb

    far = datetime(2999, 1, 1, tzinfo=timezone(timedelta(hours=8)))
    return [
        mock.patch("catos_lite.okx_demo_client.check_public_request", return_value=None),
        mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")),
        mock.patch.object(demo_instances, "daily_run_at", lambda _day: far),
    ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("role", choices=("daemon", "web"))
    ap.add_argument("--fake-okx-port", type=int, required=True)
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--kill-switch", required=True)
    ap.add_argument("--credentials", required=True)
    ap.add_argument("--main-bot-accounts-dir", required=True)
    ap.add_argument("--log", default=None)
    ap.add_argument("--tick-seconds", type=float, default=0.5)
    ap.add_argument("--heartbeat-seconds", type=float, default=0.5)
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--scratch", default=None)
    args = ap.parse_args(argv)

    sender = LoopbackSender(args.fake_okx_port)
    patches = _patches()
    for p in patches:
        p.start()
    if args.role == "daemon":
        from catos_lite.portfolio_daemon import run_daemon

        return run_daemon(
            project_root=REPO,
            work_dir=Path(args.work_dir),
            data_dir=Path(args.data_dir),
            kill_switch_path=Path(args.kill_switch),
            credentials_path=Path(args.credentials),
            main_bot_accounts_dir=Path(args.main_bot_accounts_dir),
            log_path=args.log,
            tick_seconds=args.tick_seconds,
            heartbeat_seconds=args.heartbeat_seconds,
            demo_sender=sender,
            notifier=None,
        )

    from tests.legacy_workspace import create_app

    scratch = Path(args.scratch)
    app = create_app(
        output_dir=scratch / "research",
        evidence_root=scratch / "evidence",
        simulation_root=scratch / "local-sim",
        replay_root=scratch / "replay",
        demo_bot_root=scratch / "demo-bot",
        demo_bot_accounts_dir=Path(args.main_bot_accounts_dir),
        portfolio_root=Path(args.work_dir),
        portfolio_data_dir=Path(args.data_dir),
        portfolio_demo_sender=sender,
        portfolio_kill_switch_path=Path(args.kill_switch),
        portfolio_demo_credentials_path=Path(args.credentials),
        portfolio_scheduler_mode="external",
    )
    _serve(app, args.port)
    return 0


def _serve(app, port: int) -> None:
    """Separate import block so ruff sorts it the same from any working directory."""
    import uvicorn

    uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")).run()


if __name__ == "__main__":
    sys.exit(main())
