"""Deliver images over regional OSS intranet; the gateway process handles metadata only."""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import signal
import subprocess
import tempfile
import time
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event, Lock
from typing import Callable
from uuid import UUID, uuid4

import alibabacloud_oss_v2 as oss
from alibabacloud_credentials.models import Config as RoleConfig
from alibabacloud_credentials.providers import EcsRamRoleCredentialProvider
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.requests import ClientDisconnect

from image_container import PNG_SIGNATURE, check_container

MAX_IMAGE_BYTES = 32 * 1024**2
MAX_CLI_OUTPUT = 256 * 1024
MAX_REQUEST_BYTES = 16 * 1024
JOB_TIMEOUT = 210
JOB_PREFIX = "jobs/"
SWEEP_AGE = timedelta(hours=23)
SWEEP_INTERVAL = 5 * 60
LOGGER = logging.getLogger(__name__)
FORMATS = {
    "image/png": ("png", PNG_SIGNATURE),
    "image/jpeg": ("jpg", b"\xff\xd8\xff"),
    "image/webp": ("webp", b"RIFF"),
}


class Job(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    prompt: str = Field(min_length=1, max_length=2000, pattern=r"^[^\x00]+$")
    aspect_ratio: str = Field(pattern=r"^(1:1|4:3|3:4|16:9|9:16|3:2|2:3|21:9)$")
    n: int = Field(default=1, strict=True)
    model: str | None = Field(None, pattern=r"^[a-z0-9_.]{1,64}$")
    max_credits: int | None = Field(None, strict=True, ge=0, le=1_000_000)


class RoleCredentials(oss.credentials.CredentialsProvider):
    """Share one expiring IMDSv2 session across uploads, signing and cleanup."""

    def __init__(self, name: str):
        if not re.fullmatch(r"[a-zA-Z0-9-]{1,64}", name):
            raise RuntimeError("Invalid OSS ECS role name")
        self.provider = EcsRamRoleCredentialProvider(config=RoleConfig(
            role_name=name, enable_imds_v2=True, disable_imds_v1=True,
            connect_timeout=2000, timeout=3000,
        ))
        self.lock = Lock()
        self.session = None

    def get_credentials(self):
        with self.lock:
            # A job may run for 210s before signing its last 600s link.
            minimum = time.time() + JOB_TIMEOUT + 600 + 60
            if self.session is None or self.session.expiration.timestamp() <= minimum:
                value = self.provider.get_credentials()
                if not (value.access_key_id and value.access_key_secret and value.security_token
                        and value.expiration > minimum):
                    raise RuntimeError("Insufficient OSS role session lifetime")
                self.session = oss.credentials.Credentials(
                    value.access_key_id, value.access_key_secret, value.security_token,
                    datetime.fromtimestamp(value.expiration, timezone.utc),
                )
            return self.session


def storage_credentials():
    role = os.environ.get("OSS_ECS_ROLE_NAME")
    if role is not None:
        return RoleCredentials(role)
    return oss.credentials.EnvironmentVariableCredentialsProvider()


@dataclass(frozen=True)
class CliSettings:
    cli: Path
    profile: str
    project: str
    model: str


@dataclass(frozen=True)
class Settings(CliSettings):
    bucket: str
    region: str
    credit_ceiling: int
    token: bytes = field(repr=False)
    credentials: oss.credentials.CredentialsProvider = field(default_factory=storage_credentials, repr=False)
    cli_socket: str | None = None

    @classmethod
    def from_environment(cls):
        config = cls(
            Path(os.environ["DREAMINA_CLI"]), os.environ.get("DREAMINA_PROFILE", "cdr-oss"),
            str(UUID(os.environ["DREAMINA_PROJECT"])), os.environ["DREAMINA_MODEL"],
            os.environ["OSS_BUCKET"], os.environ["OSS_REGION"], int(os.environ["DREAMINA_CREDIT_CEILING"]),
            Path(os.environ["EXECUTOR_BEARER_FILE"]).read_bytes().strip(),
            cli_socket=os.environ.get("DREAMINA_CLI_SOCKET"),
        )
        if not (
            config.cli.is_absolute() and config.cli.is_file()
            and re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", config.bucket)
            and re.fullmatch(r"cn-[a-z0-9]+(?:-[a-z0-9]+)*", config.region)
            and not config.region.endswith("-internal")
            and re.fullmatch(r"[!-~]{32,512}", config.token.decode("ascii"))
            and config.credit_ceiling >= 0
            and (config.cli_socket is None or (config.cli_socket.startswith("/") and config.credit_ceiling == 0))
        ):
            raise RuntimeError("Invalid executor configuration")
        return config

    def oss_client(self, internal: bool):
        config = oss.config.load_default()
        config.region = self.region
        config.endpoint = f"https://oss-{self.region}{'-internal' if internal else ''}.aliyuncs.com"
        config.credentials_provider = self.credentials
        config.connect_timeout = 5
        config.readwrite_timeout = 15
        config.retry_max_attempts = 1
        return oss.Client(config)


class JobCancelled(Exception):
    pass


class StorageUnavailable(Exception):
    """Only raised before any potentially billable CLI invocation."""


class DownloadFailed(RuntimeError):
    """Generic read failure for an existing resource, never a submission failure."""


def delete_objects(client: oss.Client, bucket: str, keys: list[str]) -> None:
    result = client.delete_multiple_objects(oss.DeleteMultipleObjectsRequest(
        bucket=bucket, delete=oss.Delete(objects=[oss.DeleteObject(key=key) for key in keys], quiet=False),
    ))
    if {item.key for item in result.deleted_objects or []} != set(keys):
        raise RuntimeError("OSS did not confirm deletion of all requested objects")


@dataclass
class JobRun:
    config: CliSettings
    deadline: float = field(default_factory=lambda: time.monotonic() + JOB_TIMEOUT)
    cancelled: Event = field(default_factory=Event)
    upload: oss.Client | None = None
    keys: list[str] = field(default_factory=list)
    disconnected: Callable[[], bool] | None = None

    def remaining(self) -> float:
        if self.cancelled.is_set() or (self.disconnected and self.disconnected()):
            raise JobCancelled()
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        return remaining

    def rollback(self) -> None:
        if self.upload is not None and self.keys:
            try:
                delete_objects(self.upload, self.config.bucket, self.keys)
            except Exception:
                LOGGER.warning("OSS job rollback incomplete; scheduled cleanup will retry")
            finally:
                self.keys.clear()


def cli_json(config: CliSettings, arguments: list[str], seconds: float, run: JobRun) -> dict:
    deadline = time.monotonic() + min(seconds, run.remaining())
    environment = {key: os.environ[key] for key in ("HOME", "PATH", "LANG") if key in os.environ}
    with tempfile.TemporaryFile() as output:
        with subprocess.Popen(
            [str(config.cli), "--profile", config.profile, "--region", "cn", "--format", "json",
             "--non-interactive", *arguments],
            stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
            start_new_session=True, env=environment,
        ) as process:
            try:
                while True:
                    remaining = min(deadline - time.monotonic(), run.remaining())
                    if remaining <= 0:
                        raise TimeoutError()
                    try:
                        returncode = process.wait(timeout=min(0.1, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        continue
            except BaseException:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                raise
        run.remaining()
        if returncode:
            LOGGER.warning("Dreamina CLI stage=%s exit=%d", arguments[0], returncode)
        if returncode == 1 and arguments[:2] == ["resource", "download"]:
            raise DownloadFailed("Existing resource unavailable")
        if returncode == 20:
            raise TimeoutError()
        if returncode:
            raise RuntimeError("Dreamina CLI failed")
        output.seek(0)
        payload = output.read(MAX_CLI_OUTPUT + 1)
    if len(payload) > MAX_CLI_OUTPUT:
        raise RuntimeError("Dreamina response is too large")
    decoded = json.loads(payload)
    if not isinstance(decoded, dict) or decoded.get("ok") is not True or not isinstance(decoded.get("data"), dict):
        raise RuntimeError("Dreamina response is invalid")
    return decoded["data"]


def check_image(path: Path, result: dict, resource: str) -> tuple[str, str]:
    if not path.is_file() or path.is_symlink():
        raise RuntimeError("Dreamina did not return the expected original")
    with path.open("rb") as image:
        return check_stream(image, result, resource)


def check_stream(image, result: dict, resource: str) -> tuple[str, str]:
    if result.get("resourceId") != resource:
        raise RuntimeError("Unexpected Dreamina resource")
    size = os.fstat(image.fileno()).st_size
    if not 12 <= size <= MAX_IMAGE_BYTES or result.get("size") != size:
        raise RuntimeError("Dreamina file size is invalid")
    image.seek(0)
    header = image.read(12)
    detected = next((kind for kind, (extension, prefix) in FORMATS.items()
                     if header.startswith(prefix) and (extension != "webp" or header[8:] == b"WEBP")), None)
    if detected is None or result.get("contentType") not in (None, detected):
        raise RuntimeError("Unexpected Dreamina image format")
    image.seek(0)
    if hashlib.file_digest(image, "sha256").hexdigest() != result.get("sha256"):
        raise RuntimeError("Dreamina file checksum does not match")
    check_container(image, detected)
    image.seek(0)
    return detected, FORMATS[detected][0]


def storage_preflight(config: Settings, run: JobRun) -> oss.Client:
    """Exercise the private endpoint and job permissions without reading image data."""
    run.remaining()
    try:
        if not config.credentials.get_credentials().has_keys():
            raise RuntimeError("OSS credentials unavailable")
        client = config.oss_client(internal=True)
        run.remaining()
        client.list_objects_v2(oss.ListObjectsV2Request(bucket=config.bucket, prefix=JOB_PREFIX, max_keys=1))
        run.remaining()
        key = f"{JOB_PREFIX}{uuid4()}/probe.txt"
        try:
            result = client.put_object(oss.PutObjectRequest(
                bucket=config.bucket, key=key, body=b"1", content_length=1,
                content_type="text/plain", cache_control="private, no-store",
            ))
            run.remaining()
            info = client.head_object(oss.HeadObjectRequest(bucket=config.bucket, key=key))
            if info.content_length != 1 or not result.etag or result.etag != info.etag:
                raise RuntimeError("OSS preflight metadata mismatch")
        finally:
            # Even an interrupted PUT may have stored the object.
            delete_objects(client, config.bucket, [key])
        run.remaining()
        return client
    except JobCancelled:
        raise
    except Exception:
        raise StorageUnavailable() from None


def generate(config: Settings, job: Job, run: JobRun | None = None) -> list[str]:
    run = run if run is not None else JobRun(config)
    run.upload = storage_preflight(config, run)
    return publish(config, str(uuid4()), job.n, run, job)


def image_args(config: CliSettings, job: Job) -> list[str]:
    if job.model is not None and os.getenv("DREAMINA_QUOTED_IMAGES") != "1":
        raise ValueError("Quoted models are disabled")
    return [
        "node", "create", "image", "--project-id", config.project, "--mode", "t2i",
        "--model", job.model or config.model,
        "--ratio", job.aspect_ratio, "--resolution", "2K", "--count", str(job.n),
        f"--prompt={job.prompt}",
    ]


def quote_image(config: CliSettings, job: Job, run: JobRun) -> int:
    if not job.model or job.max_credits is not None:
        raise ValueError("Expected a model without approval")
    draft = cli_json(config, [
        *image_args(config, job), "--title", "出图猫询价", "--run=false",
    ], 35, run)
    node = draft["node"]
    gen = node["generation"]
    expected = {"model": job.model, "mode": "t2i", "ratio": job.aspect_ratio,
                "resolution": "2K", "outputCount": job.n}
    if (node["type"] != "image" or any(gen.get(k) != v for k, v in expected.items())
            or not node["nodeId"] or draft.get("submission")):
        raise RuntimeError("Unexpected image draft")
    result = cli_json(config, [
        "node", "quote", "--project-id", config.project, "--node-id", node["nodeId"],
    ], 35, run)
    item, = result["items"]
    cost = result["totalMaxCredits"]
    if (result.get("confirmable") is not True or item.get("error") or item.get("generationDiff")
            or item["nodeId"] != node["nodeId"] or type(cost) is not int or not 0 <= cost <= 1_000_000
            or item["maxCredits"] != cost):
        raise RuntimeError("Unexpected image estimate")
    return cost


def submit(config: CliSettings, job: Job, submit_id: str, run: JobRun) -> None:
    if (job.model is None) != (job.max_credits is None):
        raise ValueError("Model and approved ceiling must be supplied together")
    ceiling = config.credit_ceiling if isinstance(config, Settings) else 0
    if job.max_credits is not None:
        ceiling = job.max_credits
    args = image_args(config, job)
    # A lost response can be investigated by operation ID without recording the prompt or links.
    LOGGER.info("Dreamina submission attempt id=%s count=%d model=%s ceiling=%d",
                submit_id, job.n, job.model or config.model, ceiling)
    submission = cli_json(config, [
        *args, "--credit-ceiling", str(ceiling),
        "--submit-id", submit_id, "--run",
    ], 35, run)
    receipt = submission.get("submission", {})
    if receipt.get("submitId") != submit_id or receipt.get("state") != "accepted":
        raise RuntimeError("Dreamina did not confirm the requested task ID")


def deliver(config: Settings, submit_id: str, count: int, run: JobRun | None = None) -> list[str]:
    """Wait for a known operation and publish it without ever executing a new generation."""
    if str(UUID(submit_id)) != submit_id or type(count) is not int or count not in (1, 2, 4):
        raise ValueError("Invalid Dreamina delivery reference")
    if run is None:
        run = JobRun(config)
        run.upload = storage_preflight(config, run)
    return publish(config, submit_id, count, run, None)


def local_originals(config: CliSettings, submit_id: str, count: int, run: JobRun, job: Job | None):
    if job is not None:
        submit(config, job, submit_id, run)
    project = ["--project-id", config.project]
    completed = cli_json(config, [
        "operation", "wait", submit_id, *project, "--timeout", "120s", "--interval", "5s",
    ], 125, run)
    resources = completed.get("resources", [])
    if (completed.get("operationRef") != submit_id or completed.get("state") != "succeeded"
            or completed.get("submissionOutcome") != "accepted"
            or not isinstance(resources, list) or len(resources) != count):
        raise RuntimeError("Dreamina operation incomplete")
    if any(not isinstance(item, dict) or item.get("state") != "succeeded"
           or item.get("sourceProjectId") != config.project for item in resources):
        raise RuntimeError("Invalid Dreamina source or unsuccessful candidate")
    ids = [resource["resourceId"] for resource in resources]
    if any(not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,159}", value) for value in ids):
        raise RuntimeError("Invalid Dreamina resource ID")
    if len(set(ids)) != count:
        raise RuntimeError("Duplicate Dreamina resource IDs")

    with tempfile.TemporaryDirectory(prefix="cdr-jimeng-") as temp:
        for index, resource in enumerate(ids, 1):
            path = Path(temp) / f"{index}.image"
            args = ["resource", "download", resource, *project, "--output", str(path)]
            try:
                result = cli_json(config, args, 35, run)
            except (DownloadFailed, TimeoutError):
                path.unlink(missing_ok=True)
                if run.remaining() < 5:
                    raise
                LOGGER.warning("Retrying original download id=%s index=%s", submit_id, index)
                run.cancelled.wait(0.5)
                run.remaining()
                result = cli_json(config, args, 35, run)
            run.remaining()
            if path.is_symlink() or not path.is_file() or result.get("resourceId") != resource:
                raise RuntimeError("Unexpected Dreamina download")
            with path.open("rb") as image:
                path.unlink()
                yield image, result, resource


def publish(config: Settings, submit_id: str, count: int, run: JobRun, job: Job | None) -> list[str]:
    upload = run.upload
    if upload is None or run.keys:
        raise RuntimeError("Expected an unused, preflighted delivery")
    run.remaining()
    source = local_originals
    if config.cli_socket is not None:
        from cli_channel import remote_originals
        source = remote_originals
    signing = config.oss_client(internal=False)
    # A failed recovery must never roll back objects still in use by an earlier delivery.
    delivery_id = uuid4()
    try:
        with closing(source(config, submit_id, count, run, job)) as images:
            for index, (image, result, resource) in enumerate(images, 1):
                run.remaining()
                media, extension = check_stream(image, result, resource)
                key = f"{JOB_PREFIX}{delivery_id}/{index}.{extension}"
                run.remaining()
                # Record even an ambiguous PUT that stores the object before raising.
                run.keys.append(key)
                upload.put_object(oss.PutObjectRequest(
                    bucket=config.bucket, key=key, body=image, content_type=media,
                    content_length=result["size"], cache_control="private, no-store",
                ))
        if len(run.keys) != count:
            raise RuntimeError("Incomplete delivery")
        links = []
        for key in run.keys:
            run.remaining()
            links.append(signing.presign(oss.GetObjectRequest(bucket=config.bucket, key=key),
                                         expires=timedelta(minutes=10)).url)
        run.remaining()
        return links
    except Exception:
        run.rollback()
        raise


def sweep_objects(config: Settings, stop: Event) -> None:
    cutoff = datetime.now(timezone.utc) - SWEEP_AGE
    client = config.oss_client(internal=True)
    pages = client.list_objects_v2_paginator().iter_page(
        oss.ListObjectsV2Request(bucket=config.bucket, prefix=JOB_PREFIX, max_keys=1000)
    )
    while not stop.is_set():
        page = next(pages, None)
        if page is None or stop.is_set():
            break
        expired = [
            item.key for item in page.contents or []
            if item.key and item.key.startswith(JOB_PREFIX)
            and item.last_modified is not None and item.last_modified <= cutoff
        ]
        if expired:
            try:
                delete_objects(client, config.bucket, expired)
            except Exception:
                LOGGER.warning("OSS cleanup could not delete a page of expired objects")


async def sweep_periodically(config: Settings, stopped: asyncio.Event, stop_thread: Event) -> None:
    while not stopped.is_set():
        try:
            await asyncio.to_thread(sweep_objects, config, stop_thread)
        except Exception:
            LOGGER.warning("OSS cleanup could not list expired objects")
        try:
            await asyncio.wait_for(stopped.wait(), SWEEP_INTERVAL)
        except TimeoutError:
            pass


async def wait_for_disconnect(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def drain_thread(future: asyncio.Future) -> bool:
    """Keep the slot until a running thread exits, even if cancellation is repeated."""
    cancelled = False
    while not future.done():
        try:
            await asyncio.wait((future,))
        except asyncio.CancelledError:
            cancelled = True
    future.exception()
    return cancelled


def create_app() -> FastAPI:
    config = Settings.from_environment()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        stopped, stop_thread = asyncio.Event(), Event()
        sweeper = asyncio.create_task(sweep_periodically(config, stopped, stop_thread))
        try:
            yield
        finally:
            stop_thread.set()
            stopped.set()
            await sweeper

    app = FastAPI(docs_url=None, openapi_url=None, redoc_url=None, lifespan=lifespan)
    slot = asyncio.Lock()

    @app.post("/quote")
    @app.post("/generate")
    async def post(request: Request):
        supplied = request.headers.get("Authorization", "").encode("utf-8")
        if not hmac.compare_digest(supplied, b"Bearer " + config.token):
            raise HTTPException(401, "Invalid executor credential")
        if request.headers.get("Content-Type", "").partition(";")[0].lower() != "application/json":
            raise HTTPException(415, "Expected JSON")
        data = bytearray()
        try:
            async for chunk in request.stream():
                if len(data) + len(chunk) > MAX_REQUEST_BYTES:
                    raise HTTPException(413, "Request too large")
                data.extend(chunk)
        except ClientDisconnect:
            raise HTTPException(499, "Gateway disconnected") from None
        try:
            job = Job.model_validate_json(data)
        except ValidationError:
            raise HTTPException(422, "Invalid request") from None
        quote = request.scope["route"].path == "/quote"
        if (job.n not in (1, 2, 4) or "\0" in job.prompt
                or (quote and (not job.model or job.max_credits is not None or not config.cli_socket))
                or (not quote and (job.model is None) != (job.max_credits is None))):
            raise HTTPException(422, "Invalid request")
        if slot.locked():
            raise HTTPException(429, "Dreamina executor is busy")
        async with slot:
            run = JobRun(config)
            loop = asyncio.get_running_loop()
            if quote:
                from cli_channel import remote_quote
                worker = loop.run_in_executor(None, remote_quote, config, job, run)
            else:
                worker = loop.run_in_executor(None, generate, config, job, run)
            disconnected = asyncio.create_task(wait_for_disconnect(request))
            completed = False
            try:
                await asyncio.wait((worker, disconnected), timeout=JOB_TIMEOUT, return_when=asyncio.FIRST_COMPLETED)
                if disconnected.done():
                    disconnected.result()
                    raise JobCancelled()
                if not worker.done():
                    raise TimeoutError()
                result = worker.result()
                completed = True
                return {"max_credits": result} if quote else {"image_urls": result}
            except JobCancelled:
                raise HTTPException(499, "Gateway disconnected") from None
            except StorageUnavailable:
                raise HTTPException(503, "Storage preflight failed",
                                    headers={"X-CDR-Submission": "not-submitted"}) from None
            except (TimeoutError, subprocess.TimeoutExpired):
                raise HTTPException(504, "Dreamina job timed out") from None
            except Exception:
                raise HTTPException(502, "Dreamina job failed") from None
            finally:
                disconnected.cancel()
                if not completed:
                    run.cancelled.set()
                    cancelled = await drain_thread(worker)
                    # The thread can finish signing just before the disconnect arrives.
                    if run.keys:
                        cleanup = loop.run_in_executor(None, run.rollback)
                        cancelled |= await drain_thread(cleanup)
                    if cancelled:
                        raise asyncio.CancelledError()

    return app
