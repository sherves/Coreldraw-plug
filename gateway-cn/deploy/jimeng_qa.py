"""Opt-in, loopback-only staging for the Windows integration build."""

import json
import os
import tempfile
from pathlib import Path

import httpx
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from app.dreamina_oss import LOCAL_EXECUTOR
from app.main import create_app


def create_qa():
    # Bootstrap and credit are served by the existing gateway. This process gets
    # no production subscription, admin password or writable production config.
    digest_path = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "staff-digest"
    digest = digest_path.read_text().strip()
    config = json.loads(Path("config.example.json").read_bytes())
    config["staff_token_sha256"] = [digest]
    config["dreamina_oss_executor"] = {
        "executor_url": LOCAL_EXECUTOR,
        "download_host": os.environ["JIMENG_QA_OSS_HOST"],
    }
    os.environ["GATEWAY_CN_DREAMINA_OSS_EXECUTOR_BEARER"] = (
        digest_path.parent / "executor"
    ).read_text().strip()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "config.json"
        path.write_text(json.dumps(config))
        app = create_app(path)

    async def restrict(scope, receive, send):
        if scope["type"] != "http":
            return await app(scope, receive, send)
        if (scope["method"], scope["path"]) not in {
            ("GET", "/api/v1/capabilities"), ("POST", "/api/v1/jimeng/generate"),
        }:
            return await JSONResponse({"detail": "Not found"}, status_code=404)(scope, receive, send)
        auth = Headers(scope=scope).getlist("authorization")

        async def authorized():
            if len(auth) != 1:
                return False
            try:
                response = await app.state.subscription_client.get(
                    "http://127.0.0.1:18000/api/v1/capabilities", headers={"Authorization": auth[0]},
                )
                return response.status_code == 200
            except (httpx.HTTPError, ValueError):
                return False

        if not await authorized():
            return await JSONResponse({"detail": "Staff authorization required"}, status_code=401)(scope, receive, send)

        denied = False

        async def checked_send(message):
            nonlocal denied
            if message["type"] == "http.response.start" and message["status"] == 200 and not await authorized():
                denied = True
                await JSONResponse({"detail": "Authorization lost"}, status_code=403)(scope, receive, send)
            if not denied:
                await send(message)

        await app(scope, receive, checked_send)

    return restrict
