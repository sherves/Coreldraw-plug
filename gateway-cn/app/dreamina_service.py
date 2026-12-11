"""Run the Dreamina CLI and expose only CDN URL text and credit counts."""
from __future__ import annotations

import asyncio
import html
import json
import os
import re
import signal
import time
from collections.abc import Iterator
from urllib.parse import urlsplit

from .sub_vault import valid_dns_name

_MAX_CLI_OUTPUT = 128 * 1024
_URL = re.compile(r"""(?<![\w/])https://[^\s<>"'\\`]+""", re.IGNORECASE)
_CDN_DOMAINS = ("byteimg.com",)
_CREDIT_KEYS = (
    "total_credit", "credit_total", "remaining_credit", "credit_remain",
    "credit_balance", "available_credit", "available_credits", "remaining",
    "balance", "credits", "credit",
)
_CREDIT_LINE = re.compile(
    r"""(?im)(?:^\s*|["'])(?:total[ _]?credits?|credit[ _]?(?:total|remain|balance)|"""
    r"""(?:available|remaining)[ _]?credits?|credits?|积分余额|剩余积分|总积分|可用积分)"""
    r"""["']?\s*[:：=]\s*["']?([0-9][0-9,]*)(?![\d.,])"""
)
_FACE_KEYS = {"face_detected", "has_face", "real_person_detected"}
_FACE_MESSAGE = re.compile(
    r"real[ _-]?person[ _-]?(?:detected|not[ _-]?allowed)|"
    r"contains? (?:a )?real person|"
    r"真人(?:实拍)?(?:肖像|人脸).{0,10}(?:限制|不支持|拦截)|"
    r"(?:检测到|包含|含有)真人(?:实拍)?(?:肖像|人脸)",
    re.IGNORECASE,
)


class DreaminaError(RuntimeError):
    pass


class DreaminaTimeout(DreaminaError):
    pass


class ReferenceFaceDetected(DreaminaError):
    pass


def _split_output(text: str) -> tuple[list[object], str]:
    try:
        return [json.loads(text)], ""
    except (ValueError, RecursionError):
        pass
    documents = []
    logs = []
    for line in text.splitlines():
        if line.lstrip().startswith(("{", "[")):
            try:
                documents.append(json.loads(line))
            except (ValueError, RecursionError):
                pass
            else:
                continue
        logs.append(line)
    return documents, "\n".join(logs)


def _walk(document: object) -> Iterator[object]:
    stack = [document]
    while stack:
        value = stack.pop()
        yield value
        if isinstance(value, dict):
            stack.extend(reversed(value.values()))
        elif isinstance(value, list):
            stack.extend(reversed(value))


def _cdn_url(value: str) -> bool:
    if len(value) > 4096 or re.search(r"[\s\x00-\x1f\x7f\\]", value):
        return False
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname or ""
        return (
            parsed.scheme == "https"
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
            and valid_dns_name(hostname)
            and any(hostname == domain or hostname.endswith("." + domain) for domain in _CDN_DOMAINS)
            and bool(parsed.path.strip("/"))
        )
    except ValueError:
        return False


def _text_urls(text: str) -> Iterator[str]:
    cleaned = html.unescape(text.replace(r"\/", "/"))
    for match in _URL.finditer(cleaned):
        yield match.group().rstrip(").,];}")


def extract_cdn_links(output: str) -> list[str]:
    """Parse structured output, then recover CDN links from mixed CLI logs."""
    links: dict[str, None] = {}
    documents, text = _split_output(output)
    for document in documents:
        for value in _walk(document):
            if isinstance(value, str):
                candidates = (value,) if _cdn_url(value) else _text_urls(value)
                for candidate in candidates:
                    if _cdn_url(candidate):
                        links.setdefault(candidate, None)
    for value in _text_urls(text):
        if _cdn_url(value):
            links.setdefault(value, None)
    return list(links)


def _credit_number(value: object) -> int | None:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", value):
        try:
            return int(value.replace(",", ""))
        except ValueError:
            return None
    return None


def parse_credit(output: str) -> int:
    documents, _ = _split_output(output)
    records = [
        {re.sub(r"(?<=[a-z])(?=[A-Z])", "_", key).lower(): value for key, value in record.items()}
        for document in documents
        for record in _walk(document)
        if isinstance(record, dict)
    ]
    for key in _CREDIT_KEYS:
        for record in records:
            amount = _credit_number(record.get(key))
            if amount is not None:
                return amount
    for match in _CREDIT_LINE.finditer(output):
        amount = _credit_number(match.group(1))
        if amount is not None:
            return amount
    raise DreaminaError("Dreamina credit count unavailable")


def detect_reference_face(output: str) -> bool:
    documents, logs = _split_output(output)
    for document in documents:
        for value in _walk(document):
            if not isinstance(value, dict):
                continue
            if any(value.get(key) is True for key in _FACE_KEYS):
                return True
            for key in ("error", "message", "error_code", "error_message"):
                message = value.get(key)
                if isinstance(message, str) and _FACE_MESSAGE.search(message):
                    return True
    return bool(_FACE_MESSAGE.search(logs))


async def _read_output(stream: asyncio.StreamReader) -> str:
    output = bytearray()
    while chunk := await stream.read(8192):
        output.extend(chunk)
        if len(output) > _MAX_CLI_OUTPUT:
            raise DreaminaError("Dreamina CLI output exceeded the size limit")
    return output.decode("utf-8", errors="replace")


class DreaminaService:
    def __init__(
        self,
        executable: str,
        generate_args: tuple[str, ...],
        *,
        timeout_seconds: float,
        credit_cache_seconds: int,
        max_concurrent: int,
        credit_args: tuple[str, ...] | None = None,
    ) -> None:
        self.executable = executable
        self.generate_args = generate_args
        self.supports_generation_count = any("{n}" in arg for arg in generate_args)
        self.credit_args = credit_args
        self.timeout_seconds = timeout_seconds
        self.credit_cache_seconds = credit_cache_seconds
        self.slots = asyncio.Semaphore(max_concurrent)
        self.credit_lock = asyncio.Lock()
        self.cached_credit: tuple[int, float] | None = None

    async def _run(self, *args: str) -> tuple[str, str]:
        async with self.slots:
            try:
                process = await asyncio.create_subprocess_exec(
                    self.executable,
                    *args,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    start_new_session=True,
                )
            except (OSError, ValueError):
                raise DreaminaError("Dreamina CLI could not start") from None
            assert process.stdout is not None and process.stderr is not None
            tasks = (
                asyncio.create_task(_read_output(process.stdout)),
                asyncio.create_task(_read_output(process.stderr)),
                asyncio.create_task(process.wait()),
            )
            reads = asyncio.gather(*tasks)
            try:
                # Shield the readers so cleanup can drain the pipes after killing the group.
                stdout, stderr, code = await asyncio.wait_for(
                    asyncio.shield(reads), timeout=self.timeout_seconds
                )
            except BaseException as exc:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                for task in tasks:
                    task.cancel()
                await asyncio.gather(
                    reads, *tasks, return_exceptions=True
                )
                await asyncio.gather(process.stdout.read(), process.stderr.read(), process.wait())
                if isinstance(exc, TimeoutError):
                    raise DreaminaTimeout("Dreamina CLI timed out") from None
                raise
        if detect_reference_face(stdout) or detect_reference_face(stderr):
            raise ReferenceFaceDetected("Dreamina rejected a reference containing a face")
        if code:
            raise DreaminaError("Dreamina CLI failed")
        return stdout, stderr

    async def generate(self, prompt: str, aspect_ratio: str, n: int | None = None) -> list[str]:
        values = {"{prompt}": prompt, "{aspect_ratio}": aspect_ratio, "{n}": str(n or 1)}
        template = re.compile(r"\{prompt\}|\{aspect_ratio\}|\{n\}")
        args = [template.sub(lambda match: values[match.group()], arg) for arg in self.generate_args]
        stdout, stderr = await self._run(*args)
        links = list(dict.fromkeys(extract_cdn_links(stdout) + extract_cdn_links(stderr)))
        if not links:
            raise DreaminaError("Dreamina CLI did not return a supported CDN link")
        if n is not None:
            if len(links) < n:
                raise DreaminaError("Dreamina CLI returned too few supported CDN links")
            return links[:n]
        return links

    async def user_credit(self) -> int:
        async with self.credit_lock:
            if self.cached_credit is not None:
                credit, expires = self.cached_credit
                if time.monotonic() < expires:
                    return credit
            args = self.credit_args if self.credit_args else ("user_credit",)
            stdout, stderr = await self._run(*args)
            try:
                credit = parse_credit(stdout)
            except DreaminaError:
                credit = parse_credit(stderr)
            self.cached_credit = (credit, time.monotonic() + self.credit_cache_seconds)
            return credit
