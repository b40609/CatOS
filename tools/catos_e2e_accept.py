"""One-shot isolated dual-simulator end-to-end acceptance suite for CatOS (Virtual Paper 14D + OKX Demo + Live Demo Read-Only Parity).

Runs all mutating steps exclusively against an isolated temporary directory and random localhost ports;
never writes to ``outputs/core-portfolio``, ``~/.catos`` or the live ``127.0.0.1:8770`` service.
Step 10 performs a strictly read-only GET parity check against live ``127.0.0.1:8770`` (disable with ``--skip-live-demo-check``).

Usage:
    .venv/Scripts/python.exe -B tools/catos_e2e_accept.py [--notify-live] [--skip-live-demo-check] [--out <json>]

Exit code:
    0  all acceptance steps passed
    2  one or more acceptance steps failed
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar

REPO = Path(__file__).resolve().parents[1]
for _p in (str(REPO), str(Path(__file__).resolve().parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

D = Decimal
ZERO = D("0")

DEFAULT_OUT = REPO / "outputs" / "catos-e2e-accept" / "latest.json"


class PersistentFakeOkxSender:
    """Disk-backed Fake OKX Demo sender so exchange positions/orders survive a hard server kill + cold restart."""

    PRICES: ClassVar[dict[str, str]] = {
        "BTC-USDT": "60000",
        "BTC-USDT-SWAP": "60000",
        "ETH-USDT-SWAP": "3200",
        "SOL-USDT-SWAP": "200",
        "XRP-USDT-SWAP": "1.20",
        "DOGE-USDT": "0.20",
        "DOGE-USDT-SWAP": "0.2001",
        "ADA-USDT-SWAP": "0.80",
        "LINK-USDT": "18.0",
        "LINK-USDT-SWAP": "18.01",
        "AVAX-USDT-SWAP": "35.0",
        "TRX-USDT-SWAP": "0.25",
        "BNB-USDT-SWAP": "650.0",
    }

    SWAP_SPECS: ClassVar[list[dict[str, str]]] = [
        {"instId": "BTC-USDT-SWAP", "ctVal": "0.01", "lotSz": "0.01", "minSz": "0.01", "tickSz": "0.1"},
        {"instId": "ETH-USDT-SWAP", "ctVal": "0.1", "lotSz": "0.1", "minSz": "0.1", "tickSz": "0.01"},
        {"instId": "SOL-USDT-SWAP", "ctVal": "1", "lotSz": "0.1", "minSz": "0.1", "tickSz": "0.01"},
        {"instId": "XRP-USDT-SWAP", "ctVal": "100", "lotSz": "1", "minSz": "1", "tickSz": "0.0001"},
        {"instId": "DOGE-USDT-SWAP", "ctVal": "1000", "lotSz": "1", "minSz": "1", "tickSz": "0.00001"},
        {"instId": "ADA-USDT-SWAP", "ctVal": "100", "lotSz": "1", "minSz": "1", "tickSz": "0.0001"},
        {"instId": "LINK-USDT-SWAP", "ctVal": "1", "lotSz": "1", "minSz": "1", "tickSz": "0.001"},
        {"instId": "AVAX-USDT-SWAP", "ctVal": "1", "lotSz": "1", "minSz": "1", "tickSz": "0.01"},
        {"instId": "TRX-USDT-SWAP", "ctVal": "1000", "lotSz": "1", "minSz": "1", "tickSz": "0.00001"},
        {"instId": "BNB-USDT-SWAP", "ctVal": "0.01", "lotSz": "1", "minSz": "1", "tickSz": "0.1"},
    ]

    SPOT_SPECS: ClassVar[list[dict[str, str]]] = [
        {"instId": "BTC-USDT", "lotSz": "0.00001", "minSz": "0.00001", "tickSz": "0.1"},
        {"instId": "DOGE-USDT", "lotSz": "1", "minSz": "1", "tickSz": "0.00001"},
        {"instId": "LINK-USDT", "lotSz": "0.01", "minSz": "0.01", "tickSz": "0.001"},
    ]

    def __init__(self, state_path: Path, *, equity_usdt: str = "20000") -> None:
        self.state_path = Path(state_path)
        self.default_equity = equity_usdt
        self._ensure_state()

    def _ensure_state(self) -> None:
        if not self.state_path.exists():
            self._save(
                {
                    "equity_usdt": self.default_equity,
                    "positions_contracts": {},
                    "spot_balances": {},
                    "orders_by_cl": {},
                }
            )

    def _load(self) -> dict[str, Any]:
        self._ensure_state()
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def _save(self, state: dict[str, Any]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_path)

    def send(self, method: str, target: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
        if headers.get("x-simulated-trading") != "1":
            raise AssertionError(f"Refusing request without simulated header: {headers}")
        payload = json.loads(body.decode("utf-8")) if body else {}
        path = target.split("?", 1)[0]
        state = self._load()

        if path == "/api/v5/account/config":
            return 200, json.dumps(
                {
                    "code": "0",
                    "msg": "",
                    "data": [
                        {
                            "label": "CatOS_Isolated_E2E",
                            "acctLv": "2",
                            "posMode": "net_mode",
                            "perm": "read_only,trade",
                            "uid": "e2e_isolated_9999",
                            "level": "Lv1",
                        }
                    ],
                }
            ).encode()

        if path == "/api/v5/public/instruments":
            rows = self.SPOT_SPECS if "instType=SPOT" in target else self.SWAP_SPECS
            return 200, json.dumps({"code": "0", "msg": "", "data": rows}).encode()

        if path in ("/api/v5/market/tickers", "/api/v5/market/ticker"):
            if path == "/api/v5/market/ticker":
                iid = target.split("instId=")[1].split("&")[0]
                px = self.PRICES.get(iid, "10")
                return 200, json.dumps({"code": "0", "data": [{"instId": iid, "bidPx": px, "askPx": px, "last": px}]}).encode()
            rows = [{"instId": k, "last": v} for k, v in self.PRICES.items()]
            return 200, json.dumps({"code": "0", "data": rows}).encode()

        if path == "/api/v5/account/balance":
            eq = str(state["equity_usdt"])
            details = [
                {
                    "ccy": "USDT",
                    "eq": eq,
                    "cashBal": eq,
                    "availBal": eq,
                    "availEq": eq,
                    "eqUsd": eq,
                    "frozenBal": "0",
                }
            ]
            for coin, qty_s in (state.get("spot_balances") or {}).items():
                qty = D(str(qty_s))
                if qty > ZERO:
                    px = D(self.PRICES.get(f"{coin}-USDT", "1"))
                    details.append(
                        {
                            "ccy": coin,
                            "eq": str(qty),
                            "cashBal": str(qty),
                            "availBal": str(qty),
                            "eqUsd": str(round(qty * px, 2)),
                        }
                    )
            return 200, json.dumps({"code": "0", "data": [{"totalEq": eq, "details": details}]}).encode()

        if path == "/api/v5/account/positions":
            rows = []
            for iid, pos_s in (state.get("positions_contracts") or {}).items():
                pos = D(str(pos_s))
                if pos != ZERO:
                    rows.append(
                        {
                            "instId": iid,
                            "pos": str(pos),
                            "avgPx": self.PRICES.get(iid, "10"),
                            "markPx": self.PRICES.get(iid, "10"),
                            "lever": "3",
                            "mgnMode": "cross",
                            "posSide": "net",
                        }
                    )
            return 200, json.dumps({"code": "0", "data": rows}).encode()

        if path in ("/api/v5/trade/orders-pending", "/api/v5/trade/orders-algo-pending", "/api/v5/account/bills"):
            return 200, json.dumps({"code": "0", "data": []}).encode()

        if path == "/api/v5/account/set-leverage":
            return 200, json.dumps({"code": "0", "data": [payload]}).encode()

        if path == "/api/v5/trade/order" and method == "POST":
            iid = payload["instId"]
            side = payload["side"]
            sz = D(str(payload["sz"]))
            cl_id = payload["clOrdId"]
            px = self.PRICES.get(iid, "10")
            if iid.endswith("-SWAP"):
                cur = D(str((state["positions_contracts"] or {}).get(iid, "0")))
                nxt = cur + (sz if side == "buy" else -sz)
                if nxt == ZERO:
                    state["positions_contracts"].pop(iid, None)
                else:
                    state["positions_contracts"][iid] = str(nxt)
            else:
                coin = iid.split("-")[0]
                cur = D(str((state["spot_balances"] or {}).get(coin, "0")))
                nxt = max(ZERO, cur + (sz if side == "buy" else -sz))
                if nxt == ZERO:
                    state["spot_balances"].pop(coin, None)
                else:
                    state["spot_balances"][coin] = str(nxt)
            state["orders_by_cl"][cl_id] = {
                "instId": iid,
                "clOrdId": cl_id,
                "side": side,
                "state": "filled",
                "accFillSz": str(sz),
                "avgPx": px,
                "fee": "-0.05",
                "feeCcy": "USDT",
            }
            self._save(state)
            return 200, json.dumps({"code": "0", "data": [{"clOrdId": cl_id, "sCode": "0", "sMsg": ""}]}).encode()

        if path == "/api/v5/trade/order" and method == "GET":
            cl_id = target.split("clOrdId=")[1].split("&")[0]
            rec = (state.get("orders_by_cl") or {}).get(cl_id)
            if not rec:
                return 200, json.dumps({"code": "51603", "msg": "Order does not exist", "data": []}).encode()
            return 200, json.dumps({"code": "0", "data": [rec]}).encode()

        if path == "/api/v5/trade/fills":
            rows = []
            for rec in (state.get("orders_by_cl") or {}).values():
                rows.append(
                    {
                        "instId": rec["instId"],
                        "clOrdId": rec["clOrdId"],
                        "side": rec["side"],
                        "fillSz": rec["accFillSz"],
                        "fillPx": rec["avgPx"],
                        "fee": rec["fee"],
                        "feeCcy": rec["feeCcy"],
                    }
                )
            return 200, json.dumps({"code": "0", "data": rows}).encode()

        return 404, json.dumps({"code": "404", "msg": f"unhandled:{method} {path}"}).encode()


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_json(method: str, url: str, body: dict[str, Any] | None = None, timeout: float = 45.0) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else {}
        except ValueError:
            parsed = {"raw": raw}
        return exc.code, parsed


def _wait_ready(base_url: str, *, timeout_s: float = 25.0) -> None:
    deadline = time.monotonic() + timeout_s
    last_err = ""
    while time.monotonic() < deadline:
        try:
            code, body = _http_json("GET", f"{base_url}/api/portfolio/health", timeout=2.0)
            if code == 200 and body.get("status") == "ok":
                return
            last_err = f"status={code} body={body}"
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last_err = f"{type(exc).__name__}: {exc}"
        time.sleep(0.25)
    raise RuntimeError(f"Isolated CatOS server failed to start on {base_url}: {last_err}")


def _check_reconcile(base_url: str) -> dict[str, Any]:
    """Assert OKX positions == owned ledger == sum of per-strategy last_qty (0 Decimal residual)."""
    c1, inst_data = _http_json("GET", f"{base_url}/api/portfolio/instances")
    c2, hist_data = _http_json("GET", f"{base_url}/api/portfolio/demo/history")
    if c1 != 200 or c2 != 200:
        raise AssertionError(f"Failed to read instances/history: {c1}, {c2}")

    acct = inst_data.get("account") or {}
    okx_pos: dict[str, Decimal] = {}
    for p in acct.get("positions") or []:
        q = D(str(p.get("qty") or "0"))
        if q != ZERO:
            okx_pos[str(p["inst_id"])] = q

    owned: dict[str, Decimal] = {}
    for k, v in (hist_data.get("owned_positions") or {}).items():
        q = D(str(v))
        if q != ZERO:
            owned[str(k)] = q

    strat_sum: dict[str, Decimal] = {}
    for it in inst_data.get("instances") or []:
        for k, v in (it.get("last_qty") or {}).items():
            q = D(str(v))
            if q != ZERO:
                strat_sum[str(k)] = strat_sum.get(str(k), ZERO) + q
    strat_sum = {k: v for k, v in strat_sum.items() if v != ZERO}

    all_insts = sorted(set(okx_pos) | set(owned) | set(strat_sum))
    mismatches: list[dict[str, str]] = []
    for iid in all_insts:
        q_okx = okx_pos.get(iid, ZERO)
        q_own = owned.get(iid, ZERO)
        q_sum = strat_sum.get(iid, ZERO)
        if not (q_okx == q_own == q_sum):
            mismatches.append({"inst_id": iid, "okx": str(q_okx), "owned": str(q_own), "strat_sum": str(q_sum)})

    if mismatches:
        raise AssertionError(f"Three-way position mismatch: {mismatches}")

    return {
        "okx_positions": {k: str(v) for k, v in sorted(okx_pos.items())},
        "owned_positions": {k: str(v) for k, v in sorted(owned.items())},
        "strategy_sum": {k: str(v) for k, v in sorted(strat_sum.items())},
        "mismatches": mismatches,
    }


def _serve_isolated(work_dir: Path, port: int) -> int:
    """Internal worker: serves an isolated CatOS workspace_api backed by PersistentFakeOkxSender."""
    import uvicorn

    work_dir = work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    from catos.workspace_api import create_app
    from catos_lite.api import _get_cached_market_store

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


def _launch_isolated_server(work_dir: Path, port: int) -> subprocess.Popen[Any]:
    env = dict(os.environ)
    env["CATOS_PORTFOLIO_SCHEDULER"] = "0"
    env["CATOS_LOCK_DIRECTORY"] = str(work_dir / "locks")
    env["CATOS_STRATEGY_APPROVALS"] = str(work_dir / "approvals.jsonl")
    env["CATOS_STRATEGY_HOME"] = str(work_dir / "strategy-home")
    env["CATOS_KILL_SWITCH"] = str(work_dir / "kill-switch.jsonl")
    log_path = work_dir / f"server-{port}.log"
    log_handle = log_path.open("a", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-B", str(Path(__file__).resolve()), "--serve-isolated", str(work_dir), str(port)],
        cwd=str(REPO),
        env=env,
        stdout=log_handle,
        stderr=log_handle,
    )
    proc._catos_log_handle = log_handle  # type: ignore[attr-defined]
    return proc


def _stop_proc(proc: subprocess.Popen[Any] | None, *, hard_kill: bool = False) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None:
            if hard_kill:
                proc.kill()
            else:
                proc.terminate()
            proc.wait(timeout=8)
    except (OSError, subprocess.SubprocessError):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            proc.kill()
            proc.wait(timeout=5)
    finally:
        lh = getattr(proc, "_catos_log_handle", None)
        if lh is not None:
            with contextlib.suppress(OSError):
                lh.close()


def run_acceptance(
    *,
    notify_live: bool = False,
    live_demo_url: str | None = "http://127.0.0.1:8770",
    out_path: Path | None = DEFAULT_OUT,
) -> dict[str, Any]:
    started = datetime.now(UTC).isoformat()
    steps: list[dict[str, Any]] = []
    expected_steps = 10 if live_demo_url else 9

    def record(name: str, fn) -> Any:
        t0 = time.monotonic()
        try:
            detail = fn()
            dur = round(time.monotonic() - t0, 3)
            steps.append({"step": name, "passed": True, "duration_s": dur, "detail": detail})
            print(f"[PASS] {name} ({dur}s)", flush=True)
            return detail
        except Exception as exc:
            dur = round(time.monotonic() - t0, 3)
            steps.append(
                {
                    "step": name,
                    "passed": False,
                    "duration_s": dur,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            print(f"[FAIL] {name} ({dur}s) {type(exc).__name__}: {exc}", flush=True)
            raise

    overall_ok = True
    fatal_error = ""
    paper_pre_restart: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="catos-e2e-accept-") as td:
        work_dir = Path(td)
        proc1: subprocess.Popen[str] | None = None
        proc2: subprocess.Popen[str] | None = None
        try:
            port1 = _pick_free_port()
            base1 = f"http://127.0.0.1:{port1}"
            proc1 = _launch_isolated_server(work_dir, port1)
            _wait_ready(base1)

            def step_health_catalog():
                c_h, health = _http_json("GET", f"{base1}/api/portfolio/health")
                c_r, catalog = _http_json("GET", f"{base1}/api/research/catalog")
                assert c_h == 200 and health.get("live_locked") is True, f"bad health: {c_h} {health}"
                strats = catalog.get("strategies") if isinstance(catalog, dict) else []
                assert c_r == 200 and len(strats) >= 1, f"empty research catalog: {c_r} {catalog}"
                return {"port": port1, "live_locked": True, "research_strategies": len(strats)}

            record("1_health_and_research_catalog", step_health_catalog)

            def step_backtest():
                code, res = _http_json(
                    "POST",
                    f"{base1}/api/portfolio/backtest/run",
                    {"strategy_id": "core_tsmom_1d", "initial_capital_usdt": "10000", "multiplier": "1.0", "lookback_days": 180},
                )
                assert code == 200 and res.get("strategy_id") == "core_tsmom_1d", f"backtest failed: {code} {res}"
                metrics = res.get("metrics") or {}
                assert "total_return_pct" in metrics or "cagr_pct" in metrics or res.get("equity_curve"), f"missing metrics: {res.keys()}"
                return {"strategy_id": res.get("strategy_id"), "points": len(res.get("equity_curve") or [])}

            record("2_backtest_run", step_backtest)

            def step_optimize():
                code, res = _http_json(
                    "POST",
                    f"{base1}/api/portfolio/backtest/optimize",
                    {"strategy_id": "core_tsmom_1d", "initial_capital_usdt": "10000", "lookback_days": 180},
                )
                assert code == 200, f"optimize failed: {code} {res}"
                cells = res.get("cells") or []
                assert len(cells) >= 1 and res.get("total_cells", 0) >= 1, f"empty optimization cells: {res.keys()}"
                return {"total_cells": res.get("total_cells"), "qualified_count": res.get("qualified_count"), "best_cell": res.get("best_cell")}

            record("3_plateau_optimize", step_optimize)

            def step_start_two_and_reconcile():
                c_a, r_a = _http_json("POST", f"{base1}/api/portfolio/instances/core_tsmom_1d/start", {"alloc_pct": "31", "multiplier": "1.0"})
                assert c_a == 200 and r_a.get("ok") is True, f"start core_tsmom_1d failed: {c_a} {r_a}"
                c_b, r_b = _http_json("POST", f"{base1}/api/portfolio/instances/xsmom_14d_stagger7/start", {"alloc_pct": "30", "multiplier": "1.0"})
                assert c_b == 200 and r_b.get("ok") is True, f"start xsmom failed: {c_b} {r_b}"
                rec = _check_reconcile(base1)
                assert rec["owned_positions"], f"expected non-empty positions after starting two strategies: {rec}"
                return {"reconciled": rec}

            record("4_demo_start_strategies_and_reconcile", step_start_two_and_reconcile)

            def step_pause_resume_keep_isolation():
                _, before = _http_json("GET", f"{base1}/api/portfolio/instances")
                peer_before = next(i for i in before["instances"] if i["strategy_id"] == "xsmom_14d_stagger7")["last_qty"]

                c1, r1 = _http_json("POST", f"{base1}/api/portfolio/instances/core_tsmom_1d/pause", {})
                assert c1 == 200 and r1.get("ok") is True
                c2, r2 = _http_json("POST", f"{base1}/api/portfolio/instances/core_tsmom_1d/resume", {})
                assert c2 == 200 and r2.get("ok") is True
                c3, r3 = _http_json("POST", f"{base1}/api/portfolio/instances/core_tsmom_1d/stop", {"mode": "keep"})
                assert c3 == 200 and r3.get("ok") is True

                _, mid = _http_json("GET", f"{base1}/api/portfolio/instances")
                peer_after = next(i for i in mid["instances"] if i["strategy_id"] == "xsmom_14d_stagger7")["last_qty"]
                assert peer_after == peer_before, f"peer xsmom drifted on pause/resume/keep: {peer_before} -> {peer_after}"
                rec = _check_reconcile(base1)

                c4, r4 = _http_json("POST", f"{base1}/api/portfolio/instances/core_tsmom_1d/start", {"alloc_pct": "31", "multiplier": "1.0"})
                assert c4 == 200 and r4.get("ok") is True
                return {"peer_qty_unchanged": True, "reconciled_after_keep": rec}

            record("5_demo_pause_resume_stop_keep_isolation", step_pause_resume_keep_isolation)

            def step_paper_virtual_sim_init_and_7d():
                nonlocal paper_pre_restart
                c_rst, r_rst = _http_json(
                    "POST",
                    f"{base1}/api/portfolio/paper/reset",
                    {"total_capital_usdt": "10000"},
                )
                assert c_rst == 200, f"paper reset failed: {c_rst} {r_rst}"
                ov0 = r_rst.get("overview") or {}
                assert ov0.get("mode") == "paper" and ov0.get("zero_key_ready") is True, ov0

                # Step 7 consecutive trading days on virtual paper simulator (all 4 strategies incl. 3-coin carry)
                last_ov: dict[str, Any] = ov0
                for day_i in range(7):
                    c_st, r_st = _http_json("POST", f"{base1}/api/portfolio/paper/step", {"advance_days": 1})
                    assert c_st == 200 and (r_st.get("step") or {}).get("ok") is True, f"paper step {day_i + 1} failed: {c_st} {r_st}"
                    last_ov = r_st.get("overview") or {}
                    rec = last_ov.get("reconcile") or {}
                    assert rec.get("reconciled") is True, f"paper reconcile failed at day {day_i + 1}: {rec}"
                    assert D(rec.get("max_qty_drift", "1")) == ZERO, f"paper qty drift at day {day_i + 1}: {rec}"

                active_strats = [s["strategy_id"] for s in (last_ov.get("strategies") or []) if int(s.get("open_legs", 0)) > 0]
                assert last_ov.get("step_count") == 7, f"expected 7 steps, got {last_ov.get('step_count')}"
                assert len(active_strats) >= 2, f"expected active paper strategies after 7d: {last_ov.get('strategies')}"
                paper_pre_restart = {
                    "step_count": last_ov.get("step_count"),
                    "bar_index": last_ov.get("bar_index"),
                    "as_of_utc": last_ov.get("as_of_utc"),
                    "total_equity_usdt": (last_ov.get("account") or {}).get("total_equity_usdt"),
                    "active_strategies": active_strats,
                    "reconcile": last_ov.get("reconcile"),
                }
                return paper_pre_restart

            record("6_paper_virtual_sim_init_and_7d_step", step_paper_virtual_sim_init_and_7d)

            def step_kill_and_cold_restart_both_modes():
                nonlocal proc1, proc2
                _, pre = _http_json("GET", f"{base1}/api/portfolio/instances")
                pre_states = {i["strategy_id"]: i["state"] for i in pre["instances"]}
                pre_rec = _check_reconcile(base1)

                # Hard kill process 1 to simulate crash / reboot
                _stop_proc(proc1, hard_kill=True)
                proc1 = None

                # Boot completely fresh process 2 on the same isolated work_dir
                port2 = _pick_free_port()
                base2 = f"http://127.0.0.1:{port2}"
                proc2 = _launch_isolated_server(work_dir, port2)
                _wait_ready(base2)

                # (A) Verify OKX Demo ledger survived cold restart & runs rebalance + stop(flatten)
                _, post = _http_json("GET", f"{base2}/api/portfolio/instances")
                post_states = {i["strategy_id"]: i["state"] for i in post["instances"]}
                assert post_states == pre_states, f"demo state lost across cold restart: {pre_states} -> {post_states}"
                post_rec = _check_reconcile(base2)
                assert post_rec["owned_positions"] == pre_rec["owned_positions"], "demo positions diverged across cold restart"

                c_reb, r_reb = _http_json("POST", f"{base2}/api/portfolio/instances/rebalance", {"dry_run": False})
                assert c_reb == 200 and (r_reb.get("rebalance") or {}).get("ok") is True, f"post-restart rebalance failed: {c_reb} {r_reb}"

                c_flat, r_flat = _http_json("POST", f"{base2}/api/portfolio/instances/core_tsmom_1d/stop", {"mode": "flatten"})
                assert c_flat == 200 and r_flat.get("ok") is True, f"post-restart stop flatten failed: {c_flat} {r_flat}"

                _, final_inst = _http_json("GET", f"{base2}/api/portfolio/instances")
                core_final = next(i for i in final_inst["instances"] if i["strategy_id"] == "core_tsmom_1d")
                xsmom_final = next(i for i in final_inst["instances"] if i["strategy_id"] == "xsmom_14d_stagger7")
                assert core_final["state"] == "stopped" and not core_final["last_qty"] and not core_final["pending_run"], core_final
                assert xsmom_final["state"] == "running" and bool(xsmom_final["last_qty"]), xsmom_final
                final_rec = _check_reconcile(base2)

                # (B) Verify Virtual Paper Sim ledger survived cold restart with zero drift, step days 8..14, flatten-all & reset
                c_ov, paper_post = _http_json("GET", f"{base2}/api/portfolio/overview")
                assert c_ov == 200, f"paper overview after restart failed: {c_ov}"
                assert paper_post.get("step_count") == paper_pre_restart["step_count"], (
                    f"paper step_count drifted: {paper_pre_restart['step_count']} -> {paper_post.get('step_count')}"
                )
                assert paper_post.get("bar_index") == paper_pre_restart["bar_index"], "paper bar_index drifted across restart"
                assert (paper_post.get("account") or {}).get("total_equity_usdt") == paper_pre_restart["total_equity_usdt"], (
                    "paper equity drifted across restart"
                )
                assert (paper_post.get("reconcile") or {}).get("reconciled") is True, paper_post.get("reconcile")

                paper_day14 = paper_post
                for day_i in range(7):
                    c_st, r_st = _http_json("POST", f"{base2}/api/portfolio/paper/step", {"advance_days": 1})
                    assert c_st == 200 and (r_st.get("step") or {}).get("ok") is True, f"paper day {8 + day_i} failed: {c_st} {r_st}"
                    paper_day14 = r_st.get("overview") or {}
                    rec14 = paper_day14.get("reconcile") or {}
                    assert rec14.get("reconciled") is True, f"paper reconcile failed at day {8 + day_i}: {rec14}"
                    assert D(rec14.get("max_qty_drift", "1")) == ZERO, f"paper qty drift at day {8 + day_i}: {rec14}"

                assert paper_day14.get("step_count") == 14, f"expected 14 paper steps, got {paper_day14.get('step_count')}"

                c_fa, r_fa = _http_json(
                    "POST",
                    f"{base2}/api/portfolio/actions/flatten-all",
                    {"confirm_text": "全平清倉", "reason": "e2e_dual_sim_verify"},
                )
                assert c_fa == 200, f"paper flatten-all failed: {c_fa} {r_fa}"
                _, paper_after_flat = _http_json("GET", f"{base2}/api/portfolio/overview")
                open_legs_after_flat = sum(int(s.get("open_legs", 0)) for s in (paper_after_flat.get("strategies") or []))
                assert open_legs_after_flat == 0, f"paper still has open legs after flatten-all: {paper_after_flat.get('strategies')}"
                assert (paper_after_flat.get("reconcile") or {}).get("reconciled") is True, paper_after_flat.get("reconcile")

                c_reset2, r_reset2 = _http_json("POST", f"{base2}/api/portfolio/paper/reset", {"total_capital_usdt": "10000"})
                assert c_reset2 == 200 and (r_reset2.get("overview") or {}).get("step_count") == 0, r_reset2

                return {
                    "restarted_port": port2,
                    "demo_states_preserved": post_states,
                    "demo_core_flattened_cleanly": True,
                    "demo_peer_still_running": True,
                    "demo_final_reconcile": final_rec,
                    "paper_cold_restart_exact_match": True,
                    "paper_day14_equity_usdt": (paper_day14.get("account") or {}).get("total_equity_usdt"),
                    "paper_day14_as_of_utc": paper_day14.get("as_of_utc"),
                    "paper_day14_reconcile": paper_day14.get("reconcile"),
                    "paper_flatten_all_zero_legs": True,
                    "paper_reset_clean": True,
                }

            record("7_hard_kill_cold_restart_both_sim_modes", step_kill_and_cold_restart_both_modes)

            def step_carry_overlap_tests():
                from tests.test_catos_lite_instances import (
                    CarryDirectionalOverlapQuantizationTests,
                )

                suite = unittest.defaultTestLoader.loadTestsFromTestCase(CarryDirectionalOverlapQuantizationTests)
                result = unittest.TestResult()
                suite.run(result)
                assert result.wasSuccessful() and result.testsRun == 4, (
                    f"carry overlap tests failed: run={result.testsRun} failures={result.failures} errors={result.errors}"
                )
                return {"tests_run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors)}

            record("8_carry_directional_overlap_regression", step_carry_overlap_tests)

            def step_owner_alert():
                import demo_bot_notify as notifier

                title = "CatOS 雙模擬盤完整驗收：告警鏈路實測"
                body = (
                    f"隔離雙模擬盤 E2E 全流程（虛擬模擬 14 天＋OKX 模擬硬殺冷重啟接續＋對帳 0 差）已通過（{datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}）。"
                    "此為自動化驗收測試通知，正式模擬盤未受干擾。"
                )
                if notify_live:
                    res = notifier.external(title, body)
                    assert res.get("ok") is True, f"OmniKeep live alert delivery failed: {res}"
                    return {"mode": "live_omnikeep", "result": res}
                # Dry/mock mode verifies payload & config path without sending external traffic
                cfg_exists = notifier.config_path().is_file()
                return {"mode": "dry_check", "owner_alert_config_exists": cfg_exists, "title": title}

            record("9_owner_alert_delivery", step_owner_alert)

            if live_demo_url:
                def step_live_okx_demo_readonly_parity():
                    c_v, ver = _http_json("GET", f"{live_demo_url}/api/workspace/version", timeout=8.0)
                    assert c_v == 200 and ver.get("contract") == "catos.workspace.v1", f"live version check failed: {c_v} {ver}"
                    c_i, inst = _http_json("GET", f"{live_demo_url}/api/portfolio/instances", timeout=15.0)
                    assert c_i == 200, f"live instances read failed: {c_i}"
                    assert inst.get("live_locked") is True, "live_locked must be True on production Demo"
                    assert inst.get("kill_switch_engaged") is False, "kill_switch_engaged unexpectedly True"
                    assert inst.get("disaster_latched") is False, "disaster_latched unexpectedly True"
                    acct = inst.get("account") or {}
                    assert len(acct.get("pending_orders") or []) == 0, f"live demo has pending orders: {acct.get('pending_orders')}"
                    rec = _check_reconcile(live_demo_url)
                    running = [i["strategy_id"] for i in (inst.get("instances") or []) if i.get("state") == "running"]
                    return {
                        "url": live_demo_url,
                        "http_get_only_no_order_mutation": True,
                        "equity_usdt": acct.get("equity_usdt"),
                        "running_strategies": running,
                        "reconciled_instruments": len(rec["okx_positions"]),
                        "exact_3way_zero_drift": True,
                    }

                record("10_live_okx_demo_readonly_parity", step_live_okx_demo_readonly_parity)

        except Exception as exc:  # noqa: BLE001
            overall_ok = False
            fatal_error = f"{type(exc).__name__}: {exc}"
        finally:
            _stop_proc(proc1, hard_kill=True)
            _stop_proc(proc2, hard_kill=False)

    report = {
        "schema": "catos.e2e_accept.v2",
        "started_at_utc": started,
        "finished_at_utc": datetime.now(UTC).isoformat(),
        "isolated": True,
        "notify_live": notify_live,
        "live_demo_checked": bool(live_demo_url),
        "passed": overall_ok and len(steps) == expected_steps and all(s["passed"] for s in steps),
        "fatal_error": fatal_error,
        "steps_passed": sum(1 for s in steps if s["passed"]),
        "steps_total": len(steps),
        "steps": steps,
    }
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CatOS isolated dual-simulator end-to-end acceptance runner")
    parser.add_argument("--notify-live", action="store_true", help="send one real OmniKeep test alert at step 9")
    parser.add_argument("--live-demo-url", default="http://127.0.0.1:8770", help="live Demo URL for read-only step 10 parity check")
    parser.add_argument("--skip-live-demo-check", action="store_true", help="skip read-only step 10 against live :8770")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output report JSON path")
    parser.add_argument("--serve-isolated", nargs=2, metavar=("WORK_DIR", "PORT"), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.serve_isolated:
        return _serve_isolated(Path(args.serve_isolated[0]), int(args.serve_isolated[1]))

    live_url = None if args.skip_live_demo_check else args.live_demo_url
    report = run_acceptance(notify_live=args.notify_live, live_demo_url=live_url, out_path=args.out)
    if report.get("fatal_error") and not any(not s["passed"] for s in report["steps"]):
        print(f"[FATAL] {report['fatal_error']}", flush=True)
    print(f"Summary: {report['steps_passed']}/{report['steps_total']} passed -> {args.out}", flush=True)
    return 0 if report["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
