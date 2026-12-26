"""One trusted research computation; JSON stdin/stdout, no persistence/network."""

from dataclasses import asdict
from decimal import Decimal, localcontext
import json
import os
import sys

from catos import research, research_catalog
from catos.research_catalog import execute_request, json_text

D = Decimal
DEFAULT_MAX_INPUT_BYTES = 8193
REPLAY_MAX_INPUT_BYTES = 32 * 1024 * 1024


def load_registered_optuna_dependency():
    """Expose only packaging, not the entire user site, to the -s worker."""
    try:
        import packaging  # noqa: F401
    except ModuleNotFoundError as error:
        if error.name != "packaging":
            raise
        import importlib.util
        from pathlib import Path

        package_file = Path(os.environ.get("CATOS_OPTUNA_PACKAGING", ""))
        if package_file.name != "__init__.py" or package_file.parent.name != "packaging" or not package_file.is_file():
            raise
        package_dir = package_file.parent
        spec = importlib.util.spec_from_file_location(
            "packaging", package_file, submodule_search_locations=[str(package_dir)]
        )
        if spec is None or spec.loader is None:
            raise ModuleNotFoundError("packaging") from None
        package = importlib.util.module_from_spec(spec)
        sys.modules["packaging"] = package
        try:
            spec.loader.exec_module(package)
        except Exception:
            sys.modules.pop("packaging", None)
            raise


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    written = 0
    while written < len(view):
        n = os.write(fd, view[written:])
        if n <= 0:
            break
        written += n


def _view_dict(view: research.AccountView) -> dict:
    return {k: (v if k == "time_ms" else (None if v is None else str(v))) for k, v in asdict(view).items()}


def _execute_replay_consistency(envelope: dict) -> dict:
    """Run hash-bound replay baseline (and optional published dataset backtest) in this child worker."""
    profile = envelope["profile"]
    expected = envelope.get("expected")
    if not isinstance(expected, dict):
        raise ValueError("expected_hashes_required")
    exp_source = expected.get("source_sha256")
    exp_manifest = expected.get("manifest_sha256")
    exp_version = expected.get("version")
    exp_entry = expected.get("entry")
    if not isinstance(exp_source, str) or not exp_source or not isinstance(exp_manifest, str) or not exp_manifest:
        raise ValueError("expected_hashes_required")

    spec = research_catalog.strategy_spec(profile["strategy_id"])
    artifact = research_catalog.load_strategy_manifest(spec)
    manifest_sha = research_catalog.file_hash(spec.manifest)
    if artifact["sha256"] != exp_source or manifest_sha != exp_manifest:
        raise ValueError("strategy_source_changed_since_replay")
    if exp_version and artifact.get("version") != exp_version:
        raise ValueError("strategy_source_changed_since_replay")
    if exp_entry and artifact.get("entry") != exp_entry:
        raise ValueError("strategy_source_changed_since_replay")

    # Compile strictly from hash-verified source bytes (never reads .pyc) and bind exact expected hash.
    strategy_class = research_catalog.verified_strategy_class(spec)
    if spec.sha256 != exp_source:
        raise ValueError("strategy_source_changed_since_replay")

    raw_c = envelope["contract"]
    contract = research.ContractSpec(
        inst_id=str(raw_c["inst_id"]),
        base_per_contract=D(str(raw_c["base_per_contract"])),
        tick_size=D(str(raw_c["tick_size"])),
        lot_size=D(str(raw_c["lot_size"])),
        min_size=D(str(raw_c["min_size"])),
    )
    bars = tuple(
        research.Candle(
            open_time_ms=int(b[0]),
            open=D(b[1]),
            high=D(b[2]),
            low=D(b[3]),
            close=D(b[4]),
            closed=bool(b[5]) if len(b) > 5 else True,
        )
        for b in envelope["bars"]
    )
    params = profile["parameters"]
    quantity = D(str(profile["quantity"]))
    targets: dict[str, str | None] = {}

    class Recorded(research.Strategy):
        def __init__(self):
            self.inner = research_catalog.construct(spec, strategy_class, params, quantity, contract)

        def update_indicators(self, bar):
            return self.inner.update_indicators(bar)

        @property
        def ready(self):
            return self.inner.ready

        def on_bar(self, bar, account):
            target = self.inner.on_bar(bar, account)
            targets[str(bar.open_time_ms)] = None if target is None else str(target)
            return target

    config = research.BacktestConfig(
        contract,
        int(profile["timeframe_ms"]),
        D(str(profile["initial_balance"])),
        D(str(profile["fee_rate"])),
        D(str(profile["slippage_bps"])),
        (),
    )
    warmup_bars = int(profile["warmup_bars"])
    result = research.backtest(strategy=Recorded, candles=bars, config=config, warmup_bars=warmup_bars)

    published_research = None
    pub_dataset_id = envelope.get("published_dataset_id")
    if pub_dataset_id:
        dataset = research_catalog.resolve_dataset(str(pub_dataset_id))
        exp_prov = envelope.get("published_dataset_provenance")
        if exp_prov is not None and dataset.provenance() != exp_prov:
            raise ValueError("dataset_changed_since_replay")
        pub_bars, full_config = research_catalog.load_dataset_bars(dataset.dataset_id, config)
        pub_bars = pub_bars[: len(bars)]
        full = research.backtest(
            strategy=lambda: research_catalog.construct(spec, strategy_class, params, quantity, contract),
            candles=pub_bars,
            config=full_config,
            warmup_bars=warmup_bars,
        )
        same_fills = [(t.time_ms, t.quantity, t.price, t.fee) for t in full.trades] == [
            (t.time_ms, t.quantity, t.price, t.fee) for t in result.trades
        ]
        with localcontext(research._CONTEXT):
            difference = full.performance.final_equity - result.performance.final_equity
        published_research = {
            "final_equity": str(full.performance.final_equity),
            "net_pnl": str(full.performance.net_pnl),
            "funding_paid": str(full.performance.funding_paid),
            "final_equity_minus_baseline": str(difference),
            "same_fills_as_baseline": same_fills,
            "liquidation": full.liquidation is not None,
            "margin_rejections": full.margin_rejection_count,
            "margin_model": dataset.margin_summary()["enabled"],
            "funding": dataset.funding_summary(),
        }

    # Post-execution TOCTOU check on strategy files.
    post_spec = research_catalog.strategy_spec(profile["strategy_id"])
    post_artifact = research_catalog.load_strategy_manifest(post_spec)
    post_manifest_sha = research_catalog.file_hash(post_spec.manifest)
    if post_artifact["sha256"] != exp_source or post_manifest_sha != exp_manifest:
        raise ValueError("strategy_source_changed_since_replay")

    perf = result.performance
    return {
        "source_sha256": exp_source,
        "manifest_sha256": exp_manifest,
        "warmup_bars": result.warmup_bars,
        "evaluation_start_ms": result.evaluation_start_ms,
        "evaluation_end_ms": result.evaluation_end_ms,
        "targets": targets,
        "trades": [
            {
                "time_ms": t.time_ms,
                "decision_time_ms": t.decision_time_ms,
                "quantity": str(t.quantity),
                "price": str(t.price),
                "fee": str(t.fee),
                "realized_pnl": str(t.realized_pnl),
                "position_after": str(t.position_after),
            }
            for t in result.trades
        ],
        "equity_curve": [_view_dict(v) for v in result.equity_curve],
        "performance": {
            "initial_equity": str(perf.initial_equity),
            "final_equity": str(perf.final_equity),
            "net_pnl": str(perf.net_pnl),
            "return_pct": str(perf.return_pct),
            "realized_pnl": str(perf.realized_pnl),
            "unrealized_pnl": str(perf.unrealized_pnl),
            "fees": str(perf.fees),
            "funding_paid": str(perf.funding_paid),
            "max_drawdown_pct": str(perf.max_drawdown_pct),
            "trade_count": perf.trade_count,
            "liquidation_cost": str(perf.liquidation_cost),
        },
        "pending_intent": (
            None
            if result.pending_intent is None
            else {
                "decision_time_ms": result.pending_intent.decision_time_ms,
                "target_position": str(result.pending_intent.target_position),
            }
        ),
        "assumptions": list(result.assumptions),
        "published_research": published_research,
    }


def main():
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    replay_mode = "--replay-consistency" in sys.argv[1:]
    proto_fd: int | None = None
    if replay_mode:
        # Move the protocol pipe off fd 1 and redirect stdout to os.devnull so strategy code cannot spoof output.
        proto_fd = os.dup(1)
        devnull_fd = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull_fd, 1)
        finally:
            os.close(devnull_fd)
        devnull_stream = open(os.devnull, "w", encoding="utf-8")
        sys.stdout = devnull_stream
        sys.__stdout__ = devnull_stream

    protocol_token = None
    try:
        limit = REPLAY_MAX_INPUT_BYTES if replay_mode else DEFAULT_MAX_INPUT_BYTES
        raw_in = sys.stdin.buffer.read(limit + 1)
        if len(raw_in) > limit:
            raise ValueError("input_limit_exceeded")
        envelope = json.loads(raw_in.decode("utf-8"))
        protocol_token = envelope.pop("protocol_token", None) if isinstance(envelope, dict) else None
        kind = envelope.get("kind", "backtest")
        if kind == "backtest":
            payload, report = execute_request(envelope["request"], envelope["provenance"])
        elif kind == "optimization":
            load_registered_optuna_dependency()
            from catos.research_optimization import execute_optimization
            payload, report = execute_optimization(envelope["request"], envelope["provenance"],
                                                   envelope.get("trial_log"))
        elif kind == "validation":
            load_registered_optuna_dependency()
            from catos.research_validation_job import execute_validation
            payload, report = execute_validation(envelope["request"], envelope["provenance"])
        elif kind == "check":
            from catos.research_catalog import execute_check
            payload, report = execute_check(envelope["request"], envelope["provenance"]), ""
        elif kind == "replay_consistency":
            if not replay_mode or not isinstance(protocol_token, str) or len(protocol_token) < 32:
                raise ValueError("replay_consistency_protocol_required")
            payload, report = _execute_replay_consistency(envelope), ""
        else:
            raise ValueError("unknown_research_kind")
        reply = {"payload": payload, "report": report}
        if replay_mode:
            reply["protocol_token"] = protocol_token
    except Exception as error:
        reply = {"error": f"{type(error).__name__}: {error}"}
        if replay_mode and isinstance(protocol_token, str):
            reply["protocol_token"] = protocol_token
    wire = json_text(reply).encode("utf-8")
    if proto_fd is not None:
        try:
            _write_all(proto_fd, wire)
        finally:
            os.close(proto_fd)
    else:
        sys.stdout.buffer.write(wire)


if __name__ == "__main__":
    main()
