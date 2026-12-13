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
from image_fixtures import WEBP, jpeg, png, png_chunk, riff_chunk, webp_container

TOKEN = {"Authorization": "Bearer staff-one"}
OTHER_TOKEN = {"Authorization": "Bearer staff-two"}


def setup(tmp_path, upstream=None, **overrides):
    config = {
        "cache_dir": tmp_path,
        "shop_tokens": ["staff-one", "staff-two"],
        "gemini_api_key": "mock-provider-secret",
        "codex_proxy_bearer": "mock-bridge-secret",
        **overrides,
    }
    transport = httpx.MockTransport(upstream) if upstream is not None else None
    return TestClient(create_app(Settings(**config), transport=transport))


def upload(client, image, media_type="image/png"):
    return client.post(
        "/api/v1/source", content=image, headers={**TOKEN, "Content-Type": media_type},
    )


def gemini_image(data):
    return httpx.Response(200, json={
        "candidates": [{"content": {"parts": [
            {"text": "metadata"},
            {"inlineData": {"data": base64.b64encode(data).decode(), "mimeType": "image/png"}},
        ]}}],
    })


def test_disabled_channel_cannot_send_or_implicitly_fall_back(tmp_path):
    def forbidden(_request):
        pytest.fail("disabled channel must not contact either upstream")

    with setup(tmp_path, forbidden, codex_proxy_bearer=None) as client:
        response = client.get("/api/v1/capabilities", headers=TOKEN)
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["codex"]["enabled"] is False
        assert response.json()["nanobanana"]["enabled"] is True
        result = client.post("/api/v1/generate", headers=TOKEN, json={"channel": "codex", "prompt": "test"})
        assert result.status_code == 503 and result.headers["x-cdr-submission"] == "not-submitted"


def test_upstream_busy_does_not_signal_safe_resubmission(tmp_path):
    calls = []

    def upstream(request):
        calls.append(request.url.host)
        return httpx.Response(429)

    with setup(tmp_path, upstream) as client:
        result = client.post("/api/v1/generate", headers=TOKEN, json={"channel": "codex", "prompt": "test"})
        assert result.status_code == 503 and "x-cdr-submission" not in result.headers
        assert calls == ["127.0.0.1"]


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
    data = png(padding=5 * CHUNK_SIZE)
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
    original = png(3072, short_edge, color=0, tag=b"source", padding=2 * CHUNK_SIZE)
    intermediate = png(2496, 1664, color=0, tag=b"intermediate", padding=CHUNK_SIZE)
    result = png(9984, 6656, color=0, tag=b"print image")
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
            "source_cache_id": original_id, "prompt": "纸张纹理", "aspect_ratio": "3:2",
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
        return gemini_image(png(tag=b"layer"))

    with setup(tmp_path, upstream, gemini_mode="vertex", vertex_project="example-project",
               vertex_access_token="mock-vertex-token") as client:
        source_id = upload(client, png(tag=b"poster")).json()["cache_id"]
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
    first, second, too_large = png(tag=b"a"), png(tag=b"b"), png(padding=120)
    with setup(tmp_path, cache_max_bytes=len(first), source_max_bytes=len(second)) as client:
        assert upload(client, first).status_code == 201
        assert upload(client, second).status_code == 507
        assert upload(client, too_large).status_code == 413
        assert not list(tmp_path.glob("*.part"))


def test_chunked_source_accepts_exact_byte_limit(tmp_path):
    image = png(padding=2 * CHUNK_SIZE)

    def chunks(data):
        for start in range(0, len(data), CHUNK_SIZE):
            yield data[start:start + CHUNK_SIZE]

    with setup(tmp_path, source_max_bytes=len(image)) as client:
        assert upload(client, chunks(image)).status_code == 201
        assert upload(client, chunks(png(padding=2 * CHUNK_SIZE + 1))).status_code == 413
        assert len(list(tmp_path.glob("*.png"))) == 1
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
    original = png(tag=b"logo")
    calls = []

    def upstream(request):
        body = json.loads(request.content)
        prompt, source = body["contents"][0]["parts"]
        assert pattern in prompt["text"]
        assert "No " in prompt["text"] and "gradients" in prompt["text"]
        assert base64.b64decode(source["inlineData"]["data"]) == original
        assert body["generationConfig"]["imageConfig"]["imageSize"] == "2K"
        calls.append(body)
        return gemini_image(png(tag=b"cleaned logo"))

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
        return gemini_image(png(width=index))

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
                    part = await client.get(image["download_url"], headers={**TOKEN, "Range": "bytes=16-19"})
                    assert part.status_code == 206 and part.content == index.to_bytes(4, "big")


@pytest.mark.parametrize("failure", ["bad_second_candidate", "truncated_second_candidate", "codex_deadline", "upscale_deadline"])
def test_batch_failure_removes_cached_outputs(tmp_path, monkeypatch, failure):
    calls = 0
    original = png(tag=b"source")

    async def upstream(request):
        nonlocal calls
        calls += 1
        if request.url.host == "127.0.0.1":
            return httpx.Response(200, content=png(), headers={"Content-Type": "image/png"})
        if calls == 1:
            return gemini_image(png(2048, 2048, color=0))
        if failure == "truncated_second_candidate":
            return gemini_image(png()[:33])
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
        assert response.status_code == (502 if failure.endswith("_candidate") else 504)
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
                encoded = base64.b64encode(png()).decode()
                return httpx.Response(200, json={"data": [{"b64_json": encoded}]})
            return gemini_image(png())
        assert len(list(tmp_path.glob("*.png"))) == 1
        second_started.set()
        try:
            await asyncio.sleep(30)
        finally:
            provider_cancelled.set()

    app = create_app(Settings(cache_dir=tmp_path, shop_tokens=["staff-one"], gemini_api_key="mock",
                              codex_proxy_bearer="mock-bridge-secret",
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


@pytest.mark.parametrize("damage", ["header_only", "crc", "missing_end", "trailing", "separated_idat"])
def test_invalid_png_upload_leaves_no_cache_reservation(tmp_path, damage):
    image = png()
    if damage == "header_only":
        broken = image[:33]
    elif damage == "crc":
        broken = image[:-13] + bytes([image[-13] ^ 1]) + image[-12:]
    elif damage == "missing_end":
        broken = image[:-12]
    elif damage == "trailing":
        broken = image + b"x"
    else:
        broken = image[:-12] + png_chunk(b"tEXt", b"Comment\0test") + png_chunk(b"IDAT", b"x") + image[-12:]
    with setup(tmp_path, cache_max_bytes=len(broken) + len(image) - 1) as client:
        assert upload(client, broken).status_code == 400
        assert [path.name for path in tmp_path.iterdir()] == [".lock"]
        assert upload(client, image).status_code == 201


@pytest.mark.parametrize("color, expected", [(2, 502), (4, 200), (6, 200)])
def test_transparent_generation_requires_explicit_png_alpha(tmp_path, color, expected):
    with setup(tmp_path, lambda _: gemini_image(png(color=color))) as client:
        result = client.post("/api/v1/generate", headers=TOKEN, json={
            "channel": "nanobanana", "prompt": "art", "background": "transparent",
        })
    assert result.status_code == expected
    assert len(list(tmp_path.glob("*.png"))) == (expected == 200)
    assert not list(tmp_path.glob("*.part"))


@pytest.mark.parametrize("media_type, encoded", [("image/jpeg", jpeg()), ("image/webp", WEBP)])
def test_jpeg_and_webp_upload_binary_response_and_truncation(tmp_path, media_type, encoded):
    reply = [encoded]

    def upstream(_request):
        return httpx.Response(200, headers={"Content-Type": media_type}, content=reply[0])

    with setup(tmp_path, upstream) as client:
        job = {"channel": "codex", "prompt": "art"}
        assert upload(client, encoded[:-2], media_type).status_code == 400
        assert upload(client, encoded, media_type).status_code == 201
        result = client.post("/api/v1/generate", headers=TOKEN, json=job)
        assert result.status_code == 200
        image, = result.json()["images"]
        assert client.get(image["download_url"], headers=TOKEN).content == encoded
        reply[0] = encoded[:-2]
        assert client.post("/api/v1/generate", headers=TOKEN, json=job).status_code == 502
        assert not list(tmp_path.glob("*.part"))


def test_webp_requires_actual_image_matching_the_canvas(tmp_path):
    canvas = bytes(10)  # 1 × 1, no extra features.
    extended = riff_chunk(b"VP8X", canvas)
    bad_dimensions = riff_chunk(b"VP8X", bytes(4) + b"\x01" + bytes(5))
    animation = riff_chunk(b"VP8X", b"\x02" + bytes(9)) + riff_chunk(b"ANIM", bytes(6))
    frame = riff_chunk(b"ANMF", bytes(16) + WEBP[12:])
    with setup(tmp_path) as client:
        for chunks in (extended, bad_dimensions + WEBP[12:], animation, animation + frame[:-1]):
            assert upload(client, webp_container(chunks), "image/webp").status_code == 400
        for chunks in (extended + WEBP[12:], animation + frame):
            assert upload(client, webp_container(chunks), "image/webp").status_code == 201


@pytest.mark.parametrize("width, height, expected", [
    (16384, 5120, 200), (16384, 5121, 502), (16385, 2048, 502),
])
def test_candidate_pixel_and_edge_limits(tmp_path, width, height, expected):
    image = png(width, height, color=0)
    with setup(tmp_path, lambda _: gemini_image(image)) as client:
        result = client.post("/api/v1/generate", headers=TOKEN, json={
            "channel": "nanobanana", "prompt": "art",
        })
    assert result.status_code == expected
    assert len(list(tmp_path.glob("*.png"))) == (expected == 200)
    assert not list(tmp_path.glob("*.part"))


@pytest.mark.parametrize("source_size, output_size, aspect, expected", [
    ((240, 160), (4992, 3328), None, 200),
    ((160, 240), (3328, 4992), None, 200),
    ((240, 160), (4992, 3376), "3:2", 200),
    ((240, 160), (4992, 3500), "3:2", 502),
    ((240, 160), (3328, 4992), "3:2", 502),
    ((240, 160), (2496, 1664), "3:2", 502),
    ((240, 160), (9984, 6656), "3:2", 502),
    ((256, 32), (12288, 1536), "8:1", 200),
    ((192, 108), (3840, 2160), "16:9", 200),
])
def test_4k_upscale_validates_tier_and_aspect(tmp_path, source_size, output_size, aspect, expected):
    result_image = png(*output_size, color=0)
    with setup(tmp_path, lambda _: gemini_image(result_image)) as client:
        source = upload(client, png(*source_size)).json()["cache_id"]
        job = {"channel": "nanobanana", "operation": "upscale", "source_cache_id": source}
        if aspect:
            job["aspect_ratio"] = aspect
        result = client.post("/api/v1/generate", headers=TOKEN, json=job)
        assert result.status_code == expected
        if expected == 200:
            image, = result.json()["images"]
            assert client.get(image["download_url"], headers=TOKEN).content == result_image
        else:
            assert {path.stem for path in tmp_path.glob("*.png")} == {source}
        assert not list(tmp_path.glob("*.part"))


@pytest.mark.parametrize("intermediate, final, expected_stages", [
    ((8, 8), (9984, 6656), ["2K"]),
    ((2048, 2048), (9984, 6656), ["2K"]),
    ((4992, 3328), (9984, 6656), ["2K"]),
    ((2496, 1664), (8, 8), ["2K", "8K"]),
    ((2496, 1664), (8192, 8192), ["2K", "8K"]),
])
def test_invalid_upscale_stage_never_leaves_an_output(tmp_path, intermediate, final, expected_stages):
    stages = []

    def provider(request):
        stage = json.loads(request.content)["generationConfig"]["imageConfig"]["imageSize"]
        stages.append(stage)
        return gemini_image(png(*(intermediate if stage == "2K" else final), color=0))

    with setup(tmp_path, provider) as client:
        source = upload(client, png(240, 160)).json()["cache_id"]
        result = client.post("/api/v1/generate", headers=TOKEN, json={
            "channel": "nanobanana", "operation": "upscale", "resolution": "8K", "source_cache_id": source,
        })
        assert result.status_code == 502 and stages == expected_stages
        assert {path.stem for path in tmp_path.glob("*.png")} == {source}
        assert not list(tmp_path.glob("*.part"))
