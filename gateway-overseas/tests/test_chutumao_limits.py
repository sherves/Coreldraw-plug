"""Run with the gateway-overseas virtualenv and gateway-overseas on PYTHONPATH."""

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

CAP = "/api/v1/chutumao/capabilities"
POST = "/api/v1/chutumao/responses"
SHOP = {"Authorization": "Bearer fake-shop"}
LIMIT = 1_048_576


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv("CHUTUMAO_ENABLED", "true")
    monkeypatch.setenv("CHUTUMAO_GATEWAY_TOKEN", "fake-headless")
    monkeypatch.delenv("CHUTUMAO_HEADLESS_URL", raising=False)


def forbidden(*args, **kwargs):
    pytest.fail("request should have been rejected before reaching headless")


def gateway(tmp_path, handler=forbidden):
    settings = Settings(cache_dir=tmp_path, shop_tokens=["fake-shop"])
    return create_app(settings, transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("base", [
    "http://headless.invalid:18090",
    "http://127.0.0.2",
    "http://localhost.invalid",
    "https://user:placeholder@headless.invalid",
    "http://@localhost",
    "https://headless.invalid/?x=1",
    "https://headless.invalid/?",
    "https://headless.invalid/#fragment",
])
def test_invalid_base_never_forwards(tmp_path, monkeypatch, base):
    monkeypatch.setenv("CHUTUMAO_HEADLESS_URL", base)
    with TestClient(gateway(tmp_path)) as client:
        response = client.get(CAP, headers=SHOP)
    assert response.status_code == 503
    assert "placeholder" not in response.text


@pytest.mark.parametrize("base", [
    "http://127.0.0.1:18090",
    "http://localhost",
    "http://[::1]:18090",
    "https://headless.invalid/relay",
])
def test_allowed_base_and_timeout(tmp_path, monkeypatch, base):
    monkeypatch.setenv("CHUTUMAO_HEADLESS_URL", base + "/")

    def upstream(request):
        assert str(request.url) == base + "/v1/chutumao/capabilities"
        assert request.extensions["timeout"]["connect"] == 2
        assert request.extensions["timeout"]["read"] == 4
        return httpx.Response(200, json={})

    with TestClient(gateway(tmp_path, upstream)) as client:
        assert client.get(CAP, headers=SHOP).status_code == 200


@pytest.mark.parametrize("length", [str(LIMIT + 1), "9" * 5000])
def test_oversized_length_rejected_before_send(tmp_path, monkeypatch, length):
    app = gateway(tmp_path)
    with TestClient(app) as client:
        monkeypatch.setattr(app.state.chutumao_client, "send", forbidden)
        response = client.post(POST, headers={**SHOP, "Content-Length": length}, content=b"x")
    assert response.status_code == 413


@pytest.mark.parametrize("length", [None, "1"])
def test_streamed_limit_with_missing_or_understated_length(tmp_path, length):
    async def chunks():
        yield b"x" * (LIMIT // 2)
        yield b"y" * (LIMIT // 2)
        yield b"z"
        pytest.fail("request stream was read beyond the first excess byte")

    async def exercise():
        app = gateway(tmp_path)
        headers = dict(SHOP)
        if length is not None:
            headers["Content-Length"] = length
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            response = await client.post(POST, headers=headers, content=chunks())
            assert response.status_code == 413

    asyncio.run(exercise())


def test_exact_body_limit_allowed(tmp_path):
    def upstream(request):
        assert len(request.content) == LIMIT
        return httpx.Response(200, content=b"ok")

    with TestClient(gateway(tmp_path, upstream)) as client:
        assert client.post(POST, headers=SHOP, content=b"x" * LIMIT).status_code == 200


@pytest.mark.parametrize("method,path,status", [("POST", POST, 502), ("GET", CAP, 502)])
def test_write_error_mapping(tmp_path, method, path, status):
    def upstream(request):
        raise httpx.WriteError("private detail")

    with TestClient(gateway(tmp_path, upstream)) as client:
        response = client.request(method, path, headers=SHOP)
    assert response.status_code == status
    assert "private detail" not in response.text


def test_inference_forwards_session_and_uses_full_timeout(tmp_path):
    def upstream(request):
        assert request.extensions["timeout"]["read"] == 65
        assert request.headers["x-ctm-session"] == "same-thread"
        return httpx.Response(200, headers={"X-CTM-Session": "same-thread"})

    with TestClient(gateway(tmp_path, upstream)) as client:
        result = client.post(POST, headers={**SHOP, "X-CTM-Session": "same-thread"}, json={})
        assert result.headers["x-ctm-session"] == "same-thread"
