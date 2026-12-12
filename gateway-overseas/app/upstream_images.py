"""Read selected Base64 strings from a streamed upstream JSON document."""

import base64
import binascii
import json
import re
from collections.abc import AsyncIterable, AsyncIterator, Callable

import anyio
import httpx

from .errors import GatewayError, UpstreamProtocolError
from .image_formats import cache_encoded_image
from .stream_cache import CHUNK_SIZE, CacheEntry, StreamCache

STRING_TEXT = re.compile(rb'[^"\\\x00-\x1f]+')
WHITESPACE = re.compile(rb"[ \r\n\t]*")
SCALAR = re.compile(rb"[^ \r\n\t,\]}]*")
ImagePath = tuple[str | None, ...]


class JSONImages:
    def __init__(self, chunks: AsyncIterable[bytes], image_path: ImagePath):
        self.chunks = aiter(chunks)
        self.image_path = image_path
        self.buffer = b""
        self.offset = 0

    async def _peek(self) -> int | None:
        while self.offset == len(self.buffer):
            chunk = await anext(self.chunks, None)
            if chunk is None:
                return None
            self.buffer = chunk
            self.offset = 0
        return self.buffer[self.offset]

    async def _next(self) -> int | None:
        byte = await self._peek()
        if byte is not None:
            self.offset += 1
        return byte

    async def _expect(self, byte: int) -> None:
        if await self._next() != byte:
            raise UpstreamProtocolError()

    async def _whitespace(self) -> int | None:
        while await self._peek() is not None:
            self.offset = WHITESPACE.match(self.buffer, self.offset).end()
            if self.offset < len(self.buffer):
                return self.buffer[self.offset]
        return None

    async def _string(self) -> AsyncIterator[bytes]:
        await self._expect(ord('"'))
        while (byte := await self._peek()) is not None:
            if byte == ord('"'):
                self.offset += 1
                return
            if byte == ord("\\"):
                escape = bytearray([await self._next()])
                kind = await self._next()
                if kind is None:
                    break
                escape.append(kind)
                if kind == ord("u"):
                    for _ in range(4):
                        digit = await self._next()
                        if digit is None:
                            raise UpstreamProtocolError()
                        escape.append(digit)
                try:
                    yield json.loads(b'"' + escape + b'"').encode("utf-8", "surrogatepass")
                except ValueError:
                    raise UpstreamProtocolError() from None
                continue
            match = STRING_TEXT.match(self.buffer, self.offset)
            if match is None:
                break
            self.offset = match.end()
            yield match[0]
        raise UpstreamProtocolError()

    async def _key(self) -> str:
        key = bytearray()
        async for fragment in self._string():
            key.extend(fragment)
            if len(key) > 256:
                raise UpstreamProtocolError()
        try:
            return key.decode("utf-8", "surrogatepass")
        except ValueError:
            raise UpstreamProtocolError() from None

    async def _skip_scalar(self) -> None:
        value = bytearray()
        while await self._peek() is not None:
            match = SCALAR.match(self.buffer, self.offset)
            value.extend(match[0])
            self.offset = match.end()
            if len(value) > 128:
                raise UpstreamProtocolError()
            if self.offset < len(self.buffer):
                break
        try:
            json.loads(value)
        except (ValueError, RecursionError):
            raise UpstreamProtocolError() from None

    async def _base64(self) -> AsyncIterator[bytes]:
        pending = b""
        padded = False
        async for fragment in self._string():
            if padded:
                raise UpstreamProtocolError()
            value = pending + fragment
            boundary = len(value) // 4 * 4
            complete, pending = value[:boundary], value[boundary:]
            if not complete:
                continue
            try:
                decoded = base64.b64decode(complete, validate=True)
            except binascii.Error:
                raise UpstreamProtocolError() from None
            padded = b"=" in complete
            yield decoded
        if pending:
            raise UpstreamProtocolError()

    async def _walk(self, path: ImagePath) -> AsyncIterator[AsyncIterator[bytes]]:
        if len(path) > 32:
            raise UpstreamProtocolError()
        token = await self._whitespace()
        if path == self.image_path:
            if token != ord('"'):
                raise UpstreamProtocolError()
            yield self._base64()
        elif token in (ord("{"), ord("[")):
            self.offset += 1
            is_object = token == ord("{")
            closing = ord("}") if is_object else ord("]")
            if await self._whitespace() == closing:
                self.offset += 1
                return
            while True:
                key = None
                if is_object:
                    key = await self._key()
                    await self._whitespace()
                    await self._expect(ord(":"))
                async for image in self._walk((*path, key)):
                    yield image
                separator = await self._whitespace()
                if separator == closing:
                    self.offset += 1
                    return
                await self._expect(ord(","))
                await self._whitespace()
        elif token == ord('"'):
            async for _ in self._string():
                pass
        else:
            await self._skip_scalar()

    async def images(self) -> AsyncIterator[AsyncIterator[bytes]]:
        async for image in self._walk(()):
            yield image
        if await self._whitespace() is not None:
            raise UpstreamProtocolError()


async def save_provider_response(
    response: httpx.Response,
    cache: StreamCache,
    image_path: ImagePath,
    *,
    max_images: int = 1,
    allow_binary: bool = False,
    require_alpha: bool = False,
    check_dimensions: Callable[[int, int], None] | None = None,
) -> list[CacheEntry]:
    if response.status_code in (429, 503):
        raise GatewayError(503, "Image provider temporarily unavailable")
    if not response.is_success:
        raise GatewayError(502, "Image provider rejected the request")

    chunks = response.aiter_bytes(CHUNK_SIZE)
    media_type = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()

    async def save(image: AsyncIterable[bytes]) -> CacheEntry:
        return await cache_encoded_image(
            cache, image, require_alpha=require_alpha, check_dimensions=check_dimensions,
        )

    if allow_binary and media_type in ("image/png", "image/jpeg", "image/webp"):
        return [await save(chunks)]
    if media_type != "application/json":
        raise UpstreamProtocolError()

    entries = []
    try:
        async for image in JSONImages(chunks, image_path).images():
            if len(entries) >= max_images:
                raise UpstreamProtocolError()
            entries.append(await save(image))
        if not entries:
            raise UpstreamProtocolError()
    except BaseException:
        with anyio.CancelScope(shield=True):
            for entry in entries:
                await cache.discard(entry.cache_id)
        raise
    return entries
