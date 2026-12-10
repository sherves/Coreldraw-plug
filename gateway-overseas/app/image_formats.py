"""Inspect encoded image headers without decoding pixels."""

from collections.abc import AsyncIterable, AsyncIterator
from typing import BinaryIO

import anyio

from .errors import GatewayError, UpstreamProtocolError
from .stream_cache import CacheEntry, OpenImage, StreamCache

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_FRAME_MARKERS = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                      0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def image_type(header: bytes) -> str | None:
    if header.startswith(PNG_SIGNATURE):
        return "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "image/webp"
    return None


def _jpeg_short_edge(file: BinaryIO, size: int) -> int:
    file.seek(2)
    while file.tell() + 4 <= size:
        if file.read(1) != b"\xff":
            break
        marker = file.read(1)
        while marker == b"\xff":
            marker = file.read(1)
        if not marker or marker in (b"\x00", b"\xd9", b"\xda"):
            break
        length = int.from_bytes(file.read(2), "big")
        if length < 2 or file.tell() + length - 2 > size:
            break
        if marker[0] in JPEG_FRAME_MARKERS and length >= 7:
            frame = file.read(5)
            return min(int.from_bytes(frame[1:3], "big"), int.from_bytes(frame[3:5], "big"))
        file.seek(length - 2, 1)
    return 0


def _short_edge(file: BinaryIO, size: int) -> int:
    file.seek(0)
    header = file.read(30)
    if len(header) >= 24 and header.startswith(PNG_SIGNATURE) and header[8:16] == b"\x00\x00\x00\x0dIHDR":
        return min(int.from_bytes(header[16:20], "big"), int.from_bytes(header[20:24], "big"))
    if header.startswith(b"\xff\xd8\xff"):
        return _jpeg_short_edge(file, size)
    if image_type(header) == "image/webp":
        chunk_type = header[12:16]
        if chunk_type == b"VP8X" and len(header) >= 30:
            return 1 + min(int.from_bytes(header[24:27], "little"),
                           int.from_bytes(header[27:30], "little"))
        if chunk_type == b"VP8L" and len(header) >= 25 and header[20] == 0x2F:
            bits = int.from_bytes(header[21:25], "little")
            return 1 + min(bits & 0x3FFF, (bits >> 14) & 0x3FFF)
        if chunk_type == b"VP8 " and len(header) >= 30 and header[23:26] == b"\x9d\x01\x2a":
            return min(int.from_bytes(header[26:28], "little") & 0x3FFF,
                       int.from_bytes(header[28:30], "little") & 0x3FFF)
    return 0


async def source_short_edge(source: OpenImage) -> int:
    short_edge = await anyio.to_thread.run_sync(_short_edge, source.file, source.entry.size)
    if not short_edge:
        raise GatewayError(400, "Cannot read source dimensions from the image header")
    return short_edge


async def cache_encoded_image(
    cache: StreamCache,
    chunks: AsyncIterable[bytes],
    *,
    client_media_type: str | None = None,
) -> CacheEntry:
    stream = aiter(chunks)
    prefix = bytearray()
    remainder = b""
    while len(prefix) < 12:
        chunk = await anext(stream, None)
        if chunk is None:
            break
        needed = 12 - len(prefix)
        prefix.extend(chunk[:needed])
        remainder = chunk[needed:]

    media_type = image_type(prefix)
    if client_media_type is not None and media_type != client_media_type:
        raise GatewayError(415, "Image header does not match Content-Type")
    if media_type is None:
        raise UpstreamProtocolError()

    async def image_bytes() -> AsyncIterator[bytes]:
        yield bytes(prefix)
        if remainder:
            yield remainder
        async for chunk in stream:
            yield chunk

    return await cache.save(image_bytes(), media_type)
