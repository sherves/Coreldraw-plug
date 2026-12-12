import asyncio
import base64
import json

import httpx
import pytest

from app.codex_sub_adapter import CodexSubscriptionAdapter
from app.config import Settings
from app.models import GenerateRequest
from app.stream_cache import StreamCache
from image_fixtures import png


@pytest.mark.anyio
async def test_codex_requests_serialize_and_cool_down(tmp_path):
    clock = asyncio.get_running_loop().time
    starts, ends = [], []
    active, peak = 0, 0

    async def upstream(request):
        nonlocal active, peak
        assert request.url == "http://127.0.0.1:8787/v1/images/generations"
        assert request.headers["Authorization"] == "Bearer mock-bridge-secret"
        payload = json.loads(request.content)
        assert payload["quality"] == "medium"
        assert type(payload["n"]) is int and payload["n"] == 1
        active += 1
        peak = max(peak, active)
        starts.append(clock())
        await asyncio.sleep(0.03)
        ends.append(clock())
        active -= 1
        encoded = base64.b64encode(png(tag=payload["prompt"].encode())).decode()
        return httpx.Response(200, json={"data": [{"b64_json": encoded}]})

    settings = Settings(
        _env_file=None, cache_dir=tmp_path, codex_min_interval_seconds=1,
        codex_proxy_bearer="mock-bridge-secret", codex_base_url="http://127.0.0.1:8787",
    )
    cache = StreamCache(tmp_path, 1000)
    await cache.start()
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            adapter = CodexSubscriptionAdapter(settings, client, cache)
            batch, single = await asyncio.gather(
                adapter.generate(GenerateRequest(channel="codex", prompt="batch", n=4)),
                adapter.generate(GenerateRequest(channel="codex", prompt="single")),
            )
    finally:
        await cache.close()
    assert peak == 1
    assert len(batch) == 4 and len(single) == 1
    assert len({entry.cache_id for entry in batch + single}) == 5
    assert all(entry.path.read_bytes() == png(tag=b"batch") for entry in batch)
    assert single[0].path.read_bytes() == png(tag=b"single")
    assert all(start - end >= 0.99 for start, end in zip(starts[1:], ends))
