"""FastAPI routes for CatOS V2 Declarative Backtest Engine & Unified Portfolio Backtest Workbench.

Mounted under `/api/backtest-os/*` in `catos.workspace_api`. Localhost-only (127.0.0.1), read-only against
market archives, zero writes to live/demo ledgers, zero network calls.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from catos.backtest_os import (
    SpecValidationError,
    backtest_os_catalog,
    normalize_and_echo_portfolio_spec,
    normalize_and_echo_spec,
    run_declarative_backtest,
    run_portfolio_workbench,
)
from catos.v2_strategies import V2Dataset, load_v2_dataset

MAX_SPEC_BODY_BYTES = 65_536


async def _parse_json_body(request: Request) -> dict[str, Any]:
    if request.url.hostname != "127.0.0.1":
        raise HTTPException(403, "backtest_os_requires_127_0_0_1")
    ctype = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if ctype != "application/json":
        raise HTTPException(415, "application_json_required")

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_SPEC_BODY_BYTES:
            raise HTTPException(413, "spec_payload_too_large")
        body.extend(chunk)

    def _no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise ValueError(f"duplicate_json_field:{k}")
            out[k] = v
        return out

    def _no_nan(_c: str) -> Any:
        raise ValueError("invalid_json_constant")

    try:
        parsed = json.loads(body, object_pairs_hook=_no_dups, parse_constant=_no_nan)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from None

    if not isinstance(parsed, dict):
        raise HTTPException(422, "json_object_required")
    return parsed


def mount_backtest_os(
    app: FastAPI,
    *,
    dataset: V2Dataset | None = None,
    data_dir: Path | str | None = None,
) -> FastAPI:
    """Mount `/api/backtest-os/*` declarative spec & unified portfolio workbench endpoints."""
    ds_lock = threading.Lock()
    ds_cache: dict[str, V2Dataset] = {}
    if dataset is not None:
        ds_cache["v2"] = dataset

    def _get_dataset() -> V2Dataset:
        with ds_lock:
            if "v2" not in ds_cache:
                ds_cache["v2"] = load_v2_dataset(data_dir)
            return ds_cache["v2"]

    @app.get("/api/backtest-os/catalog")
    def get_catalog(request: Request):
        if request.url.hostname != "127.0.0.1":
            return JSONResponse({"detail": "backtest_os_requires_127_0_0_1"}, status_code=403)
        return backtest_os_catalog()

    @app.post("/api/backtest-os/spec/echo")
    async def post_spec_echo(request: Request):
        raw = await _parse_json_body(request)
        try:
            swaps = ds_cache["v2"].audit_ds.swaps if "v2" in ds_cache else None
            return normalize_and_echo_spec(raw, available_swaps=swaps)
        except SpecValidationError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.post("/api/backtest-os/portfolio/echo")
    async def post_portfolio_echo(request: Request):
        raw = await _parse_json_body(request)
        try:
            swaps = ds_cache["v2"].audit_ds.swaps if "v2" in ds_cache else None
            return normalize_and_echo_portfolio_spec(raw, available_swaps=swaps)
        except SpecValidationError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.post("/api/backtest-os/declarative/run")
    async def post_declarative_run(request: Request):
        raw = await _parse_json_body(request)
        try:
            v2 = await run_in_threadpool(_get_dataset)
            return await run_in_threadpool(lambda: run_declarative_backtest(raw, dataset=v2))
        except SpecValidationError as exc:
            raise HTTPException(422, str(exc)) from None
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from None

    @app.post("/api/backtest-os/portfolio/run")
    async def post_portfolio_run(request: Request):
        raw = await _parse_json_body(request)
        try:
            v2 = await run_in_threadpool(_get_dataset)
            return await run_in_threadpool(lambda: run_portfolio_workbench(raw, dataset=v2))
        except SpecValidationError as exc:
            raise HTTPException(422, str(exc)) from None
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from None

    return app
