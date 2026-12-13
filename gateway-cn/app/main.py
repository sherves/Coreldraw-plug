"""FastAPI factory for the loopback-only China gateway."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import re
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal, get_args
from uuid import UUID

import anyio
import httpx
from argon2 import PasswordHasher, Type, extract_parameters
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .dreamina_oss import (
    LOCAL_EXECUTOR, DreaminaOssBusy, DreaminaOssConfig, DreaminaOssNotSubmitted, DreaminaOssRejected,
    DreaminaOssService,
)
from .dreamina_service import DreaminaError, DreaminaService, DreaminaTimeout
from .jimeng_images import DEFAULT_MODEL, MODELS, Quotes
from .sub_vault import (
    DEFAULT_ITERATIONS,
    MAX_ITERATIONS,
    MAX_PAYLOAD_BYTES,
    MAX_SOURCE_BYTES,
    MIN_ITERATIONS,
    SubscriptionError,
    encrypt_subscription,
    parse_subscription,
    valid_dns_name,
)

DEFAULT_GENERATE_ARGS = (
    "text2image", "--prompt={prompt}", "--ratio={aspect_ratio}", "--submit_poll=120",
)
STAFF_TOKEN = re.compile(r"[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]")
STAFF_DIGEST = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
NO_AUTH = {"WWW-Authenticate": "Bearer"}
BODY_LIMITS = {
    ("POST", "/api/v1/jimeng/generate"): 24 * 1024,
    ("POST", "/api/v1/jimeng/quote"): 24 * 1024,
    ("PUT", "/api/v1/admin/subscription-source"): MAX_SOURCE_BYTES,
    ("PUT", "/api/v1/admin/staff-tokens"): 16 * 1024,
}


class Environment(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GATEWAY_CN_")
    config: Path = Path("config.json")


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class SubscriptionSource(InputModel):
    inline: str | None = Field(default=None, min_length=1, max_length=MAX_SOURCE_BYTES, repr=False)
    url: HttpUrl | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def check_source(self) -> SubscriptionSource:
        if (self.inline is None) == (self.url is None):
            raise ValueError("configure exactly one subscription source")
        if self.url is not None and (
            self.url.scheme != "https"
            or self.url.username is not None
            or self.url.password is not None
            or self.url.fragment is not None
        ):
            raise ValueError("subscription source requires HTTPS without userinfo or fragment")
        return self


class StaffTokens(InputModel):
    staff_token_sha256: list[STAFF_DIGEST] = Field(max_length=128, repr=False)


class GatewayConfig(StaffTokens):
    admin_password_hash: str = Field(min_length=1, max_length=512, repr=False)
    shop_uuid: UUID
    subscription_source: SubscriptionSource
    subscription_hosts: list[str] = Field(default_factory=list, max_length=16)
    pbkdf2_iterations: int = Field(default=DEFAULT_ITERATIONS, ge=MIN_ITERATIONS, le=MAX_ITERATIONS)
    dreamina_executable: str = Field(default="dreamina", min_length=1)
    dreamina_generate_args: tuple[str, ...] = DEFAULT_GENERATE_ARGS
    dreamina_credit_args: tuple[str, ...] | None = None
    dreamina_timeout_seconds: float = Field(default=150, gt=0, le=360)
    dreamina_max_concurrent: int = Field(default=1, ge=1, le=4)
    dreamina_oss_executor: DreaminaOssConfig | None = None
    credit_cache_seconds: int = Field(default=60, ge=0, le=600)

    @model_validator(mode="after")
    def check_config(self) -> GatewayConfig:
        try:
            parameters = extract_parameters(self.admin_password_hash)
        except (InvalidHashError, ValueError):
            raise ValueError("invalid Argon2id hash") from None
        if parameters.type is not Type.ID:
            raise ValueError("admin password requires an Argon2id hash")
        if not all(valid_dns_name(host) and host == host.lower() for host in self.subscription_hosts):
            raise ValueError("invalid subscription host allowlist")
        if not self.dreamina_generate_args or not any(
            "{prompt}" in arg for arg in self.dreamina_generate_args
        ):
            raise ValueError("Dreamina command requires a prompt placeholder")
        check_source_host(self.subscription_source, self.subscription_hosts)
        return self


class Reference(InputModel):
    has_face: bool = Field(strict=True)


AspectRatio = Literal["1:1", "4:3", "3:4", "16:9", "9:16", "3:2", "2:3", "21:9"]


class GenerateRequest(InputModel):
    prompt: str = Field(min_length=1, max_length=2000, pattern=r"^[^\x00]+$")
    aspect_ratio: AspectRatio = "1:1"
    ref: Reference | None = None
    n: int = Field(1, strict=True)
    model: str | None = Field(None, max_length=64)
    quote_id: str | None = Field(None, pattern=r"^[a-f0-9]{48}$")
    max_credits: int | None = Field(None, strict=True, ge=0, le=1_000_000)

    def binding(self) -> bytes:
        return self.model_dump_json(exclude={"quote_id", "max_credits"}).encode()

    @field_validator("n")
    @classmethod
    def validate_count(cls, value: int) -> int:
        if value not in (1, 2, 4):
            raise ValueError("n must be 1, 2 or 4")
        return value


class TextBodyMiddleware:
    """Limit body size and accept only JSON on routes that take input."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def no_store(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [
                    (name, value) for name, value in message.get("headers", [])
                    if name.lower() != b"cache-control"
                ] + [(b"cache-control", b"no-store")]
            await send(message)

        limit = BODY_LIMITS.get((scope["method"], scope["path"]))
        if limit is None:
            await self.app(scope, receive, no_store)
            return
        headers = dict(scope["headers"])
        media = headers.get(b"content-type", b"").split(b";", 1)[0].strip().lower()
        encoding = headers.get(b"content-encoding", b"identity").lower()
        if media != b"application/json" or encoding != b"identity":
            await JSONResponse({"detail": "JSON text required"}, status_code=415)(
                scope, receive, no_store
            )
            return
        body: bytearray | None = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > limit:
                await JSONResponse({"detail": "request body too large"}, status_code=413)(
                    scope, receive, no_store
                )
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        async def replay() -> Message:
            nonlocal body
            if body is None:
                return await receive()
            message = {"type": "http.request", "body": bytes(body)}
            body = None
            return message

        await self.app(scope, replay, no_store)


async def wait_for_disconnect(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass


def check_source_host(source: SubscriptionSource, allowed_hosts: list[str]) -> None:
    if source.url is not None and source.url.host not in allowed_hosts:
        raise ValueError("subscription URL host is not approved")


async def read_subscription(source: SubscriptionSource, client: httpx.AsyncClient) -> str:
    if source.inline is not None:
        return source.inline
    try:
        assert source.url is not None
        async with asyncio.timeout(10), client.stream(
            "GET", str(source.url), headers={"Accept-Encoding": "identity"}
        ) as response:
            response.raise_for_status()
            media = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if media not in (
                "text/plain", "text/yaml", "text/x-yaml", "application/yaml",
                "application/x-yaml", "application/json",
            ) or response.headers.get("content-encoding", "identity").lower() != "identity":
                raise SubscriptionError("upstream did not return a text subscription")
            result = bytearray()
            async for chunk in response.aiter_raw(chunk_size=8192):
                if len(result) + len(chunk) > MAX_SOURCE_BYTES:
                    raise SubscriptionError("upstream subscription exceeds the size limit")
                result.extend(chunk)
            return result.decode("utf-8-sig")
    except (httpx.HTTPError, UnicodeError, TimeoutError):
        raise SubscriptionError("upstream subscription unavailable") from None


def _atomic_write(path: Path, config: GatewayConfig) -> None:
    # mkstemp creates the temporary file with mode 0600.
    descriptor, temporary = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write(config.model_dump_json(indent=2) + "\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _routing_hint(has_face: bool) -> JSONResponse:
    return JSONResponse(
        {
            "reference_face_detected": has_face,
            "suggested_channel": "nano_banana_3",
            "reason": "reference_face_detected" if has_face else "reference_requires_overseas",
        },
        status_code=422,
    )


def create_app(
    config_path: Path | str | None = None, *, executor_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    path = Path(config_path) if config_path is not None else Environment().config
    try:
        config = GatewayConfig.model_validate_json(path.read_bytes())
    except (OSError, ValidationError):
        raise RuntimeError("cannot load gateway config; check config.example.json") from None

    dreamina = DreaminaService(
        config.dreamina_executable,
        config.dreamina_generate_args,
        timeout_seconds=config.dreamina_timeout_seconds,
        credit_cache_seconds=config.credit_cache_seconds,
        max_concurrent=config.dreamina_max_concurrent,
        credit_args=config.dreamina_credit_args,
    )
    oss = None
    if config.dreamina_oss_executor is not None:
        executor_bearer = os.environ.get("GATEWAY_CN_DREAMINA_OSS_EXECUTOR_BEARER")
        if config.dreamina_oss_executor.executor_url == LOCAL_EXECUTOR and os.getenv("CREDENTIALS_DIRECTORY"):
            executor_bearer = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "executor").read_text().strip()
        oss = DreaminaOssService(
            config.dreamina_oss_executor, executor_bearer,
            max_concurrent=config.dreamina_max_concurrent,
        )
    verifier = PasswordHasher()
    quotes = Quotes()
    quoted_images = bool(oss and oss.bearer and oss.config.quoted_images
                         and oss.config.executor_url == LOCAL_EXECUTOR)
    admin_workers = anyio.CapacityLimiter(1)
    bootstrap_workers = anyio.CapacityLimiter(2)
    bearer = HTTPBearer(auto_error=False)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with httpx.AsyncClient(
            timeout=8, follow_redirects=False, trust_env=False
        ) as client:
            app.state.subscription_client = client
            if oss is None or oss.bearer is None:
                yield
            else:
                async with httpx.AsyncClient(
                    transport=executor_transport or oss.transport(), timeout=httpx.Timeout(None, connect=8),
                    follow_redirects=False, trust_env=False, headers={"Accept-Encoding": "identity"},
                    limits=httpx.Limits(max_connections=config.dreamina_max_concurrent),
                ) as executor_client:
                    app.state.executor_client = executor_client
                    yield

    app = FastAPI(title="China Gateway", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TextBodyMiddleware)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_request, _exc):
        return JSONResponse({"detail": "invalid request fields"}, status_code=422)

    def require_current_staff(token: str) -> None:
        if STAFF_TOKEN.fullmatch(token):
            digest = hashlib.sha256(token.encode("ascii")).hexdigest()
            if any(hmac.compare_digest(digest, active) for active in config.staff_token_sha256):
                return
        raise HTTPException(401, "staff credential required", headers=NO_AUTH)

    async def staff(
        credential: HTTPAuthorizationCredentials | None = Depends(bearer),
    ) -> str:
        token = credential.credentials if credential is not None else ""
        require_current_staff(token)
        return token

    async def admin(
        credential: HTTPAuthorizationCredentials | None = Depends(bearer),
    ) -> None:
        if credential is not None and len(credential.credentials) <= 512:
            try:
                await anyio.to_thread.run_sync(
                    verifier.verify, config.admin_password_hash, credential.credentials,
                    limiter=admin_workers,
                )
                return
            except (VerificationError, InvalidHashError):
                pass
        raise HTTPException(401, "administrator credential required", headers=NO_AUTH)

    def save(update: dict) -> None:
        nonlocal config
        candidate = config.model_copy(update=update)
        try:
            _atomic_write(path, candidate)
        except OSError:
            raise HTTPException(500, "gateway configuration could not be saved") from None
        config = candidate

    async def get_node(source: SubscriptionSource):
        text = await read_subscription(source, app.state.subscription_client)
        return await anyio.to_thread.run_sync(
            parse_subscription, text, config.shop_uuid, limiter=bootstrap_workers
        )

    @app.get("/api/v1/bootstrap")
    async def bootstrap(token: str = Depends(staff)):
        selected_config = config
        try:
            node = await get_node(selected_config.subscription_source)
            payload = await anyio.to_thread.run_sync(
                encrypt_subscription, node, token.encode("ascii"), selected_config.pbkdf2_iterations,
                limiter=bootstrap_workers,
            )
        except SubscriptionError:
            raise HTTPException(502, "subscription unavailable") from None
        require_current_staff(token)
        response = JSONResponse({"payload": payload})
        if len(response.body) >= MAX_PAYLOAD_BYTES:
            raise HTTPException(502, "subscription response exceeds the size limit")
        return response

    @app.get("/api/v1/capabilities", dependencies=[Depends(staff)])
    async def capabilities():
        return {"jimeng": {
            "enabled": oss is not None and oss.bearer is not None,
            "operations": ["generate"], "generation_counts": [1, 2, 4],
            "aspect_ratios": get_args(AspectRatio), "resolution": "2K", "image_origin": "oss",
        }}

    @app.get("/api/v1/jimeng/models", dependencies=[Depends(staff)])
    async def models():
        if not quoted_images:
            raise HTTPException(503, "Image selection disabled")
        return {"default_model": DEFAULT_MODEL, "models": list(MODELS.values()), "resolution": "2K"}

    @app.post("/api/v1/jimeng/quote")
    @app.post("/api/v1/jimeng/generate")
    async def generate(request: GenerateRequest, connection: Request, token: str = Depends(staff)):
        if request.ref is not None:
            return _routing_hint(request.ref.has_face)
        # Never invoke the old local CLI generation template, even on a stale deployment config.
        if oss is None or oss.bearer is None:
            raise HTTPException(503, "Dreamina generation is disabled",
                                headers={"X-CDR-Submission": "not-submitted"})
        quote = connection.scope["route"].path == "/api/v1/jimeng/quote"
        if quote or request.model_fields_set & {"model", "max_credits", "quote_id"}:
            spec = MODELS.get(request.model)
            if (not quoted_images or not spec or request.n not in spec["generation_counts"]
                    or not request.prompt.strip() or len(request.prompt) > spec["max_prompt_length"]):
                raise HTTPException(422, "Unsupported image model or parameters")
            if quote:
                if request.model_fields_set & {"max_credits", "quote_id"}:
                    raise HTTPException(422, "Unexpected confirmation fields")
            elif (request.max_credits is None or not request.quote_id or not quotes.redeem(
                    request.quote_id, token, request.binding(), request.max_credits)):
                raise HTTPException(422, "Fresh matching image quote required")
        try:
            forwarded = asyncio.create_task(
                oss.generate(app.state.executor_client, request.prompt, request.aspect_ratio, request.n,
                             model=request.model, max_credits=request.max_credits, quote=quote)
            )
            disconnected = asyncio.create_task(wait_for_disconnect(connection))
            try:
                await asyncio.wait((forwarded, disconnected), return_when=asyncio.FIRST_COMPLETED)
                if disconnected.done():
                    disconnected.result()
                    raise HTTPException(499, "Client disconnected")
                result = forwarded.result()
            finally:
                forwarded.cancel()
                disconnected.cancel()
                await asyncio.gather(forwarded, disconnected, return_exceptions=True)
        except DreaminaOssBusy:
            raise HTTPException(429, "Dreamina executor is busy") from None
        except DreaminaOssNotSubmitted:
            raise HTTPException(503, "Dreamina storage unavailable",
                                headers={"X-CDR-Submission": "not-submitted"}) from None
        except DreaminaOssRejected:
            raise HTTPException(422, "Dreamina executor rejected the request") from None
        except DreaminaTimeout:
            raise HTTPException(504, "Dreamina generation timed out") from None
        except DreaminaError:
            raise HTTPException(502, "Dreamina generation unavailable") from None
        # 401 means rejected before submission to the Windows client. Never imply that
        # a completed job was free if the staff credential was revoked mid-flight.
        try:
            require_current_staff(token)
        except HTTPException:
            raise HTTPException(403, "Staff access revoked after submission") from None
        if quote:
            return quotes.issue(token, request.binding(), result)
        dreamina.cached_credit = None
        return {"image_urls": result, "reference_face_detected": False, "image_origin": "oss"}

    @app.get("/api/v1/jimeng/credit")
    async def credit(token: str = Depends(staff)):
        try:
            remaining = await dreamina.user_credit()
        except DreaminaTimeout:
            raise HTTPException(504, "Dreamina CLI timed out") from None
        except DreaminaError:
            raise HTTPException(502, "Dreamina credit unavailable") from None
        require_current_staff(token)
        return {"remaining_credit": remaining}

    @app.put("/api/v1/admin/subscription-source", dependencies=[Depends(admin)], status_code=204)
    async def set_source(source: SubscriptionSource) -> Response:
        try:
            check_source_host(source, config.subscription_hosts)
        except ValueError:
            raise HTTPException(422, "subscription source host is not approved") from None
        try:
            await get_node(source)
        except SubscriptionError:
            raise HTTPException(422, "source has no usable shop subscription") from None
        save({"subscription_source": source})
        return Response(status_code=204)

    @app.put("/api/v1/admin/staff-tokens", dependencies=[Depends(admin)], status_code=204)
    async def set_staff(request: StaffTokens) -> Response:
        save({"staff_token_sha256": request.staff_token_sha256})
        return Response(status_code=204)

    return app
