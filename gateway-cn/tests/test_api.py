import asyncio
import hashlib
import json
import secrets
import stat
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from argon2 import PasswordHasher, Type
from fastapi.testclient import TestClient

from app.main import SubscriptionSource, create_app, read_subscription
from app.sub_vault import MIN_ITERATIONS, SubscriptionError, decrypt_subscription
from test_dreamina_service import fake_executable

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.json"
ADMIN_PASSWORD = "test-administrator-password"
ADMIN_ROUTE = "/api/v1/admin"
BOOTSTRAP = "/api/v1/bootstrap"


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def sha256(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


@pytest.fixture
def configured_gateway(tmp_path):
    config = json.loads(EXAMPLE.read_text())
    tokens = [secrets.token_urlsafe(32) for _ in range(2)]
    admin_hash = PasswordHasher(memory_cost=8192, time_cost=1, parallelism=1).hash(ADMIN_PASSWORD)
    config.update(
        admin_password_hash=admin_hash,
        staff_token_sha256=[sha256(token) for token in tokens],
        pbkdf2_iterations=MIN_ITERATIONS,
        dreamina_executable=str(fake_executable(tmp_path)),
    )
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    with TestClient(create_app(path)) as client:
        yield client, path, tokens, config


def test_bootstrap_enforces_staff_auth_and_secure_body(configured_gateway):
    client, _, tokens, config = configured_gateway
    assert client.get(BOOTSTRAP).status_code == 401
    assert client.get(BOOTSTRAP, headers=bearer(secrets.token_urlsafe(32))).status_code == 401
    for token in tokens:
        response = client.get(BOOTSTRAP, headers=bearer(token))
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert set(response.json()) == {"payload"}
        assert len(response.content) < 2_000
        payload = response.json()["payload"]
        assert len(payload.encode("ascii")) < 2_000
        assert decrypt_subscription(payload, token.encode("ascii"))["uuid"] == config["shop_uuid"]
        with pytest.raises(SubscriptionError):
            decrypt_subscription(payload, next(other for other in tokens if other != token).encode())
        assert config["shop_uuid"] not in response.text


def test_admin_argon2id_and_source_update(configured_gateway):
    client, path, tokens, config = configured_gateway
    route = f"{ADMIN_ROUTE}/subscription-source"
    source = {"inline": config["subscription_source"]["inline"].replace(":10443", ":10444")}
    for headers in ({}, bearer(tokens[0]), bearer("wrong-password")):
        assert client.put(route, headers=headers, json=source).status_code == 401
    assert client.put(
        route, headers=bearer(ADMIN_PASSWORD), json={"url": "https://other.example.invalid/token"}
    ).status_code == 422
    response = client.put(route, headers=bearer(ADMIN_PASSWORD), json=source)
    assert response.status_code == 204
    assert response.content == b""
    payload = client.get(BOOTSTRAP, headers=bearer(tokens[0])).json()["payload"]
    assert decrypt_subscription(payload, tokens[0].encode())["port"] == 10444
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    persisted = path.read_text()
    assert ADMIN_PASSWORD not in persisted
    assert json.loads(persisted)["admin_password_hash"].startswith("$argon2id$")
    assert all(token not in persisted for token in tokens)


def test_admin_revokes_and_rotates_staff_tokens_immediately(configured_gateway):
    client, path, (revoked, retained), _ = configured_gateway
    new_token = secrets.token_urlsafe(32)
    response = client.put(
        f"{ADMIN_ROUTE}/staff-tokens",
        headers=bearer(ADMIN_PASSWORD),
        json={"staff_token_sha256": [sha256(retained), sha256(new_token)]},
    )
    assert response.status_code == 204
    assert client.get(BOOTSTRAP, headers=bearer(revoked)).status_code == 401
    assert client.get(BOOTSTRAP, headers=bearer(retained)).status_code == 200
    assert client.get(BOOTSTRAP, headers=bearer(new_token)).status_code == 200
    with TestClient(create_app(path)) as restarted:
        assert restarted.get(BOOTSTRAP, headers=bearer(revoked)).status_code == 401
        assert restarted.get(BOOTSTRAP, headers=bearer(new_token)).status_code == 200


def test_non_argon2id_hash_is_rejected_at_startup(configured_gateway):
    _, path, _, config = configured_gateway
    password_hash = PasswordHasher(type=Type.I, memory_cost=8192, time_cost=1, parallelism=1)
    config["admin_password_hash"] = password_hash.hash(ADMIN_PASSWORD)
    path.write_text(json.dumps(config))
    with pytest.raises(RuntimeError, match="cannot load gateway config"):
        create_app(path)


def test_jimeng_text_only_and_face_routing(configured_gateway):
    client, _, tokens, _ = configured_gateway
    generate = "/api/v1/jimeng/generate"
    credit = "/api/v1/jimeng/credit"
    headers = bearer(tokens[0])
    assert client.get(credit).status_code == 401
    assert client.get(credit, headers=headers).json() == {"remaining_credit": 125}
    image_upload = client.post(generate, headers=headers, files={"ref": ("photo.png", b"fake")})
    assert image_upload.status_code == 415
    ref = client.post(generate, headers=headers, json={"prompt": "x", "ref": {"image": "data"}})
    assert ref.status_code == 422
    assert "data" not in ref.text
    for has_face in (True, False):
        ref = client.post(generate, headers=headers, json={"prompt": "x", "ref": {"has_face": has_face}})
        assert ref.status_code == 422
        assert ref.json()["reference_face_detected"] is has_face
        assert ref.json()["suggested_channel"] == "nano_banana_3"
    result = client.post(
        generate, headers=headers,
        json={"prompt": "--flag ; echo {aspect_ratio}", "aspect_ratio": "16:9"},
    )
    assert result.status_code == 200
    assert result.json() == {
        "image_urls": ["https://p9-dreamina.byteimg.com/result.image?x=1"],
        "reference_face_detected": False,
    }


def test_jimeng_cdn_multicandidate_template_preserves_response_shape(configured_gateway):
    client, path, tokens, config = configured_gateway
    generate = "/api/v1/jimeng/generate"
    headers = bearer(tokens[0])
    job = {"prompt": "batch {n}", "n": 4}
    assert client.post(generate, headers=headers, json=job).status_code == 400
    config["dreamina_generate_args"] = ["text2image", "--prompt={prompt}", "--ratio={aspect_ratio}", "--count={n}"]
    path.write_text(json.dumps(config))
    with TestClient(create_app(path)) as cdn:
        response = cdn.post(generate, headers=headers, json=job)
        assert response.status_code == 200
        assert response.json() == {
            "image_urls": [f"https://p9-dreamina.byteimg.com/{i}.png" for i in range(4)],
            "reference_face_detected": False,
        }


def test_upstream_validates_type_before_read_and_refuses_redirect():
    class StubStream(httpx.AsyncByteStream):
        def __init__(self, body):
            self.body = body
            self.read = False

        async def __aiter__(self):
            self.read = True
            yield self.body

    async def run():
        source = SubscriptionSource(url="https://subscriptions.example.invalid/secret")
        shop_config = json.loads(EXAMPLE.read_text())
        body = shop_config["subscription_source"]["inline"].encode()

        async def request(status, headers, payload):
            async def mock(_request):
                return httpx.Response(status, headers=headers, stream=payload)

            async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as client:
                return await read_subscription(source, client)

        text = StubStream(body)
        assert await request(200, {"content-type": "text/plain"}, text) == body.decode()
        assert text.read
        for status, headers in [
            (200, {"content-type": "image/webp"}),
            (200, {"content-type": "text/plain", "content-encoding": "gzip"}),
            (302, {"location": "https://elsewhere.example.invalid/image.png"}),
        ]:
            response_stream = StubStream(b"image bytes")
            with pytest.raises(SubscriptionError):
                await request(status, headers, response_stream)
            assert not response_stream.read
    asyncio.run(run())


def test_sample_config_starts_with_all_tokens_disabled():
    with TestClient(create_app(EXAMPLE)) as client:
        assert client.get(BOOTSTRAP, headers=bearer(secrets.token_urlsafe(32))).status_code == 401
