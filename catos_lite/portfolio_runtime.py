"""Shared OKX Demo portfolio execution service (2026-12-07 Phase B, P1-4).

One implementation of the money paths, used by BOTH the 8770 web process (``catos_lite.api``) and the
standalone scheduler process (``catos_lite.portfolio_daemon``):

  connect_demo / latest_market_snap / refresh_account / instances_rebalance / emergency_flatten

Locking model (replaces the single ``threading.RLock`` that made every read wait for OKX I/O):
  - ``_init_lock``  : only the lazy construction of engine / stores (microseconds).
  - ``exec_lock``   : ``portfolio_exec.lock`` (``process_lock.ExecLock``), cross-process + reentrant per
                      thread. Every write/trade section on the Demo book runs inside it. HTTP callers use a
                      short wait and get ``ExecLockBusy`` (-> 409); the scheduler waits longer.
  - reads           : none. ``DemoExecutionStore`` is SQLite WAL with short transactions, so readers see the
                      last committed state immediately while a rebalance is busy with the network.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from . import okx_demo_broker as odb
from .config import DIRECTIONAL_STRATEGY_IDS
from .demo_instances import (
    ACCOUNT_KV,
    DAEMON_STATUS_KV,
    EQUITY_CURVE_KV,
    INSTANCE_KV,
    RUN_REQUEST_KV,
    SCHEDULER_KV,
    XSMOM_KV,
    PortfolioScheduler,
    _emergency_pending,
    accrue_marks,
    emergency_flatten_instances,
    fetch_account_view,
    load_instances,
    peek_instances,
    rebalance_instances,
    record_failure,
    request_still_valid,
    save_instances,
    is_flattening,
    scheduler_public_status,
    spot_permission_missing,
    stale_signal_reason,
    validate_params,
)
from .health_monitor import (
    DAILY_EQUITY_KV,
    HEALTH_MONITOR_KV,
    compute_health_status,
    update_daily_equity_history,
)
from .broker import make_cl_ord_id
from .ledger import LitePaperEngine, MarketSeriesStore
from .okx_demo_broker import (
    DEFAULT_POST_ONLY_ROUNDS,
    DEFAULT_POST_ONLY_WAIT_S,
    DemoBrokerError,
    DemoExecutionStore,
    HttpSender,
    _dec,
    _next_run_key,
    connect_okx_demo,
    engine_visible_positions,
    ensure_hard_kill_switch,
    refresh_market_snapshot_from_okx,
)
from .okx_demo_reconcile import account_config_blockers, reconcile_unresolved_demo_orders
from .process_lock import EXEC_LOCK_NAME, ExecLock, exec_lock_for
from .reconciler import is_kill_switch_engaged
from .strategy_approval import StrategyApprovalLedger
from .tail_guard import (
    ALT_SHORT_ENTRIES_KV,
    TAIL_GUARD_STATUS_KV,
    check_instrument_tail_restriction,
    directional_alt_short_qty,
    evaluate_alt_short_4h_stops,
    is_alt_swap,
    is_valid_funding_info,
    is_valid_instrument_spec,
    latest_closed_4h_boundary_ms,
    sync_alt_short_entries,
)

D = Decimal
ZERO = D("0")

SCHEDULER_MODES = ("embedded", "external", "off")
SCHEDULER_MODE_ENV = "CATOS_PORTFOLIO_SCHEDULER_MODE"
HTTP_LOCK_WAIT_S = 2.0          # HTTP write endpoints: short wait, then 409
REFRESH_ATTEMPTS = 2            # R1 B1: one re-read when a newer write raced the lock-free account GETs
SCHEDULER_LOCK_WAIT_S = 300.0   # scheduler: waits out a manual rebalance started from the web
DEFAULT_HEARTBEAT_S = 10.0
MIN_DAEMON_GRACE_S = 5.0


def env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


def normalize_scheduler_mode(mode: str | None) -> str | None:
    if mode is None:
        return None
    m = str(mode).strip().lower()
    if m == "":
        return None
    if m not in SCHEDULER_MODES:
        raise ValueError(f"unsupported portfolio scheduler mode: {mode!r} (embedded / external / off)")
    return m


# ---------------------------------------------------------------- path resolution (shared by web + daemon)

_MARKET_STORE_CACHE: dict[Path, MarketSeriesStore] = {}
_MARKET_STORE_LOCK = threading.Lock()


def get_cached_market_store(data_dir: Path) -> MarketSeriesStore:
    key = data_dir.resolve()
    with _MARKET_STORE_LOCK:
        cached = _MARKET_STORE_CACHE.get(key)
        if cached is None or cached.signature != MarketSeriesStore.archive_signature(data_dir):
            cached = MarketSeriesStore(data_dir, require_portfolio=True)
            _MARKET_STORE_CACHE[key] = cached
        return cached


def resolve_data_dir(root: Path, data_dir: Path | None) -> Path:
    if data_dir is not None:
        return data_dir
    if os.environ.get("CATOS_LITE_DATA_DIR"):
        return Path(os.environ["CATOS_LITE_DATA_DIR"])
    if (root / "data" / "okx" / "btcdom-research").is_dir():
        return root / "data" / "okx" / "btcdom-research"
    if (root.parent / "CatOS" / "data" / "okx" / "btcdom-research").is_dir():
        return root.parent / "CatOS" / "data" / "okx" / "btcdom-research"
    return root / "data" / "okx" / "btcdom-research"


def resolve_kill_switch(root: Path, explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit
    if os.environ.get("CATOS_KILL_SWITCH"):
        return Path(os.environ["CATOS_KILL_SWITCH"])
    if (root / "outputs" / "controls" / "kill-switch.jsonl").is_file():
        return root / "outputs" / "controls" / "kill-switch.jsonl"
    if (root.parent / "CatOS" / "outputs" / "controls" / "kill-switch.jsonl").is_file():
        return root.parent / "CatOS" / "outputs" / "controls" / "kill-switch.jsonl"
    return root / "outputs" / "controls" / "kill-switch.jsonl"


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(ts: Any) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.strptime(str(ts), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


class KillSwitchPreempted(Exception):
    """Kill-Switch engaged during a read-only scan. Not a ``DemoBrokerError``: per-coin handlers must not eat it."""


@dataclass
class ActivationCheck:
    snap: dict[str, Any]
    errors: list[str]
    spot_missing: bool
    stale: str | None
    broker: Any = None

    @property
    def can_enable(self) -> bool:
        return not self.errors


class PortfolioRuntime:
    """Engine, stores and the money paths of one portfolio work dir, for one process."""

    def __init__(
        self,
        *,
        project_root: Path,
        data_dir: Path | None = None,
        work_dir: Path | None = None,
        kill_switch_path: Path | None = None,
        approvals_path: Path | None = None,
        demo_credentials_path: Path | None = None,
        main_bot_accounts_dir: Path | None = None,
        demo_sender: HttpSender | None = None,
        lazy: bool = False,
        on_ctx: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.root = Path(project_root).resolve()
        self.data_dir = resolve_data_dir(self.root, data_dir)
        self.work_dir = work_dir if work_dir is not None else (self.root / "outputs" / "core-portfolio")
        self._ks_explicit = kill_switch_path
        self._approvals_explicit = approvals_path
        self.demo_credentials_path = demo_credentials_path
        self.main_bot_accounts_dir = main_bot_accounts_dir
        self.demo_sender = demo_sender
        self.lazy = lazy
        self._on_ctx = on_ctx
        self._init_lock = threading.Lock()
        self._ctx: dict[str, Any] = {}
        self._demo_store: DemoExecutionStore | None = None
        self._last_valid_config: Any = None
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.exec_lock: ExecLock = exec_lock_for(self.work_dir / EXEC_LOCK_NAME)

    # --- resolution / lazy context (init lock only)
    def resolve_ks(self) -> Path:
        return resolve_kill_switch(self.root, self._ks_explicit)

    def resolve_approvals(self) -> Path:
        if self._approvals_explicit is not None:
            return self._approvals_explicit
        if os.environ.get("CATOS_PORTFOLIO_STRATEGY_APPROVALS"):
            return Path(os.environ["CATOS_PORTFOLIO_STRATEGY_APPROVALS"])
        return self.work_dir / "strategy-approvals" / "approvals.jsonl"

    def _get_demo_store(self) -> DemoExecutionStore:
        if self._demo_store is None:
            with self._init_lock:
                if self._demo_store is None:
                    self._demo_store = DemoExecutionStore(self.work_dir)
        return self._demo_store

    def ctx(self) -> dict[str, Any]:
        current = self._ctx
        if current and current["market_store"].signature == MarketSeriesStore.archive_signature(self.data_dir):
            return current
        with self._init_lock:
            current = self._ctx
            if current and current["market_store"].signature == MarketSeriesStore.archive_signature(self.data_dir):
                return current
            market = get_cached_market_store(self.data_dir) if self.lazy else MarketSeriesStore(self.data_dir, require_portfolio=True)
            if current:
                # Single-file lite_paper.sqlite3: hot-reload only swaps market_store (never creates/renames a second book).
                current["engine"].refresh_market_store(market)
                built = dict(current, market_store=market)
            else:
                engine = LitePaperEngine(work_dir=self.work_dir, market_store=market, external_kill_switch_path=self.resolve_ks())
                if self._demo_store is None:
                    self._demo_store = DemoExecutionStore(self.work_dir)
                built = {
                    "market_store": market,
                    "engine": engine,
                    "demo_store": self._demo_store,
                    "approval_ledger": StrategyApprovalLedger(self.resolve_approvals()),
                }
            if self._on_ctx is not None:
                self._on_ctx(built)
            self._ctx = built
            return built

    @property
    def demo_store(self) -> DemoExecutionStore:
        if self._ctx and "demo_store" in self._ctx:
            return self._ctx["demo_store"]
        return self._get_demo_store()

    def config(self):
        cfg = self.ctx()["engine"].get_config()
        self._last_valid_config = cfg
        return cfg

    def emergency_config(self):
        """Read config for stop-loss/flatten; reuse last valid config if Paper SQLite is transiently locked."""
        try:
            if self._ctx and "engine" in self._ctx:
                cfg = self._ctx["engine"].get_config()
                self._last_valid_config = cfg
                return cfg
            return self.config()
        except (sqlite3.Error, OSError):
            if self._last_valid_config is not None:
                return self._last_valid_config
            raise

    def peek_instances(self) -> dict[str, dict[str, Any]]:
        """Lock-free, write-free view of the strategy instances."""
        return peek_instances(self.demo_store, self.config())

    # --- the execution lock
    def exec_section(self, purpose: str, *, wait: float) -> AbstractContextManager[None]:
        """Cross-process single-writer section; raises ``ExecLockBusy`` when not acquired within ``wait``."""
        return self.exec_lock.hold(purpose, timeout=wait)

    # --- money paths (one implementation for web + daemon)
    def connect_demo(self):
        cfg = self.emergency_config()
        # P1-1 (2026-12-07): segmented post-only BBO follow, default 3 rounds x 15 s (env-tunable); the
        # in-memory test sender keeps 0 s waits.
        return connect_okx_demo(
            path=self.demo_credentials_path,
            td_mode=cfg.td_mode,
            contract_leverage=cfg.contract_leverage,
            sender=self.demo_sender,
            post_only_wait_s=(
                0.0 if self.demo_sender is not None else env_float("CATOS_PORTFOLIO_POST_ONLY_WAIT_S", DEFAULT_POST_ONLY_WAIT_S)
            ),
            post_only_rounds=int(env_float("CATOS_PORTFOLIO_POST_ONLY_ROUNDS", DEFAULT_POST_ONLY_ROUNDS)),
        )

    def activation_check(
        self, instances: dict[str, dict[str, Any]], sid: str, alloc: Decimal, mult: Decimal,
        *, preview: bool = False, broker: Any = None, refreshed_snap: dict[str, Any] | None = None,
    ) -> ActivationCheck:
        """One gate for preview, intent commit and recovery.

        Preview checks only local archive integrity (never calls OKX). Activation and recovery
        verify OKX credentials and account mode first, backfill closed 1Dutc bars via
        ``latest_market_snap``, and check signal freshness / XSMOM monotonicity last.
        """
        ctx = self.ctx()
        market = ctx["market_store"]
        store = ctx["demo_store"]
        xsmom_state = store.kv_get(XSMOM_KV)
        snap = refreshed_snap or market.snapshot_at(len(market.common_days) - 1)
        errors = validate_params(instances, sid, alloc, mult)
        integrity_ok, integrity_reason = odb.check_market_signal_freshness(snap, max_stale_days=10**9)
        if not integrity_ok:
            errors.append(integrity_reason)
        stale = stale_signal_reason(xsmom_state, snap)
        missing = sid == "carry_3_spot_swap" and spot_permission_missing(store)
        if missing:
            errors.append("模擬盤金鑰沒有現貨交易權限（OKX 50124），請先開通現貨權限再啟用收租。")
        if preview or errors:
            return ActivationCheck(snap, errors, missing, stale, broker)
        if broker is None:
            try:
                # Signed GET account/config only. Do not persist the intent before this succeeds.
                broker, conn_info = self.connect_demo()
            except DemoBrokerError as exc:
                code = f"（OKX {exc.code}）" if isinstance(exc, odb.OkxDemoApiError) else ""
                errors.append(f"無法驗證 OKX 模擬盤金鑰{code}，請檢查金鑰檔與連線後重新啟用。")
                return ActivationCheck(snap, errors, missing, stale, broker)
            acct_cfg = conn_info.get("account_config") if isinstance(conn_info, dict) else None
            if isinstance(acct_cfg, dict):
                errors.extend(account_config_blockers(acct_cfg))
                if errors:
                    return ActivationCheck(snap, errors, missing, stale, broker)
        if refreshed_snap is None:
            try:
                snap = self.latest_market_snap(broker, xsmom_state=xsmom_state)
            except DemoBrokerError as exc:
                errors.append(f"線上補齊 OKX 日線失敗：{exc}")
                return ActivationCheck(snap, errors, missing, stale, broker)
        fresh, reason = odb.check_market_signal_freshness(snap)
        stale = stale_signal_reason(xsmom_state, snap)
        if not fresh:
            errors.append(reason)
        elif stale:
            errors.append("本機行情早於上次調倉的訊號日，請補齊歷史行情後重新啟用。")
        return ActivationCheck(snap, errors, missing, stale, broker)

    def latest_market_snap(self, broker: Any, *, xsmom_state: dict[str, Any] | None = None) -> dict[str, Any]:
        market_store = self.ctx()["market_store"]
        local_snap = market_store.snapshot_at(len(market_store.common_days) - 1)
        if market_store.source != "okx_local_archive":
            return local_snap
        if self.demo_sender is None:
            return refresh_market_snapshot_from_okx(broker, market_store)
        fresh, _ = odb.check_market_signal_freshness(local_snap)
        if fresh and stale_signal_reason(xsmom_state, local_snap) is None:
            return local_snap
        return refresh_market_snapshot_from_okx(broker, market_store)

    def refresh_account(self, *, wait: float = SCHEDULER_LOCK_WAIT_S) -> dict[str, Any]:
        """Read the live account (no lock: GETs only), then write it back inside the exec lock.

        2026-12-08 R1 B1: the account-state revision is read BEFORE the GETs and must be unchanged when the
        write-back runs (compare-and-set under the exec lock). A rebalance / flatten / newer refresh that
        committed in between makes this snapshot stale: it is dropped (never written, never fed to the risk
        latch) and the read is retried once on the new baseline. Account view, equity point, instance marks
        and the risk state are written from ONE revision.
        """
        last_stale: dict[str, Any] | None = None
        for _attempt in range(REFRESH_ATTEMPTS):
            store = self.demo_store
            rev_before = store.account_rev()
            broker, _ = self.connect_demo()
            view = fetch_account_view(broker)
            with self.exec_section("account_refresh", wait=wait):
                if store.account_rev() != rev_before:
                    last_stale = view
                    continue
                self._write_account(store, view, rev_before)
            return view
        # Every attempt raced a newer write: keep the newest committed view (already newer than ours).
        newest = self.demo_store.kv_get(ACCOUNT_KV)
        out = dict(newest) if isinstance(newest, dict) else dict(last_stale or {})
        out["stale_snapshot_discarded"] = True
        return out

    def _write_account(self, store: DemoExecutionStore, view: dict[str, Any], rev: int) -> None:
        """Caller holds the exec lock and has checked ``rev`` is current."""
        cfg = self.emergency_config()
        # P0-2 (2026-12-07): every 5-minute read of live equity also updates the Taipei-day risk state,
        # using unrounded Decimal precision (F04) so rounding never hides a boundary breach.
        eq_exact_s = str(view.get("equity_usdt_exact") or view.get("equity_usdt") or "0")
        eq = D(eq_exact_s)
        if eq > ZERO:
            risk = store.get_or_update_risk_state(
                eq,
                disaster_daily_loss_pct=cfg.disaster_daily_loss_pct,
                hard_daily_loss_pct=cfg.hard_daily_loss_pct,
            )
            view["risk"] = {
                "taipei_day": risk["taipei_day"],
                "day_baseline_usdt": str(round(risk["day_baseline_equity"], 2)),
                "dd_pct": str(round(risk["dd_pct"], 4)),
                "disaster_latched": bool(risk["disaster_latched"]),
                "hard_latched": bool(risk["hard_latched"]),
                "newly_hard_latched": bool(risk["newly_hard_latched"]),
            }
            if risk["hard_latched"]:
                # R1 B9: engage the shared Kill-Switch now, held positions or not (retried until confirmed).
                view["risk"]["kill_switch"] = ensure_hard_kill_switch(store, self.resolve_ks())
        view["account_rev"] = rev + 1
        instances = load_instances(store, cfg)
        accrue_marks(instances, {k: D(v) for k, v in view["marks"].items()})
        curve = _equity_curve_with(store, eq_exact_s)
        kv_updates: dict[str, Any] = {ACCOUNT_KV: view, EQUITY_CURVE_KV: curve, INSTANCE_KV: instances}
        # B1 spec 2.1 (B03): persist daily equity history (>= 366d) and update 3-tier health monitor atomically.
        if eq > ZERO:
            daily_hist = update_daily_equity_history(
                store.kv_get(DAILY_EQUITY_KV) or [],
                eq,
            )
            kv_updates[DAILY_EQUITY_KV] = daily_hist
            running_mults = [
                D(str(instances[sid].get("multiplier") or "1"))
                for sid in DIRECTIONAL_STRATEGY_IDS
                if instances.get(sid, {}).get("state") == "running"
            ]
            eff_mult = max(running_mults) if running_mults else cfg.directional_multiplier
            hm = compute_health_status(
                curve,
                current_equity=eq,
                existing_state=store.kv_get(HEALTH_MONITOR_KV),
                multiplier=eff_mult,
                red_mdd_factor=cfg.health_red_mdd_factor,
                daily_history=daily_hist,
            )
            kv_updates[HEALTH_MONITOR_KV] = hm
            view["health_monitor"] = {
                "tier": hm["tier"],
                "red_latched": bool(hm["red_latched"]),
                "current_dd_pct": hm["current_dd_pct"],
                "red_line_pct": hm["red_line_pct"],
            }
            if hm.get("newly_red_latched"):
                store.log_event(
                    "error",
                    f"分級策略監控觸發紅燈煞車：{hm['reason']}",
                    {"kind": "health_red_latched", "dd_pct": hm["current_dd_pct"], "red_line_pct": hm["red_line_pct"]},
                )
        # B1 spec 2.2: keep altcoin directional short entry references aligned with live owned positions.
        avg_prices = {
            str(p.get("inst_id")): D(str(p.get("avg_px") or "0"))
            for p in (view.get("positions") or [])
            if p.get("inst_id") and D(str(p.get("avg_px") or "0")) > ZERO
        }
        mark_prices = {k: D(v) for k, v in (view.get("marks") or {}).items() if D(v) > ZERO}
        dir_alt_shorts = directional_alt_short_qty(instances, store.get_owned_positions_qty())
        kv_updates[ALT_SHORT_ENTRIES_KV] = sync_alt_short_entries(
            store.kv_get(ALT_SHORT_ENTRIES_KV),
            dir_alt_shorts,
            avg_prices=avg_prices,
            mark_prices=mark_prices,
        )
        # One transaction, conditional on the revision: view, equity curve, health monitor, entries & marks together.
        if not store.kv_set_if_rev(kv_updates, rev):
            raise DemoBrokerError("account_state_rev_changed_inside_exec_lock")

    def _refresh_after_trade(self) -> None:
        try:
            self.refresh_account(wait=SCHEDULER_LOCK_WAIT_S)
        except (DemoBrokerError, OSError):
            pass

    def emergency_flatten(self, reason: str, engage_kill_switch: bool, *, wait: float = SCHEDULER_LOCK_WAIT_S) -> dict[str, Any]:
        """Scheduler hook: reduce-only flatten of this engine's positions (Kill-Switch / hard daily loss)."""
        with self.exec_section(f"emergency_flatten:{reason}", wait=wait):
            cfg = self.emergency_config()
            broker, _ = self.connect_demo()
            res = emergency_flatten_instances(
                broker,
                self.demo_store,
                config=cfg,
                reason=reason,
                kill_switch_path=self.resolve_ks(),
                engage_kill_switch=engage_kill_switch,
            )
        # Account read-back after the lock: its GETs never keep HTTP writers waiting (its write is short).
        self._refresh_after_trade()
        return res

    def instances_rebalance(
        self,
        trigger: str,
        *,
        dry_run: bool = False,
        wait: float = SCHEDULER_LOCK_WAIT_S,
        request_entries: list[dict[str, Any]] | None = None,
        include_pending: bool = False,
        verified_broker: Any = None,
        verified_snap: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Rebalance the OKX Demo book from the independent strategy instances (single writer, exec lock).

        The instances are loaded, traded and saved inside ONE exec-lock section, so no other process can
        write ``strategy_instances_v1`` in between (no lost update).

        ``request_entries`` (2026-12-08 R1 B3): a queued / pending run re-checks under the lock that at least
        one entry is still valid (or, with ``include_pending``, some strategy still has ``pending_run``);
        otherwise nothing is traded or written and ``{"stale_request": True}`` comes back."""
        with self.exec_section(f"rebalance:{trigger}{':dry' if dry_run else ''}", wait=wait):
            store = self.demo_store
            cfg = self.emergency_config() if trigger == "stop_flatten" else self.config()
            instances = load_instances(store, cfg)
            if request_entries is not None:
                still = [e for e in request_entries if request_still_valid(e, instances)]
                pending = include_pending and any(r.get("pending_run") for r in instances.values())
                if not still and not pending:
                    return {
                        "ok": True, "stale_request": True, "trigger": trigger, "planned_orders": [],
                        "executed_orders": [], "entries": request_entries,
                    }
            broker = verified_broker
            snap = verified_snap
            if not dry_run and not _emergency_pending(store, self.resolve_ks()):
                for sid, rec in instances.items():
                    if rec.get("state") != "running" or not rec.get("pending_run") or not rec.get("awaiting_activation"):
                        continue
                    check = self.activation_check(
                        instances, sid, Decimal(rec["alloc_pct"]), Decimal(rec["multiplier"]),
                        broker=broker, refreshed_snap=snap,
                    )
                    if not check.can_enable:
                        # Revoke only this unexecuted intent. Never drop existing shares or a pending exit.
                        msg = "；".join(check.errors)
                        record_failure({sid: rec}, msg, trigger=trigger)
                        rec.update(state="paused" if rec.get("last_qty") else "stopped", pending_run=False)
                        rec.pop("awaiting_activation", None)
                        self.cancel_run_request(sid, instances=instances)
                        if trigger == "stop_flatten":
                            continue
                        raise DemoBrokerError(msg)
                    broker = check.broker
                    snap = check.snap
                # Clear markers only after every pending activation has passed. A failed
                # sibling must not commit the removal of another strategy's recovery check.
                for rec in instances.values():
                    if rec.get("state") == "running" and rec.get("pending_run"):
                        rec.pop("awaiting_activation", None)
            try:
                if broker is None:
                    broker, _ = self.connect_demo()
            except DemoBrokerError as exc:
                if not dry_run:
                    record_failure(instances, str(exc), trigger=trigger)
                    save_instances(store, instances)
                raise
            if snap is None:
                try:
                    snap = self.latest_market_snap(broker, xsmom_state=store.kv_get(XSMOM_KV))
                except DemoBrokerError as exc:
                    if any(is_flattening(r) for r in instances.values()):
                        # Reduce-only exit does not need fresh signal bars; fall back to local snapshot.
                        ms = self.ctx()["market_store"]
                        snap = ms.snapshot_at(len(ms.common_days) - 1)
                    else:
                        if not dry_run:
                            record_failure(instances, str(exc), trigger=trigger)
                            save_instances(store, instances)
                        raise
            res = rebalance_instances(
                broker,
                store,
                config=cfg,
                market_snap=snap,
                instances=instances,
                trigger=trigger,
                kill_switch_path=self.resolve_ks(),
                main_bot_accounts_dir=self.main_bot_accounts_dir,
                dry_run=dry_run,
            )
        if not dry_run:
            # After the exec section: the account GETs do not hold the lock (an HTTP caller that already
            # holds it, e.g. the embedded start endpoint, simply nests).
            self._refresh_after_trade()
        return res

    # --- external mode: queue a run for the standalone scheduler
    def queue_run_request(
        self, trigger: str, *, sid: str | None = None, instances: dict[str, dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        """Caller holds the exec lock. Bumps the request sequence the daemon compares with its handled one;
        with ``instances`` both are written in one transaction.

        2026-12-08 R1 B3: ``requests`` keeps the latest entry per strategy (strategy, trigger, the strategy's
        ``intent_rev`` and expected state), so the daemon can verify each request against the strategy's
        state under the lock and a stale one never triggers a run for the others."""
        store = self.demo_store
        prev = store.kv_get(RUN_REQUEST_KV) or {}
        seq = int(prev.get("seq") or 0) + 1
        now_s = _iso(datetime.now(UTC))
        handled = int((store.kv_get(SCHEDULER_KV) or {}).get("handled_request_seq") or 0)
        per = {
            k: v for k, v in (prev.get("requests") or {}).items()
            if isinstance(v, dict) and int(v.get("seq") or 0) > handled
        }
        rec = (instances or {}).get(sid or "") or {}
        entry = {
            "seq": seq, "trigger": trigger, "strategy_id": sid, "intent_rev": rec.get("intent_rev"),
            "expect_state": rec.get("state"), "requested_at": now_s,
        }
        if sid:
            per[sid] = entry
        req = {
            "seq": seq,
            "trigger": trigger,
            "strategy_id": sid,
            "requested_at": now_s,
            "requested_by_pid": os.getpid(),
            "requests": per,
        }
        if instances is not None:
            store.kv_set_many({INSTANCE_KV: instances, RUN_REQUEST_KV: req})
        else:
            store.kv_set(RUN_REQUEST_KV, req)
        return req

    def cancel_run_request(self, sid: str, *, instances: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
        """Caller holds the exec lock: drop ``sid``'s queued request and save ``instances`` in ONE
        transaction (2026-12-08 R1 B3: a pause / stop-keep revokes that strategy's pending start/resume)."""
        store = self.demo_store
        prev = store.kv_get(RUN_REQUEST_KV)
        if not isinstance(prev, dict):
            save_instances(store, instances)
            return None
        per = dict(prev.get("requests") or {})
        removed = per.pop(sid, None)
        req = {**prev, "requests": per}
        if removed is None and prev.get("strategy_id") == sid and "requests" not in prev:
            req["canceled_strategy_id"] = sid  # legacy single request: the daemon validates it anyway
        store.kv_set_many({INSTANCE_KV: instances, RUN_REQUEST_KV: req})
        return removed

    def read_run_request(self) -> dict[str, Any] | None:
        raw = self.demo_store.kv_get(RUN_REQUEST_KV)
        return raw if isinstance(raw, dict) else None

    # --- scheduler wiring (same hooks for the embedded thread and the daemon)
    def build_scheduler(
        self,
        *,
        notifier: Any = None,
        mode: str = "embedded",
        tick_seconds: float = 30.0,
    ) -> PortfolioScheduler:
        return PortfolioScheduler(
            work_dir=self.work_dir,
            get_store=lambda: self.demo_store,
            get_instances=self.peek_instances,
            run_rebalance=lambda trigger: self.instances_rebalance(trigger),
            refresh_account=lambda: self.refresh_account(wait=SCHEDULER_LOCK_WAIT_S),
            notify=notifier,
            tick_seconds=tick_seconds,
            kill_switch_engaged=lambda: is_kill_switch_engaged(self.resolve_ks()),
            emergency_flatten=lambda reason, engage: self.emergency_flatten(reason, engage),
            get_run_request=self.read_run_request if mode == "external" else None,
            mode=mode,
            run_checked=lambda trigger, entries, include_pending: self.instances_rebalance(
                trigger, request_entries=list(entries), include_pending=include_pending
            ),
            ensure_hard_kill_switch=self.ensure_hard_kill_switch,
            check_tail_guard=self.check_tail_guard,
        )

    def _raise_if_kill_switch(self) -> None:
        try:
            engaged = is_kill_switch_engaged(self.resolve_ks())
        except Exception as exc:  # unreadable switch reads as engaged (fail-closed, same as the scheduler)
            raise KillSwitchPreempted from exc
        if engaged:
            raise KillSwitchPreempted

    def check_tail_guard(self, *, wait: float = SCHEDULER_LOCK_WAIT_S, now_utc: datetime | None = None) -> dict[str, Any]:
        """Tail guard that yields to the Kill-Switch.

        2026-12-22: the scan is a dozen paced GETs (3 s and up, more per altcoin short) and repeats every tick
        while a 4H bar is missing. An engage during the scan used to wait for all of it; now the scan is
        abandoned at the next GET, before anything is ordered or saved, and the scheduler flattens at once.
        """
        try:
            return self._check_tail_guard(wait=wait, now_utc=now_utc)
        except KillSwitchPreempted:
            return {"ok": False, "actions": [], "all_boundary_ready": False, "halted": False, "preempted": True}

    def _check_tail_guard(self, *, wait: float, now_utc: datetime | None) -> dict[str, Any]:
        """B1 spec 2.2: check altcoin directional shorts & previously restricted coins for TAIL_RESTRICTED & 4H stop-loss.

        Enforces under ``exec_lock``:
          - unresolved order reconciliation & per-instrument order-pending block (B11);
          - per-instrument ownership / unexplained-gap isolation (B11);
          - never clearing an existing ``TAIL_RESTRICTED`` without valid live evidence (B08);
          - per-instrument readiness & boundary tracking so timeouts/partial fills retry (B09);
          - provisional mark-price entry upgrades from trustworthy ``avg_px`` (B10).
        """
        with self.exec_section("tail_guard_4h", wait=wait), ExitStack() as cleanup:
            self._raise_if_kill_switch()  # before the first request; the lock wait above can be long
            now_dt = now_utc or datetime.now(UTC)
            now_s = _iso(now_dt)
            expected_boundary_ms = latest_closed_4h_boundary_ms(now_dt)
            store = self.demo_store
            cfg = self.config()
            broker, _ = self.connect_demo()
            broker.bind_store(store)
            instances = load_instances(store, cfg)

            def _apply_short_reduction(inst_id: str, fill_qty: Decimal) -> None:
                if fill_qty <= ZERO:
                    return
                holders = {
                    sid: D(str((instances[sid].get("last_qty") or {}).get(inst_id) or "0"))
                    for sid in DIRECTIONAL_STRATEGY_IDS
                    if D(str((instances[sid].get("last_qty") or {}).get(inst_id) or "0")) < ZERO
                }
                total_short = sum((abs(q) for q in holders.values()), ZERO)
                if total_short <= ZERO:
                    return
                given = ZERO
                order_sids = sorted(holders)
                for idx, sid in enumerate(order_sids):
                    cut = (
                        min(abs(holders[sid]), fill_qty - given)
                        if idx == len(order_sids) - 1
                        else min(abs(holders[sid]), round(fill_qty * abs(holders[sid]) / total_short, 10))
                    )
                    given += cut
                    new_q = holders[sid] + cut
                    lq = dict(instances[sid].get("last_qty") or {})
                    if new_q >= ZERO:
                        lq.pop(inst_id, None)
                    else:
                        lq[inst_id] = str(new_q)
                    instances[sid]["last_qty"] = lq

            # B11 (F09/G01): reconcile any unresolved orders FIRST and IMMEDIATELY persist share reductions
            # & cleared pending markers before broker.get_snapshot() so a snapshot timeout cannot drop them.
            entries: dict[str, Any] = dict(store.kv_get(ALT_SHORT_ENTRIES_KV) or {})
            reconciled_dirty = False
            unresolved_before = store.get_unresolved_orders()
            has_pending_marker = any(
                isinstance(e, dict) and e.get("pending_cl_ord_id") for e in entries.values()
            )
            if unresolved_before:
                reconcile_unresolved_demo_orders(broker, store, record=True, cancel_resting=False)
            if unresolved_before or has_pending_marker:
                after_orders_rows = {
                    str(o.get("cl_ord_id")): o
                    for o in (store.get_history(limit=200).get("orders") or [])
                    if o.get("cl_ord_id")
                }
                for iid, ent in list(entries.items()):
                    if not isinstance(ent, dict):
                        continue
                    pcid = str(ent.get("pending_cl_ord_id") or "")
                    if not pcid or pcid not in after_orders_rows:
                        continue
                    row = after_orders_rows[pcid]
                    new_fq = _dec(row.get("filled_qty"), ZERO)
                    prev_applied = _dec(ent.get("pending_applied_qty"), ZERO)
                    if new_fq > prev_applied:
                        _apply_short_reduction(iid, new_fq - prev_applied)
                        ent = dict(ent)
                        ent["pending_applied_qty"] = str(new_fq)
                        entries[iid] = ent
                        reconciled_dirty = True
                    if str(row.get("state") or "") in ("FILLED", "CANCELED", "REJECTED"):
                        ent = dict(ent)
                        ent.pop("pending_cl_ord_id", None)
                        ent.pop("pending_applied_qty", None)
                        entries[iid] = ent
                        reconciled_dirty = True
            if reconciled_dirty:
                # Commit reconciled shares and entry markers atomically BEFORE the next network GET.
                store.kv_set_many({INSTANCE_KV: instances, ALT_SHORT_ENTRIES_KV: entries})
                reconciled_dirty = False
            pending_insts = {str(u.get("inst_id")) for u in store.get_unresolved_orders() if u.get("inst_id")}

            prev_tg = store.kv_get(TAIL_GUARD_STATUS_KV) or {}
            prev_reasons: dict[str, list[str]] = (
                {str(k): list(v) for k, v in (prev_tg.get("restricted_reasons") or {}).items() if is_alt_swap(str(k)) and v}
                if isinstance(prev_tg, dict)
                else {}
            )
            # Only GETs (and gap log events) from here to the end of the scan loop: safe to abandon at any GET.
            cleanup.callback(setattr, broker, "read_preempt", None)  # every exit, a reused broker included
            broker.read_preempt = self._raise_if_kill_switch
            snap = broker.get_snapshot()
            owned = store.get_owned_positions_qty()
            held_vis = engine_visible_positions(owned, snap.positions_qty)
            dir_alt_shorts = directional_alt_short_qty(instances, held_vis)
            eval_insts = sorted(set(dir_alt_shorts) | set(prev_reasons))
            if not eval_insts:
                status = {
                    "restricted_insts": [],
                    "restricted_reasons": {},
                    "inst_states": {},
                    "stale_insts": [],
                    "isolated_insts": [],
                    "all_boundary_ready": True,
                    "last_checked_at": now_s,
                    "last_actions": [],
                    "halted": False,
                }
                if reconciled_dirty or entries:
                    # F09: always persist reconciled share reductions & cleared pending markers before returning.
                    pruned_entries = {
                        k: v for k, v in entries.items()
                        if k in pending_insts and isinstance(v, dict) and v.get("pending_cl_ord_id")
                    }
                    store.kv_set_many(
                        {
                            INSTANCE_KV: instances,
                            ALT_SHORT_ENTRIES_KV: pruned_entries,
                            TAIL_GUARD_STATUS_KV: status,
                        }
                    )
                else:
                    store.kv_set(TAIL_GUARD_STATUS_KV, status)
                return {"ok": True, "actions": [], **status}

            specs = broker.load_instruments(eval_insts) or {}
            # B11: per-instrument ownership / unexplained-gap isolation (never touch mismatched instruments).
            isolated_insts: set[str] = set()
            for inst_id in eval_insts:
                if inst_id not in dir_alt_shorts:
                    continue
                own_q = owned.get(inst_id, ZERO)
                act_q = snap.positions_qty.get(inst_id, ZERO)
                spec = specs.get(inst_id)
                tol = (spec.lot_sz * spec.ct_val * D("0.01")) if spec is not None else D("1e-8")
                if abs(act_q - own_q) > tol:
                    isolated_insts.add(inst_id)
                    store.log_event(
                        "error",
                        f"尾部防線偵測到 {inst_id} 不明倉差（實倉 {act_q} vs 歸屬帳 {own_q}），已隔離不予下單",
                        {"kind": "tail_guard_isolated_gap", "inst_id": inst_id, "actual": str(act_q), "owned": str(own_q)},
                    )

            if dir_alt_shorts:
                raw_pos = broker.get_raw_positions()
                avg_prices = {
                    str(r.get("instId")): _dec(r.get("avgPx"), ZERO)
                    for r in raw_pos or []
                    if r.get("instId")
                }
                entries = sync_alt_short_entries(
                    entries,
                    dir_alt_shorts,
                    avg_prices=avg_prices,
                    mark_prices=snap.mark_prices,
                    now_utc=now_dt,
                )
            restricted_reasons: dict[str, list[str]] = {}
            stale_insts: list[str] = []
            inst_states: dict[str, str] = {}
            closed_4h: dict[str, list[dict[str, Any]]] = {}
            for inst_id in eval_insts:
                funding_info: dict[str, Any] | None = None
                funding_err = False
                try:
                    funding_info = broker.get_funding_rate_info(inst_id)
                except (DemoBrokerError, OSError):
                    funding_info = None
                    funding_err = True
                spec = specs.get(inst_id)
                is_res, r_list = check_instrument_tail_restriction(
                    inst_id,
                    spec,
                    funding_info,
                    neg_funding_alert_pct=cfg.alt_short_neg_funding_alert_pct,
                )
                valid_clear = (
                    (not funding_err)
                    and is_valid_instrument_spec(spec)
                    and is_valid_funding_info(funding_info)
                    and not is_res
                )
                if is_res:
                    restricted_reasons[inst_id] = r_list
                elif not valid_clear and inst_id in prev_reasons:
                    # B08/F06: never drop an existing restriction on missing/failed funding or missing spec state.
                    restricted_reasons[inst_id] = list(prev_reasons[inst_id])
                    stale_insts.append(inst_id)

                if inst_id in isolated_insts:
                    inst_states[inst_id] = "isolated"
                    continue
                if inst_id in pending_insts:
                    inst_states[inst_id] = "order_pending"
                    continue
                if inst_id not in dir_alt_shorts:
                    inst_states[inst_id] = "waiting_data" if inst_id in stale_insts else "evaluated"
                    continue

                bars: list[dict[str, Any]] = []
                bars_err = False
                try:
                    bars = broker.get_closed_4h_bars(inst_id, limit=6) or []
                except (DemoBrokerError, OSError):
                    bars = []
                    bars_err = True
                max_bar_ms = max((int(b.get("open_time_ms") or 0) for b in bars), default=0)
                if bars_err or max_bar_ms < expected_boundary_ms:
                    # F07: do NOT evaluate stale prior-window bars when current 4H close bar is missing.
                    inst_states[inst_id] = "waiting_data"
                else:
                    closed_4h[inst_id] = bars
                    inst_states[inst_id] = "evaluated"

            # Last look before orders; past this point the run finishes and saves what it sent.
            self._raise_if_kill_switch()
            broker.read_preempt = None

            stops = evaluate_alt_short_4h_stops(
                dir_alt_shorts,
                entries,
                closed_4h,
                stop_pct=cfg.alt_short_4h_stop_pct,
                expected_boundary_ms=expected_boundary_ms,
            )
            stop_by_inst = {s["inst_id"]: s for s in stops}
            exit_insts = sorted((set(restricted_reasons) | set(stop_by_inst)) & set(dir_alt_shorts))
            actions: list[dict[str, Any]] = []
            run_key = _next_run_key("tg")
            halted = False

            for inst_id in exit_insts:
                if inst_id in isolated_insts:
                    inst_states[inst_id] = "isolated"
                    continue
                if inst_id in pending_insts:
                    inst_states[inst_id] = "order_pending"
                    halted = True
                    continue
                cur_dir_short = dir_alt_shorts.get(inst_id, ZERO)
                close_qty = abs(cur_dir_short)
                if close_qty <= ZERO:
                    continue
                why = (
                    f"4h_stop:{stop_by_inst[inst_id]['adverse_pct']}%"
                    if inst_id in stop_by_inst
                    else "tail_restricted:" + ",".join(restricted_reasons.get(inst_id) or [])
                )
                cl = make_cl_ord_id("tgs", inst_id, run_key, "close")
                res = broker.place_market(
                    inst_id=inst_id, side="buy", qty=close_qty, cl_ord_id=cl, reduce_only=True
                )
                store.record_order(res)
                actions.append(
                    {
                        "inst_id": inst_id,
                        "reason": why,
                        "requested_qty": str(close_qty),
                        "filled_qty": str(res.filled_qty),
                        "state": res.state,
                        "cl_ord_id": res.cl_ord_id,
                    }
                )
                if res.filled_qty > ZERO:
                    _apply_short_reduction(inst_id, res.filled_qty)
                if res.state == "FILLED":
                    if inst_id in stop_by_inst and inst_id in entries:
                        entries[inst_id]["last_stopped_bar_ms"] = stop_by_inst[inst_id]["bar_ms"]
                    # F07: keep waiting_data if a TAIL_RESTRICTED close fired while the 4H bar was still missing.
                    if inst_states.get(inst_id) != "waiting_data":
                        inst_states[inst_id] = "completed"
                elif res.state == "PARTIAL":
                    if inst_id in entries:
                        entries[inst_id]["pending_cl_ord_id"] = res.cl_ord_id
                        entries[inst_id]["pending_applied_qty"] = str(res.filled_qty)
                    inst_states[inst_id] = "order_pending"
                    halted = True
                elif res.state == "UNKNOWN":
                    if inst_id in entries:
                        entries[inst_id]["pending_cl_ord_id"] = res.cl_ord_id
                        entries[inst_id]["pending_applied_qty"] = str(res.filled_qty)
                    inst_states[inst_id] = "order_pending"
                    halted = True
                else:
                    inst_states[inst_id] = "error"
                store.log_event(
                    "warn" if res.state == "FILLED" else "error",
                    f"山寨空頭尾部防線觸發平空（{inst_id}）：{why} → 成交 {res.filled_qty}/{close_qty}（{res.state}）",
                    {"kind": "alt_short_tail_guard_close", **actions[-1]},
                )
                if res.state == "UNKNOWN":
                    break

            all_boundary_ready = (not halted) and all(
                s in ("evaluated", "completed", "isolated") for s in inst_states.values()
            )
            # Refresh entry tracking after any fills (keep entries with open shorts or unresolved tracking).
            new_dir_shorts = directional_alt_short_qty(instances, store.get_owned_positions_qty())
            entries = {
                k: v for k, v in entries.items()
                if k in new_dir_shorts or (isinstance(v, dict) and v.get("pending_cl_ord_id"))
            }
            status = {
                "restricted_insts": sorted(restricted_reasons),
                "restricted_reasons": restricted_reasons,
                "stale_insts": sorted(stale_insts),
                "isolated_insts": sorted(isolated_insts),
                "inst_states": inst_states,
                "all_boundary_ready": all_boundary_ready,
                "last_checked_at": now_s,
                "last_actions": actions,
                "halted": halted,
            }
            store.kv_set_many(
                {
                    INSTANCE_KV: instances,
                    ALT_SHORT_ENTRIES_KV: entries,
                    TAIL_GUARD_STATUS_KV: status,
                }
            )
        if actions:
            self._refresh_after_trade()
        return {"ok": not halted, "actions": actions, **status}

    def ensure_hard_kill_switch(self) -> str:
        """R1 B9: retry the shared Kill-Switch write of a hard latch (short exec-lock section)."""
        with self.exec_section("hard_ks_ensure", wait=SCHEDULER_LOCK_WAIT_S):
            return ensure_hard_kill_switch(self.demo_store, self.resolve_ks())

    # --- external mode status, as the web process sees it
    def external_scheduler_status(self, instances: dict[str, dict[str, Any]], now_utc: datetime | None = None) -> dict[str, Any]:
        now = now_utc or datetime.now(UTC)
        store = self.demo_store
        daemon = store.kv_get(DAEMON_STATUS_KV) or {}
        alive, age_s, grace_s = daemon_liveness(daemon, now)
        st = store.kv_get(SCHEDULER_KV, {}) or {}
        st.setdefault("attempts", 0)
        out = scheduler_public_status(
            st, instances, now, enabled=alive, thread_alive=alive, tick_error=daemon.get("tick_error")
        )
        out.update(
            {
                "mode": "external",
                "daemon_alive": alive,
                "daemon_pid": daemon.get("pid"),
                "daemon_started_at": daemon.get("started_at"),
                "last_heartbeat_at": daemon.get("last_heartbeat_at"),
                "heartbeat_age_s": age_s,
                "heartbeat_grace_s": grace_s,
                "daemon_owner": bool(daemon.get("owner")),
                "daemon_stopped_at": daemon.get("stopped_at"),
                "last_tick_at": daemon.get("last_tick_at"),
                "pending_request": self.read_run_request(),
                "handled_request_seq": st.get("handled_request_seq"),
            }
        )
        return out


def _equity_curve_with(store: DemoExecutionStore, equity_usdt: str, now_utc: datetime | None = None) -> list[Any]:
    """``append_equity_point`` without the write (the caller commits it with the account view)."""
    from .demo_instances import CURVE_MAX_POINTS, CURVE_MIN_GAP_S

    now = now_utc or datetime.now(UTC)
    curve = list(store.kv_get(EQUITY_CURVE_KV, []) or [])
    point = [_iso(now), equity_usdt]
    last_ts = _parse_iso(curve[-1][0]) if curve and isinstance(curve[-1], list) and curve[-1] else None
    if last_ts is not None and (now - last_ts).total_seconds() < CURVE_MIN_GAP_S:
        curve[-1] = point
    else:
        curve.append(point)
    return curve[-CURVE_MAX_POINTS:]


def daemon_liveness(daemon: dict[str, Any], now: datetime) -> tuple[bool, float | None, float]:
    """(alive, heartbeat age in seconds, grace) from ``portfolio_daemon_status_v1``."""
    try:
        hb_s = float(daemon.get("heartbeat_seconds") or DEFAULT_HEARTBEAT_S)
    except (TypeError, ValueError):
        hb_s = DEFAULT_HEARTBEAT_S
    grace = max(MIN_DAEMON_GRACE_S, 6.0 * hb_s)
    hb = _parse_iso(daemon.get("last_heartbeat_at"))
    if hb is None:
        return False, None, grace
    age = round((now - hb).total_seconds(), 1)
    return bool(daemon.get("owner")) and age <= grace, age, grace
