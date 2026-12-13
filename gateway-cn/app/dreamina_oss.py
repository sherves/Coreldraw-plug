"""Exchange metadata with the separate Dreamina/OSS executor."""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import SplitResult, parse_qsl, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .dreamina_service import DreaminaError, DreaminaTimeout
from .sub_vault import valid_dns_name

MAX_METADATA_BYTES = 24 * 1024
LOCAL_SOCKET = "/run/cdr-jimeng-http.sock"
LOCAL_EXECUTOR = "unix:" + LOCAL_SOCKET
OSS_HOST = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]\.oss-cn-[a-z0-9]+(?:-[a-z0-9]+)*\.aliyuncs\.com")
SIGNATURE_FIELDS = {
    "x-oss-signature-version", "x-oss-credential", "x-oss-date", "x-oss-expires", "x-oss-signature",
}
OPTIONAL_SIGNATURE_FIELDS = {"x-oss-security-token", "x-oss-additional-headers"}


def _https_url(value: str) -> SplitResult:
    if len(value) > 4096 or not re.fullmatch(r"[!-~]+", value) or "\\" in value or "#" in value:
        raise ValueError("invalid HTTPS URL")
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    if (
        parsed.scheme != "https"
        or not valid_dns_name(host)
        or not re.search(r"\.[a-z][a-z0-9-]*$", host)
        or parsed.netloc not in (host, f"{host}:443")
        or not re.fullmatch(r"/[a-zA-Z0-9._/-]+", parsed.path)
        or any(segment in ("", ".", "..") for segment in parsed.path[1:].split("/"))
    ):
        raise ValueError("invalid HTTPS destination")
    return parsed


class DreaminaOssConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    executor_url: str
    download_host: str
    quoted_images: bool = False
    timeout_seconds: float = Field(default=260, gt=0, le=360)

    @field_validator("executor_url")
    @classmethod
    def validate_executor_url(cls, value: str) -> str:
        if value == LOCAL_EXECUTOR:
            return value
        _https_url(value)
        if "?" in value:
            raise ValueError("executor URL must have a fixed path without a query")
        return value

    @field_validator("download_host")
    @classmethod
    def validate_download_host(cls, value: str) -> str:
        if not valid_dns_name(value) or not OSS_HOST.fullmatch(value) or value.endswith("-internal.aliyuncs.com"):
            raise ValueError("configure the exact public OSS bucket host")
        return value


class ExecutorResult(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, strict=True)
    image_urls: list[str] = Field(min_length=1, max_length=4)


class ExecutorQuote(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    max_credits: int = Field(ge=0, le=1_000_000)


def _signed_object_key(value: str, download_host: str, now: datetime) -> str:
    parsed = _https_url(value)
    if parsed.hostname != download_host or re.search(r"%(?![0-9a-fA-F]{2})", parsed.query):
        raise ValueError("invalid OSS destination or query")
    pairs = parse_qsl(parsed.query, strict_parsing=True, max_num_fields=7, errors="strict")
    fields = dict(pairs)
    if (
        len(fields) != len(pairs)
        or not SIGNATURE_FIELDS <= fields.keys() <= SIGNATURE_FIELDS | OPTIONAL_SIGNATURE_FIELDS
        or fields["x-oss-signature-version"] != "OSS4-HMAC-SHA256"
        or not fields["x-oss-credential"]
        or not re.fullmatch(r"[0-9a-f]{64}", fields["x-oss-signature"])
        or not re.fullmatch(r"[1-9][0-9]{0,2}", fields["x-oss-expires"])
        or not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", fields["x-oss-date"])
        or fields.get("x-oss-additional-headers", "host") != "host"
    ):
        raise ValueError("invalid OSS signature parameters")
    ttl = int(fields["x-oss-expires"])
    signed_at = datetime.strptime(fields["x-oss-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    if ttl > 600 or signed_at > now + timedelta(seconds=30) or signed_at + timedelta(seconds=ttl) <= now:
        raise ValueError("invalid OSS link lifetime")
    if not parsed.path.startswith("/jobs/"):
        raise ValueError("unexpected OSS object prefix")
    return parsed.path


class DreaminaOssBusy(DreaminaError):
    pass


class DreaminaOssRejected(DreaminaError):
    pass


class DreaminaOssNotSubmitted(DreaminaError):
    pass


class DreaminaOssService:
    def __init__(
        self, config: DreaminaOssConfig, bearer: str | None, *, max_concurrent: int,
    ) -> None:
        self.config = config
        self.bearer = bearer if bearer and re.fullmatch(r"[!-~]{32,512}", bearer) else None
        self.timeout = config.timeout_seconds
        self.slots = asyncio.Semaphore(max_concurrent)

    def transport(self) -> httpx.AsyncHTTPTransport | None:
        if self.config.executor_url == LOCAL_EXECUTOR:
            return httpx.AsyncHTTPTransport(uds=LOCAL_SOCKET, retries=0, trust_env=False)
        return None

    async def generate(
        self, client: httpx.AsyncClient, prompt: str, aspect_ratio: str, n: int,
        *, model: str | None = None, max_credits: int | None = None, quote: bool = False,
    ) -> list[str] | int:
        body = {"prompt": prompt, "aspect_ratio": aspect_ratio, "n": n}
        if model is not None or quote or max_credits is not None:
            if (not self.config.quoted_images or self.config.executor_url != LOCAL_EXECUTOR
                    or not model or quote != (max_credits is None)):
                raise DreaminaOssRejected("Invalid quoted image request")
            body["model"] = model
            if not quote:
                body["max_credits"] = max_credits
        try:
            await asyncio.wait_for(self.slots.acquire(), min(5, self.timeout))
        except TimeoutError:
            raise DreaminaOssBusy("Dreamina executor is busy") from None
        try:
            async with asyncio.timeout(self.timeout):
                data = await self._metadata(client, body, quote)
                if quote:
                    return ExecutorQuote.model_validate_json(data).max_credits
                result = ExecutorResult.model_validate_json(data)
                now = datetime.now(timezone.utc)
                keys = {_signed_object_key(url, self.config.download_host, now) for url in result.image_urls}
                if len(result.image_urls) != n or len(keys) != n:
                    raise ValueError("unexpected OSS image count")
                return result.image_urls
        except (TimeoutError, httpx.TimeoutException):
            raise DreaminaTimeout("Dreamina executor timed out") from None
        except (httpx.HTTPError, ValidationError, ValueError, OverflowError):
            raise DreaminaError("Dreamina executor metadata unavailable") from None
        finally:
            self.slots.release()

    async def _metadata(
        self, client: httpx.AsyncClient, body: dict, quote: bool,
    ) -> bytearray:
        async with client.stream(
            "POST", ("http://localhost/quote" if quote else "http://localhost/generate")
            if self.config.executor_url == LOCAL_EXECUTOR
            else self.config.executor_url, follow_redirects=False,
            headers={"Authorization": f"Bearer {self.bearer}", "Accept": "application/json"},
            json=body,
        ) as response:
            if response.status_code == 429:
                raise DreaminaOssBusy("Dreamina executor is busy")
            if response.status_code == 503 and response.headers.get("X-CDR-Submission") == "not-submitted":
                raise DreaminaOssNotSubmitted("Dreamina storage unavailable")
            if response.status_code == 504:
                raise DreaminaTimeout("Dreamina executor timed out")
            if response.status_code == 422:
                raise DreaminaOssRejected("Dreamina executor rejected the request")
            response.raise_for_status()
            media_type = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
            encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
            length = response.headers.get("Content-Length")
            if media_type != "application/json" or encoding != "identity" or (
                length is not None and (not re.fullmatch(r"[0-9]{1,5}", length) or int(length) > MAX_METADATA_BYTES)
            ):
                raise ValueError("unexpected executor response headers")
            data = bytearray()
            async for chunk in response.aiter_bytes():
                if len(data) + len(chunk) > MAX_METADATA_BYTES:
                    raise ValueError("executor metadata exceeds the size limit")
                data.extend(chunk)
            return data
