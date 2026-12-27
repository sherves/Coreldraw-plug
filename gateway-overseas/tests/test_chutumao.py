import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from app import chutumao
from app.config import Settings
from app.main import create_app

SHOP = {"Authorization": "Bearer fake-shop"}
CAP = "/api/v1/chutumao/capabilities"
POST = "/api/v1/chutumao/responses"
RID = "ab" * 16


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv("CHUTUMAO_ENABLED", "true")
    monkeypatch.setenv("CHUTUMAO_GATEWAY_TOKEN", "fake-headless")
    monkeypatch.delenv("CHUTUMAO_HEADLESS_URL", raising=False)


def gateway(tmp_path, upstream):
    settings = Settings(cache_dir=tmp_path, shop_tokens=["fake-shop"])
    return create_app(settings, transport=httpx.MockTransport(upstream))


def test_capabilities(tmp_path, caplog):
    def upstream(request):
        assert request.method == "GET"
        assert str(request.url) == "http://127.0.0.1:18090/v1/chutumao/capabilities"
        assert request.headers["authorization"] == "Bearer fake-headless"
        assert request.headers["x-request-id"] == RID
        assert "cookie" not in request.headers
        assert request.extensions["timeout"]["connect"] == 2
        assert request.extensions["timeout"]["read"] == 4
        return httpx.Response(200, json={"vision": True}, headers={"X-Request-Id": RID})

    with TestClient(gateway(tmp_path, upstream)) as client:
        response = client.get(CAP, headers={**SHOP, "X-Request-Id": RID, "Cookie": "a=b"})
    assert response.status_code == 200
    assert response.json() == {"vision": True}
    assert response.headers["x-request-id"] == RID
    assert "fake-headless" not in caplog.text


@pytest.mark.parametrize("method,path", [("GET", CAP), ("POST", POST)])
@pytest.mark.parametrize("missing,status", [
    ("CHUTUMAO_ENABLED", 503),
    ("CHUTUMAO_GATEWAY_TOKEN", 503),
    ("shop", 401),
])
def test_deny_before_forwarding(tmp_path, monkeypatch, method, path, missing, status):
    def forbidden(_):
        pytest.fail("unauthorized or disabled request reached headless")

    if missing != "shop":
        monkeypatch.delenv(missing)
    with TestClient(gateway(tmp_path, forbidden)) as client:
        result = client.request(method, path, headers={} if missing == "shop" else SHOP)
    assert result.status_code == status


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["complete", "disconnect", "timeout"])
async def test_streaming_lifetime(tmp_path, monkeypatch, mode):
    monkeypatch.setenv("CHUTUMAO_HEADLESS_URL", "http://127.0.0.1:1234/")
    if mode == "timeout":
        monkeypatch.setattr(chutumao, "TOTAL_TIMEOUT", 0.1)
    first, last = b"data: \xe4", b"\xb8\xad\r\n\r\ndata: [DONE]\n\n"
    chunks = []
    started = []
    closed = asyncio.Event()
    sent = asyncio.Event()

    class Events(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield first
            # An eager read of the stream fails here, even with a fast fake upstream.
            assert chunks == [first]
            if mode != "complete":
                await asyncio.Event().wait()
            yield last

        async def aclose(self):
            closed.set()

    def upstream(request):
        assert str(request.url) == "http://127.0.0.1:1234/v1/responses"
        assert request.method == "POST" and request.content == b'{"stream":true}'
        assert request.headers["authorization"] == "Bearer fake-headless"
        assert request.headers["accept"] == "text/event-stream"
        assert request.headers["content-type"] == "application/json"
        assert request.headers["x-request-id"] == RID
        assert request.headers["x-ctm-operation"] == "review"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Events())

    app = gateway(tmp_path, upstream)
    scope = {
        "type": "http", "method": "POST", "path": POST, "query_string": b"",
        "headers": [(b"authorization", b"Bearer fake-shop"), (b"content-type", b"application/json"),
                    (b"x-request-id", RID.encode()), (b"x-ctm-operation", b"review")],
    }
    body = b'{"stream":true}'

    async def receive():
        nonlocal body
        if body:
            data, body = body, b""
            return {"type": "http.request", "body": data}
        if mode == "disconnect":
            await sent.wait()
            return {"type": "http.disconnect"}
        await asyncio.Event().wait()

    async def send(message):
        if message["type"] == "http.response.start":
            started.append(message)
        elif message["body"]:
            chunks.append(message["body"])
            sent.set()

    async with app.router.lifespan_context(app):
        if mode == "timeout":
            with pytest.raises(RuntimeError, match="Headless stream interrupted"):
                await asyncio.wait_for(app(scope, receive, send), 2)
        else:
            await asyncio.wait_for(app(scope, receive, send), 2)
    assert len(started) == 1 and started[0]["status"] == 200
    assert dict(started[0]["headers"])[b"content-type"] == b"text/event-stream"
    assert chunks == ([first, last] if mode == "complete" else [first])
    assert closed.is_set()


def test_headless_error_passthrough(tmp_path):
    def upstream(request):
        return httpx.Response(429, headers={"Retry-After": "2"}, json={"error": {"code": "busy"}})

    with TestClient(gateway(tmp_path, upstream)) as client:
        response = client.post(POST, headers=SHOP, json={})
    assert response.status_code == 429 and response.headers["retry-after"] == "2"
    assert response.json() == {"error": {"code": "busy"}}


def test_header_deadline_is_enforced(tmp_path, monkeypatch):
    monkeypatch.setattr(chutumao, "CAPABILITIES_TIMEOUT", 0.05)

    async def upstream(request):
        await asyncio.sleep(1)
        pytest.fail("upstream was not cancelled")

    with TestClient(gateway(tmp_path, upstream)) as client:
        assert client.get(CAP, headers=SHOP).status_code == 504

@pytest.mark.parametrize("error,status", [(httpx.ConnectTimeout, 504), (httpx.ConnectError, 502)])
def test_transport_errors_are_sanitized(tmp_path, caplog, error, status):
    def upstream(request):
        raise error(request.headers["authorization"])

    with TestClient(gateway(tmp_path, upstream)) as client:
        response = client.get(CAP, headers=SHOP)
    assert response.status_code == status
    assert "fake-headless" not in response.text + caplog.text


def test_cdr_task_passthrough_and_scope_isolation(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("CHUTUMAO_CDR_TOKEN", "fake-cdr-service")

    def upstream(request):
        if request.headers["x-ctm-operation"] == "cdr":
            assert request.headers["authorization"] == "Bearer fake-cdr-service"
            assert request.headers.get_list("x-ctm-task") == ["fake-task", "duplicate"]
        else:
            assert request.headers["authorization"] == "Bearer fake-headless"
            assert "x-ctm-task" not in request.headers
        return httpx.Response(422, headers={"x-ctm-task": "private"})

    with TestClient(gateway(tmp_path, upstream)) as client:
        for op in ("cdr", "review", "plan"):
            headers = [*SHOP.items(), ("x-ctm-operation", op), ("x-ctm-task", "fake-task"),
                       ("x-ctm-task", "duplicate")]
            result = client.post(POST, headers=headers, json={})
            assert result.status_code == 422
            assert "x-ctm-task" not in result.headers
    assert "fake-task" not in caplog.text and "fake-cdr-service" not in caplog.text


def test_cdr_never_falls_back_to_gateway_token(tmp_path, monkeypatch):
    monkeypatch.delenv("CHUTUMAO_CDR_TOKEN", raising=False)
    with TestClient(gateway(tmp_path, lambda _: pytest.fail("unexpected request"))) as client:
        result = client.post(POST, headers={**SHOP, "X-CTM-Operation": "cdr"}, json={})
        assert result.status_code == 503
