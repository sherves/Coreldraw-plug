"""Run only inside an isolated, loopback-only systemd test namespace on the overseas host."""

import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time


def configuration(auth_dir: Path, bearer: str) -> dict:
    return {
        "config-version": 8,
        "server": {
            "host": "127.0.0.1", "port": 8787, "max-request-body-bytes": 65536,
            "discovery": {"enabled": False}, "kv-store": {"disabled": True},
        },
        "management": {"allow-remote": False, "secret-key": "", "disable-control-panel": True},
        "access": {"api-keys": [bearer]},
        "routing": {
            "strategy": "round-robin", "session-affinity": False,
            "retry": {"request-retry": 0, "max-retry-credentials": 1, "max-retry-interval": 0},
        },
        "oauth": {"auth-dir": str(auth_dir)},
        "upstream": {"codex": {"disable-codex-cloaking": True}},
        "multimedia": {"disable-image-generation": False},
        "observability": {
            "logs": {"debug": False, "logging-to-file": False, "request-log": False},
            "usage": {"usage-statistics-enabled": False}, "pprof": {"enable": False},
        },
        "plugins": {"enabled": False},
    }


def probe(method: str, path: str, bearer: str | None = None) -> int:
    client = http.client.HTTPConnection("127.0.0.1", 8787, timeout=4)
    try:
        headers = {"Content-Type": "application/json"}
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        body = None
        if method == "POST":
            body = json.dumps({"model": "gpt-image-2", "prompt": "offline", "n": 1,
                               "size": "1024x1024", "quality": "medium", "output_format": "png"})
        client.request(method, path, body, headers)
        response = client.getresponse()
        response.read(16384)
        return response.status
    finally:
        client.close()


def main():
    if os.geteuid() == 0 or {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("Requires a dedicated unprivileged private network namespace")
    os.umask(0o077)
    binary = Path(__file__).resolve().with_name("cli-proxy-api")
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        auth = root / "empty"
        auth.mkdir()
        token = secrets.token_urlsafe(32)
        config = root / "config.yaml"
        config.write_text(json.dumps(configuration(auth, token)))
        with subprocess.Popen(
            [str(binary), "-config", str(config)], cwd=root, env={"HOME": work, "PATH": "/usr/bin:/bin"},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ) as process:
            try:
                for _ in range(60):
                    if process.poll() is not None:
                        raise RuntimeError("Bridge exited during startup")
                    try:
                        anonymous = probe("GET", "/v1/models")
                        break
                    except ConnectionRefusedError:
                        time.sleep(0.1)
                else:
                    raise RuntimeError("Bridge did not start")
                statuses = {
                    "anonymous": anonymous,
                    "models": probe("GET", "/v1/models", token),
                    "images_anonymous": probe("POST", "/v1/images/generations"),
                    "images_empty_pool": probe("POST", "/v1/images/generations", token),
                }
                rss = Path(f"/proc/{process.pid}/status").read_text().split("VmRSS:")[1].splitlines()[0]
                print(json.dumps(statuses), "RSS", rss.strip(), flush=True)
                if (anonymous != 401 or statuses["images_anonymous"] != 401 or statuses["models"] != 200
                        or statuses["images_empty_pool"] not in (400, 502, 503)):
                    raise RuntimeError("Unexpected bridge response")
            finally:
                process.terminate()
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    process.kill()


if __name__ == "__main__":
    main()
