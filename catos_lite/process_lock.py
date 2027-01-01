"""Cross-process OS file locks for the portfolio engine (2026-12-07 Phase B, P1-4).

Two locks live in the portfolio work dir:

  ``scheduler.lock``        SingleInstanceLock: at most one ``PortfolioScheduler`` (embedded thread in the
                            8770 web process, or the standalone ``portfolio_daemon``) is alive at any time.
  ``portfolio_exec.lock``   ExecLock: every write/trade path on the OKX Demo book (daemon rebalance,
                            emergency flatten, account write-back, and the HTTP write endpoints) runs
                            inside it, so two processes can never interleave a read-modify-write of
                            ``strategy_instances_v1`` (no lost update) or send orders for the same book.

Windows uses ``msvcrt.locking`` (LockFileEx on byte 0), POSIX uses ``fcntl.flock``. Both are released by
the OS when the holding process dies, so a killed daemon never leaves a stale lock behind. A sidecar
``<lock>.owner.json`` (best effort, diagnostics only) says who holds it, for the 409 message.
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

EXEC_LOCK_NAME = "portfolio_exec.lock"
SCHEDULER_LOCK_NAME = "scheduler.lock"
_POLL_S = 0.05


class ExecLockBusy(RuntimeError):
    """The cross-process execution lock is held by someone else (HTTP callers turn this into 409)."""

    def __init__(self, purpose: str, holder: dict[str, Any] | None = None):
        self.purpose = purpose
        self.holder = dict(holder or {})
        super().__init__(f"portfolio_exec_lock_busy:{purpose}")

    def message_zh(self) -> str:
        h = self.holder
        if h.get("purpose") == "prepare":
            return "行情仍在下載或核對中，請查看 CatOS 黑色視窗的進度，完成後再試。"
        who = ""
        if h.get("purpose"):
            who = f"（持有者：{h.get('purpose')}"
            if h.get("pid"):
                who += f"，PID {h.get('pid')}"
            if h.get("acquired_at"):
                who += f"，自 {h.get('acquired_at')}"
            who += "）"
        return f"背景排程正在調倉中，請稍候重試{who}。這次操作沒有寫入任何資料。"


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _open_lock_file(path: Path) -> BinaryIO:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    try:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
    except OSError:
        handle.close()
        raise
    return handle


def _try_os_lock(handle: BinaryIO) -> bool:
    """Non-blocking exclusive lock on byte 0. False when another handle (any process) holds it."""
    try:
        handle.seek(0)
        try:
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except ImportError:  # pragma: no cover - POSIX
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _os_unlock(handle: BinaryIO) -> None:
    try:
        handle.seek(0)
        try:
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except ImportError:  # pragma: no cover - POSIX
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def _owner_path(path: Path) -> Path:
    return Path(str(path) + ".owner.json")


def read_owner(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(_owner_path(path).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


OWNER_REPLACE_RETRIES = 4
OWNER_RETRY_BASE_S = 0.02


def _write_owner(path: Path, info: dict[str, Any]) -> bool:
    """Publish the sidecar; True only when the new holder info really landed.

    2026-12-08 R1 B2: on Windows ``os.replace`` fails while any reader keeps the sidecar open without
    FILE_SHARE_DELETE, which used to leave a held OS lock with no ``acquired_at`` (the soak guard then
    deferred forever). Retry with a short backoff, then fall back to an in-place rewrite (readers open with
    read/write sharing, so overwriting is allowed where renaming is not). A torn in-place read only makes
    ``read_owner`` return ``{}``; the guard bounds an unknown holder by its own busy clock anyway.
    """
    data = json.dumps(info, ensure_ascii=False)
    owner = _owner_path(path)
    tmp = owner.with_suffix(".tmp")
    try:
        tmp.write_text(data, encoding="utf-8")
    except OSError:
        tmp = None  # type: ignore[assignment]
    if tmp is not None:
        for attempt in range(OWNER_REPLACE_RETRIES):
            try:
                os.replace(tmp, owner)
                return True
            except OSError:
                time.sleep(OWNER_RETRY_BASE_S * (2**attempt))
        with contextlib.suppress(OSError):
            tmp.unlink()  # the in-place rewrite below replaces it
    try:
        with owner.open("r+b" if owner.exists() else "wb") as fh:
            raw = data.encode("utf-8")
            fh.seek(0)
            fh.write(raw)
            fh.truncate(len(raw))
            fh.flush()
        return True
    except OSError:
        return False


class SingleInstanceLock:
    """Non-blocking lifetime lock (``scheduler.lock``): acquire once, hold until release or process exit."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._handle: BinaryIO | None = None

    @property
    def held(self) -> bool:
        return self._handle is not None

    def acquire(self, *, purpose: str = "") -> bool:
        if self._handle is not None:
            return True
        handle = _open_lock_file(self.path)
        if not _try_os_lock(handle):
            handle.close()
            return False
        self._handle = handle
        _write_owner(self.path, {"pid": os.getpid(), "purpose": purpose, "acquired_at": _now_iso()})
        return True

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is None:
            return
        try:
            _write_owner(self.path, {"pid": None, "purpose": "", "released_at": _now_iso(), "released_by": os.getpid()})
            _os_unlock(handle)
        finally:
            handle.close()


class ExecLock:
    """Reentrant (per thread), cross-process (per OS) execution lock with timeout.

    Inside one process an ``RLock`` orders the threads (scheduler thread, HTTP worker threads), so the
    holder thread can nest sections (e.g. start = save + rebalance + account write-back). Across processes
    the OS file lock is polled until the deadline. Use ``exec_lock_for(path)`` so every component of one
    process shares one instance per path.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self._tlock = threading.RLock()
        self._depth = 0
        self._handle: BinaryIO | None = None
        self._info: dict[str, Any] = {}
        self.owner_published: bool | None = None

    def acquire(self, timeout: float, *, purpose: str = "") -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout))
        if not self._tlock.acquire(timeout=max(0.0, float(timeout))):
            return False
        if self._depth > 0:  # same thread, nested section
            self._depth += 1
            return True
        try:
            handle = _open_lock_file(self.path)
        except OSError:
            self._tlock.release()
            raise
        while True:
            if _try_os_lock(handle):
                break
            if time.monotonic() >= deadline:
                handle.close()
                self._tlock.release()
                return False
            time.sleep(_POLL_S)
        self._handle = handle
        self._depth = 1
        self._info = {"pid": os.getpid(), "purpose": purpose, "acquired_at": _now_iso(), "thread": threading.current_thread().name}
        # B2: remember whether other processes can actually see who holds the lock (never a silent success).
        self.owner_published = _write_owner(self.path, self._info)
        return True

    def release(self) -> None:
        if self._depth <= 0:
            raise RuntimeError("ExecLock.release without acquire")
        self._depth -= 1
        if self._depth == 0:
            handle, self._handle = self._handle, None
            self._info = {}
            if handle is not None:
                try:
                    _write_owner(self.path, {"pid": None, "purpose": "", "released_at": _now_iso()})
                    _os_unlock(handle)
                finally:
                    handle.close()
        self._tlock.release()

    @contextlib.contextmanager
    def hold(self, purpose: str, *, timeout: float) -> Iterator[None]:
        if not self.acquire(timeout, purpose=purpose):
            raise ExecLockBusy(purpose, self.holder())
        try:
            yield
        finally:
            self.release()

    def held_by_current_thread(self) -> bool:
        # RLock has no public owner query; _is_owned is the documented-in-source helper used by Condition.
        is_owned = getattr(self._tlock, "_is_owned", None)
        return bool(is_owned and is_owned() and self._depth > 0)

    def holder(self) -> dict[str, Any]:
        if self._depth > 0 and self._info:
            return {**self._info, "owner_published": self.owner_published}
        return read_owner(self.path)

    def probe(self) -> dict[str, Any]:
        """Is anyone (this or another process) holding it right now? Never waits."""
        if not self._tlock.acquire(blocking=False):
            return {"busy": True, **self.holder()}
        try:
            if self._depth > 0:  # this very thread holds it (not expected from read endpoints)
                return {"busy": True, **dict(self._info)}
            try:
                handle = _open_lock_file(self.path)
            except OSError as exc:
                return {"busy": None, "error": type(exc).__name__}
            try:
                if _try_os_lock(handle):
                    _os_unlock(handle)
                    return {"busy": False}
                return {"busy": True, **read_owner(self.path)}
            finally:
                handle.close()
        finally:
            self._tlock.release()


_REGISTRY: dict[str, ExecLock] = {}
_REGISTRY_LOCK = threading.Lock()


def exec_lock_for(path: Path) -> ExecLock:
    """One ExecLock instance per resolved path per process (API threads and the scheduler share it)."""
    key = os.path.normcase(str(Path(path).resolve()))
    with _REGISTRY_LOCK:
        lock = _REGISTRY.get(key)
        if lock is None:
            lock = ExecLock(Path(path))
            _REGISTRY[key] = lock
        return lock
