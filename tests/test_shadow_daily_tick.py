"""tools/shadow_daily_tick.py: one paper tick per slot and UTC day, writing only the shadow ledger (offline)."""

from __future__ import annotations

import contextlib
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

from shadow_archive_fixture import DAY, END_MS, H4, drop_rows, rows, write_archive, write_manifest

REPO = Path(__file__).resolve().parents[1]
for _entry in (str(REPO), str(REPO / "tools")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import shadow_daily_tick as tool

from catos.v2_shadow_bridge import V2ShadowSignalProvider
from catos_lite import shadow_follow as sf
from catos_lite.ledger import MarketSeriesStore
from catos_lite.process_lock import SingleInstanceLock
from catos_lite.strategy_approval import StrategyApprovalLedger, verify_folder_strategy

D = Decimal
MINUTE, HOUR = 60_000, 3_600_000
NOW = END_MS + 10 * MINUTE
CROWDING, PANIC, CORE4 = "crowding_short_only", "v2_funding_panic_long", "v2_4core_carver_idm"
FOLDER = "folder:example-sma-cross@4h"
SLOTS = {CROWDING, PANIC, CORE4, FOLDER}


class LiveOKX:
    """The two public endpoints a live tick reads, answered from the archive at ``now_ms``."""

    def __init__(self, full: Path, now_ms: int = NOW) -> None:
        self.bars = {s: rows(full, s, "candles_4h.csv") for s in sf.ALL_10_SWAPS}
        self.now_ms = now_ms
        self.down = False
        self.paths: list[str] = []

    def __call__(self, url: str) -> dict:
        parts, q = urlparse(url), {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        self.paths.append(parts.path)
        if self.down:
            raise OSError("no network")
        closed = self.now_ms // H4 * H4 - H4
        if parts.path == "/api/v5/market/tickers":
            return {"data": [
                {"instId": s, "last": bars[closed]["close"], "bidPx": bars[closed]["close"],
                 "askPx": bars[closed]["close"], "ts": str(self.now_ms)}
                for s, bars in self.bars.items()
            ]}
        if parts.path == "/api/v5/market/candles":
            newest = min(int(q.get("after", closed + 1)), closed + 1)
            stamps = [ts for ts in sorted(self.bars[q["instId"]], reverse=True) if ts < newest][: int(q["limit"])]
            return {"data": [
                [str(ts), *(self.bars[q["instId"]][ts][k] for k in ("open", "high", "low", "close")), "1", "1", "1", "1"]
                for ts in stamps
            ]}
        raise AssertionError(f"unexpected endpoint {parts.path}")


def build_archive(root: Path) -> Path:
    write_archive(root)
    for folder in root.iterdir():
        write_manifest(folder)
    return root


def shorten(archive: Path, end_ms: int) -> None:
    for sym in sf.ALL_10_SWAPS:
        drop_rows(archive, sym, "candles_4h.csv", lambda ts: ts >= end_ms)
        drop_rows(archive, sym, "funding_full.csv", lambda ts: ts > end_ms)
        write_manifest(archive / sym)


class DailyTickCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.full = build_archive(Path(cls._tmp.name) / "full")
        cls.approvals_path = Path(cls._tmp.name) / "approvals.jsonl"
        ledger = StrategyApprovalLedger(cls.approvals_path)
        ver = verify_folder_strategy(REPO, "example-sma-cross", MarketSeriesStore(None))
        assert ver["static_ok"] and ver["restart_consistent"], str(ver)
        ledger.append_approval(verification=ver, confirm_text="核准策略", operator_note="daily-tick-suite")

    def setUp(self) -> None:
        patcher = mock.patch.object(V2ShadowSignalProvider, "core3_daily_returns", return_value={})  # slow, K5 only
        patcher.start()
        self.addCleanup(patcher.stop)
        env_patch = mock.patch.dict(os.environ, {"CATOS_PORTFOLIO_STRATEGY_APPROVALS": str(self.approvals_path)})
        env_patch.start()
        self.addCleanup(env_patch.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()  # the engine reports resolved paths; TEMP can be an 8.3 short name
        self.work, self.state, self.data, self.root = self.tmp / "work", self.tmp / "state", self.full, REPO
        self.okx = LiveOKX(self.full)
        self.told: list[tuple[str, str]] = []

    def notify(self, title: str, body: str) -> dict:
        self.told.append((title, body))
        return {"ok": True, "detail": "test"}

    def engine(self) -> sf.ShadowFollowEngine:
        return sf.ShadowFollowEngine(
            project_root=self.root,
            work_dir=self.work,
            data_dir=self.data,
            approval_ledger=StrategyApprovalLedger(self.approvals_path),
        )

    def bootstrap(self, *only: str) -> sf.ShadowFollowEngine:
        eng = self.engine()
        eng.bootstrap_default_roster()
        if only:
            with eng._conn() as con:
                for table in ("shadow_slots", "shadow_state"):
                    con.execute(f"DELETE FROM {table} WHERE slot_id NOT IN ({','.join('?' * len(only))})", only)
        return eng

    def run_tool(self, now_ms: int = NOW) -> dict:
        self.okx.now_ms = now_ms
        self.okx.paths.clear()
        return tool.run_once(
            root=self.root, work_dir=self.work, data_dir=self.data, state_dir=self.state, now_ms=now_ms,
            fetcher=self.okx, local=self.notify, remote=self.notify,
        )

    def runs(self) -> int:
        with contextlib.closing(sqlite3.connect(self.work / tool.LEDGER)) as con:
            return con.execute("SELECT COUNT(*) FROM shadow_runs").fetchone()[0]


class OncePerDayTests(DailyTickCase):
    def test_waits_for_the_archive_then_ticks_every_slot_once_a_day(self) -> None:
        eng = self.bootstrap()
        self.data = Path(shutil.copytree(self.full, self.tmp / "archive"))
        yesterday = END_MS - DAY
        shorten(self.data, yesterday)

        first = self.run_tool(yesterday + 10 * MINUTE)
        self.assertEqual((first["status"], first["error"]), ("ticked", None))
        self.assertEqual(first["ticked"], dict.fromkeys(SLOTS, "ok"))
        self.assertEqual({s["last_bar_ms"] for s in eng.list_slots()}, {yesterday})
        again = self.run_tool(yesterday + 9 * HOUR)
        self.assertEqual((again["status"], again["ticked"], self.runs()), ("current", {}, 4))

        waiting = self.run_tool(NOW)  # the archive still ends at yesterday's midnight
        self.assertEqual((waiting["status"], waiting["ticked"], self.runs()), ("waiting_archive", {}, 4))
        self.assertEqual(self.okx.paths, [])

        self.data = self.full
        self.assertEqual(self.run_tool(NOW)["status"], "ticked")
        for s in eng.list_slots():
            self.assertEqual((s["last_bar_ms"], s["days_observed"]), (END_MS, 1), s["slot_id"])
            self.assertEqual(s["recent_runs"][0]["trigger"], "schedule")
        self.assertEqual(self.told, [])

    def test_prices_are_live_so_k3_is_measured(self) -> None:
        eng = self.bootstrap(CROWDING)
        self.run_tool()
        got = eng.get_slot(CROWDING)
        self.assertTrue(got["positions"])
        self.assertEqual(self.okx.paths, ["/api/v5/market/tickers"])
        self.assertIsNotNone(got["objective"]["tracking"].get("measured_notional_usdt"))

    def test_late_start_still_books_the_day(self) -> None:
        eng = self.bootstrap(FOLDER)
        self.data = Path(shutil.copytree(self.full, self.tmp / "archive"))
        shorten(self.data, END_MS - DAY)
        late = END_MS - DAY + 5 * HOUR  # the archive has no 04:00 bar, the live candles do
        self.assertEqual(self.run_tool(late)["ticked"], {FOLDER: "ok"})
        self.assertEqual(eng.get_slot(FOLDER)["last_bar_ms"], END_MS - DAY + H4)

    def test_killed_slots_are_left_alone(self) -> None:
        self.root = self.tmp / "root"
        strategy = self.root / "strategies" / "example-sma-cross"
        shutil.copytree(REPO / "strategies" / "example-sma-cross", strategy)
        eng = self.bootstrap(FOLDER)
        manifest = json.loads((strategy / "strategy.json").read_text("utf-8"))
        (strategy / "strategy.json").write_text(json.dumps(dict(manifest, lookback=9999)), "utf-8")
        out = self.run_tool()
        self.assertEqual((out["status"], out["slots"]), ("ticked", {FOLDER: "killed"}))
        self.assertEqual(eng.get_slot(FOLDER)["kill_reasons"], ["K4_RISK_OR_INTEGRITY:manifest_hash_mismatch"])
        self.assertEqual((self.run_tool(NOW + DAY)["status"], self.runs()), ("current", 1))


class NotDoneTests(DailyTickCase):
    def test_outage_keeps_the_book_retries_and_alerts_after_three_hours(self) -> None:
        eng = self.bootstrap(CROWDING)
        self.okx.down = True
        out = self.run_tool()
        self.assertEqual(out["status"], "behind")
        self.assertIn("live_quote_unavailable", out["error"])
        self.assertEqual((eng.get_slot(CROWDING)["positions"], eng.get_slot(CROWDING)["last_bar_ms"]), ({}, None))
        self.run_tool(END_MS + 3 * HOUR - MINUTE)
        self.assertEqual(self.told, [])
        self.run_tool(END_MS + 3 * HOUR)
        self.run_tool(END_MS + 3 * HOUR + 30 * MINUTE)
        self.assertEqual(len(self.told), 2)  # this computer and the phone, once
        self.assertIn("live_quote_unavailable", self.told[0][1])
        self.okx.down = False
        self.assertEqual(self.run_tool(END_MS + 3 * HOUR + 50 * MINUTE)["status"], "ticked")
        self.assertEqual(len(self.told), 3)
        self.assertIn("解除", self.told[-1][1])

    def test_first_contact_after_0800_utc_also_needs_that_settlement(self) -> None:
        eng = self.bootstrap(CORE4)
        day = END_MS - DAY
        self.run_tool(day - DAY + 10 * MINUTE)
        held = eng.get_slot(CORE4)["positions"]
        self.assertTrue(held)
        self.data = Path(shutil.copytree(self.full, self.tmp / "archive"))
        shorten(self.data, day)  # what the daily refresh leaves behind: complete up to midnight only
        out = self.run_tool(day + 9 * HOUR)
        self.assertEqual((out["status"], out["ticked"]), ("behind", {CORE4: "blocked:funding_unsettled"}))
        self.assertEqual(eng.get_slot(CORE4)["positions"], held)
        self.assertIn("先執行 tools/shadow_archive_update.py", self.told[0][1])
        self.data = self.full  # the owner refreshed the archive by hand
        self.assertEqual(self.run_tool(day + 9 * HOUR + 30 * MINUTE)["ticked"], {CORE4: "ok"})

    def test_one_broken_slot_does_not_cost_the_others_their_day(self) -> None:
        self.bootstrap(CROWDING, FOLDER)
        real = sf.ShadowFollowEngine.tick_slot

        def broken(eng, slot_id, **kw):
            if slot_id == CROWDING:
                raise PermissionError("in use")
            return real(eng, slot_id, **kw)

        with mock.patch.object(sf.ShadowFollowEngine, "tick_slot", broken):
            out = self.run_tool()
        self.assertEqual((out["status"], out["ticked"]), ("behind", {CROWDING: "error:PermissionError", FOLDER: "ok"}))
        self.assertIn("in use", (self.state / "errors.log").read_text("utf-8"))
        self.assertEqual(self.run_tool(NOW + 30 * MINUTE)["ticked"], {CROWDING: "ok"})

    def test_no_ledger_is_reported_and_not_created(self) -> None:
        self.assertEqual(self.run_tool()["status"], "no_slots")
        self.assertFalse(self.work.exists())
        self.engine()
        self.assertEqual(self.run_tool()["status"], "no_slots")

    def test_a_ledger_from_before_the_fix_is_left_untouched(self) -> None:
        eng = self.bootstrap(CROWDING)
        with eng._conn() as con:
            con.execute("UPDATE shadow_slots SET config_json='{\"top_short_k\": 2}'")
        before = (self.work / tool.LEDGER).read_bytes()
        out = self.run_tool(END_MS + 3 * HOUR)
        self.assertEqual(out["ticked"], {CROWDING: "blocked:legacy_ledger_requires_reset"})
        self.assertIn("legacy_ledger_requires_reset", self.told[0][1])
        self.assertEqual((self.work / tool.LEDGER).read_bytes(), before)

    def test_unreadable_archive_waits(self) -> None:
        self.bootstrap(CROWDING)
        self.data = Path(shutil.copytree(self.full, self.tmp / "archive"))
        with (self.data / "SOL-USDT-SWAP" / "candles_4h.csv").open("a", encoding="utf-8") as fh:
            fh.write("x\n")
        out = self.run_tool()
        self.assertEqual((out["status"], self.runs()), ("waiting_archive", 0))
        self.assertIn("SOL-USDT-SWAP", out["error"])

    def test_only_one_run_at_a_time(self) -> None:
        self.bootstrap(CROWDING)
        lock = SingleInstanceLock(self.state / "tick.lock")
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        self.assertEqual((self.run_tool()["status"], self.runs()), ("busy", 0))


# Runs in a child process because an audit hook cannot be removed again.
_AUDITED = """
import json, os, shlex, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import test_shadow_daily_tick as t
full, tmp, approvals = Path(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5])
os.environ["CATOS_PORTFOLIO_STRATEGY_APPROVALS"] = str(approvals)
case = t.DailyTickCase()
case.root, case.work, case.data, case.approvals_path = t.REPO, tmp / "work", full, approvals
case.bootstrap()
feed, seen, spawned = t.LiveOKX(full), [], []
def hook(event, args):
    if event == "open":
        target, mode, flags = args[0], args[1], args[2]
        if isinstance(target, int):
            return  # wrapping an already-open pipe fd (e.g. subprocess.Popen stdin), not a filesystem path
        writing = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
        if (isinstance(mode, str) and set(mode) & set("wax+")) or (isinstance(flags, int) and flags & writing):
            seen.append(["write", str(target)])
    elif event in ("os.mkdir", "os.rename", "os.remove", "sqlite3.connect"):
        seen.append(["write", str(args[0])])
    elif event == "subprocess.Popen":
        raw_argv = args[1]
        if isinstance(raw_argv, str):
            head = raw_argv.split(" -c ", 1)[0]
            argv = [tok.strip('"') for tok in shlex.split(head, posix=False)]
        else:
            argv = list(raw_argv) if raw_argv else []
        exe = str(args[0]) if args[0] is not None else (str(argv[0]) if argv else "")
        spawned.append({"exe": exe, "flags": argv[:5]})
    elif event.startswith(("socket.", "subprocess.", "urllib.")) or event == "os.system":
        seen.append([event, str(args[:1])])
sys.addaudithook(hook)
out = t.tool.run_once(work_dir=case.work, data_dir=full, state_dir=tmp / "state", now_ms=t.NOW, fetcher=feed)
print(json.dumps({"status": out["status"], "ticked": out["ticked"], "seen": seen, "spawned": spawned,
                  "paths": sorted(set(feed.paths)),
                  "modules": sorted(m for m in sys.modules if m.startswith(("catos", "tools")))}))
"""


class TouchesOnlyTheShadowLedgerTests(DailyTickCase):
    def test_a_full_tick_writes_only_its_ledger_and_its_own_state(self) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CATOS", "OKX"))}
        done = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                _AUDITED,
                str(REPO / "tests"),
                str(REPO),
                str(self.full),
                str(self.tmp),
                str(self.approvals_path),
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False,
            env=dict(env, PYTHONUTF8="1"), cwd=self.tmp,
        )
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        got = json.loads(done.stdout.splitlines()[-1])
        self.assertEqual((got["status"], got["ticked"]), ("ticked", dict.fromkeys(SLOTS, "ok")))
        ledger, state = self.work / tool.LEDGER, self.state
        for event, target in got["seen"]:
            self.assertEqual(event, "write", target)
            path = Path(target)
            self.assertTrue(path == ledger or path in (self.work, state) or state in path.parents, target)
        # Folder strategy runs in an isolated `-I -S -B` Python child process (never schtasks/powershell/external)
        self.assertEqual(len(got["spawned"]), 1, got["spawned"])
        child = got["spawned"][0]
        self.assertEqual(Path(child["exe"]).resolve(), Path(sys.executable).resolve())
        self.assertEqual(child["flags"][1:4], ["-I", "-S", "-B"])
        self.assertIn(["write", str(ledger)], got["seen"])
        self.assertEqual([p.name for p in self.work.iterdir()], [tool.LEDGER])
        self.assertEqual(got["paths"], ["/api/v5/market/candles", "/api/v5/market/tickers"])
        # Nothing that can hold a key or send an order is even loaded.
        for word in ("okx_demo", "demo_bot", "portfolio_runtime", "supervisor", "execution"):
            self.assertEqual([m for m in got["modules"] if word in m], [], word)


class CommandTests(unittest.TestCase):
    def cli(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = tool.main(list(argv))
        return code, out.getvalue()

    def test_print_only_shows_the_command_and_registers_nothing(self) -> None:
        with mock.patch.object(tool.archive.subprocess, "run", side_effect=AssertionError("must not run")):
            code, text = self.cli("--install-task", "--print-only", "--logon-type", "s4u")
        self.assertEqual(code, 0)
        for part in (
            "pythonw.exe", "'-B tools\\shadow_daily_tick.py --daily'", "'CatOS-Shadow-DailyTick'", "-Minutes 30",
            "-MultipleInstances IgnoreNew", "-LogonType S4U -RunLevel Limited", str(REPO),
        ):
            self.assertIn(part, text)
        self.assertNotIn("ArchiveUpdate", text)

    def test_install_registers_this_task_only_when_asked(self) -> None:
        answer = mock.Mock(returncode=0, stdout="CatOS-Shadow-DailyTick|Interactive|Ready\n", stderr="")
        with mock.patch.object(tool.archive.subprocess, "run", return_value=answer) as run:
            self.assertEqual(self.cli("--install-task")[0], 0)
        self.assertIn("shadow_daily_tick.py --daily", run.call_args.args[0][-1])

    def test_a_plain_run_never_reaches_the_task_scheduler_and_records_its_own_failure(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(tool.archive.subprocess, "run", side_effect=AssertionError("must not run")),
            mock.patch.object(tool, "tick", side_effect=RuntimeError("boom")),
        ):
            self.assertEqual(self.cli("--state-dir", tmp, "--data-dir", tmp, "--work-dir", tmp)[0], 1)
            self.assertIn("boom", (Path(tmp) / "errors.log").read_text("utf-8"))


if __name__ == "__main__":
    unittest.main()
