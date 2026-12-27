"""Authenticated Chutumao relay. The shop bearer never leaves the gateway."""

import os
from collections.abc import AsyncIterator

import anyio
import httpx
from fastapi import Request
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from .errors import GatewayError

DEFAULT_URL = "http://127.0.0.1:18090"
TOTAL_TIMEOUT = 65.0  # Headless owns the 60 s budget. Allow time for the tunnel and final frame.
CAPABILITIES_TIMEOUT = 4.0
MAX_BODY_BYTES = 1_048_576
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
RESPONSE_HEADERS = (
    "content-type", "content-encoding", "cache-control", "retry-after",
    "x-request-id", "x-ctm-operation", "x-ctm-session",
)


class _HeadlessStream(StreamingResponse):
    def __init__(self, upstream: httpx.Response, deadline: float):
        self.upstream = upstream
        self.deadline = deadline
        headers = {k: upstream.headers[k] for k in RESPONSE_HEADERS if k in upstream.headers}
        headers.setdefault("cache-control", "no-store")
        headers["x-accel-buffering"] = "no"
        body = upstream.aiter_bytes() if upstream.is_stream_consumed else upstream.aiter_raw()
        super().__init__(body, status_code=upstream.status_code, headers=headers)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            # A per-read timeout alone would allow a trickle of data to run forever.
            with anyio.fail_after(max(0, self.deadline - anyio.current_time())):
                await super().__call__(scope, receive, send)
        except (TimeoutError, httpx.HTTPError):
            # Headers already sent. Abort without synthesizing a successful SSE ending.
            raise RuntimeError("Headless stream interrupted") from None
        finally:
            with anyio.CancelScope(shield=True):
                await self.upstream.aclose()


def _check_content_length(request: Request) -> None:
    for value in request.headers.getlist("content-length"):
        value = value.strip()
        if not value.isascii() or not value.isdecimal():
            raise GatewayError(400, "Invalid Content-Length")
        # Bound integer conversion even for a very long decimal header.
        digits = value.lstrip("0") or "0"
        if len(digits) > len(str(MAX_BODY_BYTES)) or int(digits) > MAX_BODY_BYTES:
            raise GatewayError(413, "Chutumao request exceeds 1 MiB")


async def _limited_body(request: Request) -> AsyncIterator[bytes]:
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_BODY_BYTES:
            raise GatewayError(413, "Chutumao request exceeds 1 MiB")
        yield chunk


async def forward(request: Request, path: str) -> StreamingResponse:
    if os.getenv("CHUTUMAO_ENABLED", "").strip().lower() not in {"true", "1", "yes", "on"}:
        raise GatewayError(503, "Chutumao is disabled")
    # CDR has its own service identity. Never promote a shop credential or
    # forward the short-lived task header to legacy operations.
    cdr = request.method == "POST" and request.headers.getlist("x-ctm-operation") == ["cdr"]
    credential = "CHUTUMAO_CDR_TOKEN" if cdr else "CHUTUMAO_GATEWAY_TOKEN"
    token = os.getenv(credential, "").strip()
    if not token or any(not 33 <= ord(c) <= 126 for c in token):
        raise GatewayError(503, "Chutumao credential unavailable")

    base = os.getenv("CHUTUMAO_HEADLESS_URL", DEFAULT_URL).strip().rstrip("/")
    try:
        url = httpx.URL(base)
        host = url.host
    except (httpx.InvalidURL, UnicodeError):
        raise GatewayError(503, "Invalid headless URL") from None
    if (
        url.scheme not in ("http", "https")
        or not host
        or (url.scheme == "http" and host not in LOOPBACK_HOSTS)
        or url.userinfo
        or "@" in base.partition("://")[2].partition("/")[0]
        or "?" in base
        or "#" in base
    ):
        raise GatewayError(503, "Invalid headless URL")

    post = request.method == "POST"
    timeout = TOTAL_TIMEOUT if post else CAPABILITIES_TIMEOUT
    if post:
        _check_content_length(request)
    # Preserve duplicates so headless can reject ambiguous operation/request IDs.
    headers = [
        (k, v) for k, v in request.headers.raw
        if k.lower() in (b"x-request-id", b"x-ctm-operation", b"x-ctm-session", b"content-type")
        or (cdr and k.lower() == b"x-ctm-task")
    ]
    headers.extend([
        (b"authorization", b"Bearer " + token.encode("ascii")),
        (b"accept", b"text/event-stream" if post else b"application/json"),
        (b"accept-encoding", b"identity"),
    ])
    client = request.app.state.chutumao_client
    outbound = client.build_request(
        request.method, base + path, headers=headers,
        content=_limited_body(request) if post else None,
        timeout=httpx.Timeout(timeout, connect=2.0),
    )
    outbound.headers.pop("cookie", None)
    deadline = anyio.current_time() + timeout
    try:
        with anyio.fail_after(timeout):
            upstream = await client.send(outbound, stream=True, follow_redirects=False)
    except (TimeoutError, httpx.TimeoutException):
        raise GatewayError(504, "Headless request timed out") from None
    except httpx.HTTPError:
        # Only the length check and byte counter can establish an oversized body.
        raise GatewayError(502, "Headless service unavailable") from None
    return _HeadlessStream(upstream, deadline)
