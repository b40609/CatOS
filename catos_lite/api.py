"""Standalone FastAPI backend for CatOS-Lite v4 / Phase 1 Cut 2 (127.0.0.1 only, zero Pro dependency).

Provides:
  - Zero-key any-capital (>= 100 U) cross-margin Paper overview, stepping, reset, and restart-reconciled ledger
  - Pre-save real-time spot-illiquid cross-margin stress preview (30% / 40% / +100% squeeze) + 3 Astra presets
  - Four separated trading/risk operator actions (pause / cancel / exit-one / flatten-all)
  - Pure-Decimal fixed-parameter backtest + 70/30 IS/OOS 3x3 plateau parameter optimization (draft-only)
  - Isolated AI Agent strategies/ AST + cold-restart consistency verifier + hash-chained operator approval ledger
  - Live-locked OKX Demo (`x-simulated-trading: 1`) preflight, min-lot roundtrip test, quantized rebalance & flatten
"""

from __future__ import annotations

import json
import threading
from contextlib import asynccontextmanager
import csv
from datetime import UTC, datetime
from decimal import Decimal
import itertools
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .backtest_lite import load_strategy_history_cards, run_fixed_param_backtest
from .config import PRESET_PROFILES, STRATEGY_IDS, STRATEGY_LABELS
from .demo_session import DemoSession, read_demo_credentials
from .demo_instances import (
    ACCOUNT_KV,
    EQUITY_CURVE_KV,
    STOP_MODES,
    STRATEGY_META,
    XSMOM_KV,
    PortfolioScheduler,
    attribute_positions,
    clear_flattened_shares,
    committed_alloc_pct,
    load_instances,
    resolve_xsmom_prev_tranches,
    save_instances,
    single_strategy_targets,
    spot_permission_missing,
    stale_signal_reason,
    validate_params,
)
from .health_monitor import (
    CLEAR_CONFIRM_TEXT as HEALTH_CLEAR_CONFIRM_TEXT,
    HEALTH_MONITOR_KV,
    clear_health_red_latch,
)
from .tail_guard import ALT_SHORT_ENTRIES_KV, TAIL_GUARD_STATUS_KV
from .ledger import DAY_MS, MarketSeriesStore, PaperMarketMismatch
from . import okx_demo_broker as _odb
from .okx_demo_broker import (
    MIN_CONTIGUOUS_SIGNAL_DAYS,
    DemoBrokerError,
    HttpSender,
    flatten_demo_account,
    hard_latch_rearm_block,
    preflight_demo_account,
    resolve_credentials_path,
    run_demo_min_roundtrip_test,
    taipei_day_start_utc,
)
from .strategies import ALL_10_SWAPS, CARRY_3_COINS
from .optimizer import run_plateau_optimization
from .portfolio_runtime import (
    _MARKET_STORE_CACHE,  # noqa: F401 - re-exported for callers of the pre-Phase-B module layout
    HTTP_LOCK_WAIT_S,
    PortfolioRuntime,
    env_float,
    get_cached_market_store,
    normalize_scheduler_mode,
)
from .process_lock import ExecLockBusy
from .shadow_follow import ShadowFollowEngine, WEAK_GATE_POLICY
from .folder_adapter import AUTHORIZED_10_SWAPS, MAX_LOOKBACK_BARS, TIMEFRAME_MS
from .strategy_approval import (
    ApprovalAmbiguousIdError,
    ApprovalPersistenceUncertainError,
    ApprovalSupersededError,
    StrategyApprovalLedger,
    _ast_static_audit,
    _build_default_params,
    inspect_strategy_folder,
    verify_folder_strategy,
)

D = Decimal
ZERO = D("0")
LITE_VERSION = "0.5.0-beta.1"

_FETCH_MARKET_CMD = (
    ".venv\\Scripts\\python.exe -B tools\\fetch_okx_multi_research.py "
    "--output-dir data\\okx\\btcdom-research --days 1825 "
    "--spot-ids BTC-USDT DOGE-USDT LINK-USDT --resume"
)


# Real OKX archive basis (data/okx/btcdom-research): BNB-USDT-SWAP started funding 7 days after listing
# (2022-12-24..2022-12-30) with 0 gaps thereafter; allow only this observed 7-day listing head gap.
MAX_LISTING_FUNDING_HEAD_GAP_DAYS = 7


def _csv_full_days(path: Path) -> set[int]:
    slots: dict[int, set[int]] = {}
    try:
        with path.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                ms = int(row["open_time_ms"])
                slots.setdefault((ms // DAY_MS) * DAY_MS, set()).add(ms)
    except (OSError, ValueError, KeyError, TypeError):
        return set()
    return {d for d, pts in slots.items() if len(pts) >= 6}


def _csv_funding_days(path: Path) -> set[int]:
    days: set[int] = set()
    try:
        with path.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                days.add((int(row["funding_time_ms"]) // DAY_MS) * DAY_MS)
    except (OSError, ValueError, KeyError, TypeError):
        return set()
    return days


def _funding_ok(fdays: set[int], common: list[int]) -> bool:
    if not fdays:
        return False
    first_f = min(fdays)
    if first_f > common[0] + MAX_LISTING_FUNDING_HEAD_GAP_DAYS * DAY_MS or common[-1] not in fdays:
        return False
    return all(d in fdays for d in common if d >= first_f)


def _archive_problems(market_store: MarketSeriesStore) -> list[str]:
    common = market_store.common_days
    if len(common) < MIN_CONTIGUOUS_SIGNAL_DAYS:
        return [f"共同交易日不足 {MIN_CONTIGUOUS_SIGNAL_DAYS} 天"]
    if any(b - a != DAY_MS for a, b in itertools.pairwise(common)):
        return ["共同交易日存在缺日"]
    root, problems, last_days = market_store.data_dir, [], {}
    for sym in (*ALL_10_SWAPS, *(f"{c}-USDT" for c in CARRY_3_COINS)):
        if root is not None:
            days = _csv_full_days(root / sym / "candles_4h.csv")
        elif sym.endswith("-SWAP"):
            days = {b.open_time_ms for b in (market_store.daily_bars.get(sym) or [])}
        else:
            days = set((market_store.spot_closes.get(sym) or {}).keys())
        if len(days) < MIN_CONTIGUOUS_SIGNAL_DAYS or not all(d in days for d in common):
            problems.append(f"{sym} K 線不完整")
        else:
            last_days[sym] = max(days)
        if sym.endswith("-SWAP"):
            fdays = (
                _csv_funding_days(root / sym / "funding_full.csv")
                if root is not None
                else set((market_store.daily_funding_by_coin.get(sym.split("-")[0]) or {}).keys())
            )
            if not _funding_ok(fdays, common):
                problems.append(f"{sym} 資金費不完整")
    if last_days:
        latest = max(last_days.values())
        lagged = [s for s, d in last_days.items() if d != latest]
        if lagged:
            problems.append(f"{'、'.join(lagged[:3])} 最後交易日不一致")
        elif latest != common[-1]:
            problems.append("各標的最後交易日與共同交易日不一致")
    return problems


def _market_activation_error(market_store: MarketSeriesStore, snap: dict[str, Any] | None = None) -> str | None:
    """Reject strategy activation when local OKX archive is missing or incomplete."""
    snap = snap if snap is not None else market_store.snapshot_at(len(market_store.common_days) - 1)
    fresh_ok, reason = _odb.check_market_signal_freshness(snap, max_stale_days=10**9)
    src = str(snap.get("source", ""))
    if not fresh_ok:
        prefix = "缺少完整的 OKX 真實歷史行情（目前為範例資料）" if src != "okx_local_archive" else f"本機 OKX 歷史行情不完整（{reason}）"
        return f"{prefix}，無法啟用策略。請先在專案資料夾執行：{_FETCH_MARKET_CMD}；下載完成後重新啟動 CatOS 再啟用。"
    if src == "okx_local_archive":
        problems = _archive_problems(market_store)
        if problems:
            head = "、".join(problems[:4]) + ("…" if len(problems) > 4 else "")
            return f"本機 OKX 歷史行情不完整（{head}），無法啟用策略。請補抓歷史行情：{_FETCH_MARKET_CMD}；完成後重新啟動 CatOS 再啟用。"
    return None

DEMO_48H_CHECKLIST: list[dict[str, Any]] = [
    {
        "id": "D1",
        "title": "全倉 USDT 活水池＋現貨賣不掉壓測與成對縮倉保護",
        "detail": "驗證 acctLv=2 單幣全倉（tdMode=cross）下，目前設定的套利現貨、方向倍率與單幣淨上限，假設現貨完全賣不掉時雙向 30%／單幣 40% 壓後全倉保證金率仍 >= 3.0x，跳漲達門檻成對縮倉換回 USDT。",
        "status": "cut2_ready",
    },
    {
        "id": "D2",
        "title": "雙腿部分成交、小帳戶張數向下取整與斷線重啟冪等",
        "detail": "OKX Demo 實機執行雙腿開平並依 ctVal/lotSz/minSz 向下取整再驗算淨曝險；注入部分成交／撤單晚到／斷線重啟，裸腿逾 5 秒停增倉並限價修復，未知單絕不重送。",
        "status": "cut2_ready",
    },
    {
        "id": "D3",
        "title": "套利與三核同幣反向：單策略退出不誤平別人的倉",
        "detail": "同時送四組相反目標，測單策略停用、重啟與全平；每商品單一寫入者，各策略成交／費用／資金費分攤總和等於交易所流水。",
        "status": "paper_verified",
    },
    {
        "id": "D4",
        "title": "帳戶模式核對與分層日損防線（10% 停新增／15% 全平）",
        "detail": "核對 acctLv=2、單向持倉 net_mode、無提幣權限與陌生手動持倉；新安裝預設日損達 -10% 告警並暫停新增，達 -15% 只減倉全平並觸發共用 Kill-Switch（既有安裝維持原設定）。",
        "status": "paper_verified",
    },
    {
        "id": "D5",
        "title": "資金費逐筆對帳與負費／缺費保護",
        "detail": "直接串接 OKX GET /api/v5/account/bills?type=8 按 billId 去重寫入 lite_demo.sqlite3 並核對精確幣別與金額，含 30 日負費安全閥。",
        "status": "cut2_ready",
    },
    {
        "id": "D6",
        "title": "環境硬隔離與無 Pro 外圍獨立冷啟動",
        "detail": "無憑證冷啟 Paper 全程 0 私人請求；Demo 強制帶 x-simulated-trading: 1；Live 寫入程式層硬鎖；完全獨立 Repo 零完整版依賴。",
        "status": "paper_verified",
    },
]


class ConfigPatchRequest(BaseModel):
    patch: dict[str, Any] = Field(default_factory=dict)


class PaperStepRequest(BaseModel):
    advance_days: int = Field(default=1, ge=0, le=30)


class PaperResetRequest(BaseModel):
    total_capital_usdt: str = Field(default="1000")
    preset_id: str | None = Field(default=None)


class PauseRequest(BaseModel):
    paused: bool


class ExitStrategyRequest(BaseModel):
    strategy_id: str


class FlattenAllRequest(BaseModel):
    confirm_text: str = Field(default="")
    reason: str = Field(default="operator_ui_flatten")


class BacktestRequest(BaseModel):
    strategy_id: str
    initial_capital_usdt: str = Field(default="1000")
    multiplier: str = Field(default="1.0")
    lookback_days: int = Field(default=365, ge=30, le=1500)
    fee_bps: str = Field(default="5")
    top_k: int = Field(default=2, ge=1, le=4)
    target_ann_vol_pct: str = Field(default="25")


class OptimizeRequest(BaseModel):
    strategy_id: str
    initial_capital_usdt: str = Field(default="1000")
    lookback_days: int = Field(default=365, ge=60, le=730)
    fee_bps: str = Field(default="5")


class StrategyApproveRequest(BaseModel):
    confirm_text: str = Field(default="")
    operator_note: str = Field(default="")
    expected_source_sha256: str = Field(default="")
    expected_manifest_sha256: str = Field(default="")


class StrategyRevokeRequest(BaseModel):
    confirm_text: str = Field(default="")
    reason: str = Field(default="operator_ui_revoke")


class DemoRoundtripRequest(BaseModel):
    inst_id: str = Field(default="DOGE-USDT-SWAP")
    confirm_text: str = Field(default="")


class DemoRebalanceRequest(BaseModel):
    dry_run: bool = Field(default=True)
    confirm_text: str = Field(default="")


class DemoFlattenRequest(BaseModel):
    confirm_text: str = Field(default="")
    reason: str = Field(default="operator_demo_flatten")


class DemoRearmRequest(BaseModel):
    confirm_text: str = Field(default="")
    reason: str = Field(default="operator_demo_rearm")


class HealthClearRequest(BaseModel):
    confirm_text: str = Field(default="")
    reason: str = Field(default="")


class InstanceStartRequest(BaseModel, extra="forbid"):
    alloc_pct: str | None = Field(default=None)
    multiplier: str | None = Field(default=None)


class InstanceStopRequest(BaseModel):
    mode: str = Field(default="keep")


class InstanceParamsRequest(BaseModel):
    alloc_pct: str
    multiplier: str | None = Field(default=None)


class InstancesRebalanceRequest(BaseModel):
    dry_run: bool = Field(default=True)


class ShadowBootstrapRequest(BaseModel):
    base_nav_usdt: str = Field(default="64750")


class ShadowTickRequest(BaseModel):
    slot_id: str | None = Field(default=None)
    source: str = Field(default="local_archive")
    trigger: str = Field(default="api")


def _get_cached_market_store(data_dir: Path) -> MarketSeriesStore:
    """Kept for callers of the pre-Phase-B layout (tools/catos_e2e_accept.py)."""
    return get_cached_market_store(data_dir)


def _guard_local_origin(request: Request) -> None:
    """Block cross-origin / cross-site browser requests (including GET side-channel probes) while keeping local CLI/TestClient intact."""
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site == "cross-site":
        raise HTTPException(status_code=403, detail="cross_site_forbidden")
    origin = request.headers.get("origin")
    if origin is not None:
        parsed = urlparse(origin)
        if parsed.scheme not in ("http", "https") or parsed.hostname not in ("127.0.0.1", "localhost"):
            raise HTTPException(status_code=403, detail="cross_origin_forbidden")


def _is_sha256_hex(value: str) -> bool:
    return len(value) == 64 and all(ch in "0123456789abcdef" for ch in value)


def scan_folder_strategies(
    project_root: Path,
    approval_ledger: StrategyApprovalLedger | None = None,
) -> list[dict[str, Any]]:
    """Bounded, symlink-safe read-only scan of strategies/<id>/ with full 64-hex SHA-256 & approval match."""
    strat_dir = project_root / "strategies"
    if not strat_dir.is_dir():
        return []
    active_approvals: dict[str, dict[str, Any]] = {}
    if approval_ledger is not None:
        active_approvals, _ = approval_ledger.active_approvals()

    items: list[dict[str, Any]] = []
    for sub in sorted(strat_dir.iterdir()):
        if not sub.is_dir() or sub.name.startswith(".") or sub.name.startswith("_"):
            continue
        try:
            snap = inspect_strategy_folder(project_root, sub.name)
            manifest = snap.get("manifest") if isinstance(snap.get("manifest"), dict) else None
            m_sha = str(snap.get("manifest_sha256") or "")
            s_sha = str(snap.get("source_sha256") or "")
            if not snap.get("ok") or manifest is None:
                err_msg = str(snap.get("error") or "策略檔案讀取失敗")
                items.append(
                    {
                        "folder": sub.name,
                        "strategy_id": str(manifest.get("strategy_id") or sub.name) if manifest else sub.name,
                        "version": str(manifest.get("version") or "—") if manifest else "—",
                        "description": err_msg[:56],
                        "manifest_sha256": m_sha,
                        "source_sha256": s_sha,
                        "static_ok": False,
                        "approved": False,
                        "approval_id": "",
                        "hash_changed": False,
                        "status_note": err_msg,
                    }
                )
                continue

            sid = str(manifest.get("strategy_id") or sub.name)
            ver = str(manifest.get("version") or "v1")
            desc = str(manifest.get("name") or manifest.get("summary") or manifest.get("description") or "資料夾自訂策略")
            if len(desc) > 56:
                desc = desc[:56] + "…"
            src_bytes: bytes = snap["source_bytes"]
            try:
                src_text = src_bytes.decode("utf-8")
                ast_issues = _ast_static_audit(src_text)
            except UnicodeDecodeError:
                ast_issues = ["strategy.py 必須為有效 UTF-8 編碼"]
            if not ast_issues:
                try:
                    _build_default_params(manifest)
                except (ValueError, TypeError, OverflowError) as exc:
                    ast_issues = [str(exc)]
            static_ok = len(ast_issues) == 0
            app_rec = active_approvals.get(sub.name)
            is_approved = False
            approval_id = ""
            hash_changed = False
            if app_rec:
                if app_rec.get("manifest_sha256") == m_sha and app_rec.get("source_sha256") == s_sha:
                    is_approved = True
                    approval_id = str(app_rec.get("approval_id", ""))
                else:
                    hash_changed = True
            if not static_ok:
                note = f"靜態檢核未過：{ast_issues[0]}"
            elif is_approved:
                note = f"本人已核准（{approval_id[:10]}…，雜湊吻合）"
            elif hash_changed:
                note = "檔案雜湊已變更，舊核准自動失效，須重跑一致性並重新核准"
            else:
                note = "通過快速靜態檢核（可點「驗證一致性」後由本人核准）"
            items.append(
                {
                    "folder": sub.name,
                    "strategy_id": sid,
                    "version": ver,
                    "description": desc,
                    "manifest_sha256": m_sha,
                    "source_sha256": s_sha,
                    "static_ok": static_ok,
                    "approved": is_approved,
                    "approval_id": approval_id,
                    "hash_changed": hash_changed,
                    "status_note": note,
                }
            )
        except Exception as exc:  # noqa: BLE001 - isolate single-folder error so sibling strategies stay intact
            items.append(
                {
                    "folder": sub.name,
                    "strategy_id": sub.name,
                    "version": "—",
                    "description": "策略資料夾解析失敗",
                    "manifest_sha256": "",
                    "source_sha256": "",
                    "static_ok": False,
                    "approved": False,
                    "approval_id": "",
                    "hash_changed": False,
                    "status_note": f"解析錯誤：{exc}",
                }
            )
    return items


def mount_portfolio_routes(
    app: FastAPI,
    *,
    project_root: Path | None = None,
    data_dir: Path | None = None,
    work_dir: Path | None = None,
    dist_dir: Path | None = None,
    external_kill_switch_path: Path | None = None,
    approvals_path: Path | None = None,
    demo_credentials_path: Path | None = None,
    memory_demo: bool = False,
    trial_prepare=None,
    main_bot_accounts_dir: Path | None = None,
    demo_sender: HttpSender | None = None,
    prefixes: tuple[str, ...] = ("/api/portfolio", "/api/lite"),
    lazy: bool = False,
    pro_modules_loaded: bool = False,
    auto_scheduler: bool = False,
    notifier: Any = None,
    scheduler_mode: str | None = None,
) -> FastAPI:
    root = (project_root or Path.cwd()).resolve()
    resolved_work = work_dir if work_dir is not None else (root / "outputs" / "core-portfolio")
    resolved_dist = dist_dir if dist_dir is not None else (root / "frontend" / "cat-os-vite" / "dist")
    # 2026-12-07 Phase B: None keeps the legacy switch (auto_scheduler True -> embedded thread, else none).
    mode = normalize_scheduler_mode(scheduler_mode)
    if mode is None:
        mode = "embedded" if auto_scheduler else "off"
    if memory_demo and mode == "external":
        raise ValueError("記憶體金鑰僅供查詢，無法使用外部排程。")
    if trial_prepare is not None and (not memory_demo or mode != "embedded"):
        raise ValueError("Windows 試用版只允許記憶體金鑰及內建排程。")
    if memory_demo and trial_prepare is None:
        mode = "off"
    session = DemoSession(trial=trial_prepare is not None) if memory_demo else None

    def _publish_ctx(built: dict[str, Any]) -> None:
        app.state.engine = built["engine"]
        app.state.market_store = built["market_store"]
        app.state.demo_store = built["demo_store"]
        app.state.approval_ledger = built["approval_ledger"]

    runtime = PortfolioRuntime(
        project_root=root,
        data_dir=data_dir,
        work_dir=resolved_work,
        kill_switch_path=external_kill_switch_path,
        approvals_path=approvals_path,
        demo_credentials_path=demo_credentials_path,
        demo_session=session,
        main_bot_accounts_dir=main_bot_accounts_dir,
        demo_sender=demo_sender,
        lazy=lazy,
        on_ctx=_publish_ctx,
    )
    app.state.portfolio_runtime = runtime
    app.state.portfolio_scheduler_mode = mode
    # Paper engine (local SQLite, no OKX I/O) keeps its own in-process lock; it never waits for the exec lock.
    paper_lock = threading.RLock()

    @app.exception_handler(PaperMarketMismatch)
    async def _market_mismatch(_request: Request, exc: PaperMarketMismatch) -> JSONResponse:
        return JSONResponse(status_code=409, content={"reason": "paper_market_mismatch", "message": str(exc)})

    http_wait = env_float("CATOS_PORTFOLIO_HTTP_LOCK_WAIT_S", HTTP_LOCK_WAIT_S)

    if not getattr(app.state, "portfolio_exec_busy_handler", False):

        async def _exec_busy_handler(_request: Request, exc: Exception) -> JSONResponse:
            busy = exc if isinstance(exc, ExecLockBusy) else ExecLockBusy("unknown")
            return JSONResponse(
                status_code=409,
                content={"detail": busy.message_zh(), "code": "portfolio_exec_lock_busy", "holder": busy.holder},
            )

        app.add_exception_handler(ExecLockBusy, _exec_busy_handler)
        app.state.portfolio_exec_busy_handler = True

    def _ctx() -> dict[str, Any]:
        return runtime.ctx()

    if not lazy:
        _ctx()

    def _resolve_ks() -> Path:
        return runtime.resolve_ks()

    def _http_exec(purpose: str):
        """Cross-process single-writer section for an HTTP write; busy -> ExecLockBusy -> 409 (nothing written)."""
        return runtime.exec_section(f"http:{purpose}", wait=http_wait)

    def _connect_demo_from_config():
        return runtime.connect_demo()

    def _refresh_account() -> dict[str, Any]:
        if session is not None:
            session.account_known = False
        view = runtime.refresh_account(wait=http_wait)
        if session is not None:
            session.account_known = True
        return view

    def _instances_rebalance(trigger: str, *, dry_run: bool = False) -> dict[str, Any]:
        """Rebalance the OKX Demo book from the independent strategy instances (single writer, exec lock)."""
        _require_connection()
        return runtime.instances_rebalance(trigger, dry_run=dry_run, wait=http_wait)

    scheduler: PortfolioScheduler | None = None
    if mode == "embedded":
        scheduler = runtime.build_scheduler(notifier=notifier, mode="embedded")
        previous_lifespan = app.router.lifespan_context
        sched = scheduler

        @asynccontextmanager
        async def _lifespan(application):
            async with previous_lifespan(application):
                sched.start()
                try:
                    yield
                finally:
                    sched.stop()

        app.router.lifespan_context = _lifespan
    app.state.portfolio_scheduler = scheduler

    def _scheduler_status(instances: dict[str, dict[str, Any]]) -> dict[str, Any]:
        if mode == "external":
            return runtime.external_scheduler_status(instances)
        if scheduler is None:
            return {
                "enabled": False,
                "thread_alive": False,
                "next_run_at": None,
                "daily_run_time_taipei": "08:05",
                "mode": "off",
            }
        return scheduler.public_status(instances)

    def _save_or_queue(store: Any, instances: dict[str, dict[str, Any]], sid: str, trigger: str) -> dict[str, Any] | None:
        """External mode: save the instances AND queue the run for the daemon in ONE SQLite transaction (the
        daemon reads lock-free, so it sees both or neither). Other modes: plain save, None."""
        if mode != "external":
            save_instances(store, instances)
            return None
        return runtime.queue_run_request(trigger, sid=sid, instances=instances)

    def _save_or_cancel(store: Any, instances: dict[str, dict[str, Any]], sid: str) -> None:
        """R1 B3 (2026-12-08): a pause / stop-keep revokes this strategy's queued start/resume in the same
        transaction as the state change (external mode); other strategies' queued requests are untouched."""
        if mode == "external":
            runtime.cancel_run_request(sid, instances=instances)
        else:
            save_instances(store, instances)

    def _bump_intent(rec: dict[str, Any]) -> None:
        rec["intent_rev"] = int(rec.get("intent_rev") or 0) + 1

    def _queued_response(sid: str, rec: dict[str, Any], req: dict[str, Any]) -> dict[str, Any]:
        """External mode: the change is saved and a run is queued for the daemon (returns at once)."""
        status = runtime.external_scheduler_status(runtime.peek_instances())
        out: dict[str, Any] = {
            "ok": True,
            "queued_for_daemon": True,
            "request": req,
            "instance": _public_instance(sid, rec),
            "daemon_alive": bool(status.get("daemon_alive")),
            "note": "已存檔並排入獨立排程行程，數秒內自動調倉；結果看策略的最近執行紀錄。",
        }
        if not status.get("daemon_alive"):
            out["warning"] = "獨立排程行程目前沒有心跳（可能未啟動）；變更已保存，排程行程啟動後會自動接手。"
        return out

    history_cards_cache: dict[str, Any] = {}

    def _history_card(sid: str) -> dict[str, Any] | None:
        if not history_cards_cache:
            try:
                for card in load_strategy_history_cards(root):
                    history_cards_cache[str(card.get("strategy_id"))] = card
            except (OSError, ValueError):
                return None
        return history_cards_cache.get(sid)

    def _public_instance(sid: str, rec: dict[str, Any], *, curve_points: int = 400) -> dict[str, Any]:
        out = {k: v for k, v in rec.items() if k not in ("pnl_curve", "runs")}
        out["label"] = STRATEGY_LABELS.get(sid, sid)
        out["meta"] = STRATEGY_META.get(sid, {})
        out["pnl_curve"] = (rec.get("pnl_curve") or [])[-curve_points:]
        out["runs"] = (rec.get("runs") or [])[-20:]
        out["history_card"] = _history_card(sid)
        return out

    def _instance_or_404(instances: dict[str, dict[str, Any]], sid: str) -> dict[str, Any]:
        if sid not in STRATEGY_IDS or sid not in instances:
            raise HTTPException(status_code=404, detail=f"沒有這個策略：{sid}")
        return instances[sid]

    def _parse_dec(raw: str | None, default: Decimal, label: str) -> Decimal:
        if raw is None or str(raw).strip() == "":
            return default
        try:
            return D(str(raw).strip())
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"{label}不是數字：{raw}") from exc

    def _now_iso() -> str:
        return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _run_after_change(trigger: str) -> dict[str, Any]:
        try:
            res = _instances_rebalance(trigger)
            return {"ok": bool(res.get("ok")), "rebalance": res}
        except DemoBrokerError as exc:
            return {"ok": False, "error": str(exc)}

    router = APIRouter(dependencies=[Depends(_guard_local_origin)])

    def _require_connection(*, allow_bound_stop: bool = False):
        if session is not None and not session.ready:
            if allow_bound_stop and runtime.demo_store.kv_get(DemoSession.BINDING):
                return
            raise HTTPException(409, "請先到帳戶總覽的「OKX 模擬」連線。")

    def _require_trading_mode():
        if session is not None:
            raise HTTPException(409, "本版只提供查詢與停止留倉，平倉請回 OKX 模擬盤。")

    @router.get("/demo/session")
    def demo_connection():
        return {
            "mode": "memory" if session else "file",
            "connected": bool(session and session.ready),
            "uid_suffix": session.suffix if session else "",
            "market_error": _market_activation_error(_ctx()["market_store"]),
        }

    @router.post("/demo/session")
    def connect_session(credentials=Depends(read_demo_credentials)):
        if session is None:
            raise HTTPException(409, "目前使用指定檔案，無法切換。")
        with _http_exec("demo_session"):
            session.bind(credentials, runtime)
        return demo_connection()

    @router.get("/health")
    def portfolio_health() -> dict[str, Any]:
        c = _ctx()
        m_store = c["market_store"]
        return {
            "status": "ok",
            "edition": "catos" if pro_modules_loaded else "lite",
            "version": LITE_VERSION,
            "mode": "paper",
            "zero_key_ready": True,
            "demo_broker_ready": True,
            "pro_modules_loaded": pro_modules_loaded,
            "live_locked": True,
            "data_source": m_store.source,
            "data_source_label": m_store.source_label,
            "days_available": len(m_store.common_days),
            "ui_ready": (resolved_dist / "index.html").is_file() or (resolved_dist / "lite.html").is_file(),
        }

    @router.get("/overview")
    def portfolio_overview() -> dict[str, Any]:
        with paper_lock:
            return _ctx()["engine"].get_overview()

    @router.get("/strategies")
    def portfolio_strategies() -> dict[str, Any]:
        with paper_lock:
            eng = _ctx()["engine"]
            cfg = eng.get_config()
            preview = eng.preview_config({})
            return {
                "config": cfg.to_dict(),
                "preview": preview,
                "presets": list(PRESET_PROFILES.values()),
                "history_cards": load_strategy_history_cards(root),
            }

    @router.post("/config/preview")
    def portfolio_config_preview(req: ConfigPatchRequest) -> dict[str, Any]:
        with paper_lock:
            try:
                return _ctx()["engine"].preview_config(req.patch)
            except PaperMarketMismatch:
                raise
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"配置格式錯誤：{exc}") from exc

    @router.post("/config/apply")
    def portfolio_config_apply(req: ConfigPatchRequest) -> dict[str, Any]:
        with paper_lock:
            try:
                res = _ctx()["engine"].apply_config(req.patch)
            except PaperMarketMismatch:
                raise
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"配置套用失敗：{exc}") from exc
            if not res["applied"]:
                return JSONResponse(status_code=422, content=res)
            return res

    @router.post("/paper/step")
    def portfolio_paper_step(req: PaperStepRequest) -> dict[str, Any]:
        with paper_lock:
            eng = _ctx()["engine"]
            res = eng.step_rebalance(advance_days=req.advance_days)
            if not res.get("ok"):
                return JSONResponse(status_code=409, content=res)
            return {"step": res, "overview": eng.get_overview()}

    @router.post("/paper/reset")
    def portfolio_paper_reset(req: PaperResetRequest) -> dict[str, Any]:
        with paper_lock:
            eng = _ctx()["engine"]
            try:
                cap = D(req.total_capital_usdt)
            except Exception as exc:
                raise HTTPException(status_code=400, detail="無效的起始本金數字。") from exc
            res = eng.reset_paper(total_capital_usdt=cap, preset_id=req.preset_id)
            if not res.get("ok"):
                return JSONResponse(status_code=422, content={"reset": res, "overview": eng.get_overview()})
            return {"reset": res, "overview": eng.get_overview()}

    @router.get("/trading")
    def portfolio_trading() -> dict[str, Any]:
        with paper_lock:
            return _ctx()["engine"].get_trading_view()

    @router.post("/actions/pause")
    def portfolio_action_pause(req: PauseRequest) -> dict[str, Any]:
        with paper_lock:
            eng = _ctx()["engine"]
            res = eng.set_pause_new_entries(req.paused)
            if not res["ok"]:
                return JSONResponse(status_code=409, content=res)
            return {"action": res, "trading": eng.get_trading_view()}

    @router.post("/actions/cancel-orders")
    def portfolio_action_cancel_orders() -> dict[str, Any]:
        with paper_lock:
            eng = _ctx()["engine"]
            res = eng.cancel_all_open_orders()
            return {"action": res, "trading": eng.get_trading_view()}

    @router.post("/actions/exit-strategy")
    def portfolio_action_exit_strategy(req: ExitStrategyRequest) -> dict[str, Any]:
        with paper_lock:
            eng = _ctx()["engine"]
            res = eng.exit_single_strategy(req.strategy_id)
            if not res.get("ok"):
                return JSONResponse(status_code=422, content=res)
            return {"action": res, "trading": eng.get_trading_view()}

    @router.post("/actions/flatten-all")
    def portfolio_action_flatten_all(req: FlattenAllRequest) -> dict[str, Any]:
        if req.confirm_text.strip() != "全平清倉":
            raise HTTPException(status_code=400, detail="請正確輸入「全平清倉」四字確認執行緊急全平。")
        with paper_lock:
            eng = _ctx()["engine"]
            res = eng.emergency_flatten_all(reason=req.reason or "operator_ui_flatten")
            if not res["ok"]:
                return JSONResponse(status_code=409, content={"action": res, "message": res["message"]})
            return {"action": res, "trading": eng.get_trading_view()}

    @router.post("/backtest/run")
    def portfolio_backtest_run(req: BacktestRequest) -> dict[str, Any]:
        c = _ctx()
        try:
            return run_fixed_param_backtest(
                c["market_store"],
                strategy_id=req.strategy_id,
                initial_capital_usdt=D(req.initial_capital_usdt),
                multiplier=D(req.multiplier),
                lookback_days=req.lookback_days,
                fee_bps=D(req.fee_bps),
                top_k=req.top_k,
                target_ann_vol_pct=D(req.target_ann_vol_pct),
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"回測執行失敗：{exc}") from exc

    @router.post("/backtest/optimize")
    def portfolio_backtest_optimize(req: OptimizeRequest) -> dict[str, Any]:
        c = _ctx()
        try:
            return run_plateau_optimization(
                c["market_store"],
                strategy_id=req.strategy_id,
                initial_capital_usdt=D(req.initial_capital_usdt),
                lookback_days=req.lookback_days,
                fee_bps=D(req.fee_bps),
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"參數高原優化失敗：{exc}") from exc

    @router.post("/strategies/folder/{folder}/verify")
    def portfolio_strategy_folder_verify(folder: str) -> dict[str, Any]:
        c = _ctx()
        try:
            return verify_folder_strategy(root, folder, c["market_store"])
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"策略驗證失敗：{exc}") from exc

    @router.post("/strategies/folder/{folder}/approve")
    def portfolio_strategy_folder_approve(folder: str, req: StrategyApproveRequest) -> dict[str, Any]:
        if req.confirm_text.strip() != "核准策略":
            raise HTTPException(status_code=400, detail="請正確輸入「核准策略」四字，由使用者本人完成確認。")
        exp_source = req.expected_source_sha256.strip().lower()
        exp_manifest = req.expected_manifest_sha256.strip().lower()
        if not _is_sha256_hex(exp_source) or not _is_sha256_hex(exp_manifest):
            raise HTTPException(
                status_code=400,
                detail="核准請求必須綁定畫面檢視到的完整 64 碼 expected_source_sha256 與 expected_manifest_sha256。",
            )
        with paper_lock:
            c = _ctx()
            try:
                ver = verify_folder_strategy(
                    root,
                    folder,
                    c["market_store"],
                    expected_source_sha256=exp_source,
                    expected_manifest_sha256=exp_manifest,
                )
                if ver.get("hash_mismatch"):
                    detail = (
                        "驗證期間策略檔案版本已變動（TOCTOU），已取消本次核准；請重新整理並重看最新內容後再核准。"
                        if ver.get("changed_during_verification")
                        else "策略檔案內容在檢視後已變動（雜湊不符），已取消本次核准且未執行策略；請重新整理並重看最新內容後再核准。"
                    )
                    raise HTTPException(status_code=409, detail=detail)
                if ver.get("source_sha256") != exp_source or ver.get("manifest_sha256") != exp_manifest:
                    raise HTTPException(
                        status_code=409,
                        detail="驗證期間策略檔案雜湊發生變動，已取消本次核准；請重新檢視後再核准。",
                    )
                rec = c["approval_ledger"].append_approval(
                    verification=ver,
                    confirm_text=req.confirm_text,
                    operator_note=req.operator_note,
                )
            except ApprovalPersistenceUncertainError as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc
            except HTTPException:
                raise
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except Exception as exc:
                raise HTTPException(status_code=500, detail=f"核准寫入失敗：{exc}") from exc

            # Approval is already durably committed; isolate follow-up folder scan so scan errors never report write failure.
            scan_warning = ""
            refreshed = True
            try:
                folder_strategies = scan_folder_strategies(root, c["approval_ledger"])
            except Exception as scan_exc:  # noqa: BLE001
                folder_strategies = []
                refreshed = False
                scan_warning = f"核准紀錄已寫入成功，但重新掃描資料夾清單失敗（請稍後重整）：{scan_exc}"
            resp: dict[str, Any] = {
                "ok": True,
                "approval": rec,
                "verification": ver,
                "folder_strategies": folder_strategies,
                "folder_strategies_refreshed": refreshed,
            }
            if scan_warning:
                resp["scan_warning"] = scan_warning
            return resp

    @router.post("/strategies/folder/{approval_id}/revoke")
    def portfolio_strategy_folder_revoke(approval_id: str, req: StrategyRevokeRequest) -> dict[str, Any]:
        with paper_lock:
            c = _ctx()
            try:
                rec = c["approval_ledger"].append_revoke(
                    approval_id=approval_id,
                    confirm_text=req.confirm_text,
                    reason=req.reason,
                )
            except (ApprovalSupersededError, ApprovalAmbiguousIdError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except ApprovalPersistenceUncertainError as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except RuntimeError as exc:
                raise HTTPException(status_code=500, detail=f"撤銷寫入失敗：{exc}") from exc

            scan_warning = ""
            refreshed = True
            try:
                folder_strategies = scan_folder_strategies(root, c["approval_ledger"])
            except Exception as scan_exc:  # noqa: BLE001
                folder_strategies = []
                refreshed = False
                scan_warning = f"撤銷紀錄已寫入成功，但重新掃描資料夾清單失敗（請稍後重整）：{scan_exc}"
            resp: dict[str, Any] = {
                "ok": True,
                "revocation": rec,
                "folder_strategies": folder_strategies,
                "folder_strategies_refreshed": refreshed,
            }
            if scan_warning:
                resp["scan_warning"] = scan_warning
            return resp

    @router.get("/demo/history")
    def portfolio_demo_history() -> dict[str, Any]:
        """Local ledger only (no OKX request, no lock): recent orders, events and engine-owned positions."""
        demo_store = _ctx()["demo_store"]
        hist = demo_store.get_history(limit=20)
        hist["owned_positions"] = {k: str(v) for k, v in demo_store.get_owned_positions_qty().items() if v}
        # Obs-R2-1 (2026-12-08): the whole current Taipei day of orders for the soak guard's daily statistics.
        hist["today_orders"] = demo_store.get_orders_since(taipei_day_start_utc())
        return hist

    @router.get("/demo/status")
    def portfolio_demo_status() -> dict[str, Any]:
        """Explicitly triggered OKX Demo preflight (NEVER runs automatically in Paper mode).

        2026-12-07 Phase B: runs in the exec lock because the preflight resolves our unresolved orders
        (it writes them); while a rebalance holds the lock this answers 409 instead of racing it."""
        with _http_exec("demo_status"):
            c = _ctx()
            demo_store = c["demo_store"]
            market_store = c["market_store"]
            try:
                broker, conn_info = _connect_demo_from_config()
                cfg = c["engine"].get_config()
                pf = preflight_demo_account(broker, cfg, store=demo_store, main_bot_accounts_dir=main_bot_accounts_dir)
                snap = market_store.snapshot_at(len(market_store.common_days) - 1)
                fresh_ok, fresh_msg = _odb.check_market_signal_freshness(snap)
                pf_public = {k: v for k, v in pf.items() if k != "all_fetched_funding_bills"}
                pf_public["signal_source"] = snap.get("source")
                pf_public["signal_as_of_utc"] = snap.get("as_of_utc")
                pf_public["signal_fresh"] = fresh_ok
                pf_public["signal_fresh_note"] = fresh_msg
                return {
                    "connected": True,
                    "connection": conn_info,
                    "preflight": pf_public,
                    "history": demo_store.get_history(limit=25),
                }
            except DemoBrokerError as exc:
                return JSONResponse(
                    status_code=400,
                    content={
                        "connected": False,
                        "detail": str(exc),
                        "history": demo_store.get_history(limit=25),
                    },
                )

    @router.post("/demo/test-roundtrip", dependencies=[Depends(_require_trading_mode)])
    def portfolio_demo_test_roundtrip(req: DemoRoundtripRequest) -> dict[str, Any]:
        if req.confirm_text.strip() != "測試最小開平":
            raise HTTPException(status_code=400, detail="送出真實 OKX Demo 最小連通測試單前，請正確輸入「測試最小開平」五字確認。")
        with _http_exec("demo_test_roundtrip"):
            c = _ctx()
            demo_store = c["demo_store"]
            try:
                broker, _ = _connect_demo_from_config()
                res = run_demo_min_roundtrip_test(
                    broker,
                    demo_store,
                    inst_id=req.inst_id,
                    kill_switch_path=_resolve_ks(),
                    main_bot_accounts_dir=main_bot_accounts_dir,
                )
                return {"result": res, "history": demo_store.get_history(limit=25)}
            except DemoBrokerError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/demo/rebalance", dependencies=[Depends(_require_trading_mode)])
    def portfolio_demo_rebalance(req: DemoRebalanceRequest) -> dict[str, Any]:
        if not req.dry_run and req.confirm_text.strip() != "執行模擬盤調倉":
            raise HTTPException(status_code=400, detail="送出真實 OKX Demo 委託前請正確輸入「執行模擬盤調倉」確認。")
        try:
            res = _instances_rebalance("manual", dry_run=req.dry_run)
        except DemoBrokerError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"rebalance": res, "history": _ctx()["demo_store"].get_history(limit=25)}

    @router.post("/demo/flatten", dependencies=[Depends(_require_trading_mode)])
    def portfolio_demo_flatten(req: DemoFlattenRequest) -> dict[str, Any]:
        if req.confirm_text.strip() != "全平模擬盤":
            raise HTTPException(status_code=400, detail="請正確輸入「全平模擬盤」五字確認全平 OKX Demo 全部持倉。")
        with _http_exec("demo_flatten"):
            c = _ctx()
            demo_store = c["demo_store"]
            cfg = c["engine"].get_config()
            try:
                broker, _ = _connect_demo_from_config()
                res = flatten_demo_account(broker, demo_store, reason=req.reason, refresh=_refresh_account)
                instances = load_instances(demo_store, cfg)
                if clear_flattened_shares(instances, demo_store.get_owned_positions_qty(),
                                           unverified=res.get("unverified_spot_fees", ())):
                    save_instances(demo_store, instances)
                hist = demo_store.get_history(limit=25)
            except DemoBrokerError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"flatten": res, "history": hist}

    @router.post("/demo/rearm", dependencies=[Depends(_require_trading_mode)])
    def portfolio_demo_rearm(req: DemoRearmRequest) -> dict[str, Any]:
        if req.confirm_text.strip() != "解除日損鎖定":
            raise HTTPException(status_code=400, detail="請正確輸入「解除日損鎖定」六字確認解除極端日損停新增鎖存。")
        with _http_exec("demo_rearm"):
            from .reconciler import is_kill_switch_engaged

            if is_kill_switch_engaged(_resolve_ks()):
                raise HTTPException(status_code=409, detail="共用 Kill-Switch 仍處於鎖定狀態，請先解除總開關再重設日損鎖定。")
            c = _ctx()
            demo_store = c["demo_store"]
            # R1 B9 (2026-12-08): a hard latch is re-armed only after its shared Kill-Switch engage was written
            # and then cleared by the user; an unwritten one is written now and this re-arm refused.
            block = hard_latch_rearm_block(demo_store, _resolve_ks())
            if block is not None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "硬日損鎖存尚未經過共用 Kill-Switch 觸發並由你解除（"
                        f"{block}）；已補寫總開關，請先檢視並解除總開關後再重設日損鎖定。"
                    ),
                )
            try:
                broker, _ = _connect_demo_from_config()
                cfg = c["engine"].get_config()
                snap = broker.get_snapshot()
                # R2-B1: the re-arm commits with an account_state_rev bump, so a refresh that read the account
                # lock-free before it is dropped as stale instead of rolling the re-arm back.
                rearm_res = demo_store.clear_disaster_latch(
                    snap.equity_usdt,
                    disaster_daily_loss_pct=cfg.disaster_daily_loss_pct,
                )
                return {
                    "ok": True,
                    "account_rev": rearm_res.get("account_rev"),
                    "taipei_day": rearm_res["taipei_day"],
                    "day_baseline_usdt": rearm_res["day_baseline_usdt"],
                    "new_day_baseline_usdt": rearm_res["day_baseline_usdt"],
                    "current_dd_pct": rearm_res["current_dd_pct"],
                    "disaster_latched": False,
                    "history": demo_store.get_history(limit=25),
                }
            except DemoBrokerError as exc:
                msg = str(exc)
                code = 409 if "今日日損仍達" in msg else 400
                raise HTTPException(status_code=code, detail=msg) from exc

    @router.get("/instances")
    def portfolio_instances() -> dict[str, Any]:
        """Local ledger only (no OKX request, NO lock): instances, scheduler, cached account view, orders, events.

        2026-12-07 Phase B (P1-4): never waits for a rebalance; SQLite WAL serves the last committed state."""
        from .reconciler import is_kill_switch_engaged

        c = _ctx()
        store = c["demo_store"]
        cfg = c["engine"].get_config()
        instances = runtime.peek_instances()
        account = store.kv_get(ACCOUNT_KV) if session is None or session.account_known else None
        hist = store.get_history(limit=40)
        risk = store.peek_risk_state(
            None if not account else D(str(account.get("equity_usdt") or "0")),
            disaster_daily_loss_pct=cfg.disaster_daily_loss_pct,
        )
        return {
            "instances": [_public_instance(sid, instances[sid]) for sid in STRATEGY_IDS],
            "scheduler": _scheduler_status(instances),
            "account": account,
            "equity_curve": (store.kv_get(EQUITY_CURVE_KV, []) or [])[-600:],
            "attribution": attribute_positions(account, instances),
            "recent_orders": hist["orders"],
            # Obs-R2-1 (2026-12-08): every order of the current Taipei day (the 40-row window above is for
            # display; segmented BBO chases can exceed it, and the guard's daily statistics need all rows).
            "today_orders": store.get_orders_since(taipei_day_start_utc()),
            "events": hist["events"],
            "funding_total_usdt": hist["total_funding_reconciled_usdt"],
            "spot_permission_missing": spot_permission_missing(store),
            "alloc_used_pct": str(committed_alloc_pct(instances)),
            "kill_switch_engaged": is_kill_switch_engaged(_resolve_ks()),
            "disaster_latched": bool(risk.get("disaster_latched")),
            "day_baseline_usdt": str(risk.get("day_baseline_equity") or ""),
            "day_baseline_known": bool(account) and bool(risk.get("baseline_known")),
            "taipei_day": risk.get("taipei_day"),
            "day_dd_pct": (
                str(round(D(str(risk.get("dd_pct") or "0")), 4))
                if account and risk.get("baseline_known")
                else None
            ),
            "disaster_daily_loss_pct": str(cfg.disaster_daily_loss_pct),
            "hard_daily_loss_pct": str(cfg.hard_daily_loss_pct),
            "hard_latched": bool(risk.get("hard_latched")),
            "max_total_short_pct": str(cfg.max_total_short_pct),
            "xsmom_tranches": store.kv_get(XSMOM_KV),
            "external_adjustments": hist.get("external_adjustments", []),
            "fees_total_usdt": hist["total_fees_usdt"],
            "orders_total_count": hist["total_orders_count"],
            "contract_leverage": str(cfg.contract_leverage),
            "single_coin_dir_cap_pct": str(cfg.single_coin_dir_cap_pct),
            "alt_short_single_coin_cap_pct": str(cfg.alt_short_single_coin_cap_pct),
            "alt_short_4h_stop_pct": str(cfg.alt_short_4h_stop_pct),
            "health_monitor": store.kv_get(HEALTH_MONITOR_KV),
            "tail_guard": store.kv_get(TAIL_GUARD_STATUS_KV),
            "alt_short_entries": store.kv_get(ALT_SHORT_ENTRIES_KV),
            "scheduler_mode": mode,
            "exec_lock": runtime.exec_lock.probe(),
            "live_locked": True,
        }

    @router.get("/instances/{sid}")
    def portfolio_instance_detail(sid: str) -> dict[str, Any]:
        c = _ctx()
        store = c["demo_store"]
        instances = runtime.peek_instances()
        rec = _instance_or_404(instances, sid)
        return {
            "instance": _public_instance(sid, rec, curve_points=2000),
            "scheduler": _scheduler_status(instances),
            "attribution": attribute_positions(store.kv_get(ACCOUNT_KV), instances),
        }

    @router.post("/instances/{sid}/preview", dependencies=[Depends(_require_trading_mode)])
    def portfolio_instance_preview(sid: str, req: InstanceStartRequest) -> dict[str, Any]:
        """Pure computation (no OKX request, no lock): what this strategy would hold with these settings."""
        c = _ctx()
        store = c["demo_store"]
        cfg = c["engine"].get_config()
        instances = runtime.peek_instances()
        rec = _instance_or_404(instances, sid)
        alloc = _parse_dec(req.alloc_pct, D(str(rec.get("alloc_pct") or "10")), "資金占比")
        mult = _parse_dec(req.multiplier, D(str(rec.get("multiplier") or "1")), "倍率")
        errors = validate_params(instances, sid, alloc, mult)
        account = store.kv_get(ACCOUNT_KV)
        equity = (
            D(str(account["equity_usdt"])) if account and account.get("equity_usdt") else cfg.total_capital_usdt
        )
        market_store = c["market_store"]
        snap = market_store.snapshot_at(len(market_store.common_days) - 1)
        market_err = _market_activation_error(market_store, snap)
        if market_err:
            errors.append(market_err)
        stale_reason = None if market_err else stale_signal_reason(store.kv_get(XSMOM_KV), snap)
        spot_missing = sid == "carry_3_spot_swap" and spot_permission_missing(store)
        legs_out, gross_out, est_margin_out = [], None, None
        if not market_err:
            legs, _ = single_strategy_targets(
                cfg, snap, equity_usdt=equity, sid=sid, alloc_pct=alloc, multiplier=mult,
                # read-only: the saved 7-tranche book is fed in, nothing is written back
                xsmom_prev_tranches=resolve_xsmom_prev_tranches(store.kv_get(XSMOM_KV), snap),
            )
            gross = sum((abs(v) for v in legs.values()), ZERO)
            swap_gross = sum((abs(v) for k, v in legs.items() if k.endswith("-SWAP")), ZERO)
            lev = cfg.contract_leverage
            legs_out = [
                {"inst_id": k, "notional_usdt": str(round(v, 2)), "side": "long" if v > ZERO else "short"}
                for k, v in sorted(legs.items(), key=lambda kv: -abs(kv[1]))
            ]
            gross_out = str(round(gross, 2))
            est_margin_out = str(round(swap_gross / lev, 2)) if lev > ZERO else "0"
        return {
            "strategy_id": sid,
            "alloc_pct": str(alloc),
            "multiplier": str(mult),
            "equity_usdt": str(round(equity, 2)),
            "equity_source": "okx_demo_cache" if account else "config_total_capital",
            "capital_usdt": str(round(equity * alloc / D("100"), 2)),
            "legs": legs_out,
            "gross_usdt": gross_out,
            "est_margin_usdt": est_margin_out,
            "signal_as_of_utc": None if market_err else snap.get("as_of_utc"),
            "data_source": snap.get("source"),
            "data_source_label": market_store.source_label,
            "can_enable": not errors and not spot_missing,
            # R1 B6: the snapshot is older than the bar XSMOM already traded on; a real run refuses to send.
            "stale_market_snapshot": stale_reason is not None,
            "stale_reason": stale_reason,
            "errors": errors,
            "spot_permission_missing": spot_missing,
            "alloc_used_by_others_pct": str(committed_alloc_pct(instances, exclude=sid)),
            "history_card": _history_card(sid),
        }

    @router.post("/instances/{sid}/start", dependencies=[Depends(_require_trading_mode)] if trial_prepare is None else [])
    def portfolio_instance_start(sid: str, req: InstanceStartRequest) -> dict[str, Any]:
        _require_connection()
        # One exec-lock section covers save + (embedded/off) the synchronous rebalance, so the scheduler can
        # never slip in between; external mode saves, queues the run for the daemon and returns at once.
        with _http_exec(f"instance_start:{sid}"):
            c = _ctx()
            store = c["demo_store"]
            cfg = c["engine"].get_config()
            instances = load_instances(store, cfg)
            rec = _instance_or_404(instances, sid)
            if rec.get("state") == "running":
                raise HTTPException(status_code=409, detail="這個策略已經在運行中。")
            alloc = _parse_dec(req.alloc_pct, D(str(rec.get("alloc_pct") or "10")), "資金占比")
            mult = _parse_dec(req.multiplier, D(str(rec.get("multiplier") or "1")), "倍率")
            errors = validate_params(instances, sid, alloc, mult)
            if trial_prepare is not None:
                if (sid != "core_tsmom_1d" or alloc != D("10") or mult != D("1")
                        or not scheduler or not scheduler.owner or not scheduler.public_status(instances)["thread_alive"]
                        or cfg.disaster_daily_loss_pct != D("10") or cfg.hard_daily_loss_pct != D("15")
                        or cfg.carry_spot_pct or cfg.strategy_enabled.get("carry_3_spot_swap")
                        or any(r["state"] != "stopped" or r.get("pending_run") for r in instances.values())):
                    raise HTTPException(409, "請確認排程、策略與風控設定，試用版僅支援單一核心日線策略。")
                trial_prepare(runtime)
            if market_err := _market_activation_error(c["market_store"]):
                errors.append(market_err)
            if sid == "carry_3_spot_swap" and spot_permission_missing(store):
                errors.append("模擬盤金鑰沒有現貨交易權限（OKX 50124），收租會只剩空單腿；先到 OKX 開現貨權限再啟用。")
            if errors:
                raise HTTPException(status_code=422, detail="；".join(errors))
            now = _now_iso()
            if rec.get("state") == "stopped":
                rec["pnl_usdt"] = "0"
                rec["pnl_curve"] = [[now, "0"]]
                rec["started_at"] = now
                rec["stopped_at"] = None
            rec.update(
                {
                    "state": "running",
                    "stop_mode": "flatten",
                    "alloc_pct": str(alloc),
                    "multiplier": str(mult),
                    "pending_run": True,
                    "updated_at": now,
                }
            )
            _bump_intent(rec)
            queued = _save_or_queue(store, instances, sid, "start")
            store.log_event(
                "info",
                f"啟用策略：{STRATEGY_LABELS.get(sid, sid)}",
                {"alloc_pct": str(alloc), "multiplier": str(mult)},
            )
            if queued is not None:
                return _queued_response(sid, rec, queued)
            if trial_prepare is None:
                return _run_after_change("start")
            # A failed first attempt must not silently retry after the operator saw a failure.
            try:
                outcome = _run_after_change("start")
                current = runtime.peek_instances()[sid]
                if (outcome.get("ok") and not outcome["rebalance"].get("isolated_insts")
                        and current.get("state") == "running" and not current.get("pending_run")
                        and not (current.get("last_run") or {}).get("rejected")):
                    session.trading = True
                    return {"ok": True}
            except Exception:
                pass
            session.trading = False
            portfolio_instance_stop(sid, InstanceStopRequest(mode="keep"))
            raise HTTPException(409, "首次調倉未確認，策略已停止。請回 OKX 模擬盤核對持倉和委託。")

    @router.post("/instances/{sid}/pause", dependencies=[Depends(_require_trading_mode)])
    def portfolio_instance_pause(sid: str) -> dict[str, Any]:
        _require_connection(allow_bound_stop=True)
        with _http_exec(f"instance_pause:{sid}"):
            c = _ctx()
            store = c["demo_store"]
            instances = load_instances(store, c["engine"].get_config())
            rec = _instance_or_404(instances, sid)
            if rec.get("state") != "running":
                raise HTTPException(status_code=409, detail="只有運行中的策略可以暫停。")
            rec["state"] = "paused"
            # R1 B3: a paused share is frozen and needs no run: an unrun start/resume is revoked.
            rec["pending_run"] = False
            rec["updated_at"] = _now_iso()
            _bump_intent(rec)
            _save_or_cancel(store, instances, sid)
            store.log_event("info", f"暫停策略：{STRATEGY_LABELS.get(sid, sid)}（部位留著、不調倉）", {})
            return {"ok": True, "instance": _public_instance(sid, rec)}

    @router.post("/instances/{sid}/resume", dependencies=[Depends(_require_trading_mode)])
    def portfolio_instance_resume(sid: str) -> dict[str, Any]:
        _require_connection()
        with _http_exec(f"instance_resume:{sid}"):
            c = _ctx()
            store = c["demo_store"]
            instances = load_instances(store, c["engine"].get_config())
            rec = _instance_or_404(instances, sid)
            if rec.get("state") != "paused":
                raise HTTPException(status_code=409, detail="只有已暫停的策略可以繼續。")
            if market_err := _market_activation_error(c["market_store"]):
                raise HTTPException(status_code=422, detail=market_err)
            rec["state"] = "running"
            rec["pending_run"] = True
            rec["updated_at"] = _now_iso()
            _bump_intent(rec)
            queued = _save_or_queue(store, instances, sid, "resume")
            store.log_event("info", f"繼續策略：{STRATEGY_LABELS.get(sid, sid)}", {})
            if queued is not None:
                return _queued_response(sid, rec, queued)
            return _run_after_change("resume")

    @router.post("/instances/{sid}/stop")
    def portfolio_instance_stop(sid: str, req: InstanceStopRequest) -> dict[str, Any]:
        if req.mode != "keep":
            _require_trading_mode()
        _require_connection(allow_bound_stop=req.mode == "keep")
        if req.mode not in STOP_MODES:
            raise HTTPException(status_code=400, detail="停止方式只能是 flatten（停止並平倉）或 keep（只停止，部位留著）。")
        with _http_exec(f"instance_stop:{sid}"):
            c = _ctx()
            store = c["demo_store"]
            instances = load_instances(store, c["engine"].get_config())
            rec = _instance_or_404(instances, sid)
            already_keep = rec.get("state") == "stopped" and rec.get("stop_mode") == "keep"
            if rec.get("state") == "stopped" and not (already_keep and req.mode == "flatten"):
                raise HTTPException(status_code=409, detail="這個策略已經停止。")
            now = _now_iso()
            if not already_keep:
                sessions = list(rec.get("sessions") or [])
                sessions.append(
                    {
                        "started_at": rec.get("started_at"),
                        "stopped_at": now,
                        "pnl_usdt": rec.get("pnl_usdt"),
                        "mode": req.mode,
                    }
                )
                rec["sessions"] = sessions[-30:]
                rec["stopped_at"] = now
            rec["state"] = "stopped"
            rec["stop_mode"] = req.mode
            rec["pending_run"] = req.mode == "flatten" and bool(rec.get("last_qty"))
            rec["updated_at"] = now
            _bump_intent(rec)
            queued = _save_or_queue(store, instances, sid, "stop_flatten") if rec["pending_run"] else None
            if queued is None:
                _save_or_cancel(store, instances, sid)
                if trial_prepare is not None:
                    session.trading = False
            store.log_event(
                "info",
                f"停止策略：{STRATEGY_LABELS.get(sid, sid)}（{'停止並平倉' if req.mode == 'flatten' else '只停止，部位留著'}）",
                {"strategy_id": sid, "mode": req.mode},
            )
            needs_run = bool(rec["pending_run"])
            public = _public_instance(sid, rec)
            if not needs_run:
                return {"ok": True, "instance": public}
            if queued is not None:
                return _queued_response(sid, rec, queued)
            return _run_after_change("stop_flatten")

    @router.post("/instances/{sid}/params", dependencies=[Depends(_require_trading_mode)])
    def portfolio_instance_params(sid: str, req: InstanceParamsRequest) -> dict[str, Any]:
        _require_connection()
        with _http_exec(f"instance_params:{sid}"):
            c = _ctx()
            store = c["demo_store"]
            instances = load_instances(store, c["engine"].get_config())
            rec = _instance_or_404(instances, sid)
            alloc = _parse_dec(req.alloc_pct, D(str(rec.get("alloc_pct") or "10")), "資金占比")
            mult = _parse_dec(req.multiplier, D(str(rec.get("multiplier") or "1")), "倍率")
            errors = validate_params(instances, sid, alloc, mult)
            if errors:
                raise HTTPException(status_code=422, detail="；".join(errors))
            rec["alloc_pct"] = str(alloc)
            rec["multiplier"] = str(mult)
            rec["updated_at"] = _now_iso()
            save_instances(store, instances)
            store.log_event(
                "info",
                f"修改策略參數：{STRATEGY_LABELS.get(sid, sid)}（下次調倉生效）",
                {"alloc_pct": str(alloc), "multiplier": str(mult)},
            )
            return {"ok": True, "instance": _public_instance(sid, rec)}

    @router.post("/instances/rebalance", dependencies=[Depends(_require_trading_mode)])
    def portfolio_instances_rebalance(req: InstancesRebalanceRequest) -> dict[str, Any]:
        try:
            res = _instances_rebalance("manual", dry_run=req.dry_run)
        except DemoBrokerError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"rebalance": res}

    @router.post("/account/refresh")
    def portfolio_account_refresh() -> dict[str, Any]:
        try:
            view = _refresh_account()
        except DemoBrokerError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"account": view}

    @router.get("/status")
    def portfolio_status() -> dict[str, Any]:
        """2026-12-07 Phase B: compact lock-free status (no OKX request): scheduler mode / daemon heartbeat,
        execution-lock holder, Kill-Switch and daily-loss latches."""
        from .reconciler import is_kill_switch_engaged

        c = _ctx()
        store = c["demo_store"]
        cfg = c["engine"].get_config()
        instances = runtime.peek_instances()
        account = store.kv_get(ACCOUNT_KV)
        risk = store.peek_risk_state(
            None if not account else D(str(account.get("equity_usdt") or "0")),
            disaster_daily_loss_pct=cfg.disaster_daily_loss_pct,
        )
        return {
            "scheduler_mode": mode,
            "scheduler": _scheduler_status(instances),
            "exec_lock": runtime.exec_lock.probe(),
            "kill_switch_engaged": is_kill_switch_engaged(_resolve_ks()),
            "disaster_latched": bool(risk.get("disaster_latched")),
            "hard_latched": bool(risk.get("hard_latched")),
            "health_monitor": store.kv_get(HEALTH_MONITOR_KV),
            "tail_guard": store.kv_get(TAIL_GUARD_STATUS_KV),
            "running": [sid for sid in STRATEGY_IDS if instances[sid].get("state") == "running"],
            "pending_run": [sid for sid in STRATEGY_IDS if instances[sid].get("pending_run")],
            "account_ts": (account or {}).get("ts"),
            "live_locked": True,
        }

    @router.post("/demo/health-clear", dependencies=[Depends(_require_trading_mode)])
    def portfolio_demo_health_clear(req: HealthClearRequest) -> dict[str, Any]:
        if req.confirm_text.strip() != HEALTH_CLEAR_CONFIRM_TEXT:
            raise HTTPException(
                status_code=400,
                detail=f"請正確輸入「{HEALTH_CLEAR_CONFIRM_TEXT}」六字確認解除分級監控紅燈煞車。",
            )
        reason = req.reason.strip()
        if not reason:
            raise HTTPException(status_code=400, detail="請填寫解除紅燈煞車的原因。")
        with _http_exec("demo_health_clear"):
            c = _ctx()
            store = c["demo_store"]
            cfg = c["engine"].get_config()
            account = store.kv_get(ACCOUNT_KV) or {}
            cur_eq = D(str(account.get("equity_usdt_exact") or account.get("equity_usdt") or "0"))
            if cur_eq <= ZERO:
                try:
                    broker, _ = _connect_demo_from_config()
                    cur_eq = broker.get_snapshot().equity_usdt
                except DemoBrokerError as exc:
                    raise HTTPException(status_code=400, detail=f"讀取權益失敗，無法解除紅燈煞車：{exc}") from exc
            try:
                updated = clear_health_red_latch(
                    store.kv_get(HEALTH_MONITOR_KV),
                    current_equity=cur_eq,
                    multiplier=cfg.directional_multiplier,
                    reason=reason,
                    red_mdd_factor=cfg.health_red_mdd_factor,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            store.kv_set_and_bump_rev(
                {HEALTH_MONITOR_KV: updated},
                event=(
                    "warn",
                    f"操作者已手動解除分級策略監控紅燈煞車（{reason}）",
                    {"kind": "health_red_cleared", "equity_usdt": str(round(cur_eq, 2))},
                ),
            )
            return {"ok": True, "health_monitor": updated}

    @router.get("/extensions")
    def portfolio_extensions(request: Request) -> dict[str, Any]:

        # The MCP client defaults to 8770; a service started on another port has to say so.
        port = (request.scope.get("server") or (None, None))[1]
        mcp_args = ["-B", "-m", "catos.research_mcp", *(["--port", str(port)] if port not in (None, 80, 8770) else [])]
        c = _ctx()
        demo_store = c["demo_store"]
        approval_ledger = c["approval_ledger"]
        if session is not None:
            cred_exists = session.ready
            credential_note = "在帳戶總覽的「OKX 模擬」連線。金鑰只保留到本機服務結束。"
        else:
            cred_path = demo_credentials_path if demo_credentials_path is not None else resolve_credentials_path()
            cred_exists = cred_path.is_file()
            credential_note = "使用模擬盤金鑰檔。請到模擬盤預檢核對帳戶。"
        _, chain_ok = approval_ledger.load_records()
        return {
            "environments": [
                {
                    "id": "paper",
                    "name": "本機 Paper 體驗模式",
                    "status": "active",
                    "needs_api_key": False,
                    "private_requests_allowed": False,
                    "summary": "目前啟用中。完全免金鑰、零外網私人交易請求，支援任意金額（>= 100 USDT）全倉 USDT 活水池＋套利現貨疊加對帳與實戰壓測演練。",
                },
                {
                    "id": "demo",
                    "name": "OKX Demo 模擬盤（48 小時實機驗收）",
                    "status": "ready" if cred_exists else "needs_key",
                    "needs_api_key": True,
                    "private_requests_allowed": True,
                    "summary": credential_note,
                },
                {
                    "id": "live",
                    "name": "OKX 實盤交易（Live）",
                    "status": "hard_locked",
                    "needs_api_key": True,
                    "private_requests_allowed": False,
                    "disabled_reason": "程式層強制硬鎖（assert_mode_authorized 拒絕 live，所有請求硬寫 x-simulated-trading: 1）。須先跑通 48 小時 Demo 6 大阻斷級清單、完成跨家獨立驗收並取得使用者另行明確授權。",
                },
            ],
            "demo_48h_checklist": DEMO_48H_CHECKLIST,
            "demo_history": demo_store.get_history(limit=15),
            "folder_strategies": scan_folder_strategies(root, approval_ledger),
            "approval_chain_ok": chain_ok,
            "agent_mcp": {
                "strategies_dir": str(root / "strategies"),
                "stdio_command": " ".join([".venv/Scripts/python.exe", *mcp_args]),
                "verify_cli_command": ".venv/Scripts/python.exe -m catos_lite verify-strategy <folder>",
                "approval_gate_status": "operator_ui_enabled",
                "approval_gate_note": "已開通「靜態 AST 檢核 → 獨立 Python 子行程（-I -S -B -X utf8，清除環境變數）冷重啟一致性驗證 → 綁定雙雜湊本人確認核准／撤銷」流程；子行程非作業系統層級沙盒，不保證阻擋本機檔案讀取或連網，第三方策略請先人工檢視原始碼，代理不得代按核准。",
                "mcp_config_snippet": json.dumps(
                    {
                        "mcpServers": {
                            "catos-research": {
                                "command": ".venv/Scripts/python.exe",
                                "args": mcp_args,
                            }
                        }
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            },
        }

    shadow_lock = threading.RLock()
    shadow_engine_box: list[ShadowFollowEngine] = []

    def _shadow_engine() -> ShadowFollowEngine:
        with shadow_lock:
            if not shadow_engine_box:
                shadow_engine_box.append(
                    ShadowFollowEngine(
                        project_root=root,
                        work_dir=runtime.work_dir,
                        data_dir=runtime.data_dir,
                        approval_ledger=StrategyApprovalLedger(runtime.resolve_approvals()),
                    )
                )
            return shadow_engine_box[0]

    @router.get("/shadow-follow/status")
    def portfolio_shadow_follow_status() -> dict[str, Any]:
        with shadow_lock:
            return _shadow_engine().public_status()

    @router.post("/shadow-follow/bootstrap")
    def portfolio_shadow_follow_bootstrap(req: ShadowBootstrapRequest) -> dict[str, Any]:
        with shadow_lock:
            eng = _shadow_engine()
            try:
                nav = D(req.base_nav_usdt)
            except Exception as exc:
                raise HTTPException(status_code=400, detail="無效的 base_nav_usdt 數值。") from exc
            try:
                eng.bootstrap_default_roster(base_nav_usdt=nav)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return eng.public_status()

    @router.post("/shadow-follow/tick")
    def portfolio_shadow_follow_tick(req: ShadowTickRequest) -> dict[str, Any]:
        if req.source not in ("local_archive", "live_okx"):
            raise HTTPException(status_code=400, detail="source 僅支援 local_archive 或 live_okx。")
        with shadow_lock:
            eng = _shadow_engine()
            try:
                if req.slot_id:
                    res = eng.tick_slot(req.slot_id, trigger=req.trigger, source=req.source)
                else:
                    res = eng.tick_all(trigger=req.trigger, source=req.source)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return {"ok": True, "results": res, "status": eng.public_status()}

    @router.get("/folder-slots")
    def portfolio_folder_slots() -> dict[str, Any]:
        with shadow_lock:
            eng = _shadow_engine()
            st = eng.public_status()
            folder_slots = [s for s in st["slots"] if s["strategy_kind"] == "folder_adapter"]
            return {
                "status": "ok",
                "phase": "phase3_folder_adapter",
                "live_locked": True,
                "contract": {
                    "supported_timeframes": dict(TIMEFRAME_MS),
                    "max_lookback_bars": MAX_LOOKBACK_BARS,
                    "authorized_swaps": sorted(AUTHORIZED_10_SWAPS),
                    "opened_at_ms_subledger_tracked": True,
                    "fail_closed_no_empty_reconcile": True,
                },
                "weak_gate_policy_version": WEAK_GATE_POLICY["policy_version"],
                "available_folders": scan_folder_strategies(root, _ctx()["approval_ledger"]),
                "mounted_slots": folder_slots,
            }

    for idx, prefix in enumerate(prefixes):
        app.include_router(router, prefix=prefix, include_in_schema=(idx == 0))

    return app


def create_lite_app(
    *,
    project_root: Path | None = None,
    data_dir: Path | None = None,
    work_dir: Path | None = None,
    dist_dir: Path | None = None,
    external_kill_switch_path: Path | None = None,
    approvals_path: Path | None = None,
    demo_credentials_path: Path | None = None,
    main_bot_accounts_dir: Path | None = None,
    demo_sender: HttpSender | None = None,
) -> FastAPI:
    root = (project_root or Path.cwd()).resolve()
    resolved_work = work_dir if work_dir is not None else (root / "outputs" / "catos-lite-ui")
    resolved_dist = dist_dir if dist_dir is not None else (root / "frontend" / "cat-os-vite" / "dist")
    app = FastAPI(title="CatOS Core Portfolio API", version=LITE_VERSION)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:8770",
            "http://localhost:8770",
            "http://127.0.0.1:8780",
            "http://localhost:8780",
            "http://127.0.0.1:8890",
            "http://localhost:8890",
        ],
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )
    mount_portfolio_routes(
        app,
        project_root=root,
        data_dir=data_dir,
        work_dir=resolved_work,
        dist_dir=resolved_dist,
        external_kill_switch_path=external_kill_switch_path,
        approvals_path=approvals_path,
        demo_credentials_path=demo_credentials_path,
        main_bot_accounts_dir=main_bot_accounts_dir,
        demo_sender=demo_sender,
        prefixes=("/api/lite", "/api/portfolio"),
        lazy=False,
        pro_modules_loaded=False,
    )

    assets_dir = resolved_dist / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="lite-assets")

    def _index_file() -> Path | None:
        for name in ("lite.html", "index.html"):
            cand = resolved_dist / name
            if cand.is_file():
                return cand
        return None

    @app.get("/")
    def lite_root():
        idx = _index_file()
        if idx is not None:
            return FileResponse(idx)
        return JSONResponse(
            {
                "status": "api_only",
                "message": "尚未建置 frontend/dist/，請先執行 `npm --prefix frontend run build`。",
                "health": "/api/lite/health",
            }
        )

    @app.get("/{full_path:path}")
    def lite_spa_fallback(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        if resolved_dist.is_dir():
            candidate = (resolved_dist / full_path).resolve()
            if str(candidate).startswith(str(resolved_dist.resolve())) and candidate.is_file():
                return FileResponse(candidate)
        idx = _index_file()
        if idx is not None:
            return FileResponse(idx)
        raise HTTPException(status_code=404, detail="Lite UI bundle not built yet")

    return app
