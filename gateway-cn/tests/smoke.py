"""Run an actual local Uvicorn bootstrap request with a throwaway config."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time

from argon2 import PasswordHasher

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.sub_vault import MAX_PAYLOAD_BYTES, MIN_ITERATIONS, decrypt_subscription


def main():
    token = secrets.token_urlsafe(32)
    config = json.loads((ROOT / "config.example.json").read_text())
    config.update(
        admin_password_hash=PasswordHasher().hash(secrets.token_urlsafe(32)),
        staff_token_sha256=[hashlib.sha256(token.encode("ascii")).hexdigest()],
        pbkdf2_iterations=MIN_ITERATIONS,
    )
    with tempfile.TemporaryDirectory(dir=ROOT / ".venv", prefix="gateway-cn-smoke-") as directory:
        config_path = Path(directory) / "config.json"
        config_path.write_text(json.dumps(config))
        config_path.chmod(0o600)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory",
             "--host", "127.0.0.1", "--port", str(port), "--workers", "1"],
            env={**os.environ, "GATEWAY_CN_CONFIG": str(config_path)},
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            deadline = time.monotonic() + 10.0
            while True:
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                try:
                    connection.request(
                        "GET", "/api/v1/bootstrap", headers={"Authorization": f"Bearer {token}"}
                    )
                    response = connection.getresponse()
                    body = response.read()
                    break
                except (ConnectionError, TimeoutError):
                    if process.poll() is not None or time.monotonic() >= deadline:
                        raise RuntimeError("Uvicorn did not start")
                    time.sleep(0.05)
                finally:
                    connection.close()
            assert response.status == 200, response.status
            payload = json.loads(body)["payload"]
            assert len(body) < MAX_PAYLOAD_BYTES
            assert len(payload.encode("ascii")) < MAX_PAYLOAD_BYTES
            assert decrypt_subscription(payload, token.encode("ascii"))["uuid"] == config["shop_uuid"]
            print(f"GET /api/v1/bootstrap -> {response.status}; payload {len(payload)} B; body {len(body)} B")
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                logs, _ = process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                logs, _ = process.communicate()
            print(logs, end="")
        assert "Application shutdown complete." in logs


if __name__ == "__main__":
    main()
