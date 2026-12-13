import hashlib
import secrets
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from deploy import jimeng_qa


def test_qa_allowlist_and_revocation_after_submission(monkeypatch, tmp_path):
    token = secrets.token_urlsafe(32)
    (tmp_path / "staff-digest").write_text(hashlib.sha256(token.encode()).hexdigest())
    (tmp_path / "executor").write_text(secrets.token_urlsafe(32))
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("JIMENG_QA_OSS_HOST", "qa.oss-cn-chengdu.aliyuncs.com")
    monkeypatch.setenv("GATEWAY_CN_DREAMINA_OSS_EXECUTOR_BEARER", "")
    app = FastAPI()
    attempts = []
    active = True

    async def check(url, headers):
        assert url == "http://127.0.0.1:18000/api/v1/capabilities"
        return SimpleNamespace(status_code=200 if active and headers["Authorization"] == "Bearer " + token else 401)

    app.state.subscription_client = SimpleNamespace(get=check)

    @app.post("/api/v1/jimeng/generate")
    async def generate():
        nonlocal active
        attempts.append(1)
        active = False
        return {"image_urls": ["do-not-return"]}

    monkeypatch.setattr(jimeng_qa, "create_app", lambda _: app)
    with TestClient(jimeng_qa.create_qa()) as client:
        auth = {"Authorization": "Bearer " + token}
        assert client.put("/api/v1/admin/staff-tokens", headers=auth).status_code == 404
        assert client.post("/api/v1/jimeng/generate").status_code == 401
        response = client.post("/api/v1/jimeng/generate", headers=auth)
        assert response.status_code == 403 and "do-not-return" not in response.text
        assert client.post("/api/v1/jimeng/generate", headers=auth).status_code == 401
        assert attempts == [1]
