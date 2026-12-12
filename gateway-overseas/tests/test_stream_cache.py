import asyncio
import base64
from itertools import cycle

import httpx
import pytest

from app.errors import CacheFull, GatewayError, UpstreamProtocolError
from app.stream_cache import CHUNK_SIZE, StreamCache, blocks
from app.upstream_images import JSONImages, save_provider_response
from image_fixtures import png


async def fragments(data, sizes):
    offset = 0
    for size in cycle(sizes):
        if offset == len(data):
            break
        yield data[offset : offset + size]
        offset = min(offset + size, len(data))


@pytest.mark.anyio
@pytest.mark.parametrize("tail", [0, 13])
async def test_cache_uses_256_kib_blocks(tmp_path, tail):
    original = (bytes(range(256)) * 2049)[: 2 * CHUNK_SIZE + tail]
    stream = lambda: fragments(original, [CHUNK_SIZE - 17, CHUNK_SIZE + 25, 3])
    expected = [CHUNK_SIZE, CHUNK_SIZE] + ([tail] if tail else [])
    assert [len(block) async for block in blocks(stream())] == expected

    cache = StreamCache(tmp_path, 3 * CHUNK_SIZE)
    await cache.start()
    try:
        result = await cache.save(stream(), "image/png")
        assert result.path.read_bytes() == original
        async with cache.open(result.cache_id) as image:
            assert [len(block) async for block in image.chunks()] == expected
        assert not list(tmp_path.glob("*.part"))
    finally:
        await cache.close()


@pytest.mark.anyio
async def test_expiry_uses_injected_clock_and_allows_active_reader_to_finish(tmp_path):
    now = [42.0]
    cache = StreamCache(tmp_path, 100, clock=lambda: now[0])
    await cache.start()
    try:
        entry = await cache.save(fragments(b"original", [2]), "image/png")
        now[0] += 1799
        assert await cache.cleanup_expired() == 0
        async with cache.open(entry.cache_id) as reader:
            now[0] += 1
            assert await cache.cleanup_expired() == 0
            with pytest.raises(GatewayError, match="not found"):
                async with cache.open(entry.cache_id):
                    pytest.fail("expired entry accepted a new reader")
            assert b"".join([chunk async for chunk in reader.chunks()]) == b"original"
        assert await cache.cleanup_expired() == 1
        assert not entry.path.exists()
    finally:
        await cache.close()


@pytest.mark.anyio
async def test_quota_reserved_during_concurrent_writes(tmp_path):
    cache = StreamCache(tmp_path, CHUNK_SIZE)
    await cache.start()
    first_part_written = asyncio.Event()
    release_first_writer = asyncio.Event()

    async def paused_source():
        yield b"x" * CHUNK_SIZE
        first_part_written.set()
        await release_first_writer.wait()

    try:
        writer = asyncio.create_task(cache.save(paused_source(), "image/png"))
        try:
            await first_part_written.wait()
            with pytest.raises(CacheFull) as rejected:
                await cache.save(fragments(b"y", [1]), "image/png")
            assert rejected.value.status == 507
        finally:
            release_first_writer.set()
            entry = await writer
        assert entry.size == CHUNK_SIZE
        assert not list(tmp_path.glob("*.part"))
    finally:
        await cache.close()


@pytest.mark.anyio
async def test_failed_upstream_document_removes_already_cached_images(tmp_path):
    cache = StreamCache(tmp_path, CHUNK_SIZE)
    await cache.start()
    # A complete first image was followed by an invalid response.
    image = base64.b64encode(png())
    response = httpx.Response(
        200, headers={"Content-Type": "application/json"},
        content=b'{"data":[{"b64_json":"' + image + b'"}], "broken":',
    )
    try:
        with pytest.raises(UpstreamProtocolError):
            await save_provider_response(response, cache, ("data", None, "b64_json"))
        assert not list(tmp_path.glob("*.png"))
        assert not list(tmp_path.glob("*.part"))
    finally:
        await cache.close()


@pytest.mark.anyio
async def test_json_image_parser_handles_escaped_base64_across_transport_fragments():
    data = b'{"ignored":"hello\\nworld","data":[{"b64_json":"\\/wA="}],"end":true}'
    parser = JSONImages(fragments(data, [1, 2, 1]), ("data", None, "b64_json"))
    assert [b"".join([part async for part in image]) async for image in parser.images()] == [b"\xff\x00"]
