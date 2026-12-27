"""Tests for production /api/v2/codex/* bridge integration in gateway-overseas."""

import asyncio
import base64
import json
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from app.config import Settings
from app.main import create_app
from tests.image_fixtures import png

SHOP_TOKEN = "shop-test-token-alpha"
BRIDGE_TOKEN = "local-bridge-secret-token"
AUTH = {"Authorization": f"Bearer {SHOP_TOKEN}"}


def _settings(tmp_path, **overrides) -> Settings:
    cache_dir = tmp_path / "cache"
    state_dir = tmp_path / "codex_v2_state"
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    defaults = dict(
        shop_tokens=[SecretStr(SHOP_TOKEN)],
        cache_dir=cache_dir,
        codex_v2_enabled=True,
        codex_v2_bridge_bearer=SecretStr(BRIDGE_TOKEN),
        codex_v2_state_dir=state_dir,
        codex_v2_max_concurrent=3,
        codex_v2_lane_cooldown_seconds=0,
        codex_v2_unknown_quarantine_seconds=5,
    )
    defaults.update(overrides)
    return Settings(**defaults)


async def _poll_done(client: httpx.AsyncClient, job_id: str, timeout: float = 5.0) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        resp = await client.get(f"/api/v2/codex/jobs/{job_id}", headers=AUTH)
        assert resp.status_code == 200
        body = resp.json()
        if body["counts"]["queued"] == 0 and body["counts"]["running"] == 0:
            return body
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError(f"Job did not settle: {body}")
        await asyncio.sleep(0.05)


@pytest.mark.anyio
async def test_v2_disabled_by_default_returns_404(tmp_path):
    app = create_app(_settings(tmp_path, codex_v2_enabled=False))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            assert (await client.get("/api/v2/codex/capabilities", headers=AUTH)).status_code == 404
            v1 = await client.get("/api/v1/capabilities", headers=AUTH)
            assert v1.status_code == 200
            assert v1.json()["codex"]["enabled"] is False


@pytest.mark.anyio
async def test_v1_and_v2_mutually_exclusive(tmp_path):
    app = create_app(_settings(tmp_path, codex_proxy_bearer=SecretStr("v1-token")))
    with pytest.raises(RuntimeError, match="simultaneously"):
        async with app.router.lifespan_context(app):
            pass


@pytest.mark.anyio
async def test_v2_capabilities_auth_and_validation(tmp_path):
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            # v1 codex remains disabled while v2 is active
            v1 = await client.get("/api/v1/capabilities", headers=AUTH)
            assert v1.json()["codex"]["enabled"] is False

            # v2 capabilities shape
            caps = await client.get("/api/v2/codex/capabilities", headers=AUTH)
            assert caps.status_code == 200
            assert caps.headers["cache-control"] == "no-store"
            data = caps.json()
            assert data["default_speed"] == "normal"
            assert data["aspect_ratios"] == ["1:1", "3:2", "2:3"]
            assert data["modes"]["normal"] == {
                "available": True,
                "reason": None,
                "default_n": 1,
                "quick_counts": [1, 2, 3],
                "max_n": 8,
                "custom": True,
            }
            assert data["modes"]["fast"]["available"] is False
            assert data["modes"]["fast"]["reason"] == "disabled"

            # Unauthenticated POST returns 401 + not-submitted
            unauth = await client.post(
                "/api/v2/codex/jobs",
                headers={"Idempotency-Key": str(uuid4())},
                json={"prompt": "mug", "n": 1},
            )
            assert unauth.status_code == 401
            assert unauth.json() == {"code": "unauthorized"}
            assert unauth.headers["x-cdr-submission"] == "not-submitted"

            # Invalid key / extra field / non-int n / count > max_n / disabled fast
            bad_key = await client.post(
                "/api/v2/codex/jobs",
                headers={**AUTH, "Idempotency-Key": "not-a-uuid"},
                json={"prompt": "mug", "n": 1},
            )
            assert bad_key.status_code == 422
            assert bad_key.json() == {"code": "invalid_key"}
            assert bad_key.headers["x-cdr-submission"] == "not-submitted"

            bad_order = await client.post(
                "/api/v2/codex/jobs",
                headers={**AUTH, "Idempotency-Key": str(uuid4())},
                json={"prompt": "mug", "n": "1"},
            )
            assert bad_order.status_code == 422
            assert bad_order.json() == {"code": "invalid_order"}
            assert bad_order.headers["x-cdr-submission"] == "not-submitted"

            too_many = await client.post(
                "/api/v2/codex/jobs",
                headers={**AUTH, "Idempotency-Key": str(uuid4())},
                json={"prompt": "mug", "n": 9},
            )
            assert too_many.status_code == 422
            assert too_many.json() == {"code": "invalid_count"}
            assert too_many.headers["x-cdr-submission"] == "not-submitted"

            disabled_fast = await client.post(
                "/api/v2/codex/jobs",
                headers={**AUTH, "Idempotency-Key": str(uuid4())},
                json={"prompt": "mug", "n": 1, "speed": "fast"},
            )
            assert disabled_fast.status_code == 503
            assert disabled_fast.json() == {"code": "disabled"}
            assert disabled_fast.headers["x-cdr-submission"] == "not-submitted"


@pytest.mark.anyio
async def test_v2_three_way_parallel_idempotency_and_range_download(tmp_path):
    sample_png = png(1254, 1254, color=2, tag=b"codex-v2")
    b64_png = base64.b64encode(sample_png).decode("ascii")
    in_flight = 0
    max_in_flight = 0
    calls = []

    async def bridge_handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        assert request.headers["authorization"] == f"Bearer {BRIDGE_TOKEN}"
        assert request.url.path == "/v1/images/generations"
        body = json.loads(request.content)
        calls.append(body)
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        await asyncio.sleep(0.15)
        in_flight -= 1
        return httpx.Response(
            200,
            headers={"Content-Type": "application/json"},
            json={"created": 1797180801, "data": [{"b64_json": b64_png}]},
        )

    app = create_app(_settings(tmp_path), transport=httpx.MockTransport(bridge_handler))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            key = str(uuid4())
            payload = {"prompt": "teal mug", "aspect_ratio": "1:1", "speed": "normal", "n": 3}

            r1 = await client.post("/api/v2/codex/jobs", headers={**AUTH, "Idempotency-Key": key}, json=payload)
            assert r1.status_code == 202
            job_id = r1.json()["job_id"]

            # Same key + same params -> same job
            r2 = await client.post("/api/v2/codex/jobs", headers={**AUTH, "Idempotency-Key": key}, json=payload)
            assert r2.status_code == 202
            assert r2.json()["job_id"] == job_id

            # Same key + different params -> 409 key_conflict
            r3 = await client.post(
                "/api/v2/codex/jobs",
                headers={**AUTH, "Idempotency-Key": key},
                json={**payload, "n": 2},
            )
            assert r3.status_code == 409
            assert r3.json() == {"code": "key_conflict"}

            # Lookup by Idempotency-Key
            found = await client.get("/api/v2/codex/lookup", headers={**AUTH, "Idempotency-Key": key})
            assert found.status_code == 200
            assert found.json()["job_id"] == job_id

            done = await _poll_done(client, job_id)
            assert done["counts"]["ready"] == 3
            assert max_in_flight == 3
            assert len(calls) == 3

            # Range 206 download on item 2
            item2 = done["items"][1]
            assert item2["download_url"] == f"/api/v2/codex/jobs/{job_id}/images/2"
            assert item2["size"] == len(sample_png)
            assert isinstance(item2["expires_at"], int)

            part1 = await client.get(item2["download_url"], headers={**AUTH, "Range": "bytes=0-99"})
            assert part1.status_code == 206
            assert part1.content == sample_png[:100]

            full = await client.get(item2["download_url"], headers=AUTH)
            assert full.status_code == 200
            assert full.content == sample_png


@pytest.mark.anyio
async def test_v2_cancel_and_failure_states(tmp_path):
    sample_png = png(64, 64, color=2, tag=b"cancel")
    b64_png = base64.b64encode(sample_png).decode("ascii")
    gate = asyncio.Event()

    async def slow_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["prompt"] == "rate_limit":
            return httpx.Response(429, json={"error": "rate_limited"})
        if body["prompt"] == "server_500":
            return httpx.Response(500, text="upstream glitch")
        await gate.wait()
        return httpx.Response(
            200,
            headers={"Content-Type": "application/json"},
            json={"data": [{"b64_json": b64_png}]},
        )

    app = create_app(
        _settings(tmp_path, codex_v2_max_concurrent=1),
        transport=httpx.MockTransport(slow_handler),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            # 1) Submit n=3 with 1 lane -> cancel queued 2 & 3 while 1 is running
            r = await client.post(
                "/api/v2/codex/jobs",
                headers={**AUTH, "Idempotency-Key": str(uuid4())},
                json={"prompt": "slow", "n": 3},
            )
            job_id = r.json()["job_id"]
            await asyncio.sleep(0.15)
            cancelled = await client.post(f"/api/v2/codex/jobs/{job_id}/cancel", headers=AUTH)
            assert cancelled.status_code == 200
            assert cancelled.json()["counts"]["cancelled"] == 2
            gate.set()
            settled = await _poll_done(client, job_id)
            assert settled["counts"]["ready"] == 1
            assert settled["counts"]["cancelled"] == 2

            # 2) Confirmed 429 -> failed (no retry)
            r_429 = await client.post(
                "/api/v2/codex/jobs",
                headers={**AUTH, "Idempotency-Key": str(uuid4())},
                json={"prompt": "rate_limit", "n": 1},
            )
            s_429 = await _poll_done(client, r_429.json()["job_id"])
            assert s_429["counts"]["failed"] == 1

            # 3) Unexpected 500 -> unknown, pauses remaining queued items in same job
            r_500 = await client.post(
                "/api/v2/codex/jobs",
                headers={**AUTH, "Idempotency-Key": str(uuid4())},
                json={"prompt": "server_500", "n": 2},
            )
            await asyncio.sleep(0.25)
            s_500 = (await client.get(f"/api/v2/codex/jobs/{r_500.json()['job_id']}", headers=AUTH)).json()
            assert s_500["counts"]["unknown"] == 1
            assert s_500["counts"]["queued"] == 1
            assert s_500["wait_reason"] == "check_original"


@pytest.mark.anyio
@pytest.mark.parametrize("busy", [429, 409])
async def test_requeue_only_before_submission(tmp_path, busy):
    calls = []
    async def bridge(request):
        calls.append((request.headers["x-client-request-id"], request.content))
        if len(calls) == 1:
            headers = {"X-CDR-Submission": "not-submitted"} if busy == 429 else {}
            return httpx.Response(busy, headers=headers, json={"error": {"code": "account_busy"}})
        data = base64.b64encode(png(1024, 1024, color=2, tag=b"retry")).decode()
        return httpx.Response(200, json={"data": [{"b64_json": data}]})

    app = create_app(_settings(tmp_path), transport=httpx.MockTransport(bridge))
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        caps = await client.get("/api/v2/codex/capabilities", headers=AUTH)
        assert caps.json()["supports_image_edits"] is False
        job = await client.post("/api/v2/codex/jobs", headers={**AUTH, "Idempotency-Key": str(uuid4())},
                                json={"prompt": "blue", "n": 1})
        result = await _poll_done(client, job.json()["job_id"])
        assert result["counts"]["ready"] == 1
        assert len(calls) == 2 and calls[0] == calls[1]


def test_requeue_respects_cancel_and_original_deadline(tmp_path):
    from app.codex_v2 import CodexV2Store, Order, QUEUE_TTL_SECONDS
    now = 100.
    store = CodexV2Store(tmp_path / "queue", max_concurrent=1, max_n_normal=2, max_n_fast=1,
                         fast_enabled=False, cooldown=0, unknown_quarantine=180, clock=lambda: now)
    try:
        for cancel in (True, False):
            job = store.submit("owner", str(uuid4()), Order(n=1, prompt="test"))
            work = store.claim(lambda _: True)
            store.sweep()
            if cancel:
                store.cancel("owner", job)
            store.requeue(work, 3)
            assert store.claim(lambda _: True) is None
            now += QUEUE_TTL_SECONDS
            store.sweep()
            assert store.status("owner", job)["counts"]["cancelled" if cancel else "not_submitted"] == 1
    finally:
        store.close()
