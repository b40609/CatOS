"""Deterministic synthetic OKX archive (``btcdom-research`` layout) for shadow-follow tests.

Written so that, during the last four days, SOL is a crowded long (short signal for ``crowding_short_only``)
and DOGE is in a funding panic (long signal for ``v2_funding_panic_long``).
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from catos_lite.strategies import ALL_10_SWAPS

H4 = 14_400_000
H8 = 2 * H4
DAY = 86_400_000
END_MS = 1_796_083_200_000  # 2026-12-01T00:00Z: the last archived bar closes here
DAYS = 640

_BASE = {"BTC": 60000.0, "ETH": 2800.0, "SOL": 150.0, "XRP": 0.6, "DOGE": 0.14, "ADA": 0.42}


def _noise(key: str) -> float:
    return int(hashlib.sha256(key.encode()).hexdigest()[:6], 16) / 0xFFFFFF - 0.5


def funding_rate(sym: str, ts: int) -> str:
    recent = ts >= END_MS - 4 * DAY
    if recent and sym.startswith("SOL-"):
        return "0.0005"
    if recent and sym.startswith("DOGE-"):
        return "-0.0015"
    return f"{0.00005 + 0.00002 * _noise(f'f:{sym}:{ts}'):.9f}"


def write_archive(root: Path) -> Path:
    for sym in ALL_10_SWAPS:
        folder = root / sym
        folder.mkdir(parents=True)
        px = _BASE.get(sym.split("-")[0], 20.0)
        start = END_MS - DAYS * DAY
        with (folder / "candles_4h.csv").open("w", encoding="utf-8", newline="") as fh:
            out = csv.writer(fh, lineterminator="\n")
            out.writerow(["open_time_ms", "open", "high", "low", "close"])
            for i in range(DAYS * 6):
                close = px * (1 + 0.02 * _noise(f"p:{sym}:{i}") + 0.0002)
                hi, lo = max(px, close) * 1.002, min(px, close) * 0.998
                out.writerow([start + i * H4, *(f"{v:.8f}" for v in (px, hi, lo, close))])
                px = close
        with (folder / "funding_full.csv").open("w", encoding="utf-8", newline="") as fh:
            out = csv.writer(fh, lineterminator="\n")
            out.writerow(["funding_time_ms", "funding_rate", "source"])
            for ts in range(start, END_MS + 1, H8):
                out.writerow([ts, funding_rate(sym, ts), "fixture"])
    return root


def rows(root: Path, sym: str, name: str) -> dict[int, dict[str, str]]:
    with (root / sym / name).open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        key = reader.fieldnames[0]
        return {int(r[key]): r for r in reader}


def drop_rows(root: Path, sym: str, name: str, drop) -> None:
    """Rewrite one archive file without the rows whose timestamp satisfies ``drop``."""
    path = root / sym / name
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = "".join(x for x in lines[1:] if not drop(int(x.split(",")[0])))
    path.write_text(lines[0] + kept, encoding="utf-8", newline="\n")


def write_manifest(folder: Path) -> None:
    """The parts of ``fetch_okx_multi_research``'s manifest that ``shadow_archive_update`` reads."""
    names = [n for n in ("candles_4h.csv", "funding_full.csv") if (folder / n).is_file()]
    first = int((folder / "candles_4h.csv").read_text("utf-8").splitlines()[1].split(",")[0])
    manifest = {
        "inst_id": folder.name, "bar": "4H", "actual_start_ms": first, "end_ms": 0,
        "files": {n: hashlib.sha256((folder / n).read_bytes()).hexdigest() for n in names},
    }
    (folder / "manifest.json").write_text(json.dumps(manifest), "utf-8")
