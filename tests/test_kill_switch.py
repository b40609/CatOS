"""Work package B: Kill-Switch record file, its checks in every run, the HTTP routes, and the new defaults.

Every test points CATOS_KILL_SWITCH (and CATOS_STRATEGY_APPROVALS where needed) at an
isolated temporary file; nothing touches outputs/ or a network.
"""
import asyncio
import contextlib
import errno
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from test_ipc import config
from test_journal import proof
from test_risk import snapshot
from test_step2_deployment import CONTRACT, bars, profile, yes

from catos import account_lock, cli, ipc, local_sim_replay, risk
from catos import kill_switch as ks
from catos import local_sim_control as control
from catos import simulation_catalog as catalog
from catos import strategy_approvals as approvals
from catos.local_sim_control_api import PREFIX
from catos.supervisor import LocalSupervisor
from catos.workspace_api import create_app

D = Decimal
REQ_A, REQ_B, REQ_C = "a" * 32, "b" * 32, "c" * 32


class IsolatedSwitch(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.temp / "controls" / "kill-switch.jsonl"
        self.enterContext(patch.dict(os.environ, {ks.ENV_PATH: str(self.path)}))


class RecordFileTests(IsolatedSwitch):
    def test_missing_file_is_clear(self):
        value = ks.status()
        self.assertEqual((value["engaged"], value["error"], value["count"]), (False, None, 0))
        self.assertEqual(ks.require_clear(), 0)

    def test_engage_is_idempotent_and_clear_needs_the_typed_word(self):
        first, appended = ks.engage(reason="手動測試", actor="http", request_id=REQ_A)
        self.assertTrue(appended)
        self.assertEqual(first["prev_sha256"], ks.GENESIS)
        again, appended = ks.engage(reason="再按一次", actor="cli")
        self.assertEqual((again, appended), (first, False))
        replay, appended = ks.engage(reason="同一個 request", actor="http", request_id=REQ_A)
        self.assertEqual((replay, appended), (first, False))
        self.assertTrue(ks.status()["engaged"])
        with self.assertRaisesRegex(ks.KillSwitchError, "kill_switch_engaged"):
            ks.require_clear()
        for word in ("", "解除 ", "clear", None):
            with self.subTest(word=word), self.assertRaisesRegex(ks.KillSwitchError, "confirmation_required"):
                ks.clear(reason="r", actor="http", confirm=word)
        with self.assertRaisesRegex(ks.KillSwitchError, "simulation_run_active"):
            ks.clear(reason="r", actor="http", confirm="解除", runs_active=lambda: True)
        with self.assertRaisesRegex(ks.KillSwitchError, "request_id_conflict"):
            ks.clear(reason="r", actor="http", confirm="解除", request_id=REQ_A)
        cleared = ks.clear(reason="查完了", actor="http", confirm="解除", request_id=REQ_B)
        self.assertEqual(ks.clear(reason="x", actor="http", confirm="解除", request_id=REQ_B), cleared)
        with self.assertRaisesRegex(ks.KillSwitchError, "kill_switch_not_engaged"):
            ks.clear(reason="r", actor="http", confirm="解除")
        lines = self.path.read_bytes().split(b"\n")
        self.assertEqual(cleared["prev_sha256"], ks._sha256(lines[0] + b"\n"))
        self.assertEqual([r["action"] for r in ks.read_records()], ["engage", "clear"])
        self.assertEqual(ks.require_clear(), 2)

    def test_reason_and_actor_are_validated(self):
        for reason in ("", " x", "x" * 201, "a\nb", 3):
            with self.subTest(reason=reason), self.assertRaisesRegex(ks.KillSwitchError, "reason_invalid"):
                ks.engage(reason=reason, actor="http")
        with self.assertRaisesRegex(ks.KillSwitchError, "actor_invalid"):
            ks.engage(reason="r", actor="agent")
        with self.assertRaisesRegex(ks.KillSwitchError, "request_id_invalid"):
            ks.engage(reason="r", actor="http", request_id="A" * 32)
        self.assertFalse(self.path.exists())

    def test_any_doubt_about_the_file_reads_as_engaged(self):
        ks.engage(reason="r", actor="cli")
        ks.clear(reason="r", actor="cli", confirm="解除")
        good = self.path.read_bytes()
        broken = {
            "edited": good.replace(b"\"r\"", b"\"x\"", 1),
            "truncated": good[:-1],
            "reordered": b"\n".join(reversed(good.split(b"\n")[:-1])) + b"\n",
            "removed_first": good.split(b"\n", 1)[1],
            "not_json": good + b"{\n",
        }
        for name, raw in broken.items():
            with self.subTest(name=name):
                self.path.write_bytes(raw)
                value = ks.status()
                self.assertTrue(value["engaged"])
                self.assertIsNotNone(value["error"])
                with self.assertRaises(ks.KillSwitchError):
                    ks.require_clear()
                with self.assertRaises(ks.KillSwitchError):
                    ks.Watch()

    def test_deleted_or_emptied_file_after_first_use_reads_as_engaged(self):
        # Acceptance D1 (2026-11-14): only "neither file nor .lock sidecar" is a fresh install.
        ks.engage(reason="r", actor="cli")
        ks.clear(reason="r", actor="cli", confirm="解除")
        self.assertTrue(ks.lock_path(self.path).exists())
        self.path.unlink()
        value = ks.status()
        self.assertEqual((value["engaged"], value["error"]), (True, "kill_switch_file_missing"))
        for call in (ks.require_clear, ks.Watch,
                     lambda: ks.clear(reason="r", actor="cli", confirm="解除")):
            with self.assertRaisesRegex(ks.KillSwitchError, "kill_switch_file_missing"):
                call()
        # Engaging stays possible (re-verification R1): it starts a new chain, still engaged.
        record, appended = ks.engage(reason="重新觸發", actor="http")
        self.assertTrue(appended)
        self.assertEqual(record["prev_sha256"], ks.GENESIS)
        self.assertEqual((ks.status()["engaged"], ks.status()["error"]), (True, None))
        self.path.write_bytes(b"")
        value = ks.status()
        self.assertEqual((value["engaged"], value["error"]), (True, "kill_switch_file_empty"))
        with self.assertRaisesRegex(ks.KillSwitchError, "kill_switch_file_empty"):
            ks.require_clear()
        record, appended = ks.engage(reason="再觸發", actor="cli")
        self.assertTrue(appended)
        self.assertEqual([r["action"] for r in ks.read_records()], ["engage"])
        # Resetting means deleting both files on purpose.
        self.path.unlink()
        ks.lock_path(self.path).unlink()
        self.assertFalse(ks.status()["engaged"])
        self.assertEqual(ks.require_clear(), 0)

    def test_clear_on_a_fresh_install_leaves_no_sidecar_and_engage_still_works(self):
        # Re-verification R1: a clear before any engage must not create the .lock sidecar.
        with self.assertRaisesRegex(ks.KillSwitchError, "kill_switch_not_engaged"):
            ks.clear(reason="r", actor="http", confirm="解除")
        self.assertFalse(ks.lock_path(self.path).exists())
        self.assertFalse(ks.status()["engaged"])
        watch = ks.Watch()
        record, appended = ks.engage(reason="r", actor="http")
        self.assertTrue(appended)
        self.assertEqual(watch.check(), "kill-switch-" + record["record_id"])

    def test_a_sidecar_without_records_still_lets_engage_through_and_stops_runs(self):
        # A first engage that died after creating the sidecar: reads as engaged, engage recovers.
        watch = ks.Watch()
        ks.lock_path(self.path).parent.mkdir(parents=True, exist_ok=True)
        ks.lock_path(self.path).write_bytes(b"0")
        self.assertEqual(ks.status()["error"], "kill_switch_file_missing")
        self.assertEqual(watch.check(), "kill-switch-unreadable")
        record, appended = ks.engage(reason="r", actor="cli")
        self.assertTrue(appended)
        self.assertEqual(ks.status()["engaged_record"]["record_id"], record["record_id"])

    def test_run_started_fresh_stops_when_an_engaged_file_is_deleted_before_its_check(self):
        # Re-verification N2: the sidecar stays, so the watch notices the vanished file.
        watch = ks.Watch()
        ks.engage(reason="r", actor="cli")
        self.path.unlink()
        self.assertEqual(watch.check(), "kill-switch-unreadable")

    def test_a_new_chain_of_the_same_length_still_stops_a_running_run(self):
        # Re-verification M1: delete, engage, clear inside one check interval.
        for name, wipe in (("deleted", self.path.unlink), ("emptied", lambda: self.path.write_bytes(b""))):
            with self.subTest(name):
                # A fresh history of two records and a new watch for each case.
                for leftover in (self.path, ks.lock_path(self.path)):
                    leftover.unlink(missing_ok=True)
                ks.engage(reason="r", actor="cli")
                ks.clear(reason="r", actor="cli", confirm="解除")
                watch = ks.Watch()
                self.assertEqual(watch.start_count, 2)
                self.assertIsNone(watch.check())
                wipe()
                ks.engage(reason="新鏈", actor="http")
                ks.clear(reason="新鏈", actor="cli", confirm="解除")
                self.assertEqual(len(ks.read_records()), 2)
                self.assertEqual(watch.check(), "kill-switch-unreadable")

    def test_concurrent_engages_append_exactly_one_record(self):
        ids = [f"{i:032x}" for i in range(12)]
        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(lambda rid: ks.engage(reason="並行", actor="http", request_id=rid), ids))
        self.assertEqual(sum(appended for _, appended in results), 1)
        self.assertEqual(len(ks.read_records()), 1)
        self.assertEqual(ks.lock_path(self.path).stat().st_size, 33)

    def test_legacy_lock_upgrades_on_engage_and_restart_detects_lost_tail(self):
        ks.engage(reason="old", actor="cli")
        ks.clear(reason="old clear", actor="cli", confirm="解除")
        sidecar = ks.lock_path(self.path)
        sidecar.write_bytes(b"0")
        self.assertEqual(ks.require_clear(), 2)
        before = self.path.read_bytes()
        watch = ks.Watch()
        ks.engage(reason="new", actor="demo-bot")
        self.path.write_bytes(before)
        self.assertEqual(watch.check(), "kill-switch-unreadable")
        child = subprocess.run(
            [sys.executable, "-B", "-c",
             "from catos import kill_switch as ks; print(ks.status()['engaged'], ks.status()['error'])"],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=30, check=True,
        )
        self.assertEqual(child.stdout.strip(), "True kill_switch_last_engage_mismatch")

    def test_interrupted_write_after_anchor_and_damaged_sidecar_block_start(self):
        ks.engage(reason="first", actor="cli")
        ks.clear(reason="old clear", actor="cli", confirm="解除")
        before = self.path.read_bytes()
        with patch.object(ks.os, "fsync", side_effect=OSError("disk error")), \
                self.assertRaisesRegex(ks.KillSwitchError, "kill_switch_write_failed"):
            ks.engage(reason="second", actor="http")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(ks.status()["error"], "kill_switch_write_failed")
        # Even without the additional stop marker, the damaged pair must block.
        ks._stop_path(self.path).rename(self.temp / "saved-marker")
        self.assertEqual(ks.status()["error"], "kill_switch_last_engage_mismatch")
        sidecar = ks.lock_path(self.path)
        sidecar.write_bytes(sidecar.read_bytes()[:-1])
        with self.assertRaisesRegex(ks.KillSwitchError, "kill_switch_anchor_invalid"):
            ks.require_clear()
        sidecar.unlink()
        with self.assertRaisesRegex(ks.KillSwitchError, "kill_switch_anchor_unavailable"):
            ks.Watch()


class RecoveryTests(IsolatedSwitch):
    def setUp(self):
        super().setUp()
        ks.engage(actor="cli", reason="old")
        ks.clear(actor="cli", reason="checked", confirm="解除")
        self.lock = ks.lock_path(self.path)
        self.watch = ks.Watch()

    def blocked(self):
        self.assertTrue(self.watch.check())
        result = subprocess.run(
            [sys.executable, "-B", "-c",
             "from catos import kill_switch as k; print(k.status()['engaged'])"],
            capture_output=True, text=True, check=True, timeout=30)
        self.assertEqual(result.stdout.strip(), "True")

    def recover(self):
        with self.assertRaises(ks.KillSwitchError):
            ks.clear(actor="http", reason="stale", confirm="解除")
        with self.assertRaisesRegex(ks.KillSwitchError, "simulation_run_active"):
            ks.clear(actor="http", reason="busy", confirm="復原並解除", runs_active=lambda: True)
        ks.clear(actor="http", reason="checked", confirm="復原並解除")
        self.assertFalse(ks.status()["engaged"])
        self.assertTrue(self.watch.check())

    def test_process_killed_after_anchor_sync(self):
        signal = self.temp / "synced"
        code = """
import os, sys, time
from pathlib import Path
from catos import kill_switch as ks
sync = os.fsync
def pause(fd):
    sync(fd)
    Path(sys.argv[1]).touch()
    time.sleep(60)
os.fsync = pause
ks.engage(actor='http', reason='interrupt')
"""
        before = self.path.read_bytes()
        with subprocess.Popen([sys._base_executable, "-B", "-c", code, str(signal)],
                              env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}) as child:
            try:
                deadline = time.monotonic() + 20
                while not signal.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(signal.exists())
            finally:
                child.kill()
                child.wait(timeout=10)
        self.assertEqual(self.path.read_bytes(), before)
        anchor = self.lock.read_bytes()
        self.blocked()
        self.recover()
        saved, = self.path.parent.glob("*.recovery-*")
        self.assertEqual((saved / self.path.name).read_bytes(), before)
        self.assertEqual((saved / self.lock.name).read_bytes(), anchor)

    @unittest.skipUnless(os.name == "nt", "Windows byte-range locks")
    def test_windows_denies_next_anchor_write(self):
        import msvcrt
        with self.lock.open("r+b", buffering=0) as stream:
            stream.seek(0, os.SEEK_END)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 32)
            with contextlib.suppress(OSError, ks.KillSwitchError):
                ks.engage(actor="http", reason="locked")
        self.blocked()
        self.recover()

    def test_disk_full_before_anchor_write(self):
        original = Path.open

        def limited(path, *args, **kwargs):
            stream = original(path, *args, **kwargs)
            if path == self.lock and stream.writable():
                stream.write = unittest.mock.Mock(side_effect=OSError(errno.ENOSPC, "full"))
            return stream

        with patch.object(Path, "open", limited), contextlib.suppress(OSError, ks.KillSwitchError):
            ks.engage(actor="cli", reason="full")
        self.blocked()
        self.recover()

    def test_retry_after_missing_lock_or_partial_write_restores_tail_check(self):
        self.lock.rename(self.temp / "lost-lock")
        ks.engage(actor="cli", reason="retry")
        ks.clear(actor="cli", reason="checked", confirm="解除")
        clear = self.path.read_bytes()
        ks.engage(actor="cli", reason="stop")
        self.path.write_bytes(clear)
        self.assertEqual(ks.status()["error"], "kill_switch_last_engage_mismatch")
        self.path.rename(self.temp / "missing-log")
        self.lock.write_bytes(b"0short")
        ks.engage(actor="cli", reason="retry")
        self.assertTrue(ks.status()["engaged"])
        self.assertIsNone(ks.status()["error"])

    def test_no_writable_storage_reports_local_only_and_stops_current_watch(self):
        with patch.object(Path, "open", side_effect=PermissionError), \
                self.assertRaisesRegex(ks.KillSwitchError, "kill_switch_stop_not_persisted"):
            ks.engage(actor="http", reason="read only")
        self.assertEqual(ks.status()["error"], "kill_switch_stop_not_persisted")
        self.assertTrue(self.watch.check())
        self.recover()

    def test_legacy_writer_between_upgrades(self):
        # Old writers append valid records but leave the last known anchor unchanged.
        ks.engage(actor="http", reason="new")
        anchor = self.lock.read_bytes()
        self.lock.write_bytes(b"0")
        ks.clear(actor="cli", reason="old", confirm="解除")
        ks.engage(actor="cli", reason="old")
        ks.clear(actor="cli", reason="old", confirm="解除")
        self.lock.write_bytes(anchor)
        self.blocked()
        self.recover()

    def test_cli_never_drops_missing_log_path(self):
        from catos_lite import cli as lite
        from catos_lite.strategies import TargetAllocation

        self.path.unlink()
        market = {"latest_prices": {"BTC-USDT-SWAP": D(60000)}, "as_of_utc": "2026-12-26"}
        target = TargetAllocation("BTC-USDT-SWAP", D(600), "TAKER", "test")
        self.enterContext(patch("catos_lite.runner.load_local_market_snapshot", return_value=market))
        self.enterContext(patch("catos_lite.runner.build_directional_targets", return_value=([target], [])))
        for cmd, args in (("plan", []), ("paper-run", ["--kill-switch", str(self.path)])):
            with self.subTest(cmd=cmd), contextlib.redirect_stdout(io.StringIO()) as output:
                lite.main([cmd, "--sleeve", "directional", "--work-dir", str(self.temp / cmd), *args])
                self.assertIn("Kill=True", output.getvalue())
                self.assertIn("計畫委託：0 筆 | 實際送單：0", output.getvalue())


class WatchTests(IsolatedSwitch):
    def test_fires_on_engage_even_if_cleared_before_the_next_check(self):
        watch = ks.Watch()
        self.assertIsNone(watch.check())
        record, _ = ks.engage(reason="r", actor="http")
        ks.clear(reason="r", actor="http", confirm="解除")
        self.assertEqual(watch.check(), "kill-switch-" + record["record_id"])
        self.assertEqual(watch.check(), "kill-switch-" + record["record_id"])  # stays fired

    def test_earlier_history_does_not_fire_and_a_vanished_file_does(self):
        ks.engage(reason="r", actor="cli")
        ks.clear(reason="r", actor="cli", confirm="解除")
        watch = ks.Watch()
        self.assertEqual(watch.start_count, 2)
        self.assertIsNone(watch.check())
        self.path.unlink()
        self.assertEqual(watch.check(), "kill-switch-unreadable")

    def test_watch_reports_who_engaged(self):
        watch = ks.Watch()
        self.assertEqual(watch.actor, "kill-switch")
        ks.engage(reason="r", actor="http")
        watch.check()
        self.assertEqual(watch.actor, "kill-switch-http")

    def test_engaged_switch_refuses_a_new_watch(self):
        ks.engage(reason="r", actor="cli")
        with self.assertRaisesRegex(ks.KillSwitchError, "kill_switch_engaged"):
            ks.Watch()

    def test_watch_latches_when_trailing_whole_lines_are_dropped_or_prefix_is_rewritten(self):
        # CatOS-C2 (b): dropping whole trailing lines below Watch.max_count latches halted permanently.
        for index in range(2):
            ks.engage(reason=f"e{index}", actor="cli")
            ks.clear(reason=f"c{index}", actor="cli", confirm="解除")
            if index == 0:
                first_lock = ks.lock_path(self.path).read_bytes()
        snapshot_four = self.path.read_bytes()
        watch = ks.Watch()
        self.assertEqual(watch.max_count, 4)
        self.assertIsNone(watch.check())
        ks.engage(reason="e2", actor="http")
        lines = self.path.read_bytes().split(b"\n")[:-1]
        # First drop records alone, then roll the sidecar back too to isolate Watch memory.
        self.path.write_bytes(b"\n".join(lines[:2]) + b"\n")
        self.assertEqual(ks.status()["error"], "kill_switch_last_engage_mismatch")
        ks.lock_path(self.path).write_bytes(first_lock)
        self.assertFalse(ks.status()["engaged"])
        self.assertEqual(watch.check(), "kill-switch-unreadable")
        self.assertEqual(watch.error, "kill_switch_records_truncated")
        # Restoring the 4-record clear file must not self-recover a latched Watch.
        self.path.write_bytes(snapshot_four)
        self.assertEqual(watch.check(), "kill-switch-unreadable")

    def test_watch_catches_in_place_overwrite_with_identical_stat_attributes(self):
        # R1 P1 regression: same-size, preserved-timestamp in-place overwrite (shutil.copy2)
        # must never be skipped by stat caching on Windows.
        import shutil

        def make_chain(target, reasons):
            for idx, reason in enumerate(reasons):
                if idx % 2:
                    ks.clear(reason=reason, actor="cli", confirm="解除", path=target)
                else:
                    ks.engage(reason=reason, actor="cli", path=target)

        backup_engaged = self.path.parent / "backup_engaged.jsonl"
        backup_clear = self.path.parent / "backup_clear.jsonl"
        sample = self.path.parent / "sample.jsonl"
        make_chain(sample, ("a", "b"))
        make_chain(backup_engaged, ("c", "d", "e"))
        extra = backup_engaged.stat().st_size - sample.stat().st_size
        make_chain(self.path, ("x" * (1 + extra // 2), "y" * (1 + extra - extra // 2)))
        make_chain(backup_clear, ("p" * (1 + extra // 2), "q" * (1 + extra - extra // 2)))
        st = self.path.stat()
        self.assertEqual(st.st_size, backup_engaged.stat().st_size)
        self.assertEqual(st.st_size, backup_clear.stat().st_size)
        os.utime(backup_engaged, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.utime(backup_clear, ns=(st.st_atime_ns, st.st_mtime_ns))

        # Case 1: overwritten with valid 3-record engaged chain of identical size & timestamps.
        watch_engaged = ks.Watch(self.path)
        before = watch_engaged._stat()
        shutil.copy2(backup_engaged, self.path)
        shutil.copy2(ks.lock_path(backup_engaged), ks.lock_path(self.path))
        self.assertEqual(before, watch_engaged._stat())
        self.assertTrue(ks.status(self.path)["engaged"])
        self.assertEqual((watch_engaged.check(), watch_engaged.check()), ("kill-switch-unreadable",) * 2)
        self.assertEqual(watch_engaged.error, "kill_switch_prefix_rewritten")

        # Case 2: overwritten with valid same-length clear chain of identical size & timestamps.
        shutil.copy2(backup_clear, self.path)
        shutil.copy2(ks.lock_path(backup_clear), ks.lock_path(self.path))
        os.utime(self.path, ns=(st.st_atime_ns, st.st_mtime_ns))
        watch_clear = ks.Watch(self.path)
        before_clear = watch_clear._stat()
        alt_clear = self.path.parent / "alt_clear.jsonl"
        make_chain(alt_clear, ("m" * (1 + extra // 2), "n" * (1 + extra - extra // 2)))
        self.assertEqual(alt_clear.stat().st_size, self.path.stat().st_size)
        os.utime(alt_clear, ns=(st.st_atime_ns, st.st_mtime_ns))
        shutil.copy2(alt_clear, self.path)
        shutil.copy2(ks.lock_path(alt_clear), ks.lock_path(self.path))
        self.assertEqual(before_clear, watch_clear._stat())
        self.assertFalse(ks.status(self.path)["engaged"])
        self.assertEqual((watch_clear.check(), watch_clear.check()), ("kill-switch-unreadable",) * 2)
        self.assertEqual(watch_clear.error, "kill_switch_prefix_rewritten")


class CliTests(IsolatedSwitch):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.stdout", out), patch("sys.stderr", err):
            code = cli.main(["kill", *argv])
        return code, out.getvalue() + err.getvalue()

    def test_engage_status_and_clear_needs_an_interactive_terminal(self):
        code, text = self.run_cli("engage", "--reason", "cli test")
        self.assertEqual(code, 0, text)
        self.assertIn("已觸發", text)
        code, text = self.run_cli("status")
        self.assertIn("已觸發", text)
        code, text = self.run_cli("clear", "--reason", "agent tries")
        self.assertEqual(code, 1)
        self.assertIn("interactive_terminal_required", text)
        self.assertTrue(ks.status()["engaged"])


class NewDefaultTests(unittest.TestCase):
    def verdict(self, s=None, target="2", limits=None, **kwargs):
        limits = risk.Limits() if limits is None else limits
        state = risk.observe(risk.State(), snapshot() if s is None else s, limits)
        return risk.evaluate(state, limits, config().contract, D(target), state.snapshot.position,
                             state.snapshot.time_ms, reconciled=True, **kwargs)

    def test_default_values(self):
        self.assertEqual(risk.Limits().to_wire(),
                         {"leverage": "1.0", "symbol_share": "0.50", "soft_loss": "0.05", "hard_loss": "0.10"})
        self.assertEqual(risk.LEGACY_LIMITS.to_wire(),
                         {"leverage": "3.0", "symbol_share": "0.50", "soft_loss": "0.10", "hard_loss": "0.20"})
        self.assertEqual(local_sim_replay.LIMIT_SETS["current"], risk.Limits())
        self.assertEqual(local_sim_replay.LIMIT_SETS["legacy-v1"], risk.LEGACY_LIMITS)
        self.assertEqual(control.LocalSimControlService(Path(tempfile.gettempdir())).limits, risk.Limits())

    def test_single_coin_is_half_of_equity_and_account_is_one_times(self):
        # equity 1000, mark 100, 0.01 base per contract: 500 contracts = 500 notional = 0.5x.
        self.assertTrue(self.verdict(target="500").accepted)
        self.assertEqual(self.verdict(target="501").reason, "symbol_exposure_limit")
        self.assertTrue(self.verdict(snapshot(other_notional=D("500")), target="500").accepted)
        self.assertEqual(self.verdict(snapshot(other_notional=D("501")), target="500").reason,
                         "account_exposure_limit")
        self.assertTrue(self.verdict(target="1500", limits=risk.LEGACY_LIMITS).accepted)

    def test_soft_five_and_hard_ten_percent_boundaries(self):
        for equity, expected in (("950.0001", "RUN"), ("950", "NO_INCREASE"), ("900.0001", "NO_INCREASE"),
                                 ("900", "FLAT")):
            with self.subTest(equity=equity):
                self.assertEqual(risk.observe(risk.State(), snapshot(equity=D(equity)), risk.Limits()).mode, expected)


class SupervisorKillTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.directory / "state.sqlite3"
        self.enterContext(patch.object(account_lock, "LOCK_DIRECTORY", self.directory / "locks"))
        self.s = self.make()
        await self.s.start()
        await self.s.reconcile(proof(0))
        self.s.observe_risk(snapshot(1, 1))
        await self.s.persist_controls()

    async def asyncTearDown(self):
        await self.s.close()

    def make(self):
        return LocalSupervisor(self.path, account_id="fake-account", bot_id="bot", config=config(),
                               fixture_budget=D(100), risk_limits=risk.Limits())

    async def test_manual_kill_latches_flat_with_an_audit_row_and_survives_restart(self):
        state = await self.s.manual_kill(actor="kill-switch", evidence_id="kill-switch-" + "e" * 32)
        self.assertEqual((state.mode, set(state.reasons)), ("FLAT", {"manual_kill"}))
        audit = await self.s._io(lambda: [tuple(r) for r in self.s._journal.connection.execute(
            "SELECT kind, actor, evidence_id, before_json, after_json FROM risk_actions")])
        self.assertEqual([row[:3] for row in audit], [("manual_kill", "kill-switch", "kill-switch-" + "e" * 32)])
        self.assertEqual(json.loads(audit[0][3])["mode"], "RUN")
        self.assertEqual(json.loads(audit[0][4])["mode"], "FLAT")
        await self.s.close()
        self.s = self.make()
        await self.s.start()
        self.assertIn("manual_kill", self.s.halt_reasons)
        self.assertEqual(self.s.risk_state.mode, "FLAT")

    async def test_invalid_evidence_is_rejected_before_latching(self):
        with self.assertRaises(ipc.ProtocolError):
            await self.s.manual_kill(actor="kill switch", evidence_id="x")
        self.assertEqual(self.s.risk_state.mode, "RUN")


class ControlPlaneKillTests(unittest.IsolatedAsyncioTestCase):
    """The real runner (Supervisor, Worker, FakeExchange) in an isolated data root."""

    async def asyncSetUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {ks.ENV_PATH: str(self.temp / "kill.jsonl")}))
        self.enterContext(patch.object(account_lock, "LOCK_DIRECTORY", self.temp / "locks"))  # not ~/.catos
        self.service = control.LocalSimControlService(self.temp / "simulation")
        self.service.open()

    async def asyncTearDown(self):
        await self.service.close()

    async def test_poll_reports_anchor_change_even_when_log_is_unchanged(self):
        await self.service.engage_kill(REQ_A, "first")
        await self.service.clear_kill(REQ_B, "checked", "解除")
        before = self.service.state()
        sidecar = ks.lock_path(ks.kill_switch_path())
        sidecar.write_bytes(sidecar.read_bytes() + b"f" * 32)
        after = self.service.state(since_version=before["version"])
        self.assertFalse(after["unchanged"])
        self.assertTrue(after["kill_switch"]["engaged"])
        self.assertEqual(after["kill_switch"]["error"], "kill_switch_last_engage_mismatch")
        self.assertFalse(after["service"]["capabilities"]["start"])
        self.assertEqual(after["kill_switch"]["confirm_word"], "復原並解除")

    async def test_failed_engage_stops_running_worker_and_blocks_restart(self):
        await self.service.engage_kill(REQ_A, "first")
        await self.service.clear_kill(REQ_B, "checked", "解除")
        run = await self.service.start(REQ_C, control.TEMPLATE)
        run_id = run["run_id"]
        async with asyncio.timeout(60):
            while not self.service.runs[run_id]["warmup_bars"]:
                self.assertIsNotNone(self.service.active)
                await asyncio.sleep(0.05)
        with patch.object(ks, "_append", side_effect=OSError(errno.ENOSPC, "full")), \
                self.assertRaisesRegex(control.ControlError, "kill_switch_write_failed"):
            await self.service.engage_kill("d" * 32, "disk full")
        await asyncio.wait_for(asyncio.shield(self.service.task), 60)
        record = self.service.runs[run_id]
        self.assertEqual((record["control_state"], record["error"]), ("stopped", "manual_kill"))
        self.assertLess(record["bars"], 8)
        self.assertFalse(self.service.version()["capabilities"]["start"])
        with self.assertRaisesRegex(control.ControlError, "kill_switch_unreadable"):
            await self.service.start("e" * 32, control.TEMPLATE)
        await self.service.clear_kill("f" * 32, "checked", "復原並解除")
        self.assertTrue(self.service.version()["capabilities"]["start"])

    async def test_engage_refuses_new_runs_and_stops_a_running_one_before_its_next_bar(self):
        run = await self.service.start(REQ_A, control.TEMPLATE)
        run_id = run["run_id"]
        for _ in range(200):
            if self.service.runs[run_id]["warmup_bars"] >= 1:
                break
            await asyncio.sleep(0.05)
        reply = await self.service.engage_kill(REQ_B, "測試中途停止")
        self.assertTrue(reply["appended"])
        with self.assertRaisesRegex(control.ControlError, "simulation_run_active"):
            await self.service.clear_kill(REQ_C, "太早", "解除")
        await asyncio.wait_for(asyncio.shield(self.service.task), 60)
        record = self.service.runs[run_id]
        self.assertEqual((record["control_state"], record["error"], record["cleanup_confirmed"]),
                         ("stopped", "manual_kill", True))
        self.assertLess(record["bars"], 8)
        kinds = [event["kind"] for event in record["events"]]
        self.assertIn("kill_switch", kinds)
        connection = sqlite3.connect(self.temp / "simulation" / run_id / "state.sqlite3")
        try:
            rows = connection.execute("SELECT kind, evidence_id FROM risk_actions").fetchall()
            reasons = json.loads(connection.execute("SELECT halt_reasons FROM control").fetchone()[0])
        finally:
            connection.close()
        self.assertEqual(rows, [("manual_kill", "kill-switch-" + reply["record"]["record_id"])])
        actors = sqlite3.connect(self.temp / "simulation" / run_id / "state.sqlite3")
        try:
            self.assertEqual(actors.execute("SELECT actor FROM risk_actions").fetchall(), [("kill-switch-http",)])
        finally:
            actors.close()
        self.assertIn("manual_kill", reasons)
        with self.assertRaises(control.ControlError) as caught:
            await self.service.start("d" * 32, control.TEMPLATE)
        self.assertEqual((str(caught.exception), caught.exception.status), ("kill_switch_engaged", 409))
        self.assertTrue(self.service.state()["kill_switch"]["engaged"])
        await self.service.clear_kill(REQ_C, "確認過了", "解除")
        self.assertFalse(self.service.kill_switch()["engaged"])
        self.assertEqual(record["control_state"], "stopped")  # a killed run stays terminal


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {ks.ENV_PATH: str(self.temp / "kill.jsonl")}))

    def client(self):
        app = create_app(output_dir=self.temp / "research", evidence_root=self.temp / "r4",
                         simulation_root=self.temp / "simulation", replay_root=self.temp / "replay")
        return TestClient(app, base_url="http://127.0.0.1")

    def headers(self, client):
        value = client.get(PREFIX + "/version").json()
        return {"X-CatOS-Build": value["build_id"], "X-CatOS-Instance": value["instance_id"]}

    def test_routes_checks_and_state(self):
        with self.client() as client:
            headers = self.headers(client)
            status = client.get(PREFIX + "/kill-switch").json()
            self.assertEqual((status["engaged"], status["confirm_word"]), (False, "解除"))
            self.assertEqual(status["default_limits"], risk.Limits().to_wire())
            self.assertNotIn("path", status)
            before = client.get(PREFIX + "/state").json()
            self.assertFalse(before["kill_switch"]["engaged"])
            engage = PREFIX + "/kill-switch/engage"
            self.assertEqual(client.post(engage, json={"request_id": REQ_A, "reason": "r"},
                                         headers={**headers, "Origin": "http://evil.example"}).status_code, 403)
            self.assertEqual(client.post(engage, json={"request_id": REQ_A, "reason": "r", "x": 1},
                                         headers=headers).status_code, 422)
            self.assertEqual(client.post(engage, json={"request_id": REQ_A, "reason": ""},
                                         headers=headers).status_code, 422)
            # Engage is not bound to the page's instance/build: a stale page can still stop everything.
            reply = client.post(engage, json={"request_id": REQ_A, "reason": "介面測試"},
                                headers={"X-CatOS-Build": "old", "X-CatOS-Instance": "old"})
            self.assertEqual(reply.status_code, 200, reply.text)
            self.assertTrue(reply.json()["kill_switch"]["engaged"])
            after = client.get(PREFIX + f"/state?since_version={before['version']}").json()
            self.assertFalse(after["unchanged"])
            self.assertTrue(after["kill_switch"]["engaged"])
            start = client.post(PREFIX + "/bots/start", json={"request_id": REQ_B, "bot_id": catalog.BOT_ID},
                                headers=headers)
            self.assertEqual((start.status_code, start.json()["detail"]), (409, "kill_switch_engaged"))
            clear = PREFIX + "/kill-switch/clear"
            self.assertEqual(client.post(clear, json={"request_id": REQ_C, "reason": "r", "confirm": "解除"},
                                         headers={**headers, "X-CatOS-Build": "old"}).status_code, 409)
            wrong = client.post(clear, json={"request_id": REQ_C, "reason": "r", "confirm": "clear"}, headers=headers)
            self.assertEqual((wrong.status_code, wrong.json()["detail"]), (422, "kill_switch_confirmation_required"))
            self.assertEqual(client.post(clear + "?mode=live", json={"request_id": REQ_C, "reason": "r",
                                         "confirm": "解除"}, headers=headers).status_code, 403)
            ok = client.post(clear, json={"request_id": REQ_C, "reason": "查過了", "confirm": "解除"}, headers=headers)
            self.assertEqual(ok.status_code, 200, ok.text)
            self.assertFalse(ok.json()["kill_switch"]["engaged"])
            self.assertEqual([r["action"] for r in client.get(PREFIX + "/kill-switch").json()["recent"]],
                             ["clear", "engage"])
        with TestClient(create_app(output_dir=self.temp / "research2", evidence_root=self.temp / "r4b",
                                   simulation_root=self.temp / "simulation2"),
                        base_url="http://localhost") as remote:
            self.assertEqual(remote.get(PREFIX + "/kill-switch").status_code, 403)


class ReplayKillTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {approvals.ENV_PATH: str(self.temp / "approvals.jsonl"),
                                                  ks.ENV_PATH: str(self.temp / "kill.jsonl")}))
        self.enterContext(patch.object(account_lock, "LOCK_DIRECTORY", self.temp / "locks"))  # not ~/.catos
        value = profile()
        artifact, _ = approvals.deployment_identity(value)
        self.record = approvals.approve(strategy_id=value["strategy_id"], version=value["version"],
                                        sha256=artifact["sha256"], profile=value, confirm=yes)

    async def replay(self, name, **kwargs):
        return await local_sim_replay.replay_bars(record=self.record, contract=CONTRACT, bars=bars(),
                                                  output_dir=self.temp / name, **kwargs)

    def ledger(self, name, query):
        connection = sqlite3.connect(self.temp / name / "state.sqlite3")
        try:
            return connection.execute(query).fetchall()
        finally:
            connection.close()

    async def test_engaged_switch_refuses_before_the_run_directory_exists(self):
        ks.engage(reason="r", actor="cli")
        with self.assertRaisesRegex(ks.KillSwitchError, "kill_switch_engaged"):
            await self.replay("a")
        self.assertFalse((self.temp / "a").exists())

    async def test_engage_mid_run_latches_and_stops_without_flatten_and_cannot_resume(self):
        fired = {}

        def at(status):
            if status["bars"] == 7 and status["state"] == "running" and not fired:
                fired["record"], _ = ks.engage(reason="中途停", actor="cli")

        with patch.object(local_sim_replay, "PROGRESS_EVERY_BARS", 1):
            summary = await self.replay("a", progress=at)
        evidence = "kill-switch-" + fired["record"]["record_id"]
        self.assertEqual((summary["status"]["state"], summary["status"]["stop_reason"]),
                         ("stopped", "manual_kill:" + evidence))
        self.assertEqual(summary["status"]["bars"], 7)
        self.assertEqual(self.ledger("a", "SELECT kind, evidence_id FROM risk_actions"),
                         [("manual_kill", evidence)])
        self.assertEqual(self.ledger("a", "SELECT count(*) FROM execution_orders WHERE json_extract(payload_json,"
                                          "'$.reduceOnly')=1"), [(0,)])
        self.assertEqual(self.ledger("a", "SELECT position FROM ownership"), [("1",)])
        ks.clear(reason="r", actor="cli", confirm="解除")
        resumed = await local_sim_replay.replay_bars(record=self.record, contract=CONTRACT, bars=bars(),
                                                     output_dir=self.temp / "a", resume=True)
        self.assertEqual((resumed["status"]["state"], resumed["status"]["stop_reason"]),
                         ("stopped", "supervisor_not_healthy"))

    async def test_a_latch_that_does_not_persist_is_a_failure_not_a_clean_stop(self):
        def at(status):
            if status["bars"] == 7 and status["state"] == "running" and not ks.status()["engaged"]:
                ks.engage(reason="r", actor="cli")

        async def broken(self, **kwargs):
            raise OSError("disk full")

        with patch.object(local_sim_replay, "PROGRESS_EVERY_BARS", 1), \
                patch.object(LocalSupervisor, "manual_kill", broken):
            summary = await self.replay("a", progress=at)
        self.assertEqual(summary["status"]["state"], "failed")
        self.assertIn("manual_kill_latch_failed", summary["status"]["stop_reason"])

    async def test_legacy_limit_set_is_recorded_in_the_manifest(self):
        summary = await self.replay("a", risk_limits=local_sim_replay.LIMIT_SETS["legacy-v1"])
        self.assertEqual(summary["risk_limits"], risk.LEGACY_LIMITS.to_wire())
        default = await self.replay("b")
        self.assertEqual(default["risk_limits"], risk.Limits().to_wire())
        self.assertEqual(default["fills_sha256"], summary["fills_sha256"])


if __name__ == "__main__":
    unittest.main()
