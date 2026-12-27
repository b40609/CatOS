"""Manual, single-process Paper workspace. No account discovery or trading service."""
from contextlib import contextmanager
from dataclasses import astuple
from datetime import UTC, datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException, Request

from catos_lite.ledger import LitePaperEngine, MarketSeriesStore, _taipei_today

INVALID = "無法辨識體驗帳戶或樣本。請保留原資料，使用全新資料夾。"
FAILURE = "帳戶讀寫失敗，無法確認停止狀態。已禁止操作，請檢查磁碟後重新啟動。"


def sample_identity(store):
    data = {
        "days": store.common_days,
        "bars": {s: [astuple(b) for b in bars] for s, bars in store.daily_bars.items()},
        "spot": store.spot_closes,
        "funding": store.daily_funding_by_coin,
    }
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    return {"version": "synthetic-420-v1", "sha256": sha256(raw.encode()).hexdigest()}


def require(condition):
    if not condition:
        raise ValueError(INVALID)


def check_path(path):
    # Reject junctions, links and aliases before SQLite can create a WAL or open a ledger.
    require(path.resolve() == path and not path.is_symlink())
    if path.is_file():
        require(path.stat().st_nlink == 1)


def file_id(path):
    check_path(path)
    info = path.stat()
    require(info.st_ino and info.st_nlink == 1)
    return [info.st_dev, info.st_ino]


class Trial:
    def __init__(self, root: Path):
        self.root = root
        self.lock = Lock()
        self.failed = False
        self.store = MarketSeriesStore()
        self.sample = sample_identity(self.store)
        self.pointer = root / "active.json"
        check_path(root)
        root.mkdir(exist_ok=True)
        if not any(root.iterdir()):
            self._new()
            return
        for path in (self.pointer, root / "research", root / "market"):
            check_path(path)
        require(self.pointer.is_file())
        meta = json.loads(self.pointer.read_text(encoding="utf-8"))
        require(isinstance(meta, dict) and meta.get("sample") == self.sample)
        self.history = meta.get("history", [])
        require(isinstance(self.history, list))
        self.engine = self._open(meta)
        self.game = meta["game"]

    def _open(self, meta, *, archived=False):
        game = meta.get("game")
        require(isinstance(game, str) and re.fullmatch("[0-9a-f]{32}", game))
        folder = self.root / game
        check_path(folder)
        for path in folder.iterdir():
            check_path(path)
        require((folder / "lite_paper.sqlite3").is_file())
        require(meta.get("file") == file_id(folder / "lite_paper.sqlite3"))
        return TrialEngine(work_dir=folder, market_store=self.store, identity=meta, archived=archived)

    def _new(self, previous=None):
        game = uuid4().hex
        folder = self.root / game
        folder.mkdir()
        history = []
        if previous is not None:
            history = [{"game": self.game, "file": self.engine.identity["file"],
                        "ended": datetime.now(UTC).isoformat(), "days": previous["step_count"],
                        "equity": previous["account"]["total_equity_usdt"]}, *self.history]
        # Publish the new game and its archive index together, without changing the old ledger.
        meta = {"game": game, "sample": self.sample, "history": history}
        engine = TrialEngine(work_dir=folder, market_store=self.store, identity=meta, fresh=True)
        meta["file"] = file_id(engine.db_path)
        engine.fresh = False
        temp = folder / "active.tmp"
        temp.write_text(json.dumps(meta), encoding="utf-8")
        temp.replace(self.pointer)
        self.game, self.engine, self.history = game, engine, history

    def archive(self, game):
        with self.lock:
            item = next((h for h in self.history if h["game"] == game), None)
            if not item or game == self.game:
                raise HTTPException(404, "找不到這一局")
            try:
                engine = self._open({**item, "sample": self.sample}, archived=True)
                return self.view(engine)
            except (sqlite3.Error, OSError, ValueError):
                raise HTTPException(503, "無法核對舊局，請保留原始資料") from None

    def view(self, engine=None):
        engine = engine or self.engine
        with engine._connect() as conn:
            stop = engine.control(conn)
            daily = engine._kv_get(conn, "disaster_latched") and (
                engine._kv_get(conn, "taipei_day") == _taipei_today() or not engine._flat_status(conn)["ok"]
            )
        overview = engine.get_overview()
        trading = engine.get_trading_view()
        complete = not overview["can_step_forward"]
        overview["daily_locked"] = daily
        if daily or stop["stopped"] or complete or overview["account"]["killed"]:
            overview["can_step_forward"] = False
        if stop["stopped"]:
            overview["run_state"] = "stopped"
        elif complete:
            overview["run_state"] = "complete"
        if engine.archived:
            overview.update(can_step_forward=False, run_state="archived")
        return {**overview, "game": engine.identity["game"], "sample": self.sample, "complete": complete,
                "archived": engine.archived,
                "history": [{k: h[k] for k in ("game", "ended", "days", "equity")} for h in self.history],
                "stop": stop, "positions": trading["reconcile_rows"], "fills": trading["fills"],
                "fundings": trading["fundings"]}

    def perform(self, action, body):
        # Only this process owns the installation lock. Serialize commands and their responses.
        with self.lock:
            if self.failed:
                raise HTTPException(503, FAILURE)
            try:
                if action == "view":
                    return self.view()
                if body.get("game", self.game) != self.game:
                    raise HTTPException(409, "帳戶已切換，請重新整理")
                engine = self.engine
                if action in ("stop", "resume"):
                    engine.set_stop(action, body)
                else:
                    view = self.view()
                    if action == "new":
                        if body.get("game") != self.game or body.get("confirm") != "重新開始":
                            raise HTTPException(422, "請確認重新開始")
                        self._new(view)
                        return self.view()
                    if view["stop"]["stopped"]:
                        raise HTTPException(409, "已停止，持倉保留")
                    if action == "carry":
                        if view["step_count"] or view["account"]["killed"] or type(body.get("enabled")) is not bool:
                            raise HTTPException(409, "只能在第一天前選擇資金費策略")
                        result = engine.apply_config({
                            "strategy_enabled": {"carry_3_spot_swap": body["enabled"]},
                            "carry_spot_pct": "10" if body["enabled"] else "0",
                        })
                        if not result["applied"]:
                            raise HTTPException(409, "策略未通過組合風控檢查")
                    elif action in ("step", "flatten"):
                        if action == "step" and (body.get("game") != self.game or
                                                 type(body.get("step_count")) is not int or
                                                 body["step_count"] != view["step_count"]):
                            raise HTTPException(409, "本局進度已變更，請重新讀取帳戶")
                        if action == "step" and view["daily_locked"]:
                            raise HTTPException(409, "日損保護中，請確認持倉已全平並等候台北換日")
                        if view["complete"] or view["account"]["killed"]:
                            raise HTTPException(409, "本局已結束")
                        if action == "flatten" and body.get("confirm") != "本機全平":
                            raise HTTPException(422, "請確認本機全平")
                        result = engine.step_rebalance(1) if action == "step" else engine.emergency_flatten_all()
                        if not result["ok"]:
                            raise HTTPException(409, result.get("message", "請核對帳戶狀態"))
                    else:
                        raise HTTPException(404)
                return self.view()
            except (sqlite3.Error, OSError, ValueError):
                self.failed = True
                raise HTTPException(503, FAILURE) from None


class TrialEngine(LitePaperEngine):
    """An existing game must never enter the legacy upgrade/reset code."""

    def __init__(self, *, identity, fresh=False, archived=False, **kwargs):
        self.archived = archived
        self.identity = identity
        self.binding = {k: identity[k] for k in ("game", "sample")}
        self.fresh = fresh
        super().__init__(**kwargs)

    @contextmanager
    def _connect(self):
        if self.fresh:
            with super()._connect() as conn:
                yield conn
            return
        require(self.identity["file"] == file_id(self.db_path))
        # Never create, migrate or enable WAL on an existing file. An in-place
        # overwrite can retain the file ID, so check the WAL header and binding too.
        with self.db_path.open("rb") as stream:
            header = stream.read(20)
        require(header[:16] == b"SQLite format 3\0" and header[18:20] == b"\x02\x02")
        mode = "ro" if self.archived else "rw"
        conn = sqlite3.connect(self.db_path.as_uri() + "?mode=" + mode, uri=True, timeout=15)
        try:
            conn.row_factory = sqlite3.Row
            with conn:
                self.control(conn)
                yield conn
        finally:
            conn.close()

    def _init_db(self):
        if self.fresh:
            super()._init_db()

    def _ensure_initialized(self):
        with self._connect() as conn:
            if self.fresh:
                from catos_lite.config import LitePortfolioConfig
                self._reset_conn(conn, LitePortfolioConfig())
                self._kv_set(conn, "trial", self.binding)
                self._kv_set(conn, "demo", {"status": "new"})
                self._kv_set(conn, "stop", {"stopped": False, "stop_id": None})
            self.control(conn)

    def control(self, conn):
        require(self._kv_get(conn, "trial") == self.binding and self._kv_get(conn, "initialized") is True)
        require(self._kv_get(conn, "paper_market") is not None)
        state = self._kv_get(conn, "stop")
        require(isinstance(state, dict) and type(state.get("stopped")) is bool and "stop_id" in state)
        if state["stopped"]:
            require(isinstance(state["stop_id"], str) and re.fullmatch("[0-9a-f]{32}", state["stop_id"]))
        else:
            require(state["stop_id"] is None)
        return state

    def set_stop(self, action, body):
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            state = self.control(conn)
            if action == "stop":
                state = {"stopped": True, "stop_id": uuid4().hex, "reason": "手動停止",
                         "stopped_at": datetime.now(UTC).isoformat()}
            else:
                if not state["stopped"] or body.get("stop_id") != state["stop_id"]:
                    raise HTTPException(409, "停止編號已變更，請重新整理並再次確認")
                if body.get("confirm") != "解除停止" or not all(
                    isinstance(body.get(k), str) and body[k].strip() for k in ("reason", "request_id")
                ):
                    raise HTTPException(422, "請填寫解除原因及確認字")
                self._log_event(conn, "info", "resume", "解除手動停止",
                                {k: body[k] for k in ("stop_id", "request_id", "reason")})
                state = {"stopped": False, "stop_id": None}
            self._kv_set(conn, "stop", state)


def mount_paper(app, trial):
    @app.get("/api/paper")
    def paper():
        return trial.perform("view", {})

    @app.get("/api/paper/history/{game}")
    def history(game: str):
        return trial.archive(game)

    @app.post("/api/paper/{action}")
    def command(request: Request, action: str, body: dict):
        if request.headers.get("origin", str(request.base_url).rstrip("/")) != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "origin_mismatch")
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise HTTPException(415)
        return trial.perform(action, body)
