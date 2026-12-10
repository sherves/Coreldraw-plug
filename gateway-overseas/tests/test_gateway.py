import base64
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient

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
def test_8k_pipeline_streams_original_then_intermediate(tmp_path, short_edge, expected_stages):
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
        stage = body["generationConfig"]["imageConfig"]["imageSize"]
        raw_source = base64.b64decode(body["contents"][0]["parts"][1]["inlineData"]["data"])
        assert raw_source == (original if not stages else intermediate)
        stages.append(stage)
        return gemini_image(intermediate if stage == "2K" else result)

    with setup(tmp_path, upstream) as client:
        original_id = upload(client, original).json()["cache_id"]
        response = client.post("/api/v1/generate", headers=TOKEN, json={
            "channel": "nanobanana", "operation": "upscale", "resolution": "8K",
            "source_cache_id": original_id,
        })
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
