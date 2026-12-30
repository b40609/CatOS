"""One immutable, process-local Demo connection per V2 workspace."""
from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException, Request

from .okx_demo_client import OkxDemoBroker
from .okx_demo_types import DemoBrokerError, DemoCredentials


async def read_demo_credentials(request: Request) -> DemoCredentials:
    # No Pydantic body validation: validation errors can echo the supplied value.
    if (request.url.hostname != "127.0.0.1" or request.headers.get("origin") != f"http://{request.url.netloc}"
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"):
        raise HTTPException(403, "請在本機 CatOS 面板連線。")
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "格式錯誤。")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 4096:
            raise HTTPException(413, "輸入過長。")
        body.extend(chunk)
    try:
        data = json.loads(body)
        if not isinstance(data, dict) or set(data) != {"api_key", "secret", "passphrase"}:
            raise ValueError
        if not all(isinstance(v, str) and 0 < len(v) <= 512 for v in data.values()):
            raise ValueError
        return DemoCredentials(**data)
    except (ValueError, DemoBrokerError, RecursionError):
        raise HTTPException(400, "請檢查三個欄位，不可包含空白。") from None


class DemoSession:
    BINDING = "v2_demo_uid_digest"
    _credentials: DemoCredentials | None = None
    _digest = ""
    suffix = ""
    account_known = False

    def __init__(self, *, trial: bool = False):
        self.trial = trial
        self.trading = False  # explicit start succeeded in this process

    @property
    def ready(self) -> bool:
        return self._credentials is not None

    def require_credentials(self) -> DemoCredentials:
        if self._credentials is None:
            raise DemoBrokerError("請先到帳戶總覽的「OKX 模擬」連線。")
        return self._credentials

    def verify(self, config: dict[str, Any]) -> None:
        permissions = {p.strip().lower() for p in config["perm"].split(",")}
        if not config["uid_digest"] or (self._digest and config["uid_digest"] != self._digest):
            raise DemoBrokerError("無法核對原模擬帳戶。")
        if config["acctLv"] != "2" or config["posMode"] != "net_mode":
            raise DemoBrokerError("請使用單幣種保證金、單向持倉的模擬帳戶。")
        if "withdraw" in permissions or not permissions.intersection({"read_only", "read", "trade"}):
            raise DemoBrokerError("請使用僅開讀取權限的模擬金鑰，不可開提幣。")

    def bind(self, credentials: DemoCredentials, runtime: Any) -> None:
        # Caller holds the same execution lock as instance start/stop.
        if self.ready:
            raise HTTPException(409, "本次服務已連線，不能更換帳戶。")
        store = runtime.demo_store
        bound = store.kv_get(self.BINDING)
        if bound is None and store.has_unbound_state():
            raise HTTPException(409, "既有帳本無法確認帳戶，請沿用原安裝與明確指定的金鑰檔。")
        try:
            config = OkxDemoBroker(credentials, sender=runtime.demo_sender, memory_session=True).get_account_config()
        except Exception:
            raise HTTPException(400, "無法驗證模擬帳戶，請確認模擬盤金鑰及網路。") from None
        try:
            self.verify(config)
        except DemoBrokerError as exc:
            raise HTTPException(400, str(exc)) from None
        if bound is not None and bound != config["uid_digest"]:
            raise HTTPException(409, "帳戶與此安裝的帳本不符，請使用原模擬帳戶。")
        if bound is None:
            store.kv_set(self.BINDING, config["uid_digest"])
        self._digest = config["uid_digest"]
        self.suffix = config["uid"]
        self._credentials = credentials
