import asyncio
import base64
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient

from app import codex_sub_adapter, nanobanana_adapter
from app.config import Settings
from app.main import create_app
from app.stream_cache import CHUNK_SIZE

TOKEN = {"Authorization": "Bearer staff-one"}
OTHER_TOKEN = {"Authorization": "Bearer staff-two"}
PNG = b"\x89PNG\r\n\x1a\n"


def png_header(width=1024, height=2048):
    return (PNG + b"\x00\x00\x00\x0dIHDR" + width.to_bytes(4, "big")
            + height.to_bytes(4, "big") + b"\x08\x06\x00\x00\x00")


def setup(tmp_path, upstream=None, **overrides):
    config = {
        "cache_dir": tmp_path,
        "shop_tokens": ["staff-one", "staff-two"],
        "gemini_api_key": "mock-provider-secret",
        **overrides,
    }
    transport = httpx.MockTransport(upstream) if upstream is not None else None
    return TestClient(create_app(Settings(**config), transport=transport))


def upload(client, image):
    return client.post(
        "/api/v1/source", content=image, headers={**TOKEN, "Content-Type": "image/png"},
    )


def gemini_image(data):
    return httpx.Response(200, json={
        "candidates": [{"content": {"parts": [
            {"text": "metadata"},
            {"inlineData": {"data": base64.b64encode(data).decode(), "mimeType": "image/png"}},
        ]}}],
    })


def test_shop_token_auth_and_live_revocation(tmp_path):
    revocations = tmp_path / "revoked.json"
    revocations.write_text("[]")
    with setup(tmp_path, shop_revoked_token_hashes_file=revocations) as client:
        assert client.get("/healthz").status_code == 200
        for method, url in [
            ("GET", "/api/v1/capabilities"),
            ("POST", "/api/v1/generate"),
            ("POST", "/api/v1/source"),
            ("GET", "/api/v1/download/unknown"),
        ]:
            response = client.request(method, url)
            assert response.status_code == 401
            assert response.headers["WWW-Authenticate"] == "Bearer"
        response = client.get("/api/v1/capabilities", headers=TOKEN)
        assert response.status_code == 200
        assert response.json()["codex"]["supports_transparent_background"] is False
        assert response.json()["codex"]["supports_image_edits"] is False
        temporary = tmp_path / "new_revocations.json"
        temporary.write_text(json.dumps([hashlib.sha256(b"staff-one").hexdigest()]))
        temporary.replace(revocations)
        assert client.get("/api/v1/capabilities", headers=TOKEN).status_code == 401
        assert client.get("/api/v1/capabilities", headers=OTHER_TOKEN).status_code == 200


def test_range_downloads_with_four_concurrent_clients(tmp_path):
    data = (png_header() + bytes(range(256)) * (5 * CHUNK_SIZE // 256))[: 5 * CHUNK_SIZE]
    with setup(tmp_path) as client:
        upload_response = upload(client, data)
        assert upload_response.status_code == 201
        url = upload_response.json()["download_url"]
        assert client.get(url, headers=TOKEN).content == data
        size = len(data)
        ranges = [(index * size // 4, (index + 1) * size // 4 - 1) for index in range(4)]

        def download(bounds):
            start, end = bounds
            response = client.get(url, headers={**TOKEN, "Range": f"bytes={start}-{end}"})
            assert response.status_code == 206
            assert response.headers["Accept-Ranges"] == "bytes"
            assert response.headers["Content-Range"] == f"bytes {start}-{end}/{size}"
            assert int(response.headers["Content-Length"]) == end - start + 1
            return response.content

        with ThreadPoolExecutor(max_workers=4) as pool:
            assert b"".join(pool.map(download, ranges)) == data

        suffix = client.get(url, headers={**TOKEN, "Range": "bytes=-17"})
        assert suffix.status_code == 206
        assert suffix.content == data[-17:]
        assert suffix.headers["Content-Range"] == f"bytes {size - 17}-{size - 1}/{size}"
        clipped = client.get(url, headers={**TOKEN, "Range": f"bytes={size - 1}-{size + 50}"})
        assert clipped.status_code == 206
        assert clipped.content == data[-1:]
        for header in (f"bytes={size}-", "bytes=2-1", "bytes=0-1,2-3", "bytes=-0"):
            response = client.get(url, headers={**TOKEN, "Range": header})
            assert response.status_code == 416
            assert response.headers["Content-Range"] == f"bytes */{size}"


@pytest.mark.parametrize("short_edge, expected_stages", [(2047, ["2K", "8K"]), (2048, ["8K"])])
@pytest.mark.parametrize("style, instructions", [(None, "Preserve framing"), ("redraw", "Redraw blurred materials")])
def test_8k_pipeline_streams_original_then_intermediate(tmp_path, short_edge, expected_stages, style, instructions):
    original = png_header(short_edge, 2400) + b"s" * (2 * CHUNK_SIZE)
    intermediate = png_header(2048, 2048) + b"p" * CHUNK_SIZE
    result = png_header(8192, 8192) + b"print image"
    stages = []

    def upstream(request):
        assert request.url.host == "generativelanguage.googleapis.com"
        assert request.url.path.startswith("/v1beta/models/")
        assert request.headers["x-goog-api-key"] == "mock-provider-secret"
        assert "mock-provider-secret" not in str(request.url)
        assert int(request.headers["Content-Length"]) == len(request.content)
        body = json.loads(request.content)
        assert instructions in body["contents"][0]["parts"][0]["text"]
        assert "纸张纹理" in body["contents"][0]["parts"][0]["text"]
        stage = body["generationConfig"]["imageConfig"]["imageSize"]
        raw_source = base64.b64decode(body["contents"][0]["parts"][1]["inlineData"]["data"])
        assert raw_source == (original if not stages else intermediate)
        stages.append(stage)
        return gemini_image(intermediate if stage == "2K" else result)

    with setup(tmp_path, upstream) as client:
        original_id = upload(client, original).json()["cache_id"]
        job = {
            "channel": "nanobanana", "operation": "upscale", "resolution": "8K",
            "source_cache_id": original_id, "prompt": "纸张纹理",
        }
        if style is not None:
            job["upscale_style"] = style
        response = client.post("/api/v1/generate", headers=TOKEN, json=job)
        assert response.status_code == 200
        assert stages == expected_stages
        asset, = response.json()["images"]
        assert client.get(asset["download_url"], headers=TOKEN).content == result
        assert len(list(tmp_path.glob("*.png"))) == 2


def test_vertex_layer_decomposition_and_validation(tmp_path):
    calls = []

    def upstream(request):
        assert request.url.host == "aiplatform.googleapis.com"
        assert "/projects/example-project/locations/global/" in request.url.path
        assert request.headers["Authorization"] == "Bearer mock-vertex-token"
        assert "x-goog-api-key" not in request.headers
        calls.append(json.loads(request.content))
        return gemini_image(png_header() + b"layer")

    with setup(tmp_path, upstream, gemini_mode="vertex", vertex_project="example-project",
               vertex_access_token="mock-vertex-token") as client:
        source_id = upload(client, png_header() + b"poster").json()["cache_id"]
        job = {"channel": "nanobanana", "operation": "decompose", "source_cache_id": source_id}
        for override in ({"thinking_level": "low"}, {"resolution": "4K"}, {"resolution": "8K"}):
            rejected = client.post("/api/v1/generate", headers=TOKEN, json={**job, **override})
            assert rejected.status_code == 400
        assert calls == []

        response = client.post("/api/v1/generate", headers=TOKEN, json={**job, "layer_count": 3})
        assert response.status_code == 200
        assert len(response.json()["images"]) == len(calls) == 3
        for index, call in enumerate(calls):
            config = call["generationConfig"]
            assert config["thinkingConfig"]["thinkingLevel"] == "HIGH"
            assert config["imageConfig"]["imageSize"] == "2K"
            assert config["imageConfig"].get("background") == (None if index == 0 else "transparent")


def test_quota_error_is_507_and_upload_limit_is_413(tmp_path):
    with setup(tmp_path, cache_max_bytes=80, source_max_bytes=120) as client:
        assert upload(client, png_header() + b"a" * 40).status_code == 201
        assert upload(client, png_header() + b"b" * 40).status_code == 507
        assert upload(client, png_header() + b"c" * 120).status_code == 413
        assert not list(tmp_path.glob("*.part"))


def test_transparency_request_and_sanitized_provider_error(tmp_path):
    def upstream(request):
        payload = json.loads(request.content)
        assert payload["generationConfig"]["imageConfig"] == {
            "imageSize": "1K", "aspectRatio": "8:1", "background": "transparent",
        }
        return httpx.Response(400, json={"error": "mock-provider-secret"})

    with setup(tmp_path, upstream) as client:
        response = client.post("/api/v1/generate", headers=TOKEN, json={
            "channel": "nanobanana", "prompt": "Product photo", "background": "transparent",
            "aspect_ratio": "8:1",
        })
        assert response.status_code == 502
        assert "mock-provider-secret" not in response.text


def test_strict_count_and_operation_options(tmp_path):
    def upstream(_request):
        pytest.fail("invalid requests must not reach providers")

    with setup(tmp_path, upstream) as client:
        job = {"channel": "nanobanana", "prompt": "logo"}
        for count in (0, 3, 5, True, "2", 2.0, None):
            assert client.post("/api/v1/generate", headers=TOKEN, json={**job, "n": count}).status_code == 422
        for options in (
            {"operation": "decompose", "n": 2}, {"operation": "upscale", "n": 4},
            {"operation": "vector_cleanup", "vector_style": "flat_color", "n": 2},
            {"operation": "vector_cleanup"}, {"vector_style": "monochrome"},
            {"upscale_style": "preserve"}, {"operation": "upscale", "upscale_style": "unknown"},
        ):
            assert client.post("/api/v1/generate", headers=TOKEN, json={**job, **options}).status_code == 422


@pytest.mark.parametrize("style, pattern", [("monochrome", "pure black"), ("flat_color", "solid color shapes")])
def test_vector_cleanup_uses_source_and_fixed_2k(tmp_path, style, pattern):
    original = png_header() + b"logo"
    calls = []

    def upstream(request):
        body = json.loads(request.content)
        prompt, source = body["contents"][0]["parts"]
        assert pattern in prompt["text"]
        assert "No " in prompt["text"] and "gradients" in prompt["text"]
        assert base64.b64decode(source["inlineData"]["data"]) == original
        assert body["generationConfig"]["imageConfig"]["imageSize"] == "2K"
        calls.append(body)
        return gemini_image(png_header() + b"cleaned logo")

    with setup(tmp_path, upstream) as client:
        source = upload(client, original).json()
        job = {"channel": "nanobanana", "operation": "vector_cleanup", "vector_style": style}
        for invalid in (
            job, {**job, "source_cache_id": source["cache_id"], "resolution": "4K"},
            {**job, "channel": "codex", "source_cache_id": source["cache_id"]},
        ):
            assert client.post("/api/v1/generate", headers=TOKEN, json=invalid).status_code == 400
        assert not calls
        response = client.post("/api/v1/generate", headers=TOKEN, json={**job, "source_cache_id": source["cache_id"]})
        assert response.status_code == 200
        assert len(response.json()["images"]) == len(calls) == 1


@pytest.mark.anyio
async def test_gemini_candidates_are_serial_ordered_and_downloadable(tmp_path):
    active = peak = count = 0
    prompt_order = []

    async def upstream(request):
        nonlocal active, peak, count
        active += 1
        peak = max(active, peak)
        count += 1
        index = count
        body = json.loads(request.content)
        text = body["contents"][0]["parts"][0]["text"]
        prompt_order.append(text)
        await asyncio.sleep(0.01)
        active -= 1
        return gemini_image(png_header() + bytes([index]))

    app = create_app(Settings(cache_dir=tmp_path, shop_tokens=["staff-one"], gemini_api_key="mock"),
                     transport=httpx.MockTransport(upstream))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local") as client:
            first, second = await asyncio.gather(*[
                client.post("/api/v1/generate", headers=TOKEN, json={
                    "channel": "nanobanana", "prompt": prompt, "n": n,
                }) for prompt, n in [("four", 4), ("two", 2)]
            ])
            assert first.status_code == second.status_code == 200
            assert peak == 1 and count == 6
            assert prompt_order in (["four"] * 4 + ["two"] * 2, ["two"] * 2 + ["four"] * 4)
            for response, prompt, expected_count in [(first, "four", 4), (second, "two", 2)]:
                images = response.json()["images"]
                assert len({image["cache_id"] for image in images}) == expected_count
                for image, index in zip(images, [i for i, text in enumerate(prompt_order, 1) if text == prompt]):
                    part = await client.get(image["download_url"], headers={**TOKEN, "Range": "bytes=-1"})
                    assert part.status_code == 206 and part.content == bytes([index])


@pytest.mark.parametrize("failure", ["bad_second_candidate", "codex_deadline", "upscale_deadline"])
def test_batch_failure_removes_cached_outputs(tmp_path, monkeypatch, failure):
    calls = 0
    original = png_header() + b"source"

    async def upstream(request):
        nonlocal calls
        calls += 1
        if request.url.host == "127.0.0.1":
            return httpx.Response(200, content=png_header(), headers={"Content-Type": "image/png"})
        if calls == 1:
            return gemini_image(png_header(2048, 2048))
        if failure == "upscale_deadline":
            await asyncio.sleep(10)
        return httpx.Response(200, json={"malformed": "no image"})

    with setup(tmp_path, upstream, codex_min_interval_seconds=1) as client:
        source = upload(client, original).json()
        job = {"channel": "nanobanana", "prompt": "art", "n": 2}
        if failure == "codex_deadline":
            monkeypatch.setattr(codex_sub_adapter, "CODEX_BATCH_TIMEOUT_SECONDS", 0.2)
            job["channel"] = "codex"
        if failure == "upscale_deadline":
            monkeypatch.setattr(nanobanana_adapter, "EIGHT_K_TIMEOUT_SECONDS", 0.2)
            job = {"channel": "nanobanana", "operation": "upscale", "resolution": "8K",
                   "source_cache_id": source["cache_id"]}
        response = client.post("/api/v1/generate", headers=TOKEN, json=job)
        assert response.status_code == (502 if failure == "bad_second_candidate" else 504)
        assert calls == (1 if failure == "codex_deadline" else 2)
        assert {path.stem for path in tmp_path.glob("*.png")} == {source["cache_id"]}
        assert not list(tmp_path.glob("*.part"))


@pytest.mark.anyio
@pytest.mark.parametrize("channel", ["nanobanana", "codex"])
async def test_disconnect_cancels_provider_and_discards_first_candidate(tmp_path, channel):
    second_started = asyncio.Event()
    provider_cancelled = asyncio.Event()
    calls = 0

    async def upstream(_request):
        nonlocal calls
        calls += 1
        if calls == 1:
            if channel == "codex":
                encoded = base64.b64encode(png_header()).decode()
                return httpx.Response(200, json={"data": [{"b64_json": encoded}]})
            return gemini_image(png_header())
        assert len(list(tmp_path.glob("*.png"))) == 1
        second_started.set()
        try:
            await asyncio.sleep(30)
        finally:
            provider_cancelled.set()

    app = create_app(Settings(cache_dir=tmp_path, shop_tokens=["staff-one"], gemini_api_key="mock",
                              codex_min_interval_seconds=1), transport=httpx.MockTransport(upstream))
    body = json.dumps({"channel": channel, "prompt": "art", "n": 4}).encode()
    messages = []

    async def receive():
        nonlocal body
        if body:
            data, body = body, b""
            return {"type": "http.request", "body": data}
        await second_started.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        messages.append(message)

    scope = {"type": "http", "method": "POST", "path": "/api/v1/generate", "query_string": b"",
             "headers": [(b"authorization", b"Bearer staff-one"), (b"content-type", b"application/json")]}
    async with app.router.lifespan_context(app):
        await asyncio.wait_for(app(scope, receive, send), timeout=4)
    assert messages[0]["status"] == 499
    assert calls == 2 and provider_cancelled.is_set()
    assert not list(tmp_path.glob("*.png")) and not list(tmp_path.glob("*.part"))
