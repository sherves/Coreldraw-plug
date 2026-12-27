"""FastAPI entry point for the overseas, loopback-only image gateway."""

import asyncio
import hashlib
import hmac
import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import anyio
import httpx
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import ValidationError

from . import chutumao, codex_sub_adapter, codex_v2, nanobanana_adapter
from .config import Settings
from .errors import GatewayError
from .image_formats import cache_encoded_image
from .models import GenerateRequest
from .stream_cache import EXTENSIONS, OpenImage, StreamCache, range_response

BEARER = HTTPBearer(auto_error=False)
TOKEN_HASH = re.compile(r"[a-fA-F0-9]{64}")
MAX_GENERATION_REQUEST_BYTES = 64 * 1024


def revoked_hashes(path: Path) -> set[bytes]:
    try:
        with path.open("rb") as file:
            data = file.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError
        values = json.loads(data)
        if not isinstance(values, list) or any(
            not isinstance(value, str) or not TOKEN_HASH.fullmatch(value) for value in values
        ):
            raise ValueError
        return {bytes.fromhex(value) for value in values}
    except (OSError, ValueError, RecursionError):
        raise GatewayError(503, "Shop credential configuration is unavailable") from None


def is_digest_authorized(application: FastAPI, digest: bytes) -> bool:
    allowed = False
    for configured in application.state.shop_token_hashes:
        allowed |= hmac.compare_digest(digest, configured)
    if not allowed:
        return False
    path = application.state.settings.shop_revoked_token_hashes_file
    if path is None:
        return True
    try:
        return digest not in revoked_hashes(path)
    except GatewayError:
        return False


async def require_shop_token(
    request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(BEARER),
) -> None:
    if credentials is not None:
        digest = hashlib.sha256(credentials.credentials.encode()).digest()
        allowed = False
        for configured in request.app.state.shop_token_hashes:
            allowed |= hmac.compare_digest(digest, configured)
        if allowed:
            path = request.app.state.settings.shop_revoked_token_hashes_file
            if path is None or digest not in await anyio.to_thread.run_sync(revoked_hashes, path):
                return
    raise HTTPException(401, "Invalid or missing shop token", headers={"WWW-Authenticate": "Bearer"})


async def require_codex_v2_owner(
    request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(BEARER),
) -> str:
    if getattr(request.app.state, "codex_v2", None) is None:
        raise codex_v2.CodexV2Error(404, "not_found")
    if credentials is not None and credentials.credentials:
        digest = hashlib.sha256(credentials.credentials.encode()).digest()
        allowed = False
        for configured in request.app.state.shop_token_hashes:
            allowed |= hmac.compare_digest(digest, configured)
        if allowed:
            path = request.app.state.settings.shop_revoked_token_hashes_file
            if path is None or digest not in await anyio.to_thread.run_sync(revoked_hashes, path):
                return digest.hex()
    raise codex_v2.CodexV2Error(401, "unauthorized")


async def read_download(cache_id: str, request: Request) -> AsyncIterator[OpenImage]:
    # Request-scoped dependency keeps the file pinned through the streaming response.
    async with request.app.state.cache.open(cache_id) as image:
        yield image


async def cancel_on_disconnect(request: Request, scope: anyio.CancelScope) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass
    scope.cancel()


def create_app(
    settings: Settings | None = None, *, transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        config = settings if settings is not None else Settings()
        cache = StreamCache(config.cache_dir, config.cache_max_bytes)
        await cache.start()
        try:
            async with httpx.AsyncClient(
                transport=transport, timeout=None, trust_env=False, follow_redirects=False,
                limits=httpx.Limits(max_connections=12, max_keepalive_connections=6),
                headers={"Accept-Encoding": "identity"},
            ) as client, httpx.AsyncClient(transport=transport, trust_env=False) as headless:
                application.state.settings = config
                application.state.chutumao_client = headless
                application.state.shop_token_hashes = tuple(
                    hashlib.sha256(token.get_secret_value().encode()).digest()
                    for token in config.shop_tokens
                )
                application.state.cache = cache
                application.state.codex = codex_sub_adapter.CodexSubscriptionAdapter(
                    config, client, cache,
                )
                application.state.nanobanana = nanobanana_adapter.NanoBananaAdapter(
                    config, client, cache,
                )
                v2_bearer = config.codex_v2_bridge_bearer
                v2_active = bool(config.codex_v2_enabled and v2_bearer and v2_bearer.get_secret_value().strip())
                if v2_active and application.state.codex.enabled:
                    raise RuntimeError("Cannot enable legacy v1 codex adapter and codex_v2 simultaneously")
                v2_service: codex_v2.CodexV2Service | None = None
                if v2_active:
                    v2_service = codex_v2.CodexV2Service(
                        config,
                        client,
                        cache,
                        lambda owner_hex: is_digest_authorized(application, bytes.fromhex(owner_hex)),
                    )
                    v2_service.start()
                application.state.codex_v2 = v2_service
                cleaner = asyncio.create_task(cache.cleanup_loop(), name="image-cache-cleanup")
                try:
                    yield
                finally:
                    if v2_service is not None:
                        await v2_service.stop()
                    cleaner.cancel()
                    with suppress(asyncio.CancelledError):
                        await cleaner
        finally:
            await cache.close()

    application = FastAPI(
        title="CDR Overseas Image Gateway", lifespan=lifespan, docs_url=None,
        redoc_url=None, openapi_url=None,
    )
    business = [Depends(require_shop_token)]

    @application.exception_handler(GatewayError)
    async def gateway_error(_request: Request, error: GatewayError) -> JSONResponse:
        return JSONResponse({"detail": error.detail}, status_code=error.status)

    @application.exception_handler(codex_v2.CodexV2Error)
    async def codex_v2_error(request: Request, error: codex_v2.CodexV2Error) -> JSONResponse:
        response = JSONResponse(
            {"code": error.code},
            status_code=error.status,
            headers={"Cache-Control": "no-store"},
        )
        if (
            request.method == "POST"
            and request.url.path == codex_v2.PREFIX + "/jobs"
            and error.status in (401, 413, 422, 429, 503)
        ):
            response.headers["X-CDR-Submission"] = "not-submitted"
        return response

    application.include_router(codex_v2.build_router(require_codex_v2_owner))

    @application.get("/healthz")
    async def health():
        return {"status": "ok"}

    @application.get("/api/v1/capabilities", dependencies=business)
    async def capabilities():
        return JSONResponse({
            "codex": {**codex_sub_adapter.CAPABILITIES, "enabled": application.state.codex.enabled},
            "nanobanana": {**nanobanana_adapter.CAPABILITIES, "enabled": application.state.nanobanana.enabled},
        }, headers={"Cache-Control": "no-store"})

    @application.get("/api/v1/chutumao/capabilities", dependencies=business)
    async def chutumao_capabilities(request: Request):
        return await chutumao.forward(request, "/v1/chutumao/capabilities")

    @application.post("/api/v1/chutumao/responses", dependencies=business)
    async def chutumao_responses(request: Request):
        return await chutumao.forward(request, "/v1/responses")

    @application.post("/api/v1/source", dependencies=business, status_code=201)
    async def upload_source(request: Request):
        media_type = request.headers.get("Content-Type", "").partition(";")[0].strip().lower()
        if media_type not in EXTENSIONS:
            raise GatewayError(415, "Upload PNG, JPEG or WebP bytes")
        limit = request.app.state.settings.source_max_bytes

        async def limited_chunks() -> AsyncIterator[bytes]:
            total = 0
            async for chunk in request.stream():
                total += len(chunk)
                if total > limit:
                    raise GatewayError(413, "Source image exceeds the upload size limit")
                yield chunk

        entry = await cache_encoded_image(
            request.app.state.cache, limited_chunks(), client_media_type=media_type,
        )
        return entry.download_info()

    @application.post("/api/v1/generate", dependencies=business)
    async def generate(request: Request):
        payload = bytearray()
        async for chunk in request.stream():
            if len(payload) + len(chunk) > MAX_GENERATION_REQUEST_BYTES:
                raise GatewayError(413, "Generation request is too large")
            payload.extend(chunk)
        try:
            job = GenerateRequest.model_validate_json(payload)
        except ValidationError:
            raise GatewayError(422, "Invalid generation parameters") from None
        if job.operation == "generate" and not job.prompt:
            raise GatewayError(400, "A prompt is required for generation")

        adapter = request.app.state.codex if job.channel == "codex" else request.app.state.nanobanana
        if not adapter.enabled:
            return JSONResponse({"detail": "Generation channel is disabled"}, status_code=503,
                                headers={"X-CDR-Submission": "not-submitted", "Cache-Control": "no-store"})
        async with request.app.state.cache.generation_batch() as entries:
            with anyio.CancelScope() as connection:
                watcher = asyncio.create_task(cancel_on_disconnect(request, connection))
                try:
                    entries.extend(await adapter.generate(job))
                finally:
                    watcher.cancel()
                    with anyio.CancelScope(shield=True), suppress(asyncio.CancelledError):
                        await watcher
            if connection.cancel_called:
                raise GatewayError(499, "Client disconnected")
            return {"channel": job.channel, "images": [entry.download_info() for entry in entries]}

    @application.get("/api/v1/download/{cache_id}", dependencies=business)
    async def download(request: Request, image: OpenImage = Depends(read_download)):
        values = request.headers.getlist("Range")
        return range_response(image, ",".join(values) if values else None)

    return application


app = create_app()


def run() -> None:
    settings = Settings()
    # Strictly loopback only. Never bind this gateway to 0.0.0.0.
    uvicorn.run(
        create_app(settings), host="127.0.0.1", port=settings.gateway_port,
        workers=1, access_log=False,
    )


if __name__ == "__main__":
    run()
