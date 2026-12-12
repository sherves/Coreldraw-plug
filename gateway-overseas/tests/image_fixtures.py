"""Small encoded fixtures and solid-color PNGs at real print dimensions."""

import struct
import zlib
from functools import lru_cache

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


@lru_cache(maxsize=32)
def png(width=8, height=8, *, color=6, tag=b"", padding=0):
    channels = {0: 1, 2: 3, 4: 2, 6: 4}[color]
    header = struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0)
    encoder = zlib.compressobj(level=1)
    row = bytes(1 + width * channels)
    payload = b"".join(encoder.compress(row) for _ in range(height)) + encoder.flush()
    metadata = png_chunk(b"tEXt", b"Comment\0" + tag + b" " * padding) if tag or padding else b""
    return (
        PNG_SIGNATURE + png_chunk(b"IHDR", header) + png_chunk(b"IDAT", payload)
        + metadata + png_chunk(b"IEND", b"")
    )


def jpeg():
    """A single neutral grayscale sample with one DC and one AC Huffman symbol."""
    def segment(marker, data):
        return bytes((0xFF, marker)) + struct.pack(">H", len(data) + 2) + data

    table = b"\x01" + bytes(16)
    return (
        b"\xff\xd8"
        + segment(0xDB, b"\x00" + b"\x01" * 64)
        + segment(0xC0, b"\x08\x00\x01\x00\x01\x01\x01\x11\x00")
        + segment(0xC4, b"\x00" + table + b"\x10" + table)
        + segment(0xDA, b"\x01\x01\x00\x00\x3f\x00")
        + b"\x3f\xff\xd9"
    )


# A complete lossy 1 × 1 VP8 keyframe and its enclosing RIFF header.
WEBP = bytes.fromhex("52494646220000005745425056503820160000003001009d012a010001000ec0fe25a400037000000000")


def webp_container(chunks):
    return b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WEBP" + chunks


def riff_chunk(kind, data):
    return kind + struct.pack("<I", len(data)) + data + (b"\x00" if len(data) % 2 else b"")
