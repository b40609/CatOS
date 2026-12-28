"""Run with python -m tests.demo_soak. Only the child owns the trial ledger."""
import argparse
import json
import random
import sys
import tempfile
import time
from collections import Counter
from contextlib import contextmanager
from decimal import Decimal as D
from multiprocessing import get_context
from pathlib import Path

from catos.demo_sync import DAY, SyncClient
from catos.demo_trial import Blocked, Supervisor
from catos.okx_demo import Credentials
from catos.trial import Trial
from catos_lite.strategies import ALL_10_SWAPS
from tests.soak_exchange import LocalWire, Market, read_book, serve, target_lots

FAULTS = ("timeout", "disconnect", "late", "refused_fill", "partial", "position_first", "fill_first", "duplicate")
CONFIRM = {"start": "啟動模擬盤", "flatten": "全平模擬盤", "probe": "只試最小一筆"}


def child(root, endpoint, pipe):
    """No credential discovery, proxies, fallback transports or background trading."""
    wire = LocalWire(*endpoint)
    client = SyncClient(Credentials("dummy", "offline", "fake"), wire, sleep=lambda _: None)
    s = Supervisor(Trial(root).engine)
    try:
        while raw := pipe.recv_bytes():
            step = json.loads(raw)
            action = step["action"]
            wire.timeout_post = step.get("fault") == "timeout"
            try:
                if action == "restart":
                    s.command("connect", {}, client)
                elif action == "tick":
                    s.run_once()
                else:
                    s.command(action, dict(s.view(), confirm=CONFIRM.get(action, "")))
                view = s.view()
            except Blocked as exc:
                view = dict(s.view(), error=str(exc))
            pipe.send_bytes(json.dumps(view).encode())
    finally:
        wire.http.close()
        pipe.close()


@contextmanager
def worker(root, endpoint):
    ctx = get_context("spawn")
    parent, remote = ctx.Pipe()
    proc = ctx.Process(target=child, args=(root, endpoint, remote))
    proc.start()
    remote.close()
    try:
        yield proc, parent
    finally:
        if proc.is_alive():
            parent.send_bytes(b"")
        parent.close()
        proc.join(10)
        if proc.is_alive():
            proc.terminate()
            proc.join()
        if proc.exitcode:
            raise RuntimeError(f"test child exited {proc.exitcode}")


def diff(left, right):
    return {s: str(v) for s in sorted(left.keys() | right.keys())
            if (v := left.get(s, 0) - right.get(s, 0))}


def audit(ex, book, view, was_closing):
    """Compare the committed SQLite book with independent fills, not the HTTP reports."""
    problems = list(ex.violations)
    tickets = book.get("unresolved", []) + ([book["pending"]] if book["pending"] else [])
    pending = {t["payload"]["clOrdId"] for t in tickets}
    checks = {c["cid"] for c in view["checks"]}
    if not pending <= checks or len(pending) != len(tickets):
        problems.append("hidden_ticket")
    if len(ex.posts) > 1:
        problems.append("multiple_posts")
    booked = {o["payload"]["clOrdId"] for o in book["orders"]}
    if (booked | pending != ex.seen_ids or booked & pending or len(booked) != len(book["orders"])):
        problems.append("order_count")
    net = Counter()
    fees = D(0)
    for row in book["fills"].values():
        net[row["instId"]] += D(row["fillSz"]) * (1 if row["side"] == "buy" else -1)
        fees += D(row["fee"])
    true_net = {s: q - ex.manual.get(s, 0) for s, q in ex.pos.items()}
    true_fees = sum((D(f["fee"]) for f in ex.fills), D(0))
    committed = dict(true_net)
    expected = {}
    for f in ex.fills:
        if f["clOrdId"] in pending:
            committed[f["instId"]] -= D(f["fillSz"]) * (1 if f["side"] == "buy" else -1)
        else:
            expected[f["instId"] + "/" + f["tradeId"]] = f
    if diff(net, committed):
        problems.append("position")
    if fees != sum((D(f["fee"]) for f in expected.values()), D(0)):
        problems.append("fee")
    keys = ("clOrdId", "ordId", "instId", "side", "fillSz", "fee", "fillPx", "billId")
    if expected.keys() != book["fills"].keys() or any(
            any(row[k] != expected[key][k] for k in keys) for key, row in book["fills"].items()):
        problems.append("fill_evidence")
    for row in view["rows"]:
        sym = row["sym"]
        if row["actual"] is not None and D(row["actual"]) != ex.pos.get(sym, 0):
            problems.append("display_position")
    for row in view["exits"]:
        sym = row["sym"]
        if row["reason"] == "已核實空倉" and (ex.pos.get(sym) or sym in ex.isolated):
            problems.append("false_flat_symbol")
    if was_closing and not view["closing"] and (
            any(ex.pos.values()) or ex.isolated or pending or ex.delay in ("late", "refused")):
        problems.append("false_flat")
    return dict(problems=sorted(set(problems)), position_gap=diff(net, true_net),
                fee_gap=str(fees - true_fees), fees=str(fees), exchange_fees=str(true_fees),
                exposure={s: str(q) for s, q in ex.pos.items() if q}, isolated=ex.isolated,
                manual=ex.manual, checks=len(checks))


def check_progress(ex, b, view, result, expect, opened, idle):
    problems = result["problems"]
    if expect == "flat":
        legs = [(o["side"], D(o["sz"]), o["reduceOnly"]) for o in ex.orders.values()]
        if opened or view["pending"] or view["closing"] or legs != [("buy", 4, False), ("sell", 4, True)]:
            problems.append("minimum_roundtrip")
    if expect == "settled":
        if not idle or not opened or b["day"] != ex.now // DAY:
            problems.append("no_progress")
        for sym in ALL_10_SWAPS:
            if ex.pos.get(sym, 0) != target_lots(b, sym):
                problems.append("missed_target")
                break
    if expect == "portfolio":
        problems.append("insufficient_portfolio")
    if expect == "others_flat" and (
            set(opened) != ex.frozen or result["position_gap"] or D(result["fee_gap"])
            or result["checks"] != 1 or not view["closing"] or not ex.counts["refused"]):
        problems.append("other_contracts")


def scenario(seed, days):
    """Yield explicit, replayable actions. A healthy pause between bursts tests convergence."""
    rng = random.Random(seed)
    yield dict(action="restart")
    yield dict(action="preview", lot=["2", "3"])
    yield dict(action="probe")
    yield dict(action="tick")
    yield dict(action="tick", expect="flat")
    modes = []
    for day in range(days):
        if not modes:
            modes = list(FAULTS)
            rng.shuffle(modes)
        mode = modes.pop()
        if mode == "refused_fill" and (day // len(FAULTS)) % 2:
            mode = "refused_late"
        # Force a fresh target even on days with almost unchanged synthetic prices.
        mark = str(rng.randrange(87, 96) if day % 2 else rng.randrange(104, 113))
        state = yield dict(action="advance", advance=DAY, mark=mark, lot=["1", "1"], fault=mode)
        if mode == "partial":
            state = yield dict(action="flatten")
        else:
            restart = day % 7 == 2 or mode in ("refused_fill", "refused_late")
            state = yield dict(action="restart" if restart else "tick")
            if mode in ("late", "refused_fill", "refused_late"):
                state = yield dict(action="start")
            if mode in ("late", "refused_fill", "refused_late", "position_first", "fill_first", "duplicate"):
                state = yield dict(action="tick", release=True)
        for _ in range(30):
            if state["idle"]:
                break
            state = yield dict(action="advance")
        yield dict(action="tick", expect="settled")
    # A permanently rejected close, external cross and isolated positions, and
    # a changed minimum must not prevent the remaining contracts from exiting.
    symbols = sorted(state["open"])
    if len(symbols) < 5:
        yield dict(action="tick", expect="portfolio")
        return
    rng.shuffle(symbols)
    manual, isolated, dust = symbols[:3]
    foreign = {manual: "1"}
    unused = sorted(set(ALL_10_SWAPS) - set(symbols))
    if unused:
        foreign[rng.choice(unused)] = "2"
    state = yield dict(action="flatten", manual=foreign, isolated={isolated: "9"},
                       dust=[dust], fault="refused")
    yield dict(action="restart")
    yield dict(action="flatten")
    for _ in range(len(symbols) + 2):
        state = yield dict(action="tick")
        if state["stopped"]:
            break
    yield dict(action="flatten", expect="others_flat")


@contextmanager
def record_steps(folder, seed, actions):
    with (folder / "steps.jsonl").open("w", encoding="utf8") as log:
        try:
            yield log
        finally:
            # Include the attempted action even if the child crashed before returning its view.
            save(folder / "replay.json", dict(seed=seed, actions=actions))


def run(folder, seed, days, *, replay=None, pause=0):
    import psutil

    start = time.monotonic()
    folder.mkdir()
    ex = Market()
    script = scenario(seed, days) if replay is None else iter(replay)
    step = next(script, None)
    actions = []
    peaks, counts = Counter(), Counter()
    previous = None
    failures = {}
    root = folder / "trial"
    with serve(ex) as endpoint, record_steps(folder, seed, actions) as log:
        while step:
            if step["action"] != "restart":
                raise ValueError("first action must connect")
            with worker(root, endpoint) as (proc, pipe):
                process = psutil.Process(proc.pid)
                while step:
                    step = dict(step)
                    if step["action"] == "advance":
                        step["action"] = ("tick" if previous["status"] == "running" else
                                          "flatten" if previous["closing"] else "start")
                    actions.append(step)
                    ex.prepare(step)
                    pipe.send_bytes(json.dumps(step).encode())
                    if not pipe.poll(60):
                        raise TimeoutError("CatOS did not finish a step within 60 s")
                    view = json.loads(pipe.recv_bytes())
                    if ex.error:
                        raise ex.error
                    if not hasattr(ex, "db"):
                        ex.db, = root.glob("*/lite_paper.sqlite3")
                    b = read_book(ex.db)
                    closing = step["action"] == "flatten" or bool(previous and previous["closing"])
                    result = audit(ex, b, view, closing)
                    stopped = view["status"] == "stopped"
                    idle = not stopped and not view["closing"] and not view["pending"] and not ex.posts
                    opened = [s for s, q in ex.pos.items() if q]
                    check_progress(ex, b, view, result, step.get("expect"), opened, idle)
                    if step.get("fault") and (ex.inject or (step["fault"] == "timeout" and not view["error"])):
                        result["problems"].append("fault_not_observed")
                    for problem in result["problems"]:
                        if problem not in failures:
                            failures[problem] = len(actions)
                            save(folder / f"{problem}.json", dict(seed=seed, problem=problem, actions=actions))
                    resources = dict(rss=process.memory_info().rss, db=ex.db.stat().st_size,
                                     wal=sum(p.stat().st_size for p in ex.db.parent.glob("*-wal")))
                    peaks |= Counter(resources)
                    counts[step["action"]] += 1
                    counts["gap_steps"] += int(bool(result["position_gap"]) or D(result["fee_gap"]) != 0)
                    counts["strategy_reductions"] += sum(p["reduceOnly"] and not view["closing"] for p in ex.posts)
                    record = dict(seed=seed, step=len(actions), input=step, day=ex.now // DAY,
                                  pid=proc.pid, **resources, **result, error=view["error"], orders=len(ex.orders),
                                  status=view["status"], closing=view["closing"], posts=ex.posts, exits=view["exits"])
                    print(json.dumps(record, default=str, ensure_ascii=False), file=log, flush=True)
                    previous = view
                    if pause:
                        time.sleep(pause)
                    if replay is not None:
                        step = next(script, None)
                    else:
                        try:
                            step = script.send(dict(idle=idle, open=opened, stopped=stopped))
                        except StopIteration:
                            step = None
                    if not step or step["action"] == "restart":
                        break
    summary = dict(seed=seed, seconds=round(time.monotonic() - start, 3), days=ex.now // DAY - 20000,
                   steps=len(actions), **counts, **ex.counts, accepted=len(ex.orders), fills=len(ex.fills),
                   cancels=len(ex.cancels), fees=result["fees"], fee_gap=result["fee_gap"],
                   position_gap=result["position_gap"], peak=peaks, growth=growth(folder), failures=failures)
    save(folder / "summary.json", summary)
    return summary


def growth(folder):
    """Keep cold starts separate from within-process RSS growth."""
    processes = {}
    with (folder / "steps.jsonl").open(encoding="utf8") as stream:
        for line in stream:
            row = json.loads(line)
            stats = processes.setdefault(row["pid"], dict(first=row["rss"], peak=0))
            stats.update(last=row["rss"], peak=max(stats["peak"], row["rss"]))
            if row["step"] == 1:
                first_db = row["db"]
    return dict(db_bytes=row["db"] - first_db, rss_by_process=list(processes.values()))


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf8")


def reduce_actions(actions, reproduces):
    """Keep the initial connection and failing observation. Try blocks, then individual deletions."""
    width = max(1, (len(actions) - 2) // 2)
    while True:
        for start in range(1, len(actions) - 1, width):
            trial = actions[:start] + actions[min(start + width, len(actions) - 1):]
            if reproduces(trial):
                actions = trial
                break
        else:
            if width == 1:
                return actions
            width = max(1, width // 2)


def minimize(folder, problem):
    trace = json.loads((folder / f"{problem}.json").read_text(encoding="utf8"))
    path = folder / f"{problem}.min.json"

    def reproduces(actions):
        # Don't make a liveness test fail by deleting the very steps we gave it to converge.
        if actions[-1].get("expect"):
            last = max((i for i, a in enumerate(trace["actions"][:-1])
                        if a.get("expect")), default=0)
            tail = trace["actions"][last + 1:]
            if actions[-len(tail):] != tail:
                return False
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            result = run(Path(tmp) / "try", trace["seed"], 0, replay=actions)
        if result["failures"].get(problem) == len(actions):
            save(path, dict(trace, actions=actions))
            return True
        return False

    if reproduces(trace["actions"]):
        reduce_actions(trace["actions"], reproduces)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", nargs="+", type=int, default=[41, 228, 1228])
    parser.add_argument("--days", type=int, default=16)
    parser.add_argument("--hours", type=float, default=0, help="repeat complete batches for at least this long")
    parser.add_argument("--pause", type=float, default=0, help="seconds between steps")
    parser.add_argument("--replay", type=Path)
    args = parser.parse_args()
    if args.days < 1 or args.days > 365 or args.hours < 0 or args.pause < 0:
        parser.error("days must be 1..365 and durations nonnegative")
    base = Path("outputs/demo-soak").resolve()
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=base))
    print(folder, flush=True)
    trace = json.loads(args.replay.read_text(encoding="utf8")) if args.replay else None
    end = time.monotonic() + args.hours * 3600
    failed = False
    i = 0
    while True:
        for seed in [trace["seed"]] if trace else args.seeds:
            i += 1
            target = folder / f"{i}-{seed}"
            result = run(target, seed, args.days,
                         replay=trace["actions"] if trace else None, pause=args.pause)
            print(json.dumps(result), flush=True)
            failed |= bool(result["failures"])
            if not trace:
                for problem in result["failures"]:
                    minimize(target, problem)
        if trace or time.monotonic() >= end:
            return int(failed)


if __name__ == "__main__":
    sys.exit(main())
