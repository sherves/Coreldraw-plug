"""Run on a separate China-region host; the domestic gateway never receives images."""

import asyncio
import hashlib
import hmac
import json
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import alibabacloud_oss_v2 as oss
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

MAX_IMAGE_BYTES = 32 * 1024**2
MAX_CLI_OUTPUT = 256 * 1024
MAX_REQUEST_BYTES = 16 * 1024
FORMATS = {
    "image/png": ("png", b"\x89PNG\r\n\x1a\n"),
    "image/jpeg": ("jpg", b"\xff\xd8\xff"),
    "image/webp": ("webp", b"RIFF"),
}


class Job(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    prompt: str = Field(min_length=1, max_length=2000)
    aspect_ratio: str = Field(pattern=r"^(1:1|4:3|3:4|16:9|9:16|3:2|2:3|21:9)$")
    n: int = Field(default=1, strict=True)


@dataclass(frozen=True)
class Settings:
    cli: Path
    profile: str
    project: str
    model: str
    bucket: str
    region: str
    credit_ceiling: int
    token: bytes = field(repr=False)

    @classmethod
    def from_environment(cls):
        config = cls(
            Path(os.environ["DREAMINA_CLI"]), os.environ.get("DREAMINA_PROFILE", "cdr-oss"),
            str(UUID(os.environ["DREAMINA_PROJECT"])), os.environ["DREAMINA_MODEL"],
            os.environ["OSS_BUCKET"], os.environ["OSS_REGION"], int(os.environ["DREAMINA_CREDIT_CEILING"]),
            Path(os.environ["EXECUTOR_BEARER_FILE"]).read_bytes().strip(),
        )
        if not (
            config.cli.is_absolute() and config.cli.is_file()
            and re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", config.bucket)
            and re.fullmatch(r"cn-[a-z0-9]+(?:-[a-z0-9]+)*", config.region)
            and not config.region.endswith("-internal")
            and re.fullmatch(r"[!-~]{32,512}", config.token.decode("ascii"))
            and config.credit_ceiling > 0
        ):
            raise RuntimeError("Invalid executor configuration")
        return config

    def oss_client(self, internal: bool):
        config = oss.config.load_default()
        config.region = self.region
        config.endpoint = f"https://oss-{self.region}{'-internal' if internal else ''}.aliyuncs.com"
        config.credentials_provider = oss.credentials.EnvironmentVariableCredentialsProvider()
        config.connect_timeout = 5
        config.readwrite_timeout = 15
        config.retry_max_attempts = 2
        return oss.Client(config)


def cli_json(config: Settings, arguments: list[str], seconds: float) -> dict:
    if seconds <= 0:
        raise TimeoutError()
    environment = {key: os.environ[key] for key in ("HOME", "PATH", "LANG") if key in os.environ}
    with tempfile.TemporaryFile() as output:
        completed = subprocess.run(
            [str(config.cli), "--profile", config.profile, "--region", "cn", "--format", "json",
             "--non-interactive", *arguments],
            stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
            timeout=seconds, check=False, env=environment,
        )
        if completed.returncode == 20:
            raise TimeoutError()
        if completed.returncode:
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
    media = result.get("contentType")
    if result.get("resourceId") != resource or not path.is_file() or path.is_symlink():
        raise RuntimeError("Dreamina did not return the expected original")
    size = path.stat().st_size
    if not 12 <= size <= MAX_IMAGE_BYTES or result.get("size") != size:
        raise RuntimeError("Dreamina file size is invalid")
    with path.open("rb") as image:
        header = image.read(12)
        detected = next((kind for kind, (extension, prefix) in FORMATS.items()
                         if header.startswith(prefix) and (extension != "webp" or header[8:] == b"WEBP")), None)
        if detected is None or media not in (None, detected):
            raise RuntimeError("Unexpected Dreamina image format")
        image.seek(0)
        if hashlib.file_digest(image, "sha256").hexdigest() != result.get("sha256"):
            raise RuntimeError("Dreamina file checksum does not match")
    return detected, FORMATS[detected][0]


def generate(config: Settings, job: Job) -> list[str]:
    deadline = time.monotonic() + 210
    submit_id = str(uuid4())
    project = ["--project-id", config.project]
    submission = cli_json(config, [
        "node", "create", "image", *project, "--mode", "t2i", "--model", config.model,
        "--ratio", job.aspect_ratio, "--resolution", "2K", "--count", str(job.n),
        f"--prompt={job.prompt}", "--credit-ceiling", str(config.credit_ceiling),
        "--submit-id", submit_id, "--run",
    ], 35)
    if submission.get("submission", {}).get("submitId") != submit_id:
        raise RuntimeError("Dreamina did not confirm the requested task ID")
    completed = cli_json(config, [
        "operation", "wait", submit_id, *project, "--timeout", "120s", "--interval", "5s",
    ], 125)
    resources = completed.get("resources", [])
    if completed.get("operationRef") != submit_id or not isinstance(resources, list) or len(resources) != job.n:
        raise RuntimeError("Dreamina did not return the requested number of candidates")
    ids = [resource["resourceId"] for resource in resources]
    if any(not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,159}", value) for value in ids):
        raise RuntimeError("Invalid Dreamina resource ID")
    if len(set(ids)) != job.n:
        raise RuntimeError("Duplicate Dreamina resource IDs")

    upload = config.oss_client(internal=True)
    signing = config.oss_client(internal=False)
    keys = []
    try:
        with tempfile.TemporaryDirectory(prefix="cdr-jimeng-") as temp:
            for index, resource in enumerate(ids, 1):
                if resources[index - 1].get("sourceProjectId") not in (None, config.project):
                    raise RuntimeError("Unexpected Dreamina source canvas")
                path = Path(temp) / f"{index}.image"
                result = cli_json(config, ["resource", "download", resource, *project, "--output", str(path)],
                                  min(35, deadline - time.monotonic()))
                media, extension = check_image(path, result, resource)
                key = f"jobs/{submit_id}/{index}.{extension}"
                keys.append(key)
                with path.open("rb") as image:
                    upload.put_object(oss.PutObjectRequest(
                        bucket=config.bucket, key=key, body=image, content_type=media,
                        content_length=path.stat().st_size, cache_control="private, no-store",
                    ))
                if time.monotonic() > deadline:
                    raise TimeoutError()
        return [
            signing.presign(oss.GetObjectRequest(bucket=config.bucket, key=key),
                            expires=timedelta(minutes=10)).url for key in keys
        ]
    except Exception:
        for key in keys:
            try:
                upload.delete_object(oss.DeleteObjectRequest(bucket=config.bucket, key=key))
            except Exception:
                # The bucket lifecycle policy also covers incomplete jobs and process crashes.
                pass
        raise


def create_app() -> FastAPI:
    config = Settings.from_environment()
    app = FastAPI(docs_url=None, openapi_url=None, redoc_url=None)
    slot = asyncio.Lock()

    @app.post("/generate")
    async def post(request: Request):
        supplied = request.headers.get("Authorization", "").encode("utf-8")
        if not hmac.compare_digest(supplied, b"Bearer " + config.token):
            raise HTTPException(401, "Invalid executor credential")
        if request.headers.get("Content-Type", "").partition(";")[0].lower() != "application/json":
            raise HTTPException(415, "Expected JSON")
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_REQUEST_BYTES:
                raise HTTPException(413, "Request too large")
            data.extend(chunk)
        try:
            job = Job.model_validate_json(data)
        except ValidationError:
            raise HTTPException(422, "Invalid request") from None
        if job.n not in (1, 2, 4) or "\0" in job.prompt:
            raise HTTPException(422, "Invalid request")
        if slot.locked():
            raise HTTPException(429, "Dreamina executor is busy")
        async with slot:
            try:
                return {"image_urls": await asyncio.to_thread(generate, config, job)}
            except (TimeoutError, subprocess.TimeoutExpired):
                raise HTTPException(504, "Dreamina job timed out") from None
            except Exception:
                raise HTTPException(502, "Dreamina job failed") from None

    return app
