import asyncio
import base64
import json

import httpx
import pytest

from app.codex_sub_adapter import CodexSubscriptionAdapter
from app.config import Settings
from app.models import GenerateRequest
from app.stream_cache import StreamCache


@pytest.mark.anyio
async def test_codex_requests_serialize_and_cool_down(tmp_path):
    clock = asyncio.get_running_loop().time
    starts, ends = [], []
    active, peak = 0, 0

    async def upstream(request):
        nonlocal active, peak
        assert request.url == "http://127.0.0.1:8787/v1/images/generations"
        assert request.headers["Authorization"] == "Bearer mock-bridge-secret"
        assert json.loads(request.content)["quality"] == "medium"
        active += 1
        peak = max(peak, active)
        starts.append(clock())
        await asyncio.sleep(0.03)
        ends.append(clock())
        active -= 1
        encoded = base64.b64encode(b"\x89PNG\r\n\x1a\nmock-image").decode()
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
            results = await asyncio.gather(*[
                adapter.generate(GenerateRequest(channel="codex", prompt=f"Image {index}"))
                for index in range(3)
            ])
    finally:
        await cache.close()
    assert peak == 1
    assert len({result[0].cache_id for result in results}) == 3
    assert all(start - end >= 0.99 for start, end in zip(starts[1:], ends))
