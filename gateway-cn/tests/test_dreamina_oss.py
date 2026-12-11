import asyncio
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
import pytest
from fastapi.testclient import TestClient

from app.dreamina_oss import MAX_METADATA_BYTES
from app.main import create_app
from test_api import bearer, configured_gateway

ROUTE = "/api/v1/jimeng/generate"
EXECUTOR_URL = "https://executor.example.invalid/v1/generate"
OSS_HOST = "fixtures.oss-cn-example.aliyuncs.com"
EXECUTOR_TOKEN = "mock-executor-token"


def signed_link(index=1, *, ttl=600, signed_at=None):
    date = (signed_at or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    params = {
        "x-oss-credential": f"fixture/{date[:8]}/cn-example/oss/aliyun_v4_request",
        "x-oss-date": date,
        "x-oss-expires": ttl,
        "x-oss-signature": "a" * 64,
        "x-oss-signature-version": "OSS4-HMAC-SHA256",
    }
    return f"https://{OSS_HOST}/jobs/fixture/{index}.png?{urlencode(params)}"


@pytest.fixture
def oss_gateway(configured_gateway, monkeypatch):
    _, path, tokens, config = configured_gateway
    config["dreamina_oss_executor"] = {"executor_url": EXECUTOR_URL, "download_host": OSS_HOST}
    config["dreamina_executable"] = "/nonexistent/cdn-cli"
    monkeypatch.setenv("GATEWAY_CN_DREAMINA_OSS_EXECUTOR_BEARER", EXECUTOR_TOKEN)

    def setup(upstream, **overrides):
        path.write_text(json.dumps({**config, **overrides}))
        transport = httpx.MockTransport(upstream)
        return TestClient(create_app(path, executor_transport=transport)), bearer(tokens[0])

    return setup


def test_oss_response_contract_staff_auth_and_default_count(oss_gateway):
    calls = []

    def upstream(request):
        assert request.method == "POST" and request.url == EXECUTOR_URL
        assert request.headers["Authorization"] == f"Bearer {EXECUTOR_TOKEN}"
        assert request.headers["Accept-Encoding"] == "identity"
        body = json.loads(request.content)
        assert body == {"prompt": "门头底纹", "aspect_ratio": "16:9", "n": body["n"]}
        calls.append(body["n"])
        links = [signed_link(index) for index in range(body["n"])]
        return httpx.Response(200, json={"image_urls": links})

    client, auth = oss_gateway(upstream)
    with client:
        job = {"prompt": "门头底纹", "aspect_ratio": "16:9"}
        assert client.post(ROUTE, json=job).status_code == 401
        for invalid in (0, 3, 5, True, "2", 2.0, None):
            assert client.post(ROUTE, headers=auth, json={**job, "n": invalid}).status_code == 422
        face = client.post(ROUTE, headers=auth, json={**job, "ref": {"has_face": True}})
        assert face.status_code == 422 and face.json()["reference_face_detected"] is True
        assert not calls
        for count in (None, 1, 2, 4):
            response = client.post(ROUTE, headers=auth, json=job if count is None else {**job, "n": count})
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            assert set(response.json()) == {"image_urls", "image_origin", "reference_face_detected"}
            assert response.json()["image_origin"] == "oss"
            assert response.json()["reference_face_detected"] is False
            assert len(response.json()["image_urls"]) == (count or 1)
    assert calls == [1, 1, 2, 4]


def test_enabled_oss_without_service_bearer_fails_closed(oss_gateway, monkeypatch):
    monkeypatch.delenv("GATEWAY_CN_DREAMINA_OSS_EXECUTOR_BEARER")

    def upstream(_request):
        pytest.fail("missing executor credentials must prevent the request")

    client, auth = oss_gateway(upstream)
    with client:
        assert client.post(ROUTE, headers=auth, json={"prompt": "art"}).status_code == 503
        assert client.get("/api/v1/bootstrap", headers=auth).status_code == 200


@pytest.mark.parametrize("destination", [
    "http://executor.example.invalid/v1/generate", "https://127.0.0.1/v1/generate",
    "https://executor.example.invalid:8443/v1/generate", "https://executor.example.invalid@other.invalid/path",
    "https://executor.example.invalid/v1/generate?next=other", "https://executor.example.invalid/v1/../media",
    "https://executor.example.invalid/v1/%2e%2e/media", "https://executor.example.invalid/v1/generate#fragment",
])
def test_invalid_executor_destination_is_rejected(oss_gateway, destination):
    with pytest.raises(RuntimeError, match="cannot load gateway config"):
        oss_gateway(None, dreamina_oss_executor={"executor_url": destination, "download_host": OSS_HOST})


@pytest.mark.parametrize("invalid", [
    lambda link: link.replace("https://", "http://"),
    lambda link: link.replace(OSS_HOST, "other." + OSS_HOST),
    lambda link: link.replace(OSS_HOST, OSS_HOST + ".example.invalid"),
    lambda link: link.replace(OSS_HOST, "foo@" + OSS_HOST),
    lambda link: link.replace(OSS_HOST, OSS_HOST + ":8443"),
    lambda link: link.replace("/jobs/", "/%2f../"),
    lambda link: link + "#fragment",
    lambda link: link + "&x-oss-expires=600",
    lambda link: link.split("?")[0],
    lambda link: signed_link(ttl=601),
    lambda link: signed_link(signed_at=datetime.now(timezone.utc) - timedelta(minutes=11)),
])
def test_unsafe_or_expired_oss_link_is_not_returned(oss_gateway, invalid):
    url = invalid(signed_link())
    client, auth = oss_gateway(lambda _: httpx.Response(200, json={"image_urls": [url]}))
    with client:
        response = client.post(ROUTE, headers=auth, json={"prompt": "art"})
    assert response.status_code == 502 and url not in response.text


def test_metadata_type_size_redirect_and_cardinality_limits(oss_gateway):
    class StubStream(httpx.AsyncByteStream):
        chunks_read = 0

        async def __aiter__(self):
            for _ in range(3):
                self.chunks_read += 1
                yield b" " * MAX_METADATA_BYTES

    for status, headers, chunks_read in [
        (200, {"content-type": "image/png"}, 0),
        (302, {"location": signed_link()}, 0),
        (200, {"content-type": "application/json", "content-encoding": "gzip"}, 0),
        (200, {"content-type": "application/json", "content-length": str(MAX_METADATA_BYTES + 1)}, 0),
        (200, {"content-type": "application/json"}, 2),
    ]:
        stream = StubStream()

        def upstream(request):
            assert request.url == EXECUTOR_URL
            return httpx.Response(status, headers=headers, stream=stream)

        client, auth = oss_gateway(upstream)
        with client:
            assert client.post(ROUTE, headers=auth, json={"prompt": "art"}).status_code == 502
        assert stream.chunks_read == chunks_read

    for bad_result in [
        {"image_urls": [signed_link()]},
        {"image_urls": [signed_link()] * 2},
        {"image_urls": [signed_link(1), signed_link(2)], "image_origin": "oss"},
    ]:
        client, auth = oss_gateway(lambda _: httpx.Response(200, json=bad_result))
        with client:
            assert client.post(ROUTE, headers=auth, json={"prompt": "art", "n": 2}).status_code == 502


def test_metadata_timeout(oss_gateway):
    async def upstream(_request):
        await asyncio.sleep(10)

    client, auth = oss_gateway(upstream, dreamina_timeout_seconds=0.05)
    with client:
        assert client.post(ROUTE, headers=auth, json={"prompt": "art"}).status_code == 504
