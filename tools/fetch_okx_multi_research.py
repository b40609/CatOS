"""Fetch OKX public 4H candles and full monthly + recent funding history for multi-asset research.

Authorized 2026-12-02 (AGENTS.md): public GET endpoints only (no API key, no account endpoint).
Allowed endpoints:
  - https://www.okx.com/api/v5/public/instruments
  - https://www.okx.com/api/v5/market/history-candles
  - https://www.okx.com/api/v5/public/funding-rate-history
  - https://www.okx.com/api/v5/public/market-data-history
  - https://static.okx.com/ (ZIP archives returned by market-data-history, parsed in memory)

Usage (repo root):
    .venv/Scripts/python.exe -B tools/fetch_okx_multi_research.py --output-dir data/okx/btcdom-research --days 1825 --include-btc-spot --resume
"""

import argparse
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

BASE_URL = "https://www.okx.com"
INSTRUMENTS_PATH = "/api/v5/public/instruments"
CANDLES_PATH = "/api/v5/market/history-candles"
FUNDING_PATH = "/api/v5/public/funding-rate-history"
MDH_PATH = "/api/v5/public/market-data-history"
ALLOWED_API_PATHS = frozenset({INSTRUMENTS_PATH, CANDLES_PATH, FUNDING_PATH, MDH_PATH})
STATIC_PREFIX = "https://static.okx.com/"
USER_AGENT = "catOS-research/1.0"

DEFAULT_SWAPS = (
    "BTC-USDT-SWAP",
    "ETH-USDT-SWAP",
    "SOL-USDT-SWAP",
    "XRP-USDT-SWAP",
    "DOGE-USDT-SWAP",
    "ADA-USDT-SWAP",
    "LINK-USDT-SWAP",
    "AVAX-USDT-SWAP",
    "BNB-USDT-SWAP",
    "TRX-USDT-SWAP",
)
BAR_MS = {"1H": 3_600_000, "4H": 14_400_000, "1D": 86_400_000}
DAY_MS = 86_400_000
MIN_INTERVAL_S = 0.25
PAGE_LIMIT = 100
MAX_RETRIES = 4


class FetchError(RuntimeError):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def utc_iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def urlopen_bytes(url: str) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


class PacedClient:
    """Paced public GET client honoring >= 0.25s spacing and bounded retries."""

    def __init__(self, *, opener=urlopen_bytes, clock=time.monotonic, sleep=time.sleep):
        self.opener = opener
        self.clock = clock
        self.sleep = sleep
        self.requests = 0
        self._last: float | None = None

    def _pace(self) -> None:
        if self._last is not None:
            wait = MIN_INTERVAL_S - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)
        self._last = self.clock()
        self.requests += 1

    def get_api(self, path: str, params: dict[str, str]):
        if path not in ALLOWED_API_PATHS:
            raise FetchError(f"endpoint_not_allowed: {path}")
        url = f"{BASE_URL}{path}?{urllib.parse.urlencode(params)}"
        for attempt in range(MAX_RETRIES + 1):
            self._pace()
            try:
                status, body = self.opener(url)
            except (urllib.error.URLError, OSError) as err:
                failure = f"network: {err}"
            else:
                if status == 200:
                    payload = json.loads(body)
                    code = payload.get("code")
                    if code == "0":
                        return payload.get("data")
                    if code != "50011":
                        raise FetchError(f"okx_error {code}: {payload.get('msg')}")
                    failure = "okx_rate_limited"
                elif status == 429 or status >= 500:
                    failure = f"http_{status}"
                else:
                    detail = body.decode("utf-8", "replace")[:300]
                    raise FetchError(f"http_{status}: {url} :: {detail}")
            if attempt == MAX_RETRIES:
                raise FetchError(f"retries_exhausted: {failure}")
            self.sleep(2 ** attempt)
        raise AssertionError("unreachable")

    def get_static_zip(self, url: str) -> bytes:
        if not url.startswith(STATIC_PREFIX):
            raise FetchError(f"static_url_not_allowed: {url}")
        for attempt in range(MAX_RETRIES + 1):
            self._pace()
            try:
                status, body = self.opener(url)
            except (urllib.error.URLError, OSError) as err:
                failure = f"network: {err}"
            else:
                if status == 200:
                    return body
                if status == 404:
                    raise FetchError(f"static_not_found: {url}")
                if status == 429 or status >= 500:
                    failure = f"http_{status}"
                else:
                    detail = body.decode("utf-8", "replace")[:300]
                    raise FetchError(f"http_{status}: {url} :: {detail}")
            if attempt == MAX_RETRIES:
                raise FetchError(f"static_retries_exhausted: {failure}")
            self.sleep(2 ** attempt)
        raise AssertionError("unreachable")


def _valid_price(text: str, name: str) -> str:
    try:
        val = Decimal(text)
    except InvalidOperation:
        raise FetchError(f"invalid_{name}: {text!r}") from None
    if not val.is_finite() or val <= 0:
        raise FetchError(f"non_positive_{name}: {text!r}")
    return text


def _valid_rate(text: str, name: str) -> str:
    try:
        val = Decimal(text)
    except InvalidOperation:
        raise FetchError(f"invalid_{name}: {text!r}") from None
    if not val.is_finite() or not (-1 < val < 1):
        raise FetchError(f"out_of_range_{name}: {text!r}")
    return text


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())
    # A Windows reader can briefly deny replacement. Keep the previous file intact.
    for attempt in range(4):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 3:
                raise
            time.sleep(0.02 * 2**attempt)


def _atomic_write_json(path: Path, data: object) -> None:
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def fetch_instrument(client: PacedClient, inst_id: str, inst_type: str) -> dict:
    data = client.get_api(INSTRUMENTS_PATH, {"instType": inst_type, "instId": inst_id})
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        raise FetchError(f"instrument_not_found: {inst_id}")
    return data[0]


def fetch_candles_resumable(
    client: PacedClient,
    inst_id: str,
    bar: str,
    start_ms: int,
    end_ms: int,
    staging_path: Path | None,
    *,
    checkpoint_pages: int = 25,
) -> tuple[list[tuple[int, str, str, str, str]], bool]:
    rows: dict[int, tuple[int, str, str, str, str]] = {}
    cursor = end_ms
    exhausted = False
    window = {"inst_id": inst_id, "bar": bar, "start_ms": start_ms, "end_ms": end_ms}
    if staging_path and staging_path.is_file():
        try:
            staged = json.loads(staging_path.read_text(encoding="utf-8"))
            digest = staged.pop("sha256")
            if (all(staged[k] == v for k, v in window.items())
                    and digest == sha256_bytes(json.dumps(staged, sort_keys=True).encode())):
                saved = int(staged["cursor"])
                # The checksum can be correct even if an earlier API page omitted a candle.
                expected = range(max(start_ms, saved), end_ms, BAR_MS[bar])
                if [row[0] for row in staged["rows"]] == list(expected):
                    rows = {ms: (ms, o, h, low, c) for ms, o, h, low, c in staged["rows"]}
                    cursor = saved
        except (ValueError, TypeError, KeyError, AttributeError, IndexError):
            # A damaged or obsolete checkpoint is never a completed archive.
            rows, cursor = {}, end_ms

    pages_since_save = 0
    while cursor > start_ms and not exhausted:
        page = client.get_api(
            CANDLES_PATH,
            {"instId": inst_id, "bar": bar, "after": str(cursor), "limit": str(PAGE_LIMIT)},
        )
        if not page:
            exhausted = True
            break
        times = [int(row[0]) for row in page]
        if len(times) > PAGE_LIMIT or any(t >= cursor for t in times) or times != sorted(set(times), reverse=True):
            raise FetchError(f"pagination_unexpected for {inst_id}: {times[:3]}")
        for ms, item in zip(times, page):
            if ms < start_ms:
                continue
            if item[8] != "1":
                raise FetchError(f"unclosed_candle_in_range: {inst_id} {ms}")
            o = _valid_price(str(item[1]), "open")
            h = _valid_price(str(item[2]), "high")
            low = _valid_price(str(item[3]), "low")
            c = _valid_price(str(item[4]), "close")
            if not (Decimal(low) <= min(Decimal(o), Decimal(c)) <= max(Decimal(o), Decimal(c)) <= Decimal(h)):
                raise FetchError(f"invalid_ohlc_bounds: {inst_id} {ms}")
            rows[ms] = (ms, o, h, low, c)
        cursor = times[-1]
        pages_since_save += 1
        if staging_path and (pages_since_save >= checkpoint_pages or cursor <= start_ms):
            staged = {**window, "cursor": cursor, "rows": [rows[m] for m in sorted(rows)]}
            staged["sha256"] = sha256_bytes(json.dumps(staged, sort_keys=True).encode())
            _atomic_write_text(staging_path, json.dumps(staged))
            pages_since_save = 0

    return [rows[m] for m in sorted(rows)], exhausted


def _parse_zip_funding(raw_zip: bytes, inst_id: str) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename
            if ".." in name or name.startswith(("/", "\\")) or ":" in name or not name.lower().endswith(".csv"):
                raise FetchError(f"unsafe_zip_entry: {name}")
            raw_csv = zf.read(info).decode("utf-8-sig")
            reader = csv.DictReader(io.StringIO(raw_csv))
            for row in reader:
                if row.get("instrument_name") != inst_id:
                    continue
                ms = int(row["funding_time"])
                rate = _valid_rate(str(row["funding_rate"]).strip(), "monthly_funding_rate")
                out.append((ms, rate))
    return out


def fetch_funding_full(
    client: PacedClient,
    inst_id: str,
    start_ms: int,
    end_ms: int,
) -> list[tuple[int, str, str]]:
    """Fetch 5y monthly funding ZIPs via market-data-history plus recent funding-rate-history."""
    family = inst_id.rsplit("-", 1)[0]
    merged: dict[int, tuple[str, str]] = {}

    # OKX monthly discovery can omit the first month when the end day is
    # earlier than the start day in UTC+8. Query from day 1, at most eight
    # calendar months per request (50077 limits the range to ten months).
    archive_zone = timezone(timedelta(hours=8))
    cur = start_ms
    seen_files: set[str] = set()
    while cur < end_ms:
        local = datetime.fromtimestamp(cur // 1000, archive_zone)
        first = datetime(local.year, local.month, 1, tzinfo=archive_zone)
        years, month = divmod(first.month - 1 + 8, 12)
        boundary = first.replace(year=first.year + years, month=month + 1)
        nxt = min(end_ms, int(boundary.timestamp()) * 1000)
        data = client.get_api(
            MDH_PATH,
            {
                "module": "3",
                "instType": "SWAP",
                "instFamilyList": family,
                "dateAggrType": "monthly",
                "begin": str(int(first.timestamp()) * 1000),
                "end": str(nxt - 1),
            },
        )
        for batch in data or []:
            for detail in batch.get("details", []):
                if detail.get("instFamily") != family:
                    continue
                for g in detail.get("groupDetails", []):
                    fname = g.get("filename", "")
                    url = g.get("url", "")
                    if not fname or fname in seen_files or not url:
                        continue
                    seen_files.add(fname)
                    try:
                        zip_bytes = client.get_static_zip(url)
                    except FetchError as err:
                        if "static_not_found" in str(err):
                            continue
                        raise
                    for ms, rate in _parse_zip_funding(zip_bytes, inst_id):
                        if start_ms <= ms < end_ms:
                            merged[ms] = (rate, "monthly_zip")
        cur = nxt

    # Overlay recent realized funding from public/funding-rate-history (~90 days)
    cursor = end_ms
    while cursor > start_ms:
        page = client.get_api(FUNDING_PATH, {"instId": inst_id, "after": str(cursor), "limit": str(PAGE_LIMIT)})
        if not page:
            break
        times = [int(item["fundingTime"]) for item in page]
        if len(times) > PAGE_LIMIT or any(t >= cursor for t in times) or times != sorted(set(times), reverse=True):
            raise FetchError(f"funding_pagination_unexpected for {inst_id}")
        for ms, item in zip(times, page):
            if ms < start_ms:
                continue
            rate_raw = item.get("realizedRate") or item.get("fundingRate")
            rate = _valid_rate(str(rate_raw), "realized_funding_rate")
            merged[ms] = (rate, "funding_history_api")
        cursor = times[-1]

    return [(ms, merged[ms][0], merged[ms][1]) for ms in sorted(merged)]


def verify_existing_dir(inst_dir: Path, expected_end_ms: int) -> bool:
    manifest_path = inst_dir / "manifest.json"
    if not manifest_path.is_file():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (manifest.get("end_ms") != expected_end_ms or manifest.get("inst_id") != inst_dir.name
                or manifest.get("bar") not in BAR_MS):
            return False
        files = manifest.get("files")
        required = {f"candles_{manifest['bar'].lower()}.csv"}
        if inst_dir.name.endswith("-SWAP"):
            required.add("funding_full.csv")
        if not isinstance(files, dict) or not (required <= files.keys() <= required | {"instrument.json"}):
            return False
        for rel, expected_hash in files.items():
            fpath = inst_dir / rel
            if not fpath.is_file() or sha256_file(fpath) != expected_hash:
                return False
        return True
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def find_gaps(times: list[int], step_ms: int) -> list[dict]:
    gaps = []
    for prev, curr in zip(times, times[1:]):
        diff = curr - prev
        if diff != step_ms:
            gaps.append({"from_ms": prev, "to_ms": curr, "missing_bars": (diff // step_ms) - 1})
    return gaps


def write_candles_csv(path: Path, rows: list[tuple[int, str, str, str, str]]) -> None:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["open_time_ms", "open", "high", "low", "close"])
    for row in rows:
        writer.writerow(row)
    _atomic_write_text(path, buf.getvalue())


def write_funding_csv(path: Path, rows: list[tuple[int, str, str]]) -> None:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["funding_time_ms", "funding_rate", "source"])
    for row in rows:
        writer.writerow(row)
    _atomic_write_text(path, buf.getvalue())


def fetch_one_instrument(
    client: PacedClient,
    *,
    inst_id: str,
    inst_type: str,
    bar: str,
    start_ms: int,
    end_ms: int,
    out_dir: Path,
    resume: bool,
    checkpoint_pages: int = 25,
) -> dict:
    inst_dir = out_dir / inst_id
    if resume and verify_existing_dir(inst_dir, end_ms):
        manifest = json.loads((inst_dir / "manifest.json").read_text(encoding="utf-8"))
        return {"inst_id": inst_id, "status": "skipped_verified", "bars": manifest["bars"]}

    req_before = client.requests
    instrument = fetch_instrument(client, inst_id, inst_type)
    list_time = int(instrument["listTime"]) if str(instrument.get("listTime", "")).isdigit() else None
    effective_start = max(start_ms, list_time) if list_time else start_ms
    timeframe_ms = BAR_MS[bar]
    # Align effective_start up to timeframe grid so gaps aren't falsely flagged
    if effective_start % timeframe_ms:
        effective_start = ((effective_start // timeframe_ms) + 1) * timeframe_ms

    staging_path = out_dir / ".staging" / f"{inst_id}-{bar}.json"
    candles, exhausted = fetch_candles_resumable(
        client, inst_id, bar, effective_start, end_ms, staging_path, checkpoint_pages=checkpoint_pages,
    )
    if not candles:
        raise FetchError(f"no_candles_fetched for {inst_id}")
    candle_times = [c[0] for c in candles]
    candle_gaps = find_gaps(candle_times, timeframe_ms)

    funding_rows: list[tuple[int, str, str]] = []
    funding_gaps: list[dict] = []
    if inst_type == "SWAP":
        funding_rows = fetch_funding_full(client, inst_id, candle_times[0], end_ms)
        funding_gaps = find_gaps([f[0] for f in funding_rows], 8 * 3_600_000)

    inst_dir.mkdir(parents=True, exist_ok=True)
    candles_path = inst_dir / f"candles_{bar.lower()}.csv"
    instrument_path = inst_dir / "instrument.json"
    write_candles_csv(candles_path, candles)
    _atomic_write_json(instrument_path, instrument)

    files = {
        candles_path.name: sha256_file(candles_path),
        "instrument.json": sha256_file(instrument_path),
    }
    funding_meta: dict | None = None
    if inst_type == "SWAP":
        funding_path = inst_dir / "funding_full.csv"
        write_funding_csv(funding_path, funding_rows)
        files[funding_path.name] = sha256_file(funding_path)
        expected_events = max(1, (end_ms - candle_times[0]) // (8 * 3_600_000))
        funding_meta = {
            "events": len(funding_rows),
            "expected_8h_events": expected_events,
            "coverage_pct": round(len(funding_rows) / expected_events * 100.0, 2),
            "first_ms": funding_rows[0][0] if funding_rows else None,
            "last_ms": funding_rows[-1][0] if funding_rows else None,
            "first_utc": utc_iso(funding_rows[0][0]) if funding_rows else None,
            "last_utc": utc_iso(funding_rows[-1][0]) if funding_rows else None,
            "gaps_non_8h_count": len(funding_gaps),
        }

    manifest = {
        "schema": "catos.research.multi-asset-dataset",
        "schema_version": 1,
        "inst_id": inst_id,
        "inst_type": inst_type,
        "bar": bar,
        "timeframe_ms": timeframe_ms,
        "requested_start_ms": start_ms,
        "actual_start_ms": candle_times[0],
        "end_ms": end_ms,
        "actual_start_utc": utc_iso(candle_times[0]),
        "end_utc": utc_iso(end_ms),
        "list_time_ms": list_time,
        "exhausted_at_listing": exhausted,
        "bars": len(candles),
        "candle_gaps": candle_gaps,
        "funding": funding_meta,
        "requests_spent": client.requests - req_before,
        "files": files,
    }
    _atomic_write_json(inst_dir / "manifest.json", manifest)
    # Keep the last candle checkpoint through funding and all final writes.
    staging_path.unlink(missing_ok=True)
    return {
        "inst_id": inst_id,
        "status": "fetched",
        "bars": len(candles),
        "actual_start_utc": utc_iso(candle_times[0]),
        "end_utc": utc_iso(end_ms),
        "candle_gaps": len(candle_gaps),
        "funding_events": len(funding_rows) if inst_type == "SWAP" else 0,
        "funding_coverage_pct": funding_meta["coverage_pct"] if funding_meta else None,
        "requests": client.requests - req_before,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Fetch OKX public 4H candles & full funding history.")
    parser.add_argument("--inst-ids", nargs="*", default=list(DEFAULT_SWAPS))
    parser.add_argument("--spot-ids", nargs="*", default=[])
    parser.add_argument("--skip-swaps", action="store_true")
    parser.add_argument("--bar", default="4H", choices=sorted(BAR_MS))
    parser.add_argument("--days", type=int, default=1825)
    parser.add_argument("--end-ms", type=int, default=None)
    parser.add_argument("--include-btc-spot", action="store_true")
    parser.add_argument("--output-dir", default="data/okx/btcdom-research")
    parser.add_argument("--summary-name", default="bundle_summary.json")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)

    timeframe_ms = BAR_MS[args.bar]
    now_ms = int(time.time() * 1000)
    end_ms = args.end_ms if args.end_ms is not None else (now_ms // timeframe_ms) * timeframe_ms
    if end_ms % timeframe_ms or end_ms > now_ms:
        parser.error("end-ms must align with bar boundary and not be in the future")
    start_ms = end_ms - args.days * DAY_MS
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    client = PacedClient()
    targets: list[tuple[str, str]] = []
    if not args.skip_swaps:
        targets.extend((s, "SWAP") for s in args.inst_ids)
    spot_list: list[str] = list(args.spot_ids)
    if args.include_btc_spot and "BTC-USDT" not in spot_list:
        spot_list.insert(0, "BTC-USDT")
    for s in reversed(spot_list):
        targets.insert(0, (s, "SPOT"))

    summaries = []
    for inst_id, inst_type in targets:
        summary = fetch_one_instrument(
            client,
            inst_id=inst_id,
            inst_type=inst_type,
            bar=args.bar,
            start_ms=start_ms,
            end_ms=end_ms,
            out_dir=out_dir,
            resume=args.resume,
        )
        summaries.append(summary)
        print(json.dumps(summary, ensure_ascii=False), flush=True)

    _atomic_write_json(
        out_dir / args.summary_name,
        {
            "bar": args.bar,
            "requested_start_ms": start_ms,
            "end_ms": end_ms,
            "requested_start_utc": utc_iso(start_ms),
            "end_utc": utc_iso(end_ms),
            "total_requests": client.requests,
            "instruments": summaries,
        },
    )
    print(f"DONE total_requests={client.requests}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
