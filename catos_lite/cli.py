"""Offline strategy verification only. No trading commands."""
import argparse
import json
from pathlib import Path
import sys


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] not in ("verify-strategy", "--help", "-h"):
        print("paper-only: 請使用 start.bat", file=sys.stderr)
        return 1
    parser = argparse.ArgumentParser(prog="python -m catos_lite")
    sub = parser.add_subparsers(required=True)
    verify = sub.add_parser("verify-strategy")
    verify.add_argument("folder")
    fields = parser.parse_args(args)
    from .ledger import MarketSeriesStore
    from .strategy_approval import verify_folder_strategy
    try:
        report = verify_folder_strategy(Path.cwd(), fields.folder, MarketSeriesStore())
    except (FileNotFoundError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("verifiable") else 1


if __name__ == "__main__":
    sys.exit(main())
