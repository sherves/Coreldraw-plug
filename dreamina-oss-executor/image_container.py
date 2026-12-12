"""Check still-image container boundaries without decoding pixels."""

import re
import struct
import zlib
from mmap import ACCESS_READ, mmap


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_SCAN_MARKER = re.compile(rb"(?<!\xff)\xff++[\x01-\xcf\xd8-\xfe]")
JPEG_FRAME_MARKERS = {*range(0xC0, 0xC4), *range(0xC5, 0xC8), *range(0xC9, 0xCC), *range(0xCD, 0xD0)}


def png_complete(data: mmap) -> bool:
    offset = len(PNG_SIGNATURE)
    has_image_data = False
    with memoryview(data) as view:
        while offset + 12 <= len(data):
            length, kind = struct.unpack_from(">I4s", data, offset)
            end = offset + 8 + length
            if end + 4 > len(data):
                return False
            if zlib.crc32(view[offset + 4:end]) != struct.unpack_from(">I", data, end)[0]:
                return False
            if kind == b"IHDR":
                if offset != 8 or length != 13 or not all(struct.unpack_from(">II", data, offset + 8)):
                    return False
            elif offset == 8:
                return False
            if kind == b"IDAT" and length:
                has_image_data = True
            if kind == b"IEND":
                return has_image_data and length == 0 and end + 4 == len(data)
            offset = end + 4
    return False


def jpeg_complete(data: mmap) -> bool:
    offset = 2
    has_frame = has_scan = False
    while offset + 2 <= len(data) and data[offset] == 0xFF:
        while offset < len(data) and data[offset] == 0xFF:
            offset += 1
        if offset >= len(data):
            return False
        marker = data[offset]
        offset += 1
        if marker == 0xD9:
            return has_frame and has_scan and offset == len(data)
        if marker in (0, 0xD8) or 0xD0 <= marker <= 0xD7 or offset + 2 > len(data):
            return False
        length = struct.unpack_from(">H", data, offset)[0]
        end = offset + length
        if length < 2 or end > len(data):
            return False
        if marker in JPEG_FRAME_MARKERS:
            if length < 11 or not all(struct.unpack_from(">HH", data, offset + 3)):
                return False
            has_frame = True
        if marker == 0xDA:
            if length < 8 or not has_frame:
                return False
            following = JPEG_SCAN_MARKER.search(data, end)
            if following is None or following.start() == end:
                return False
            has_scan = True
            end = following.start()
        offset = end
    return False


def webp_complete(data: mmap) -> bool:
    if struct.unpack_from("<I", data, 4)[0] + 8 != len(data):
        return False
    offset = 12
    has_image = False
    while offset + 8 <= len(data):
        kind, length = struct.unpack_from("<4sI", data, offset)
        start = offset + 8
        end = start + length
        offset = end + (length % 2)
        if offset > len(data) or (length % 2 and data[end] != 0):
            return False
        if kind == b"VP8X" and (start != 20 or length != 10 or data[start] & 2):
            return False
        if kind in (b"VP8 ", b"VP8L"):
            if has_image:
                return False
            has_image = True
            if kind == b"VP8 ":
                if (length <= 10 or data[start] & 1 or data[start + 3:start + 6] != b"\x9d\x01\x2a"
                        or not all(dimension & 0x3FFF for dimension in struct.unpack_from("<HH", data, start + 6))):
                    return False
            elif length <= 5 or data[start] != 0x2F or data[start + 4] & 0xE0:
                return False
    return has_image and offset == len(data)


def check_container(image, media: str) -> None:
    checker = {"image/png": png_complete, "image/jpeg": jpeg_complete, "image/webp": webp_complete}[media]
    with mmap(image.fileno(), 0, access=ACCESS_READ) as data:
        if not checker(data):
            raise RuntimeError("Dreamina image container is incomplete or invalid")
