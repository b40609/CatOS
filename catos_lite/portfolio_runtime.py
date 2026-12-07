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
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from .demo_instances import (
    ACCOUNT_KV,
    DAEMON_STATUS_KV,
    INSTANCE_KV,
    RUN_REQUEST_KV,
    SCHEDULER_KV,
    PortfolioScheduler,
    accrue_marks,
    append_equity_point,
    emergency_flatten_instances,
    fetch_account_view,
    load_instances,
    peek_instances,
    rebalance_instances,
    record_failure,
    save_instances,
    scheduler_public_status,
)
from .ledger import LitePaperEngine, MarketSeriesStore
from .okx_demo_broker import (
    DEFAULT_POST_ONLY_ROUNDS,
    DEFAULT_POST_ONLY_WAIT_S,
    DemoBrokerError,
    DemoExecutionStore,
    HttpSender,
    connect_okx_demo,
    refresh_market_snapshot_from_okx,
)
from .process_lock import EXEC_LOCK_NAME, ExecLock, exec_lock_for
from .reconciler import is_kill_switch_engaged
from .strategy_approval import StrategyApprovalLedger

D = Decimal
ZERO = D("0")

SCHEDULER_MODES = ("embedded", "external", "off")
SCHEDULER_MODE_ENV = "CATOS_PORTFOLIO_SCHEDULER_MODE"
HTTP_LOCK_WAIT_S = 2.0          # HTTP write endpoints: short wait, then 409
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
        if cached is None:
            cached = MarketSeriesStore(data_dir)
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

    def ctx(self) -> dict[str, Any]:
        if self._ctx:
            return self._ctx
        with self._init_lock:
            if not self._ctx:
                m_store = get_cached_market_store(self.data_dir) if self.lazy else MarketSeriesStore(self.data_dir)
                eng = LitePaperEngine(work_dir=self.work_dir, market_store=m_store, external_kill_switch_path=self.resolve_ks())
                d_store = DemoExecutionStore(self.work_dir)
                a_ledger = StrategyApprovalLedger(self.resolve_approvals())
                built = {"market_store": m_store, "engine": eng, "demo_store": d_store, "approval_ledger": a_ledger}
                if self._on_ctx is not None:
                    self._on_ctx(built)
                self._ctx.update(built)
            return self._ctx

    @property
    def demo_store(self) -> DemoExecutionStore:
        return self.ctx()["demo_store"]

    def config(self):
        return self.ctx()["engine"].get_config()

    def peek_instances(self) -> dict[str, dict[str, Any]]:
        """Lock-free, write-free view of the strategy instances."""
        return peek_instances(self.demo_store, self.config())

    # --- the execution lock
    def exec_section(self, purpose: str, *, wait: float) -> AbstractContextManager[None]:
        """Cross-process single-writer section; raises ``ExecLockBusy`` when not acquired within ``wait``."""
        return self.exec_lock.hold(purpose, timeout=wait)

    # --- money paths (one implementation for web + daemon)
    def connect_demo(self):
        cfg = self.config()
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

    def latest_market_snap(self, broker: Any) -> dict[str, Any]:
        market_store = self.ctx()["market_store"]
        if self.demo_sender is None and market_store.source == "okx_local_archive":
            return refresh_market_snapshot_from_okx(broker, market_store)
        return market_store.snapshot_at(len(market_store.common_days) - 1)

    def refresh_account(self, *, wait: float = SCHEDULER_LOCK_WAIT_S) -> dict[str, Any]:
        """Read the live account (no lock: GETs only), then write it back inside the exec lock."""
        broker, _ = self.connect_demo()
        view = fetch_account_view(broker)
        with self.exec_section("account_refresh", wait=wait):
            store = self.demo_store
            cfg = self.config()
            # P0-2 (2026-12-07): every 5-minute read of live equity also updates the Taipei-day risk state,
            # so the day baseline is fixed within 5 minutes of 00:00 and a hard-line breach latches at once.
            eq = D(str(view.get("equity_usdt") or "0"))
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
            store.kv_set(ACCOUNT_KV, view)
            append_equity_point(store, view["equity_usdt"])
            instances = load_instances(store, cfg)
            accrue_marks(instances, {k: D(v) for k, v in view["marks"].items()})
            save_instances(store, instances)
        return view

    def _refresh_after_trade(self) -> None:
        try:
            self.refresh_account(wait=SCHEDULER_LOCK_WAIT_S)
        except (DemoBrokerError, OSError):
            pass

    def emergency_flatten(self, reason: str, engage_kill_switch: bool, *, wait: float = SCHEDULER_LOCK_WAIT_S) -> dict[str, Any]:
        """Scheduler hook: reduce-only flatten of this engine's positions (Kill-Switch / hard daily loss)."""
        with self.exec_section(f"emergency_flatten:{reason}", wait=wait):
            broker, _ = self.connect_demo()
            res = emergency_flatten_instances(
                broker,
                self.demo_store,
                config=self.config(),
                reason=reason,
                kill_switch_path=self.resolve_ks(),
                engage_kill_switch=engage_kill_switch,
            )
        # Account read-back after the lock: its GETs never keep HTTP writers waiting (its write is short).
        self._refresh_after_trade()
        return res

    def instances_rebalance(self, trigger: str, *, dry_run: bool = False, wait: float = SCHEDULER_LOCK_WAIT_S) -> dict[str, Any]:
        """Rebalance the OKX Demo book from the independent strategy instances (single writer, exec lock).

        The instances are loaded, traded and saved inside ONE exec-lock section, so no other process can
        write ``strategy_instances_v1`` in between (no lost update)."""
        with self.exec_section(f"rebalance:{trigger}{':dry' if dry_run else ''}", wait=wait):
            store = self.demo_store
            cfg = self.config()
            instances = load_instances(store, cfg)
            try:
                broker, _ = self.connect_demo()
                snap = self.latest_market_snap(broker)
            except DemoBrokerError as exc:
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
        with ``instances`` both are written in one transaction."""
        store = self.demo_store
        prev = store.kv_get(RUN_REQUEST_KV) or {}
        req = {
            "seq": int(prev.get("seq") or 0) + 1,
            "trigger": trigger,
            "strategy_id": sid,
            "requested_at": _iso(datetime.now(UTC)),
            "requested_by_pid": os.getpid(),
        }
        if instances is not None:
            store.kv_set_many({INSTANCE_KV: instances, RUN_REQUEST_KV: req})
        else:
            store.kv_set(RUN_REQUEST_KV, req)
        return req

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
        )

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
