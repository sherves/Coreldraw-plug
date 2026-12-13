import asyncio
import hashlib
import json
import os
import socket
import struct
import sys
import threading
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

import app

def png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


PNG = (app.PNG_SIGNATURE + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
       + png_chunk(b"IDAT", zlib.compress(bytes(5))) + png_chunk(b"IEND", b""))
TOKEN = b"synthetic-executor-token-for-pytest"
JOB = {"prompt": "sample", "aspect_ratio": "16:9", "n": 4}


class Storage:
    def __init__(self):
        self.objects = {}
        self.uploaded = []
        self.deleted = []
        self.probes = {}
        self.after_upload = lambda: None

    def list_objects_v2(self, request):
        assert request.prefix == "jobs/" and request.max_keys == 1
        return app.oss.ListObjectsV2Result(contents=[])

    def head_object(self, request):
        assert self.probes[request.key] == b"1"
        return app.oss.HeadObjectResult(content_length=1, etag='"probe"')

    def put_object(self, request):
        assert request.cache_control == "private, no-store"
        if request.key.endswith("/probe.txt"):
            assert request.key.startswith("jobs/") and request.content_length == 1
            self.probes[request.key] = request.body
            return app.oss.PutObjectResult(etag='"probe"')
        self.objects[request.key] = request.body.read()
        self.uploaded.append(request.key)
        self.after_upload()

    def delete_multiple_objects(self, request):
        assert request.bucket == "fixture-bucket" and request.delete.quiet is False
        for obj in request.delete.objects:
            if obj.key.endswith("/probe.txt"):
                self.probes.pop(obj.key, None)
                continue
            self.objects.pop(obj.key, None)
            self.deleted.append(obj.key)
        return SimpleNamespace(deleted_objects=request.delete.objects)


@pytest.fixture
def executor(monkeypatch):
    config = app.Settings(Path("/dev/null"), "offline", "fixture", "test-model",
                          "fixture-bucket", "cn-hangzhou", 10, TOKEN,
                          app.oss.credentials.StaticCredentialsProvider("synthetic-id", "synthetic-secret"))
    storage = Storage()
    submission = {}
    paths = []

    def cli(settings, args, seconds, run):
        assert seconds in (35, 125)
        run.remaining()
        if args[0] == "node":
            submission["id"] = args[args.index("--submit-id") + 1]
            submission["count"] = int(args[args.index("--count") + 1])
            return {"submission": {"submitId": submission["id"], "state": "accepted"}}
        if args[0] == "operation":
            return {"operationRef": submission["id"], "state": "succeeded", "submissionOutcome": "accepted",
                    "resources": [
                {"resourceId": f"resource-{index}", "state": "succeeded", "format": "jpeg",
                 "sourceProjectId": settings.project}
                for index in range(submission["count"])
            ]}
        path = Path(args[args.index("--output") + 1])
        assert not any(previous.exists() for previous in paths)
        path.write_bytes(PNG)
        paths.append(path)
        return {"resourceId": args[2], "size": len(PNG), "sha256": hashlib.sha256(PNG).hexdigest()}

    original_client = app.Settings.oss_client
    monkeypatch.setattr(app, "cli_json", cli)
    monkeypatch.setattr(app.Settings, "from_environment", lambda: config)
    monkeypatch.setattr(app.Settings, "oss_client",
                        lambda settings, internal: storage if internal else original_client(settings, internal))
    return config, storage, paths


def test_quote_is_draft_only_and_confirmed_model_uses_exact_ceiling(executor, monkeypatch):
    cfg, _, _ = executor
    job = app.Job(**JOB, model="seedream_5.5")
    run = app.JobRun(cfg)
    with pytest.raises(ValueError):
        app.quote_image(cfg, job, run)
    monkeypatch.setenv("DREAMINA_QUOTED_IMAGES", "1")
    calls = []

    def cli(config, args, *rest):
        calls.append(args)
        if args[:2] == ["node", "quote"]:
            return {"confirmable": True, "totalMaxCredits": 24,
                    "items": [{"nodeId": "draft", "maxCredits": 24}]}
        assert args[:3] == ["node", "create", "image"]
        assert args[args.index("--model") + 1] == "seedream_5.5"
        if "--run" in args:
            assert args[args.index("--credit-ceiling") + 1] == "24"
            return {"submission": {"submitId": "abc", "state": "accepted"}}
        assert "--run=false" in args and "--submit-id" not in args
        return {"node": {"type": "image", "nodeId": "draft", "generation": {
            "mode": "t2i", "model": job.model, "resolution": "2K", "ratio": "16:9", "outputCount": 4,
        }}}

    monkeypatch.setattr(app, "cli_json", cli)
    assert app.quote_image(cfg, job, run) == 24
    with pytest.raises(ValueError):
        app.submit(cfg, job, "abc", run)
    assert len(calls) == 2 and all("--run" not in cmd for cmd in calls)
    app.submit(cfg, job.model_copy(update={"max_credits": 24}), "abc", run)
    assert len(calls) == 3 and "--run" in calls[-1]


def test_zero_credit_ceiling_is_valid_but_negative_is_not(monkeypatch, tmp_path):
    token_file = tmp_path / "bearer"
    token_file.write_bytes(TOKEN)
    for key, value in {
        "DREAMINA_CLI": "/bin/sh", "DREAMINA_PROJECT": str(app.uuid4()), "DREAMINA_MODEL": "test-model",
        "DREAMINA_CREDIT_CEILING": "0", "OSS_BUCKET": "fixture-bucket", "OSS_REGION": "cn-chengdu",
        "EXECUTOR_BEARER_FILE": str(token_file), "OSS_ECS_ROLE_NAME": "test-role",
    }.items():
        monkeypatch.setenv(key, value)
    assert app.Settings.from_environment().credit_ceiling == 0
    monkeypatch.setenv("DREAMINA_CREDIT_CEILING", "-1")
    with pytest.raises(RuntimeError, match="Invalid executor"):
        app.Settings.from_environment()


def test_recovery_never_submits_again_or_damages_first_delivery(executor, monkeypatch):
    from dataclasses import replace

    config, storage, _ = executor
    config = replace(config, credit_ceiling=0)
    original = app.cli_json
    attempts = []

    def cli(settings, args, *rest):
        if args[0] == "node":
            assert args[args.index("--credit-ceiling") + 1] == "0"
            attempts.append(args[args.index("--submit-id") + 1])
        return original(settings, args, *rest)

    monkeypatch.setattr(app, "cli_json", cli)
    links = app.generate(config, app.Job(**JOB))
    assert all(urlsplit(link).path.endswith(".png") for link in links)
    first = storage.objects.copy()

    def fail_after_upload():
        raise OSError("ambiguous write")

    storage.after_upload = fail_after_upload
    with pytest.raises(OSError):
        app.deliver(config, attempts[0], 4)
    assert storage.objects == first
    storage.after_upload = lambda: None
    recovered = app.deliver(config, attempts[0], 4)
    assert len(recovered) == 4 and len(storage.objects) == 8 and len(attempts) == 1


@pytest.mark.parametrize("failure", ["once", "persistent", "submit", "cancel"])
def test_read_retry_only_for_the_same_confirmed_resource(executor, monkeypatch, failure):
    config, storage, _ = executor
    original = app.cli_json
    calls = []

    def cli(settings, args, seconds, run):
        calls.append(args)
        if failure == "submit":
            raise TimeoutError()
        if args[0] == "resource" and (len(calls) == 3 or failure == "persistent"):
            path = Path(args[-1])
            assert not path.exists()
            path.write_bytes(b"partial")
            if failure == "cancel":
                run.cancelled.set()
            raise app.DownloadFailed()
        return original(settings, args, seconds, run)

    monkeypatch.setattr(app, "cli_json", cli)
    job = app.Job(**(JOB | {"n": 1}))
    if failure == "once":
        assert len(app.generate(config, job)) == 1
    else:
        with pytest.raises({"submit": TimeoutError, "cancel": app.JobCancelled,
                            "persistent": app.DownloadFailed}[failure]):
            app.generate(config, job)
        assert not storage.objects
    assert sum(args[0] == "node" for args in calls) == 1
    if failure in ("once", "persistent"):
        assert len(calls) == 4 and calls[2] == calls[3]
    else:
        assert len(calls) == (1 if failure == "submit" else 3)


@pytest.mark.parametrize("case", ["running", "failed_resource", "wrong_canvas", "wrong_id", "wrong_count",
                                  "missing_canvas", "missing_acceptance"])
def test_bad_receipt_stops_before_any_download(executor, monkeypatch, case):
    config, storage, paths = executor
    original = app.cli_json

    def cli(settings, args, *rest):
        assert args[0] != "resource"
        result = original(settings, args, *rest)
        if args[0] == "operation":
            if case == "running":
                result["state"] = "running"
            elif case == "failed_resource":
                result["resources"][-1]["state"] = "failed"
            elif case == "wrong_canvas":
                result["resources"][-1]["sourceProjectId"] = "another"
            elif case == "wrong_id":
                result["operationRef"] = str(app.uuid4())
            elif case == "missing_canvas":
                del result["resources"][0]["sourceProjectId"]
            elif case == "missing_acceptance":
                del result["submissionOutcome"]
            else:
                result["resources"].pop()
        return result

    monkeypatch.setattr(app, "cli_json", cli)
    with pytest.raises(RuntimeError):
        app.generate(config, app.Job(**JOB))
    assert not storage.uploaded and not paths


@pytest.mark.skipif(sys.platform != "linux", reason="Linux systemd seqpacket channel")
@pytest.mark.parametrize("case", ["success", "disconnect", "mismatch", "invalid_hash"])
def test_separate_cli_account(executor, tmp_path, monkeypatch, case):
    from dataclasses import replace
    import cli_channel

    monkeypatch.chdir(tmp_path)
    cfg, storage, paths = executor
    cfg = replace(cfg, project=str(app.uuid4()), model=cli_channel.FLASH, credit_ceiling=0, cli_socket="cli.sock")
    broker = app.CliSettings(cfg.cli, cfg.profile, str(app.uuid4()) if case == "mismatch" else cfg.project, cfg.model)
    original = app.cli_json
    calls, failures = [], []

    def cli(settings, args, *rest):
        assert settings is broker
        calls.append(args[0])
        if args[0] == "node":
            assert args[args.index("--credit-ceiling") + 1] == "0"
        receipt = original(settings, args, *rest)
        if case == "invalid_hash" and args[0] == "resource":
            receipt["sha256"] = "0" * 64
        return receipt

    monkeypatch.setattr(app, "cli_json", cli)
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as server:
        server.bind(cfg.cli_socket)
        server.listen()
        server.settimeout(3)

        def serve():
            try:
                with server.accept()[0] as peer:
                    cli_channel.serve_one(peer, broker)
            except Exception as exc:
                failures.append(type(exc))

        thread = threading.Thread(target=serve)
        thread.start()
        run = app.JobRun(cfg)
        if case == "disconnect":
            storage.after_upload = run.cancelled.set
        if case == "success":
            assert len(app.generate(cfg, app.Job(**JOB), run)) == 4
        else:
            with pytest.raises((app.JobCancelled, RuntimeError)):
                app.generate(cfg, app.Job(**JOB), run)
        thread.join(4)
        assert not thread.is_alive()
    assert not any(path.parent.exists() for path in paths)
    if case == "success":
        assert not failures and len(storage.objects) == 4
        assert calls == ["node", "operation"] + ["resource"] * 4
    else:
        assert not storage.objects
        assert calls == ([] if case == "mismatch" else ["node", "operation", "resource"])
        assert len(storage.deleted) == (1 if case == "disconnect" else 0)


def test_role_session_refresh_and_fail_before_billable_call(monkeypatch):
    from time import time

    role = app.RoleCredentials("chutumao-jobs")
    assert role.provider.disable_imds_v1
    responses = iter([3600, 30, 3600])

    def session():
        return SimpleNamespace(access_key_id="fake", access_key_secret="test", security_token="sts-test",
                               expiration=int(time()) + next(responses))

    monkeypatch.setattr(role.provider, "get_credentials", session)
    initial = role.get_credentials()
    assert role.get_credentials() is initial
    initial.expiration = datetime.now(timezone.utc) + timedelta(minutes=10)
    monkeypatch.setattr(app, "cli_json", lambda *_: pytest.fail("must not launch generation"))
    config = app.Settings(Path("/dev/null"), "offline", "fixture", "test-model",
                          "fixture-bucket", "cn-chengdu", 10, TOKEN, role)
    with pytest.raises(app.StorageUnavailable):
        app.generate(config, app.Job(**JOB))
    link = config.oss_client(False).presign(app.oss.GetObjectRequest(
        bucket=config.bucket, key="jobs/sample/1.png"), expires=timedelta(minutes=10)).url
    assert parse_qs(urlsplit(link).query)["x-oss-security-token"] == ["sts-test"]
    assert role.get_credentials() is not initial


async def post(application, body=JOB, disconnected=None, headers=None):
    incoming = asyncio.Queue()
    incoming.put_nowait({"type": "http.request", "body": json.dumps(body).encode()})
    sent = []

    async def receive():
        if not incoming.empty():
            return await incoming.get()
        if disconnected is None:
            return await incoming.get()
        await disconnected.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "POST", "scheme": "http", "path": "/generate", "query_string": b"",
        "headers": [(b"authorization", b"Bearer " + TOKEN), (b"content-type", b"application/json")],
    }
    await application(scope, receive, send)
    if headers is not None:
        headers.update(sent[0]["headers"])
    return sent[0]["status"], json.loads(sent[-1]["body"])


@pytest.mark.parametrize("failure", ["list_objects_v2", "put_object", "head_object", "etag", "delete_multiple_objects"])
def test_storage_preflight_stops_before_submission(executor, monkeypatch, failure):
    _, storage, _ = executor
    monkeypatch.setattr(app, "cli_json", lambda *_: pytest.fail("storage failure must prevent generation"))

    def fail(request):
        if failure == "put_object":
            Storage.put_object(storage, request)
        raise OSError("sensitive provider error")

    if failure == "etag":
        monkeypatch.setattr(storage, "head_object", lambda _: app.oss.HeadObjectResult(content_length=1, etag="bad"))
    else:
        monkeypatch.setattr(storage, failure, fail)
    headers = {}
    status, body = asyncio.run(post(app.create_app(), headers=headers))
    assert status == 503 and headers[b"x-cdr-submission"] == b"not-submitted"
    assert "sensitive" not in str(body) and not storage.uploaded
    assert bool(storage.probes) == (failure == "delete_multiple_objects")


@pytest.mark.parametrize("count", [1, 2, 4])
def test_success_uses_real_sdk_signature(executor, count):
    _, storage, paths = executor
    status, body = asyncio.run(post(app.create_app(), JOB | {"n": count}))
    assert status == 200 and len(body["image_urls"]) == len(storage.objects) == count
    for link in body["image_urls"]:
        url = urlsplit(link)
        query = parse_qs(url.query)
        assert url.hostname == "fixture-bucket.oss-cn-hangzhou.aliyuncs.com"
        assert url.path[1:] in storage.objects
        assert query["x-oss-signature-version"] == ["OSS4-HMAC-SHA256"]
        assert 599 <= int(query["x-oss-expires"][0]) <= 600
    assert not storage.probes and not storage.deleted and all(not path.parent.exists() for path in paths)


@pytest.mark.parametrize(("reason", "status"), [("disconnect", 499), ("cancel", None), ("timeout", 504)])
def test_slot_stays_busy_until_upload_ends_and_rollback_finishes(executor, monkeypatch, reason, status):
    _, storage, paths = executor
    entered = threading.Event()
    release = threading.Event()
    rolled_back = threading.Event()
    release_cleanup = threading.Event()
    original_delete = storage.delete_multiple_objects

    def upload():
        entered.set()
        assert release.wait(3)

    def delete(request):
        if not request.delete.objects[0].key.endswith("/probe.txt"):
            rolled_back.set()
            assert release_cleanup.wait(3)
        return original_delete(request)

    storage.after_upload = upload
    monkeypatch.setattr(storage, "delete_multiple_objects", delete)
    if reason == "timeout":
        monkeypatch.setattr(app, "JOB_TIMEOUT", 0.2)

    async def verify():
        application = app.create_app()
        disconnected = asyncio.Event()
        pending = asyncio.create_task(post(application, disconnected=disconnected))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            if reason == "disconnect":
                disconnected.set()
            elif reason == "cancel":
                pending.cancel()
                await asyncio.sleep(0)
                pending.cancel()
            else:
                await asyncio.sleep(0.25)
            await asyncio.sleep(0)
            assert not pending.done()
            assert (await post(application))[0] == 429
            release.set()
            assert await asyncio.to_thread(rolled_back.wait, 2)
            assert (await post(application))[0] == 429
        finally:
            release.set()
            release_cleanup.set()
        if status is None:
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(pending, 2)
        else:
            assert (await asyncio.wait_for(pending, 2))[0] == status
        assert storage.uploaded == storage.deleted and len(storage.uploaded) == 1
        assert not storage.objects and all(not path.parent.exists() for path in paths)
        assert (await post(application, JOB | {"n": 1}))[0] == 200

    asyncio.run(verify())


def test_ambiguous_put_failure_deletes_attempted_key(executor):
    _, storage, paths = executor

    def fail_second():
        if len(storage.uploaded) == 2:
            raise OSError("fixture failure after write")

    storage.after_upload = fail_second
    headers = {}
    status, body = asyncio.run(post(app.create_app(), headers=headers))
    assert b"x-cdr-submission" not in headers
    assert status == 502 and "fixture" not in body["detail"]
    assert len(storage.uploaded) == 2 and storage.uploaded == storage.deleted and not storage.objects
    assert all(not path.parent.exists() for path in paths)


@pytest.mark.parametrize(("media", "data"), [
    ("image/png", PNG[:16]),
    ("image/png", PNG[:-12]),
    ("image/png", PNG[:-13] + bytes([PNG[-13] ^ 1]) + PNG[-12:]),
    ("image/png", PNG + b"extra"),
    ("image/jpeg", b"\xff\xd8\xff\xe0\x00\x10" + b"\0" * 10),
    ("image/webp", b"RIFF\x10\0\0\0WEBPVP8L\x08\0\0\0\x2f\0\0\0"),
])
def test_invalid_containers_rejected_even_with_matching_hash(tmp_path, media, data):
    path = tmp_path / "image"
    path.write_bytes(data)
    receipt = {"resourceId": "fixture", "contentType": media, "size": len(data),
               "sha256": hashlib.sha256(data).hexdigest()}
    with pytest.raises(RuntimeError, match="container"):
        app.check_image(path, receipt, "fixture")


def test_sweeper_only_deletes_old_job_objects_on_all_pages(executor, monkeypatch, caplog):
    config, storage, _ = executor
    now = datetime.now(timezone.utc)
    old, young = now - timedelta(hours=23, minutes=1), now - timedelta(hours=22)

    class Paginator:
        def iter_page(self, request):
            assert request.bucket == config.bucket and request.prefix == "jobs/"
            for objects in [[("jobs/one", old), ("jobs/fresh", young)],
                            [("elsewhere/old", old), ("jobs/two", old)]]:
                yield app.oss.ListObjectsV2Result(contents=[
                    app.oss.ObjectProperties(key=key, last_modified=date) for key, date in objects
                ])

    def partial_delete(request):
        if request.delete.objects[0].key == "jobs/one":
            return SimpleNamespace(deleted_objects=[])
        return Storage.delete_multiple_objects(storage, request)

    monkeypatch.setattr(storage, "list_objects_v2_paginator", Paginator, raising=False)
    monkeypatch.setattr(storage, "delete_multiple_objects", partial_delete)
    app.sweep_objects(config, threading.Event())
    assert storage.deleted == ["jobs/two"]
    assert "could not delete" in caplog.text and "jobs/one" not in caplog.text


def test_lifespan_starts_and_stops_sweeper(executor, monkeypatch):
    started = threading.Event()
    exited = threading.Event()

    def sweep(_, stop):
        started.set()
        assert stop.wait(2)
        exited.set()

    monkeypatch.setattr(app, "sweep_objects", sweep)

    async def verify():
        application = app.create_app()
        async with application.router.lifespan_context(application):
            assert await asyncio.to_thread(started.wait, 1)
        assert exited.is_set()

    asyncio.run(verify())


def test_cli_cancellation_reaps_local_process(tmp_path):
    cli = tmp_path / "fake-cli"
    pid_file = tmp_path / "pid"
    cli.write_text(f"#!/bin/sh\nprintf '%s' \"$$\" > '{pid_file}'\nexec /bin/sleep 30\n")
    cli.chmod(0o700)
    config = app.Settings(cli, "offline", "fixture", "test-model", "fixture-bucket", "cn-hangzhou", 10, TOKEN,
                          app.oss.credentials.StaticCredentialsProvider("synthetic-id", "synthetic-secret"))
    run = app.JobRun(config)

    async def verify():
        pending = asyncio.create_task(asyncio.to_thread(app.cli_json, config, ["operation", "wait"], 3, run))
        try:
            async with asyncio.timeout(2):
                while not (pid_file.exists() and pid_file.stat().st_size):
                    await asyncio.sleep(0.01)
        finally:
            run.cancelled.set()
        with pytest.raises(app.JobCancelled):
            await asyncio.wait_for(pending, 1)
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)

    asyncio.run(verify())
