import asyncio
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
import pytest
from fastapi.testclient import TestClient

from app.dreamina_oss import LOCAL_EXECUTOR, MAX_METADATA_BYTES, DreaminaOssConfig
from app.main import create_app
from test_api import ADMIN_PASSWORD, bearer, configured_gateway

ROUTE = "/api/v1/jimeng/generate"
EXECUTOR_URL = "https://executor.example.invalid/v1/generate"
OSS_HOST = "fixtures.oss-cn-example.aliyuncs.com"
EXECUTOR_TOKEN = "mock-executor-token-for-offline-tests"


def test_image_quote_requires_exact_staff_job_cost_and_single_use(oss_gateway, configured_gateway):
    quote = "/api/v1/jimeng/quote"
    catalog = "/api/v1/jimeng/models"
    job = {"prompt": "白底杯", "model": "seedream_5.5", "aspect_ratio": "1:1", "n": 1}
    calls = []

    def upstream(request):
        body = json.loads(request.content)
        calls.append(request.url.path)
        if request.url.path == "/quote":
            assert body == job
            return httpx.Response(200, json={"max_credits": 6})
        assert body == dict(job, max_credits=6)
        return httpx.Response(200, json={"image_urls": [signed_link()]})

    client, auth = oss_gateway(upstream, dreamina_oss_executor={
        "executor_url": LOCAL_EXECUTOR, "quoted_images": True, "download_host": OSS_HOST,
    })
    with client:
        assert client.get(catalog).status_code == 401
        assert client.post(quote, json=job).status_code == 401
        models = client.get(catalog, headers=auth).json()["models"]
        assert len({m["id"] for m in models}) == 17
        assert client.post(ROUTE, json=job, headers=auth).status_code == 422
        for invalid in ({"model": "video"}, {"model": "jm_image_model_oa_it", "n": 2},
                        {"model": "jm_image_model_yc_mj82"}, {"max_credits": 0}, {"mode": "video"}):
            assert client.post(quote, json=job | invalid, headers=auth).status_code == 422
        reply = client.post(quote, json=job, headers=auth).json()
        assert reply.pop("expires_in") == 300 and reply["max_credits"] == 6
        approved = job | reply
        for change in ({"prompt": "new"}, {"model": "seedream_4.7"}, {"n": 2}, {"aspect_ratio": "4:3"},
                       {"max_credits": 7}, {"max_credits": True}, {"quote_id": "a" * 48}):
            assert client.post(ROUTE, json=approved | change, headers=auth).status_code == 422
        other = bearer(configured_gateway[2][1])
        assert client.post(ROUTE, json=approved, headers=other).status_code == 422
        assert client.post(ROUTE, json=approved, headers=auth).status_code == 200
        assert client.post(ROUTE, json=approved, headers=auth).status_code == 422
        assert calls == ["/quote", "/generate"]


def test_expired_quote_is_not_redeemable(monkeypatch):
    from app import jimeng_images

    quotes = jimeng_images.Quotes()
    receipt = quotes.issue("staff", b"job", 0)
    monkeypatch.setattr(jimeng_images, "time", type("Clock", (), {"monotonic": lambda: float("inf")}))
    assert not quotes.redeem(receipt["quote_id"], "staff", b"job", 0)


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

    def setup(upstream, *, timeout=None, **overrides):
        settings = {**config, **overrides}
        if timeout is not None:
            settings["dreamina_oss_executor"] = {**settings["dreamina_oss_executor"], "timeout_seconds": timeout}
        path.write_text(json.dumps(settings))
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
        assert client.get("/api/v1/capabilities", headers=auth).json()["jimeng"]["enabled"]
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


def test_revocation_after_acceptance_withholds_links_without_reporting_preflight_rejection(oss_gateway):
    import threading

    submitted, finish = threading.Event(), threading.Event()

    async def upstream(_request):
        submitted.set()
        assert await asyncio.to_thread(finish.wait, 5)
        return httpx.Response(200, json={"image_urls": [signed_link()]})

    client, auth = oss_gateway(upstream)
    with client:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(client.post, ROUTE, headers=auth, json={"prompt": "art"})
            try:
                assert submitted.wait(5)
                result = client.put("/api/v1/admin/staff-tokens", headers=bearer(ADMIN_PASSWORD),
                                    json={"staff_token_sha256": []})
                assert result.status_code == 204
            finally:
                finish.set()
            response = job.result()
        assert response.status_code == 403 and "image_urls" not in response.text
        assert "x-cdr-submission" not in response.headers
        assert client.get("/api/v1/capabilities", headers=auth).status_code == 401


def test_enabled_oss_without_service_bearer_fails_closed(oss_gateway, monkeypatch):
    monkeypatch.delenv("GATEWAY_CN_DREAMINA_OSS_EXECUTOR_BEARER")

    def upstream(_request):
        pytest.fail("missing executor credentials must prevent the request")

    client, auth = oss_gateway(upstream)
    with client:
        assert client.post(ROUTE, headers=auth, json={"prompt": "art"}).status_code == 503
        assert client.get("/api/v1/bootstrap", headers=auth).status_code == 200


@pytest.mark.parametrize("destination", [
    "unix:/tmp/other.sock", "unix:/run/cdr-jimeng-http.sock?x=1",
    "http://executor.example.invalid/v1/generate", "https://127.0.0.1/v1/generate",
    "https://executor.example.invalid:8443/v1/generate", "https://executor.example.invalid@other.invalid/path",
    "https://executor.example.invalid/v1/generate?next=other", "https://executor.example.invalid/v1/../media",
    "https://executor.example.invalid/v1/%2e%2e/media", "https://executor.example.invalid/v1/generate#fragment",
])
def test_invalid_executor_destination_is_rejected(oss_gateway, destination):
    with pytest.raises(RuntimeError, match="cannot load gateway config"):
        oss_gateway(None, dreamina_oss_executor={"executor_url": destination, "download_host": OSS_HOST})


def test_local_executor_uses_only_the_private_unix_socket(configured_gateway, monkeypatch, tmp_path):
    import socket
    import threading
    from app import dreamina_oss

    _, path, tokens, config = configured_gateway
    config["dreamina_oss_executor"] = {"executor_url": dreamina_oss.LOCAL_EXECUTOR, "download_host": OSS_HOST}
    path.write_text(json.dumps(config))
    monkeypatch.setenv("GATEWAY_CN_DREAMINA_OSS_EXECUTOR_BEARER", EXECUTOR_TOKEN)
    monkeypatch.chdir(tmp_path)
    sock = "local.sock"
    monkeypatch.setattr(dreamina_oss, "LOCAL_SOCKET", sock)
    received = []
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(sock)
        server.listen()
        server.settimeout(3)

        def respond():
            with server.accept()[0] as conn:
                conn.settimeout(3)
                stream = conn.makefile("rb")
                received.append(stream.readline().strip())
                headers = dict(line.strip().split(b": ", 1) for line in iter(stream.readline, b"\r\n"))
                received.append(headers[b"Authorization"])
                received.append(json.loads(stream.read(int(headers[b"Content-Length"]))))
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n"
                             + json.dumps({"image_urls": [signed_link()]}).encode())
                stream.close()

        thread = threading.Thread(target=respond)
        thread.start()
        with TestClient(create_app(path)) as client:
            response = client.post(ROUTE, headers=bearer(tokens[0]), json={"prompt": "art"})
        thread.join(4)
    assert response.status_code == 200
    assert received == [b"POST /generate HTTP/1.1", b"Bearer " + EXECUTOR_TOKEN.encode(),
                        {"prompt": "art", "aspect_ratio": "1:1", "n": 1}]


@pytest.mark.parametrize("invalid", [
    lambda link: link.replace("https://", "http://"),
    lambda link: link.replace(OSS_HOST, "other." + OSS_HOST),
    lambda link: link.replace(OSS_HOST, OSS_HOST + ".example.invalid"),
    lambda link: link.replace(OSS_HOST, "foo@" + OSS_HOST),
    lambda link: link.replace(OSS_HOST, OSS_HOST + ":8443"),
    lambda link: link.replace("/jobs/", "/%2f../"),
    lambda link: link.replace("/jobs/", "/unrelated/"),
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

    client, auth = oss_gateway(upstream, timeout=0.05)
    with client:
        assert client.post(ROUTE, headers=auth, json={"prompt": "art"}).status_code == 504


@pytest.mark.parametrize(("status", "expected"), [(422, 422), (429, 429), (504, 504), (401, 502), (500, 502)])
def test_executor_status_is_normalized_without_reading_error_body(oss_gateway, status, expected):
    class ErrorBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            pytest.fail("gateway must not read executor error bodies")
            yield b""

    client, auth = oss_gateway(lambda _: httpx.Response(status, stream=ErrorBody()))
    with client:
        assert client.post(ROUTE, headers=auth, json={"prompt": "art"}).status_code == expected


@pytest.mark.parametrize(("status", "markers", "expected"), [
    (503, ["not-submitted"], 503),
    (503, [], 502),
    (503, ["unknown"], 502),
    (503, ["not-submitted", "unknown"], 502),
    (500, ["not-submitted"], 502),
])
def test_only_explicit_preflight_failure_is_safe(oss_gateway, status, markers, expected):
    calls = []

    def upstream(request):
        calls.append(request.url)
        return httpx.Response(status, headers=[("X-CDR-Submission", marker) for marker in markers],
                              text="private storage details")

    client, auth = oss_gateway(upstream)
    with client:
        response = client.post(ROUTE, headers=auth, json={"prompt": "art"})
        assert response.status_code == expected and len(calls) == 1
        assert "private storage details" not in response.text
        assert response.headers.get("X-CDR-Submission") == ("not-submitted" if expected == 503 else None)


def test_same_oss_key_cannot_count_as_two_candidates(oss_gateway):
    first = signed_link()
    second = first.replace(OSS_HOST, OSS_HOST + ":443").replace("a" * 64, "b" * 64)
    client, auth = oss_gateway(lambda _: httpx.Response(200, json={"image_urls": [first, second]}))
    with client:
        assert client.post(ROUTE, headers=auth, json={"prompt": "art", "n": 2}).status_code == 502


def test_unsupported_ratio_is_rejected_before_forwarding(oss_gateway):
    def upstream(_):
        pytest.fail("unsupported ratio was forwarded")

    client, auth = oss_gateway(upstream)
    with client:
        assert client.post(ROUTE, headers=auth, json={"prompt": "art", "aspect_ratio": "8:1"}).status_code == 422


def test_oss_default_timeout_includes_executor_and_cleanup_budget():
    assert DreaminaOssConfig(executor_url=EXECUTOR_URL, download_host=OSS_HOST).timeout_seconds == 260


def test_disconnect_closes_executor_stream_before_admitting_next_job(oss_gateway):
    async def verify():
        reading = asyncio.Event()
        disconnected = asyncio.Event()
        stream_closed = asyncio.Event()
        calls = []
        sent = []

        class Stall(httpx.AsyncByteStream):
            async def __aiter__(self):
                reading.set()
                await asyncio.Future()
                yield b""

            async def aclose(self):
                stream_closed.set()

        async def upstream(request):
            calls.append(json.loads(request.content)["prompt"])
            if len(calls) == 1:
                return httpx.Response(200, headers={"content-type": "application/json"}, stream=Stall())
            assert stream_closed.is_set()
            return httpx.Response(200, json={"image_urls": [signed_link()]})

        wrapper, auth = oss_gateway(upstream)
        app = wrapper.app
        incoming = asyncio.Queue()
        incoming.put_nowait({"type": "http.request", "body": b'{"prompt":"first"}'})

        async def receive():
            result = await incoming.get()
            if result["type"] == "http.disconnect":
                disconnected.set()
            return result

        async def send(message):
            sent.append(message)

        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "POST", "scheme": "http", "path": ROUTE, "query_string": b"",
            "headers": [(b"authorization", auth["Authorization"].encode()), (b"content-type", b"application/json")],
        }
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                first = asyncio.create_task(app(scope, receive, send))
                await asyncio.wait_for(reading.wait(), 1)
                second = asyncio.create_task(client.post(ROUTE, headers=auth, json={"prompt": "second"}))
                await asyncio.sleep(0)
                assert calls == ["first"]
                incoming.put_nowait({"type": "http.disconnect"})
                _, response = await asyncio.wait_for(asyncio.gather(first, second), 1)
        assert disconnected.is_set() and stream_closed.is_set()
        assert sent[0]["status"] == 499 and response.status_code == 200 and calls == ["first", "second"]

    asyncio.run(verify())
