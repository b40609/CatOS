"""Operator Kill-Switch shared by every local process that holds a Supervisor.

Work package B (docs/wp-b-kill-switch-proposal.md, approved 2026-11-14 as "照建議").
The 8770 app, the local-sim control runs and CLI replays live in different
processes, so the switch is one append-only, hash-chained JSON Lines file that
each of them reads; it is not a ledger. Each Bot's ledger keeps its own latch
(``manual_kill``) and audit row, and stays the source of truth for that Bot.

- Operator actions require consent (AGENTS.md). Clear requires a reason and
  a typed confirmation in the UI or an interactive terminal.
- While engaged no new run starts. A running run checks before every bar and
  stops on any engage written after it started, even if it was cleared since.
- Any doubt about the file (unreadable, edited, truncated, emptied, or deleted
  after it was first used) reads as engaged. A fresh install is the only state
  without records, a lock, or a stop marker. Never delete them to recover.
- Engaging works on a missing or emptied record file too: it starts a new
  chain with the engage record. A running run (``Watch``) tracks the highest
  record count, full-line SHA-256 prefix and chain-head hash it has observed,
  and latches halted if the count ever drops (trailing whole lines deleted) or
  any previously seen prefix record changes (a new chain), so delete-engage-clear
  or truncating back to an earlier clear record still stops it.
- An interrupted write blocks new runs. A human can archive both originals
  and start a new chain with a stop followed by an explicitly confirmed clear.
- On write failure a zero-length .stop file signals all readers. If even
  this fails, only this process can guarantee a stop; report that explicitly.
- Before appending an engage, persist its record_id after the lock byte in
  the existing sidecar. This detects loss of whole trailing records even
  after restart. Legacy one-byte locks gain this check on the next engage.
  Restoring or deleting BOTH files together can still roll back history.
  This is a procedural guard, not a hostile-tamper security boundary.

``CATOS_KILL_SWITCH`` overrides the path for isolated tests and self-tests.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from catos import research_catalog

ENV_PATH = "CATOS_KILL_SWITCH"
DEFAULT_PATH = research_catalog.ROOT / "outputs" / "controls" / "kill-switch.jsonl"
SCHEMA = "catos.kill-switch"
SCHEMA_VERSION = 1
GENESIS = "0" * 64
CONFIRM_WORD = "解除"
RECOVERY_WORD = "復原並解除"
_LOCAL_STOPS = set()
# "demo-bot": the OKX Demo Bot engages on a Hard loss (INVARIANTS: Hard starts the Kill-Switch). Only http/cli clear.
# "catos-portfolio" (2026-12-07 Phase B): the four-strategy portfolio engine engages on its hard daily-loss line;
# it may only engage, never clear (CLEAR_ACTORS unchanged).
ACTORS = frozenset({"http", "cli", "demo-bot", "catos-portfolio"})
CLEAR_ACTORS = frozenset({"http", "cli"})
MAX_FILE_BYTES = 4_000_000
MAX_RECORDS = 10_000
MAX_REASON = 200
RECENT = 20
FIELDS = frozenset({"schema", "schema_version", "record_id", "prev_sha256", "action", "actor",
                    "reason", "request_id", "created_at"})
_RECORD_ID = re.compile(r"[0-9a-f]{32}\Z")
_REQUEST_ID = re.compile(r"[0-9a-f]{32}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class KillSwitchError(Exception):
    pass


def kill_switch_path():
    override = os.environ.get(ENV_PATH)
    return Path(override) if override else DEFAULT_PATH


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _record_id(record):
    return _sha256(canonical({k: v for k, v in record.items() if k != "record_id"}).encode("utf-8"))[:32]


def _line_sha256(record):
    return _sha256(canonical(record).encode("utf-8") + b"\n")


def valid_reason(value):
    return (type(value) is str and value.strip() == value and 1 <= len(value) <= MAX_REASON
            and all(ch.isprintable() for ch in value))


def _strict_json(line):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise KillSwitchError("kill_switch_duplicate_field")
            result[key] = value
        return result

    def reject(_value):
        raise KillSwitchError("kill_switch_invalid_json_constant")

    try:
        return json.loads(line.decode("utf-8"), object_pairs_hook=pairs, parse_constant=reject,
                          parse_float=reject)
    except (ValueError, RecursionError):
        raise KillSwitchError("kill_switch_invalid_json") from None


def _check(record, prev, engaged):
    if type(record) is not dict or set(record) != FIELDS:
        raise KillSwitchError("kill_switch_exact_fields_required")
    if record["schema"] != SCHEMA or type(record["schema_version"]) is not int or record["schema_version"] != SCHEMA_VERSION:
        raise KillSwitchError("kill_switch_schema_mismatch")
    if record["prev_sha256"] != prev or type(record["record_id"]) is not str \
            or _RECORD_ID.fullmatch(record["record_id"]) is None or record["record_id"] != _record_id(record):
        raise KillSwitchError("kill_switch_chain_broken")
    if record["action"] not in ("engage", "clear") or type(record["actor"]) is not str or record["actor"] not in ACTORS:
        raise KillSwitchError("kill_switch_action_invalid")
    if not valid_reason(record["reason"]):
        raise KillSwitchError("kill_switch_reason_invalid")
    request_id = record["request_id"]
    if request_id is not None and (type(request_id) is not str or _REQUEST_ID.fullmatch(request_id) is None):
        raise KillSwitchError("kill_switch_request_id_invalid")
    try:
        stamp = datetime.fromisoformat(record["created_at"])
    except (TypeError, ValueError):
        raise KillSwitchError("kill_switch_timestamp_invalid") from None
    if stamp.utcoffset() is None:
        raise KillSwitchError("kill_switch_timestamp_invalid")
    # Engage only from clear and clear only from engage: the file reads as one sequence.
    if (record["action"] == "engage") == engaged:
        raise KillSwitchError("kill_switch_sequence_invalid")


def lock_path(path):
    return Path(str(path) + ".lock")


def _check_last_engage(path, records):
    # Byte 0 is locked on Windows. Read only the last fixed-width id, even under the writer lock.
    try:
        with lock_path(path).open("rb", buffering=0) as stream:
            size = stream.seek(0, os.SEEK_END)
            if size == 1:  # legacy lock
                return
            if size < 33 or (size - 1) % 32:
                raise KillSwitchError("kill_switch_anchor_invalid")
            stream.seek(size - 32)
            expected = stream.read(32)
    except OSError:
        raise KillSwitchError("kill_switch_anchor_unavailable") from None
    last_engage = records[-1] if records[-1]["action"] == "engage" else records[-2]
    if expected != last_engage["record_id"].encode("ascii"):
        raise KillSwitchError("kill_switch_last_engage_mismatch")


def _stop_path(path):
    return Path(str(path) + ".stop")


def _present(path):
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def read_records(path=None, *, for_engage=False):
    """One gate for the UI, new runs, existing watchers and background writers."""
    path = kill_switch_path() if path is None else Path(path)
    if path.absolute() in _LOCAL_STOPS:
        raise KillSwitchError("kill_switch_stop_not_persisted")
    try:
        if _present(_stop_path(path)):
            raise KillSwitchError("kill_switch_write_failed")
        if lock_path(path).is_symlink():
            raise KillSwitchError("kill_switch_anchor_invalid")
        return _read_log(path, for_engage)
    except (OSError, RecursionError, UnicodeError, ValueError):
        raise KillSwitchError("kill_switch_file_unavailable") from None


def _read_log(path, for_engage):
    if path.is_symlink():
        raise KillSwitchError("kill_switch_file_symlink_rejected")
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_FILE_BYTES + 1)
    except FileNotFoundError:
        if for_engage and lock_path(path).stat().st_size == 1:
            return []  # initial write, under the writer lock
        if _present(lock_path(path)):
            raise KillSwitchError("kill_switch_file_missing") from None
        return []
    if len(raw) > MAX_FILE_BYTES:
        raise KillSwitchError("kill_switch_file_too_large")
    if not raw:
        raise KillSwitchError("kill_switch_file_empty")
    if not raw.endswith(b"\n"):
        raise KillSwitchError("kill_switch_file_truncated")
    records, prev, engaged = [], GENESIS, False
    for line in raw.split(b"\n")[:-1]:
        record = _strict_json(line)
        _check(record, prev, engaged)
        if canonical(record).encode("utf-8") != line:
            raise KillSwitchError("kill_switch_line_not_canonical")
        records.append(record)
        if len(records) > MAX_RECORDS:
            raise KillSwitchError("kill_switch_record_limit")
        engaged = record["action"] == "engage"
        prev = _sha256(line + b"\n")
    _check_last_engage(path, records)
    return records


def status(path=None):
    """JSON-ready state for the UI/API. An unreadable file reports engaged with the error."""
    path = kill_switch_path() if path is None else Path(path)
    try:
        records = read_records(path)
    except KillSwitchError as error:
        return {"engaged": True, "error": str(error), "engaged_record": None, "count": None,
                "recent": [], "path": str(path)}
    last = records[-1] if records else None
    engaged = last is not None and last["action"] == "engage"
    return {"engaged": engaged, "error": None, "engaged_record": last if engaged else None,
            "count": len(records), "recent": [public(r) for r in records[-RECENT:]][::-1], "path": str(path)}


def public(record):
    return {name: record[name] for name in ("record_id", "action", "actor", "reason", "created_at")}


class _FileLock:
    """Exclusive sidecar lock so the 8770 app and a CLI never append at once."""

    def __init__(self, path):
        self.log = path
        self.path = lock_path(path)
        self.stream = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.is_symlink():
            raise KillSwitchError("kill_switch_anchor_invalid")
        stream = self.path.open("a+b")
        deadline = time.monotonic() + 5
        while True:
            try:
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    stream.close()
                    raise KillSwitchError("kill_switch_file_busy") from None
                time.sleep(0.05)
        try:
            # Never turn a missing anchor beside an existing log into a valid legacy lock.
            if stream.seek(0, os.SEEK_END) == 0 and not _present(self.log):
                stream.write(b"0")
                stream.flush()
        except OSError:
            stream.close()
            raise
        self.stream = stream
        return self

    def __exit__(self, *exc):
        try:
            if os.name == "nt":
                import msvcrt
                self.stream.seek(0)
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        finally:
            self.stream.close()


def _append(path, action, actor, reason, request_id, records, lock):
    prev = _sha256(path.read_bytes().split(b"\n")[-2] + b"\n") if records else GENESIS
    record = {"schema": SCHEMA, "schema_version": SCHEMA_VERSION, "prev_sha256": prev, "action": action,
              "actor": actor, "reason": reason, "request_id": request_id,
              "created_at": datetime.now(UTC).isoformat()}
    record["record_id"] = _record_id(record)
    _check(record, prev, bool(records) and records[-1]["action"] == "engage")
    if action == "engage":
        # Fail closed even if the process stops between these two writes.
        lock.stream.write(record["record_id"].encode("ascii"))
        lock.stream.flush()
        os.fsync(lock.stream.fileno())
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as stream:
        stream.write(canonical(record).encode("utf-8") + b"\n")
        stream.flush()
        os.fsync(stream.fileno())
    if read_records(path)[-1] != record:
        raise KillSwitchError("kill_switch_append_unverified")
    return record


def _validate_command(actor, reason, request_id):
    if actor not in ACTORS:
        raise KillSwitchError("kill_switch_actor_invalid")
    if not valid_reason(reason):
        raise KillSwitchError("kill_switch_reason_invalid")
    if request_id is not None and (type(request_id) is not str or _REQUEST_ID.fullmatch(request_id) is None):
        raise KillSwitchError("kill_switch_request_id_invalid")


def _replayed(records, request_id, action):
    if request_id is None:
        return None
    for record in records:
        if record["request_id"] == request_id:
            if record["action"] != action:
                raise KillSwitchError("request_id_conflict")
            return record
    return None


def _archive(path, lock):
    """Under the writer lock. Never expose the old clear while resetting the anchor."""
    if path.is_symlink():
        raise KillSwitchError("kill_switch_file_symlink_rejected")
    saved = Path(tempfile.mkdtemp(dir=path.parent, prefix=path.name + ".recovery-"))
    lock.stream.seek(0)
    with (saved / lock.path.name).open("xb") as backup:
        backup.write(lock.stream.read())
        backup.flush()
        os.fsync(backup.fileno())
    # From here until the new engage, the missing log + existing lock mean stop.
    for original in (path, _stop_path(path)):
        if _present(original):
            original.rename(saved / original.name)
    lock.stream.truncate(1)
    _LOCAL_STOPS.discard(path.absolute())


def _stop_after_failure(path):
    # No space for another record, or the lock is held. This marker needs no
    # payload, no writer lock, and remains until an explicit recovery.
    try:
        with _stop_path(path).open("xb"):
            pass
    except FileExistsError:
        pass
    except OSError:
        _LOCAL_STOPS.add(path.absolute())
        raise KillSwitchError("kill_switch_stop_not_persisted") from None
    raise KillSwitchError("kill_switch_write_failed") from None


def engage(*, reason, actor, request_id=None, path=None):
    """Returns (record, appended). A retry never clears a damaged switch."""
    _validate_command(actor, reason, request_id)
    path = kill_switch_path() if path is None else Path(path)
    try:
        with _FileLock(path) as lock:
            try:
                records = read_records(path, for_engage=True)
            except KillSwitchError:
                _archive(path, lock)
                records = []
            replay = _replayed(records, request_id, "engage")
            if replay is not None:
                return replay, False
            if records and records[-1]["action"] == "engage":
                return records[-1], False
            return _append(path, "engage", actor, reason, request_id, records, lock), True
    except (KillSwitchError, OSError) as error:
        if str(error) == "request_id_conflict":
            raise
        _stop_after_failure(path)


def clear(*, reason, actor, confirm, request_id=None, path=None, runs_active=lambda: False):
    """An ordinary clear can never implicitly authorize an archive or repair."""
    _validate_command(actor, reason, request_id)
    if actor not in CLEAR_ACTORS:
        raise KillSwitchError("kill_switch_actor_invalid")
    if confirm not in (CONFIRM_WORD, RECOVERY_WORD):
        raise KillSwitchError("kill_switch_confirmation_required")
    path = kill_switch_path() if path is None else Path(path)
    if path.absolute() not in _LOCAL_STOPS and not any(map(_present, (path, lock_path(path), _stop_path(path)))):
        raise KillSwitchError("kill_switch_not_engaged")
    with _FileLock(path) as lock:
        try:
            records = read_records(path)
        except KillSwitchError:
            if confirm != RECOVERY_WORD:
                raise
            if runs_active():
                raise KillSwitchError("simulation_run_active") from None
            _archive(path, lock)
            records = [_append(path, "engage", actor, "異常紀錄已備份，復原前維持停止", None, [], lock)]
        else:
            replay = _replayed(records, request_id, "clear")
            if replay is not None:
                return replay
            if confirm != CONFIRM_WORD:
                raise KillSwitchError("kill_switch_confirmation_required")
        if not records or records[-1]["action"] != "engage":
            raise KillSwitchError("kill_switch_not_engaged")
        if runs_active():
            raise KillSwitchError("simulation_run_active")
        return _append(path, "clear", actor, reason, request_id, records, lock)


def require_clear(path=None):
    """Called before a run starts; engaged or unreadable raises (fail closed)."""
    path = kill_switch_path() if path is None else Path(path)
    records = read_records(path)
    if records and records[-1]["action"] == "engage":
        raise KillSwitchError("kill_switch_engaged")
    return len(records)


class Watch:
    """Per-run check before every bar.

    Fires on the engaged state, on any engage written after the run started
    (even if it was cleared since), on any drop below the highest record count
    observed during the Watch's lifetime, on any rewrite of the previously seen
    record prefix / chain-head hash, and on any doubt about the file. Once
    fired, the Watch latches and never self-recovers on later ``check()`` calls.

    Every ``check()`` re-reads and validates the record file directly without
    relying on filesystem stat caching (an in-place overwrite with identical
    size and preserved timestamps on Windows cannot bypass prefix or engage
    detection; a run started on a fresh install still sees an
    engaged-then-deleted file because the ``.lock`` sidecar stays).

    A paired rollback of both files before any Watch observes the newer
    chain is indistinguishable from an unchanged switch.
    """

    def __init__(self, path=None):
        self.path = kill_switch_path() if path is None else Path(path)
        records = read_records(self.path)  # one read: engaged or unreadable raises (fail closed)
        if records and records[-1]["action"] == "engage":
            raise KillSwitchError("kill_switch_engaged")
        self.start_count = len(records)
        self.max_count = len(records)
        self.seen_prefix = tuple(_line_sha256(r) for r in records)
        self.chain_head = self.seen_prefix[-1] if self.seen_prefix else GENESIS
        # Compatibility attribute for the chain tip record_id at startup.
        self.anchor = records[-1]["record_id"] if records else None
        self.fired = None
        self.error = None
        self.actor = "kill-switch"  # ledger audit actor; "kill-switch-http"/"-cli" once fired

    def _stat(self):
        try:
            info = self.path.stat()
            record = (info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        except FileNotFoundError:
            record = None
        return (record, lock_path(self.path).exists())

    def check(self):
        """None while clear; else the latched evidence ("kill-switch-<record_id>" or "kill-switch-unreadable")."""
        if self.fired is not None:
            return self.fired
        try:
            records = read_records(self.path)
        except (OSError, KillSwitchError) as error:
            self.fired = "kill-switch-unreadable"
            self.error = str(error)
            return self.fired
        hashes = tuple(_line_sha256(r) for r in records)
        common = min(len(hashes), len(self.seen_prefix))
        if hashes[:common] != self.seen_prefix[:common]:
            self.fired = "kill-switch-unreadable"
            self.error = "kill_switch_prefix_rewritten"
            return self.fired
        if len(records) < self.max_count:
            self.fired = "kill-switch-unreadable"
            self.error = "kill_switch_records_truncated"
            return self.fired
        self.max_count = len(records)
        self.seen_prefix = hashes
        self.chain_head = hashes[-1] if hashes else GENESIS
        engaged = [r for r in records[self.start_count:] if r["action"] == "engage"]
        if engaged:
            self.fired = "kill-switch-" + engaged[0]["record_id"]
            self.actor = "kill-switch-" + engaged[0]["actor"]
            return self.fired
        return None


def terminal_confirm(text, word):
    """Interactive confirmation only: a script or agent pipe cannot answer it."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise KillSwitchError("interactive_terminal_required")
    print(text, flush=True)
    return input(f"確認請輸入 {word}：").strip()


def cli_main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m catos.cli kill",
                                     description="Kill-Switch 總開關（使用者可在風控中心或互動式終端機解除）")
    commands = parser.add_subparsers(dest="command", required=True)
    engage_cmd = commands.add_parser("engage", help="觸發：停止所有 local-sim run，禁止啟動新 run")
    engage_cmd.add_argument("--reason", required=True)
    clear_cmd = commands.add_parser("clear", help="解除（只限使用者；代理不得執行）")
    clear_cmd.add_argument("--reason", required=True)
    commands.add_parser("status", help="顯示狀態與最近紀錄（唯讀）")
    args = parser.parse_args(argv)
    try:
        if args.command == "engage":
            record, appended = engage(reason=args.reason, actor="cli")
            print(("已觸發" if appended else "原本就在觸發中") + f"：{record['record_id']}（{kill_switch_path()}）")
        elif args.command == "clear":
            expected = RECOVERY_WORD if status()["error"] else CONFIRM_WORD
            word = terminal_confirm(
                "異常時先備份舊紀錄。解除後可以再啟動新的 local-sim run；已被 Kill 停下的 run 不會恢復，帳本仍鎖存。", expected)
            record = clear(reason=args.reason, actor="cli", confirm=word)
            print(f"已解除：{record['record_id']}")
        else:
            value = status()
            if value["error"]:
                print(f"紀錄檔有問題，視同已觸發：{value['error']}（{value['path']}）")
            else:
                print(f"{'已觸發' if value['engaged'] else '未觸發'}（{value['count']} 筆紀錄，雜湊鏈完整；{value['path']}）")
            for record in value["recent"]:
                print(f"  {record['created_at']}  {record['action']}  {record['actor']}  {record['record_id']}  {record['reason']}")
        return 0
    except (KillSwitchError, OSError) as error:
        print(f"錯誤：{error}", file=sys.stderr)
        return 1
