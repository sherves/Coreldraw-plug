"""Encoded image storage and single-range HTTP downloads."""

import asyncio
import errno
import fcntl
import logging
import os
import re
import stat
import time
from collections.abc import AsyncIterable, AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

import anyio
from starlette.exceptions import HTTPException
from starlette.responses import StreamingResponse

from .errors import CacheFull, GatewayError

CHUNK_SIZE = 256 * 1024
CACHE_TTL_SECONDS = 30 * 60
CLEANUP_INTERVAL_SECONDS = 60
MEDIA_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
EXTENSIONS = {content_type: extension for extension, content_type in MEDIA_TYPES.items()}
CACHE_FILE = re.compile(r"([a-f0-9]{32})\.(png|jpg|webp)")
TEMP_FILE = re.compile(r"[a-f0-9]{32}\.part")
BYTE_RANGE = re.compile(r"bytes=([0-9]*)-([0-9]*)", re.IGNORECASE)
LOGGER = logging.getLogger(__name__)


async def blocks(chunks: AsyncIterable[bytes]) -> AsyncIterator[bytes]:
    """Coalesce transport fragments and split large fragments into disk blocks."""
    buffer = bytearray()
    async for chunk in chunks:
        view = memoryview(chunk)
        for offset in range(0, len(view), CHUNK_SIZE):
            fragment = view[offset : offset + CHUNK_SIZE]
            needed = CHUNK_SIZE - len(buffer)
            buffer.extend(fragment[:needed])
            if len(buffer) == CHUNK_SIZE:
                yield bytes(buffer)
                buffer.clear()
            buffer.extend(fragment[needed:])
    if buffer:
        yield bytes(buffer)


@dataclass(frozen=True)
class CacheEntry:
    cache_id: str
    path: Path
    size: int
    media_type: str
    created_at: float

    def download_info(self) -> dict:
        return {
            "cache_id": self.cache_id,
            "download_url": f"/api/v1/download/{self.cache_id}",
            "size": self.size,
            "content_type": self.media_type,
        }


@dataclass
class OpenImage:
    entry: CacheEntry
    file: BinaryIO

    async def chunks(self, start: int = 0, size: int | None = None) -> AsyncIterator[bytes]:
        await anyio.to_thread.run_sync(self.file.seek, start)
        remaining = self.entry.size - start if size is None else size
        while remaining:
            chunk = await anyio.to_thread.run_sync(self.file.read, min(remaining, CHUNK_SIZE))
            if not chunk:
                raise OSError("Cached image ended unexpectedly")
            remaining -= len(chunk)
            yield chunk


class StreamCache:
    def __init__(
        self,
        root: Path,
        max_bytes: int,
        *,
        clock: Callable[[], float] = time.time,
    ):
        self.root = root
        self.max_bytes = max_bytes
        self.clock = clock
        self._lock = asyncio.Lock()
        self._owner: int | None = None
        self._entries: dict[str, CacheEntry] = {}
        self._readers: dict[str, int] = {}
        self._bytes = 0

    async def start(self) -> None:
        await anyio.to_thread.run_sync(self._load)
        try:
            await self.cleanup_expired()
        except BaseException:
            await self.close()
            raise

    def _load(self) -> None:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise RuntimeError("Cache must be a private directory owned by the gateway user")
        owner = os.open(self.root / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            # A single worker owns the cache, including pending writes and active readers.
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._entries.clear()
            self._bytes = 0
            for path in self.root.iterdir():
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    continue
                if TEMP_FILE.fullmatch(path.name):
                    path.unlink()
                    continue
                self._bytes += info.st_size
                match = CACHE_FILE.fullmatch(path.name)
                if match:
                    cache_id, extension = match.groups()
                    self._entries[cache_id] = CacheEntry(
                        cache_id, path, info.st_size, MEDIA_TYPES[extension], info.st_mtime
                    )
        except BaseException:
            os.close(owner)
            raise
        self._owner = owner

    async def close(self) -> None:
        with anyio.CancelScope(shield=True):
            if self._owner is not None:
                await anyio.to_thread.run_sync(os.close, self._owner)
                self._owner = None

    async def save(
        self, chunks: AsyncIterable[bytes], media_type: str, *,
        validate: Callable[[Path, int], None] | None = None,
    ) -> CacheEntry:
        cache_id = uuid4().hex
        temporary = self.root / f"{cache_id}.part"
        target = self.root / f"{cache_id}.{EXTENSIONS[media_type]}"
        reserved = 0
        published = False
        try:
            file = await anyio.open_file(temporary, "xb")
            try:
                async for block in blocks(chunks):
                    async with self._lock:
                        if self._bytes + len(block) > self.max_bytes:
                            await self._cleanup_locked()
                        if self._bytes + len(block) > self.max_bytes:
                            raise CacheFull()
                        reserved += len(block)
                        self._bytes += len(block)
                    if await file.write(block) != len(block):
                        raise CacheFull()
            finally:
                with anyio.CancelScope(shield=True):
                    await file.aclose()
            if not reserved:
                raise GatewayError(400, "Empty image")
            if validate is not None:
                await anyio.to_thread.run_sync(validate, temporary, reserved)
            async with self._lock:
                now = self.clock()
                entry = CacheEntry(cache_id, target, reserved, media_type, now)

                def publish() -> None:
                    os.utime(temporary, (now, now))
                    temporary.replace(target)

                # A timeout cannot interrupt the rename and index update.
                with anyio.CancelScope(shield=True):
                    await anyio.to_thread.run_sync(publish)
                    self._entries[cache_id] = entry
                    published = True
            return entry
        except OSError as error:
            if error.errno in (errno.ENOSPC, errno.EDQUOT):
                raise CacheFull() from None
            raise
        finally:
            if not published:
                with anyio.CancelScope(shield=True):
                    await anyio.to_thread.run_sync(lambda: temporary.unlink(missing_ok=True))
                    async with self._lock:
                        self._bytes -= reserved

    @asynccontextmanager
    async def open(self, cache_id: str) -> AsyncIterator[OpenImage]:
        async with self._lock:
            entry = self._entries.get(cache_id)
            if entry is None or self.clock() - entry.created_at >= CACHE_TTL_SECONDS:
                raise GatewayError(404, "Cached image not found")
            file = await anyio.to_thread.run_sync(entry.path.open, "rb")
            self._readers[cache_id] = self._readers.get(cache_id, 0) + 1
        try:
            yield OpenImage(entry, file)
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(file.close)
                async with self._lock:
                    self._readers[cache_id] -= 1
                    if not self._readers[cache_id]:
                        del self._readers[cache_id]

    async def discard(self, cache_id: str) -> None:
        async with self._lock:
            await self._delete_locked(cache_id)

    @asynccontextmanager
    async def generation_batch(self) -> AsyncIterator[list[CacheEntry]]:
        entries: list[CacheEntry] = []
        try:
            yield entries
            await anyio.lowlevel.checkpoint_if_cancelled()
        except BaseException:
            with anyio.CancelScope(shield=True):
                for entry in entries:
                    await self.discard(entry.cache_id)
            raise

    async def _delete_locked(self, cache_id: str) -> bool:
        entry = self._entries.get(cache_id)
        if entry is None or cache_id in self._readers:
            return False
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(lambda: entry.path.unlink(missing_ok=True))
            self._bytes -= entry.size
            del self._entries[cache_id]
        return True

    async def _cleanup_locked(self) -> int:
        cutoff = self.clock() - CACHE_TTL_SECONDS
        expired = [entry.cache_id for entry in self._entries.values() if entry.created_at <= cutoff]
        removed = 0
        for cache_id in expired:
            removed += await self._delete_locked(cache_id)
        return removed

    async def cleanup_expired(self) -> int:
        async with self._lock:
            return await self._cleanup_locked()

    async def cleanup_loop(self) -> None:
        while True:
            await asyncio.sleep(CLEANUP_INTERVAL_SECONDS)
            try:
                await self.cleanup_expired()
            except OSError:
                LOGGER.warning("Image cache cleanup failed and will retry on the next sweep")


def parse_range(header: str, size: int) -> tuple[int, int]:
    match = BYTE_RANGE.fullmatch(header.strip())
    if not match or not size:
        raise ValueError("Invalid or unsatisfiable byte range")
    first, last = match.groups()
    if first:
        start, end = int(first), min(int(last), size - 1) if last else size - 1
        if start > end:
            raise ValueError("Unsatisfiable byte range")
        return start, end
    if not last or int(last) == 0:
        raise ValueError("Unsatisfiable suffix range")
    return max(0, size - int(last)), size - 1


def range_response(image: OpenImage, range_header: str | None) -> StreamingResponse:
    size = image.entry.size
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, no-store"}
    start, length, status = 0, size, 200
    if range_header is not None:
        try:
            start, end = parse_range(range_header, size)
        except ValueError:
            raise HTTPException(
                416, "Range not satisfiable",
                headers={**headers, "Content-Range": f"bytes */{size}"},
            ) from None
        length, status = end - start + 1, 206
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"

    headers["Content-Length"] = str(length)
    return StreamingResponse(
        image.chunks(start, length), status_code=status, headers=headers,
        media_type=image.entry.media_type,
    )
