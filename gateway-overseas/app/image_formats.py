"""Check encoded image containers without expanding their pixel data."""

import re
import struct
from collections.abc import AsyncIterable, AsyncIterator, Callable
from pathlib import Path
from typing import BinaryIO
from zlib import crc32

import anyio

from .errors import GatewayError, UpstreamProtocolError
from .stream_cache import CHUNK_SIZE, CacheEntry, OpenImage, StreamCache

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_DEPTHS = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8}, 4: {8, 16}, 6: {8, 16}}
JPEG_FRAME_MARKERS = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                      0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
JPEG_SCAN_END = re.compile(rb"\xff[^\x00\xff\xd0-\xd7]")
MAX_IMAGE_EDGE = 16384
MAX_IMAGE_PIXELS = 80 * 1024 * 1024
Dimensions = tuple[int, int]


def image_type(header: bytes) -> str | None:
    if header.startswith(PNG_SIGNATURE):
        return "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "image/webp"
    return None


def _read(file: BinaryIO, length: int) -> bytes:
    data = file.read(length)
    if len(data) != length:
        raise ValueError("Truncated image")
    return data


def _png_chunk(file: BinaryIO, end: int) -> tuple[int, bytes]:
    length, kind = struct.unpack(">I4s", _read(file, 8))
    if length > min(0x7FFFFFFF, end - file.tell() - 4) or not kind.isalpha() or not kind[2:3].isupper():
        raise ValueError("Invalid PNG chunk header")
    return length, kind


def _png_crc(file: BinaryIO, checksum: int, remaining: int) -> None:
    while remaining:
        data = _read(file, min(remaining, CHUNK_SIZE))
        remaining -= len(data)
        checksum = crc32(data, checksum)
    if checksum != int.from_bytes(_read(file, 4), "big"):
        raise ValueError("Invalid PNG chunk checksum")


def _png(file: BinaryIO, end: int) -> tuple[Dimensions, bool]:
    if _read(file, 8) != PNG_SIGNATURE or _png_chunk(file, end) != (13, b"IHDR"):
        raise ValueError("Missing PNG header")
    header = _read(file, 13)
    width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", header)
    if depth not in PNG_DEPTHS.get(color, ()) or compression or filtering or interlace not in (0, 1):
        raise ValueError("Invalid PNG header")
    _png_crc(file, crc32(header, crc32(b"IHDR")), 0)

    palette = False
    image_bytes = 0
    zlib_header = bytearray()
    data_started = False
    data_ended = False
    while True:
        length, kind = _png_chunk(file, end)
        checksum = crc32(kind)
        if kind == b"IDAT":
            if data_ended or (color == 3 and not palette):
                raise ValueError("Invalid PNG image data order")
            data_started = True
            image_bytes += length
            prefix = _read(file, min(length, 2 - len(zlib_header)))
            zlib_header.extend(prefix)
            checksum = crc32(prefix, checksum)
            length -= len(prefix)
        else:
            data_ended = data_started
            if kind == b"PLTE":
                if palette or data_ended or color in (0, 4) or length % 3 or not 0 < length <= 768:
                    raise ValueError("Invalid PNG palette")
                if color == 3 and length // 3 > 1 << depth:
                    raise ValueError("PNG palette exceeds its indexed color depth")
                palette = True
            elif kind == b"IEND":
                if length or image_bytes < 8 or file.tell() + 4 != end:
                    raise ValueError("Invalid PNG ending")
                method, flags = zlib_header
                if method & 0x0F != 8 or method >> 4 > 7 or flags & 0x20 or (method * 256 + flags) % 31:
                    raise ValueError("Invalid PNG compression header")
                _png_crc(file, checksum, 0)
                return (width, height), color in (4, 6)
            elif kind[:1].isupper():
                raise ValueError("Unexpected critical PNG chunk")
        _png_crc(file, checksum, length)


def _jpeg_scan(file: BinaryIO, end: int) -> None:
    start = file.tell()
    while file.tell() < end:
        offset = file.tell()
        data = _read(file, min(CHUNK_SIZE, end - offset))
        marker = JPEG_SCAN_END.search(data)
        if marker:
            boundary = offset + marker.start()
            if boundary == start:
                raise ValueError("Empty JPEG scan")
            file.seek(boundary)
            return
        # Recheck a final FF with the next block to detect split markers.
        if data.endswith(b"\xff") and file.tell() < end:
            file.seek(-1, 1)
    raise ValueError("Missing JPEG scan terminator")


def _jpeg(file: BinaryIO, end: int) -> Dimensions:
    if _read(file, 2) != b"\xff\xd8":
        raise ValueError("Missing JPEG start marker")
    dimensions = None
    scanned = False
    while file.tell() < end:
        if _read(file, 1) != b"\xff":
            raise ValueError("Invalid JPEG marker")
        marker = _read(file, 1)[0]
        while marker == 0xFF:
            marker = _read(file, 1)[0]
        if marker == 0xD9 and dimensions and scanned and file.tell() == end:
            return dimensions
        if marker < 0xC0 or 0xD0 <= marker <= 0xD9:
            raise ValueError("Unexpected JPEG marker")

        length = int.from_bytes(_read(file, 2), "big") - 2
        segment_end = file.tell() + length
        if length < 0 or segment_end > end:
            raise ValueError("Truncated JPEG segment")
        if marker in JPEG_FRAME_MARKERS:
            if dimensions or length < 6:
                raise ValueError("Invalid JPEG frame")
            _, height, width, components = struct.unpack(">BHHB", _read(file, 6))
            if not components or length != 6 + 3 * components:
                raise ValueError("Invalid JPEG frame components")
            dimensions = (width, height)
        if marker == 0xDA:
            if not dimensions or length < 4:
                raise ValueError("Invalid JPEG scan header")
            components = _read(file, 1)[0]
            if not components or length != 4 + 2 * components:
                raise ValueError("Invalid JPEG scan components")
            file.seek(segment_end)
            _jpeg_scan(file, end)
            scanned = True
        else:
            file.seek(segment_end)
    raise ValueError("Missing JPEG ending")


def _u24(data: bytes) -> int:
    return int.from_bytes(data, "little")


def _webp_chunk(file: BinaryIO, end: int) -> tuple[bytes, int, int]:
    kind, length = struct.unpack("<4sI", _read(file, 8))
    next_chunk = file.tell() + length + (length % 2)
    if next_chunk > end:
        raise ValueError("Truncated WebP chunk")
    return kind, length, next_chunk


def _webp_pixels(file: BinaryIO, kind: bytes, length: int) -> Dimensions:
    if kind == b"VP8L" and length > 5:
        header = _read(file, 5)
        bits = int.from_bytes(header[1:], "little")
        if header[0] == 0x2F and bits >> 29 == 0:
            return 1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF)
    if kind == b"VP8 " and length > 10:
        header = _read(file, 10)
        tag = _u24(header[:3])
        if not tag & 1 and header[3:6] == b"\x9d\x01\x2a" and 0 < tag >> 5 <= length - 10:
            width, height = struct.unpack("<HH", header[6:])
            return width & 0x3FFF, height & 0x3FFF
    raise ValueError("Invalid WebP image header")


def _webp_finish_chunk(file: BinaryIO, length: int, next_chunk: int) -> None:
    if length % 2:
        file.seek(next_chunk - 1)
        if _read(file, 1) != b"\x00":
            raise ValueError("Invalid WebP chunk padding")
    else:
        file.seek(next_chunk)


def _webp_frame(file: BinaryIO, length: int, canvas: Dimensions) -> None:
    if length < 16:
        raise ValueError("Truncated WebP frame")
    end = file.tell() + length
    header = _read(file, 16)
    x, y = 2 * _u24(header[:3]), 2 * _u24(header[3:6])
    width, height = 1 + _u24(header[6:9]), 1 + _u24(header[9:12])
    if x + width > canvas[0] or y + height > canvas[1] or header[15] & 0xFC:
        raise ValueError("Invalid WebP frame bounds")
    pixels = None
    while file.tell() < end:
        kind, length, next_chunk = _webp_chunk(file, end)
        if kind in (b"VP8 ", b"VP8L"):
            if pixels is not None:
                raise ValueError("Repeated WebP frame image")
            pixels = _webp_pixels(file, kind, length)
        _webp_finish_chunk(file, length, next_chunk)
    if pixels != (width, height):
        raise ValueError("Missing or mismatched WebP frame image")


def _webp(file: BinaryIO, end: int) -> Dimensions:
    header = _read(file, 12)
    if image_type(header) != "image/webp" or int.from_bytes(header[4:8], "little") + 8 != end:
        raise ValueError("Invalid WebP container length")
    canvas = dimensions = None
    animated = animation_header = frames = False
    while file.tell() < end:
        first = file.tell() == 12
        kind, length, next_chunk = _webp_chunk(file, end)
        if first and kind not in (b"VP8X", b"VP8 ", b"VP8L"):
            raise ValueError("Missing initial WebP image or canvas")
        if kind == b"VP8X":
            if not first or length != 10:
                raise ValueError("Invalid WebP canvas header")
            extended = _read(file, 10)
            if extended[0] & 0xC1 or any(extended[1:4]):
                raise ValueError("Invalid WebP canvas flags")
            canvas = 1 + _u24(extended[4:7]), 1 + _u24(extended[7:10])
            animated = bool(extended[0] & 0x02)
        elif kind == b"ANIM":
            if not animated or animation_header or length != 6:
                raise ValueError("Invalid WebP animation header")
            animation_header = True
        elif kind == b"ANMF":
            if not animation_header:
                raise ValueError("Missing WebP animation header")
            _webp_frame(file, length, canvas)
            frames = True
        elif kind in (b"VP8 ", b"VP8L"):
            if animated or dimensions is not None:
                raise ValueError("Unexpected WebP image chunk")
            dimensions = _webp_pixels(file, kind, length)
        _webp_finish_chunk(file, length, next_chunk)
    if animated and frames:
        return canvas
    if dimensions is None or (canvas is not None and dimensions != canvas):
        raise ValueError("Missing or mismatched WebP image chunk")
    return dimensions


def _inspect(file: BinaryIO, size: int, media_type: str, require_alpha: bool = False) -> Dimensions:
    file.seek(0)
    explicit_alpha = False
    if media_type == "image/png":
        dimensions, explicit_alpha = _png(file, size)
    elif media_type == "image/jpeg":
        dimensions = _jpeg(file, size)
    else:
        dimensions = _webp(file, size)
    width, height = dimensions
    if min(dimensions) < 1 or max(dimensions) > MAX_IMAGE_EDGE or width * height > MAX_IMAGE_PIXELS:
        raise ValueError("Image dimensions exceed permitted bounds")
    if require_alpha and not explicit_alpha:
        raise ValueError("A PNG with an explicit alpha channel is required")
    return dimensions


async def source_dimensions(source: OpenImage) -> Dimensions:
    try:
        return await anyio.to_thread.run_sync(
            _inspect, source.file, source.entry.size, source.entry.media_type,
        )
    except ValueError:
        raise GatewayError(400, "Invalid source image container or dimensions") from None


async def cache_encoded_image(
    cache: StreamCache,
    chunks: AsyncIterable[bytes],
    *,
    client_media_type: str | None = None,
    require_alpha: bool = False,
    check_dimensions: Callable[[int, int], None] | None = None,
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

    def validate(path: Path, size: int) -> None:
        try:
            with path.open("rb") as file:
                dimensions = _inspect(file, size, media_type, require_alpha)
            if check_dimensions is not None:
                check_dimensions(*dimensions)
        except ValueError:
            if client_media_type is not None:
                raise GatewayError(400, "Invalid source image container or dimensions") from None
            raise UpstreamProtocolError() from None

    return await cache.save(image_bytes(), media_type, validate=validate)
