"""Shared stateless OKX Demo primitives used by both ``catos`` and ``catos_lite``.

Depends strictly on the Python standard library (zero imports from ``catos.*`` or
``catos_lite.*`` and zero I/O at import time) to keep module dependencies acyclic.
Every error raised here omits raw file contents, credential values, and headers.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import http.client
import json
import re
import ssl
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Protocol

DEMO_HOST = "openapi.okx.com"
SIMULATED_HEADER: tuple[str, str] = ("x-simulated-trading", "1")
MAX_BODY = 2_000_000
MAX_CREDENTIAL_FILE_BYTES = 16_384
REQUIRED_CREDENTIAL_FIELDS = frozenset(("api_key", "secret", "passphrase"))


def demo_swap_units(inst_id: str, row: dict) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """Return base units per contract, size step, minimum size and price tick for both Demo engines."""
    if (not isinstance(row, dict) or not re.fullmatch(r"[A-Z0-9]+-USDT-SWAP", inst_id)
            or row.get("instId") != inst_id or row.get("instType") != "SWAP"
            or row.get("ctType") != "linear" or row.get("settleCcy") != "USDT"
            or row.get("ctValCcy") != inst_id.split("-")[0]):
        raise ValueError("不支援或不完整的 USDT 永續合約規格。")
    try:
        value, mult, lot, minimum, tick = (
            Decimal(str(row.get(field))) for field in ("ctVal", "ctMult", "lotSz", "minSz", "tickSz")
        )
    except InvalidOperation:
        raise ValueError("合約面值、乘數或精度缺失。") from None
    if not all(n.is_finite() and n > 0 for n in (value, mult, lot, minimum, tick)) or mult != 1:
        raise ValueError("不支援的合約面值、乘數或精度。")
    return value, lot, minimum, tick


_CRED_LABELS: dict[str, str] = {
    "apikey": "api_key",
    "okxapikey": "api_key",
    "secret": "secret",
    "secretkey": "secret",
    "apisecret": "secret",
    "okxsecretkey": "secret",
    "passphrase": "passphrase",
    "apipassphrase": "passphrase",
    "okxpassphrase": "passphrase",
}
_CRED_LINE_RE = re.compile(r"\s*([^:=：]+?)\s*[:=：]\s*(.+?)\s*$")


class CredentialParseError(ValueError):
    """Sanitized credential parsing failure carrying a reason code and file metadata only."""

    def __init__(self, code: str, *, path: Path | str | None = None, index: int | None = None) -> None:
        self.code = code
        self.path = Path(path) if path is not None else None
        self.index = index
        suffix = f" (set {index})" if index is not None else ""
        target = f": {self.path.name}" if self.path is not None else ""
        super().__init__(f"{code}{suffix}{target}")


def validate_credential_fields(api_key: str, secret: str, passphrase: str) -> None:
    """Ensure api_key, secret, and passphrase are non-empty printable ASCII strings without spaces."""
    for value in (api_key, secret, passphrase):
        if type(value) is not str or not (1 <= len(value) <= 512) or any(not (33 <= ord(c) <= 126) for c in value):
            raise CredentialParseError("invalid_field_format")


def decode_credential_bytes(raw_bytes: bytes, path: Path) -> str:
    """Validate file size and decode UTF-8 (with optional BOM) or UTF-16 credential bytes."""
    if len(raw_bytes) > MAX_CREDENTIAL_FILE_BYTES:
        raise CredentialParseError("file_too_large", path=path)
    try:
        if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
            return raw_bytes.decode("utf-16")
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CredentialParseError("bad_encoding", path=path) from None


def parse_text_credential_dicts(text: str, path: Path) -> list[dict[str, str]]:
    """Parse labelled multi-set credential text (any field order; repeated field starts a new set)."""
    sets: list[dict[str, str]] = []
    for line in text.splitlines():
        matched = _CRED_LINE_RE.match(line)
        if not matched:
            continue
        field = _CRED_LABELS.get(re.sub(r"[ _-]", "", matched.group(1)).lower())
        if field is None:
            continue
        value = matched.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if not sets or field in sets[-1]:
            sets.append({})
        sets[-1][field] = value
    if not sets:
        raise CredentialParseError("text_missing_apikey", path=path)
    for index, entry in enumerate(sets, 1):
        if set(entry) != REQUIRED_CREDENTIAL_FIELDS:
            raise CredentialParseError("text_incomplete_set", path=path, index=index)
    return [
        {"api_key": e["api_key"], "secret": e["secret"], "passphrase": e["passphrase"]}
        for e in sets
    ]


def parse_json_credential_dicts(raw_bytes: bytes | str, path: Path) -> list[dict[str, str]]:
    """Parse exact 3-field JSON credential object from raw bytes or decoded text."""
    text = decode_credential_bytes(raw_bytes, path) if isinstance(raw_bytes, bytes) else raw_bytes
    try:
        obj = json.loads(text)
    except ValueError:
        raise CredentialParseError("invalid_json", path=path) from None
    if not isinstance(obj, dict) or set(obj) != REQUIRED_CREDENTIAL_FIELDS:
        raise CredentialParseError("json_missing_fields", path=path)
    return [{"api_key": obj["api_key"], "secret": obj["secret"], "passphrase": obj["passphrase"]}]


def parse_credential_bytes(raw_bytes: bytes, path: Path) -> list[dict[str, str]]:
    """Decode raw credential file bytes and dispatch to JSON or labelled text parser."""
    text = decode_credential_bytes(raw_bytes, path)
    if text.lstrip().startswith("{"):
        return parse_json_credential_dicts(text, path)
    return parse_text_credential_dicts(text, path)


def desktop_key_hint() -> str:
    """Extra sentence for "no key file" errors: the desktop OKX_API.txt stopped being read on 2026-12-22.

    Existence check only; the file is never opened.
    """
    if (Path.home() / "Desktop" / "OKX_API.txt").exists():
        return "；桌面的 OKX_API.txt 已不再讀取，請自己把它搬到 ~/.catos/okx-demo.json（內容不用改）"
    return ""


def iso_stamp(ms: int) -> str:
    """Format epoch milliseconds as OKX ISO-8601 UTC timestamp (``YYYY-MM-DDTHH:MM:SS.sssZ``)."""
    return datetime.fromtimestamp(ms / 1000, tz=UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def sign_okx(secret: str, timestamp: str, method: str, target: str, body: str) -> str:
    """Compute base64-encoded OKX REST v5 HMAC-SHA256 signature."""
    digest = hmac.new(
        secret.encode("ascii"),
        (timestamp + method + target + body).encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode("ascii")


class _ResponseTooLarge(Exception):
    """Internal sentinel separating body-limit aborts from untrusted transport exceptions."""


class HttpSender(Protocol):
    def send(self, method: str, target: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
        """Execute one HTTP request without retry or redirect."""


class DirectHttpsSender:
    """Direct TLS connection to fixed OKX Demo host (no env proxy, no cookies, simulated header enforced)."""

    def __init__(
        self,
        *,
        timeout: float = 12.0,
        max_body: int = MAX_BODY,
        error_cls: type[Exception] = ValueError,
        too_large_msg: str = "OKX Demo 回應超過大小上限，已中止",
        conn_fail_prefix: str = "連線 OKX Demo 失敗",
    ) -> None:
        self.timeout = timeout
        self.max_body = max_body
        self._error_cls = error_cls
        self._too_large_msg = too_large_msg
        self._conn_fail_prefix = conn_fail_prefix

    def send(self, method: str, target: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
        req_headers = {k: v for k, v in headers.items() if k.lower() != SIMULATED_HEADER[0]}
        req_headers[SIMULATED_HEADER[0]] = SIMULATED_HEADER[1]
        too_large = False
        try:
            conn = http.client.HTTPSConnection(
                DEMO_HOST, 443, timeout=self.timeout, context=ssl.create_default_context()
            )
            try:
                conn.request(method, target, body=body or None, headers=req_headers)
                resp = conn.getresponse()
                data = resp.read(self.max_body + 1)
                if len(data) > self.max_body:
                    too_large = True
                    raise _ResponseTooLarge()
                return resp.status, data
            finally:
                if too_large:
                    with contextlib.suppress(Exception):
                        conn.close()
                else:
                    conn.close()
        except _ResponseTooLarge:
            raise self._error_cls(self._too_large_msg) from None
        except Exception as exc:  # noqa: BLE001 - security boundary: strip raw transport message
            # Omit underlying exception message so raw headers or secrets can never leak.
            raise self._error_cls(f"{self._conn_fail_prefix}（{type(exc).__name__}）") from None
