"""Request logging for the API.

Each request is logged twice: when it reaches the server, and when it has been
answered, with its path params, query params, JSON body, status and duration.

Secrets are masked by field name. Headers are not logged, and a body that is not
JSON is logged by size only, since there is no field name to mask by.

A plain ASGI middleware, not BaseHTTPMiddleware: it watches the body go past
instead of reading it itself, so the endpoint receives it untouched.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any
from urllib.parse import parse_qsl

logger = logging.getLogger("shopai.requests")

# uvicorn configures only its own loggers, so without a handler of its own this
# one would print nothing.
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

# A field whose name contains one of these is masked.
_SECRET_NAMES = ("token", "password", "secret", "authorization", "apikey", "api_key")

_MAX_BODY_BYTES = 64 * 1024
_MAX_LOGGED_CHARS = 2000


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: "***" if item and any(s in str(key).lower() for s in _SECRET_NAMES)
            else _redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def _render(value: Any) -> str:
    text = json.dumps(_redact(value), ensure_ascii=False, default=str)
    if len(text) > _MAX_LOGGED_CHARS:
        return text[:_MAX_LOGGED_CHARS] + "…(truncated)"
    return text


def _render_body(body: bytes, size: int) -> str:
    if not size:
        return "-"
    if size > _MAX_BODY_BYTES:
        return f"<{size} bytes, too large to log>"
    try:
        parsed = json.loads(body)
    except (ValueError, RecursionError):
        return f"<{size} bytes, not JSON>"
    # A bare string has no field names to mask by.
    if not isinstance(parsed, (dict, list)):
        return f"<{size} bytes, not a JSON object>"
    return _render(parsed)


class RequestLoggingMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method, path = scope["method"], scope["path"]
        client = scope.get("client")
        caller = client[0] if client else "-"
        started = time.perf_counter()
        body = bytearray()
        size = 0
        status = 500  # what the client gets if the app raises before replying

        async def _receive():
            nonlocal size
            message = await receive()
            if message["type"] == "http.request":
                chunk = message.get("body", b"")
                size += len(chunk)
                if size <= _MAX_BODY_BYTES:
                    body.extend(chunk)
            return message

        async def _send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        logger.info("--> %s %s from %s", method, path, caller)
        try:
            await self.app(scope, _receive, _send)
        finally:
            # path_params are only known once the router has run.
            query = dict(parse_qsl(scope.get("query_string", b"").decode("latin-1")))
            logger.info(
                "<-- %s %s %s %.1fms path_params=%s query=%s body=%s",
                method, path, status, (time.perf_counter() - started) * 1000,
                _render(scope.get("path_params", {})),
                _render(query),
                _render_body(bytes(body), size),
            )
