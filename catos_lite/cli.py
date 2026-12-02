"""Minimal CLI entrypoint for CatOS Lite (plan / paper-run / status)."""

from __future__ import annotations

import argparse
from decimal import Decimal
import json
from pathlib import Path
import sys

from .runner import run_paper_cycle


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m catos_lite", description="CatOS Lite headless execution CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    for name in ("plan", "paper-run"):
        p = sub.add_parser(name, help="Preview plan (dry-run) or execute paper-broker reconciliation cycle")
        p.add_argument("--data-dir", default="data/okx/btcdom-research")
        p.add_argument("--work-dir", default="outputs/catos-lite-paper")
        p.add_argument("--capital", default="10000")
        p.add_argument("--sleeve", default="all", choices=("all", "directional", "carry"))
        p.add_argument("--kill-switch", default="outputs/controls/kill-switch.jsonl")

    ps = sub.add_parser("status", help="Show latest CatOS Lite paper state")
    ps.add_argument("--work-dir", default="outputs/catos-lite-paper")

    args = parser.parse_args(argv)
    if args.cmd in ("plan", "paper-run"):
        ks = Path(args.kill_switch) if args.kill_switch else None
        digest, outcomes = run_paper_cycle(
            data_dir=Path(args.data_dir),
            work_dir=Path(args.work_dir),
            initial_cash_usdt=Decimal(args.capital),
            sleeve=args.sleeve,
            dry_run=(args.cmd == "plan"),
            kill_switch_path=ks if (ks and ks.is_file()) else None,
        )
        print(digest)
        return 2 if any(o.halted for o in outcomes.values()) else 0

    if args.cmd == "status":
        wdir = Path(args.work_dir)
        out = {}
        for sname in ("directional", "carry"):
            sp = wdir / sname / "paper_state.json"
            mp = wdir / sname / "meta.json"
            if sp.is_file():
                state = json.loads(sp.read_text(encoding="utf-8"))
                meta = json.loads(mp.read_text(encoding="utf-8")) if mp.is_file() else {}
                out[sname] = {"state": state, "meta": {k: v for k, v in meta.items() if k != "xsmom_tranches"}}
        if not out:
            print(f"尚未執行過 paper-run（找不到 {wdir} 下的子帳戶狀態檔）")
            return 0
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
