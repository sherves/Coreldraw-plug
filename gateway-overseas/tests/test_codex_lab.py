import asyncio
import base64
import hashlib
import json
import time
from uuid import uuid4

import httpx
import pytest

from app.stream_cache import StreamCache
from codex_lab.api import PREFIX, create_lab
from codex_lab.orders import Lane, Mode, Order, Orders, Snapshot
from codex_lab.worker import ConfirmedFailure, Worker, images_request
from image_fixtures import png


def ledger(root, *, limit=3, reserve=2, clock=time.time, cooldown=0):
    modes = {"normal": Mode(10, True), "fast": Mode(8, True)}
    lanes = {k: Lane(k, ("fast", "normal")) for k in "abc"}
    return Orders(root, modes, lanes, limit=limit, reserve=reserve, cooldown=cooldown, clock=clock)


def observe(q, balances=(100, 100, 100), images=True):
    now = q.clock()
    for pool, amount in zip("abc", balances):
        five, week = amount if isinstance(amount, tuple) else (amount, amount)
        q.observe(pool, Snapshot(now, now + 60, five, week, images, "fixture"))


def allowed(_):
    return True


@pytest.fixture
def q(tmp_path):
    orders = ledger(tmp_path / "state")
    yield orders
    orders.close()


@pytest.mark.parametrize("values,reserve,expected", [
    ((50, 49, 0), 1, False), ((51, 49, 0), 1, False), ((51, 50, 0), 1, True),
    ((51, 50, 0), 2, False), ((52, 50, 0), 2, True),
    (((90, 10), (10, 90), (70, 70)), 1, False),
    (((88, 66), (42, 60), (99, 48)), 2, True),
])
def test_two_windows_and_projected_floor(q, values, reserve, expected):
    q.reserve = reserve
    observe(q, values)
    assert q.capabilities()["modes"]["fast"]["available"] is expected
    assert q.capabilities()["modes"]["normal"]["available"]


def test_phone_observation_shared_pool_freshness_and_image_unknown(q):
    now = 200
    q.clock = lambda: now
    q.lanes["c"] = Lane("c", ())
    q.lanes["extra"] = Lane("b", ("fast",))
    observe(q, (30, 30, 50))
    assert sum(q.balances().values()) == 110
    assert q.available("fast")[0] == ["a", "b", "extra"]
    with pytest.raises(ValueError):
        q.observe("a", Snapshot(190, 260, 99, 99, True, "older"))
    with pytest.raises(ValueError):
        q.observe("unregistered", Snapshot(200, 260, 100, 100, True, "bad"))
    now += 60
    assert q.balances() == {}
    assert not q.available("normal")[0]
    observe(q, images=None)
    assert not q.available("fast")[0] and not q.available("normal")[0]


def test_two_staff_atomic_reservations_and_reconciliation(q):
    now = 200
    q.clock = lambda: now
    observe(q, (51, 51, 0))
    req = Order(prompt="P", n=8, speed="fast")
    ids = [q.submit(staff, "same", req) for staff in "AB"]
    assert ids[0] != ids[1]
    work = q.claim(allowed)
    assert work.job_id == ids[0] and q.claim(allowed) is None
    q.finish(work.job_id, 1, "failed")
    assert q.claim(allowed) is None
    assert q.status("B", ids[1])["wait_reason"] == "reserve_protected"
    now += 1
    q.observe("a", Snapshot(now, now + 60, 51, 51, True, "later"))
    assert q.claim(allowed) is None  # delayed accounting
    now += 1
    q.observe("a", Snapshot(now, now + 60, 51, 51, True, "settled"), settled=[(ids[0], 1)])
    assert q.claim(allowed).job_id == ids[1]
    assert q.claim(allowed) is None


def test_combined_ceiling_and_cooldown(tmp_path):
    now = 200
    q = ledger(tmp_path / "state", cooldown=5, clock=lambda: now)
    try:
        observe(q)
        for speed in ("normal", "fast"):
            q.submit(speed, "key", Order(prompt="P", n=4, speed=speed))
        tasks = [q.claim(allowed) for _ in range(3)]
        assert {w.speed for w in tasks} == {"normal", "fast"}
        assert len({w.lane for w in tasks}) == 3
        assert q.claim(allowed) is None
        q.finish(tasks[1].job_id, tasks[1].index, "failed")
        assert q.claim(allowed) is None
        now += 5
        assert q.claim(allowed).lane == tasks[1].lane
    finally:
        q.close()


def test_restart_unknown_is_not_retryable(tmp_path):
    root = tmp_path / "state"
    q = ledger(root)
    observe(q)
    order = Order(prompt="P", speed="fast", n=3)
    job = q.submit("A", "key", order)
    q.claim(allowed)
    with pytest.raises(BlockingIOError):
        ledger(root)
    q.close()
    q = ledger(root)
    try:
        observe(q)
        assert q.submit("A", "key", order) == job
        assert q.status("A", job)["counts"]["unknown"] == 1
        assert q.claim(allowed) is None and sum(q.balances().values()) == 298
        with pytest.raises(ValueError):
            q.observe("a", Snapshot(time.time(), time.time()+60, 100, 100, True, "new"),
                      settled=[(job, 1)])
        q.finish(job, 1, "not_submitted", reconcile=True)
        assert q.claim(allowed).index == 2
    finally:
        q.close()


@pytest.mark.anyio
async def test_finished_order_and_cache_survive_restart(tmp_path):
    root = tmp_path / "state"
    cache = StreamCache(tmp_path / "cache", 2**22)
    await cache.start()
    q = ledger(root, limit=1)
    observe(q)
    content = png(1024, 1024)

    async def data():
        yield content

    try:
        job = q.submit("A", "key", Order(prompt="P", n=3))
        q.claim(allowed)
        q.finish(job, 1, "ready", await cache.save(data(), "image/png"))
        q.claim(allowed)
    finally:
        q.close()
        await cache.close()

    cache = StreamCache(tmp_path / "cache", 2**22)
    await cache.start()
    q = ledger(root, limit=1)
    try:
        assert q.available("normal")[1] == "quota_unavailable"
        observe(q)
        assert q.available("normal")[1] == "check_original"
        assert [i["state"] for i in q.lookup("A", "key")["items"]] == ["ready", "unknown", "queued"]
        async with cache.open(q.image("A", job, 1)) as original:
            assert b"".join([block async for block in original.chunks()]) == content
        assert q.claim(allowed) is None
    finally:
        q.close()
        await cache.close()


def test_revocation_and_stale_queued_work(q):
    now = 200
    q.clock = lambda: now
    observe(q)
    for staff in ("alice", "bob"):
        q.submit(staff, "one", Order(prompt="P", n=4))
    assert q.claim(lambda owner: owner == "bob").index == 1
    now += 901
    q.sweep()
    assert q.lookup("alice", "one")["counts"]["not_submitted"] == 4
    assert q.lookup("bob", "one")["counts"]["not_submitted"] == 3
    assert not q.db.execute("SELECT count(*) FROM jobs WHERE prompt IS NOT NULL").fetchone()[0]


@pytest.mark.anyio
@pytest.mark.parametrize("invalid", [0, -1, 1.5, "2", "", " ", None, True, 9])
async def test_bad_order_never_calls_provider(q, tmp_path, invalid):
    observe(q)
    cache = StreamCache(tmp_path / "cache", 2**20)
    app = create_lab(Worker(q, allowed, None), cache)
    headers = {"Authorization": "Bearer test", "Idempotency-Key": str(uuid4())}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://lab") as c:
        r = await c.post(PREFIX + "/jobs", headers=headers, json=dict(speed="fast", n=invalid, prompt="P"))
        assert r.status_code == 422 and r.headers["x-cdr-submission"] == "not-submitted"
        assert q.claim(allowed) is None


@pytest.mark.anyio
async def test_out_of_order_first_preview_disconnect_owner_and_cancel(q, tmp_path):
    observe(q)
    q.limit = 2
    staff = {hashlib.sha256(value.encode()).hexdigest() for value in ("A", "B")}
    cache = StreamCache(tmp_path / "cache", 2**22)
    await cache.start()
    release, second = asyncio.Event(), asyncio.Event()
    calls = []
    content = png(1024, 1024, padding=300000)

    async def upstream(request):
        payload = json.loads(request.content)
        assert payload["n"] == 1 and payload["prompt"] == "same"
        index = int(request.headers["x-client-request-id"].split("-")[-1])
        calls.append(index)
        if index == 2:
            second.set()
        else:
            await release.wait()
        if index == 3:
            raise httpx.ReadTimeout("untrusted error")
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(content).decode()}]})

    async def generate(work):
        return await images_request(work, cache, model="gpt-image-2.6-flare", bearer="fixture",
                                    transport=httpx.MockTransport(upstream))

    app = create_lab(Worker(q, staff.__contains__, generate), cache)
    headers = {"Authorization": "Bearer A", "Idempotency-Key": str(uuid4())}
    other = {**headers, "Authorization": "Bearer B"}
    order = {"prompt": "same", "n": 8, "speed": "fast"}
    url = PREFIX + "/jobs"

    def connect():
        return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://lab")

    try:
        async with app.router.lifespan_context(app), asyncio.timeout(5):
            try:
                async with connect() as c:
                    assert (await c.get(PREFIX + "/capabilities")).status_code == 401
                    r = await c.post(url, headers=headers, json=order)
                    assert r.status_code == 202
                    job = r.json()["job_id"]
                await second.wait()
                async with connect() as c:
                    assert (await c.get(PREFIX + "/lookup", headers=headers)).json()["job_id"] == job
                    assert (await c.post(url, headers=headers, json=order)).json()["job_id"] == job
                    assert (await c.post(url, headers=headers, json={**order, "n": 1})).status_code == 409
                    path = f"{url}/{job}"
                    while len(calls) < 3:
                        await asyncio.sleep(0.02)
                    report = (await c.get(path, headers=headers)).json()
                    assert [i["state"] for i in report["items"][:3]] == ["running", "ready", "running"]
                    image = report["items"][1]["download_url"]
                    for target in (path, image, PREFIX + "/lookup"):
                        assert (await c.get(target, headers=other)).status_code == 404
                    r = await c.get(image, headers={**headers, "Range": "bytes=256000-"})
                    assert r.status_code == 206 and r.content == content[256000:]
                    assert (await c.post(path + "/cancel", headers=other)).status_code == 404
                    assert (await c.post(path + "/cancel", headers=headers)).json()["counts"]["cancelled"] == 5
                    release.set()
                    while (await c.get(path, headers=headers)).json()["counts"]["running"]:
                        await asyncio.sleep(0.02)
                    report = (await c.get(path, headers=headers)).json()
                    assert report["counts"]["ready"] == 2 and report["counts"]["unknown"] == 1
                    assert (await c.get(image, headers=headers)).content == content
                    q.clock = lambda: time.time() + 1801
                    assert (await c.get(image, headers=headers)).status_code == 410
                    assert (await c.post(url, headers=headers, json=order)).json()["job_id"] == job
                    assert calls == [1, 2, 3]
                    assert sum(r["images"] for r in q.stats(0, time.time())) == 8
            finally:
                release.set()
    finally:
        await cache.close()


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["empty", "extra", "size", "corrupt", "timeout", "rejected"])
async def test_ambiguous_provider_never_retries(q, tmp_path, case):
    observe(q)
    cache = StreamCache(tmp_path / "cache", 2**22)
    await cache.start()
    calls = []

    async def upstream(request):
        calls.append(request.url)
        if case == "rejected":
            raise ConfirmedFailure
        if case == "timeout":
            await asyncio.sleep(1)
        data = png(1024, 1024) if case != "size" else png()
        values = [{"b64_json": base64.b64encode(data).decode()}]
        if case == "corrupt":
            values[0]["b64_json"] = "bad"
        return httpx.Response(200, json={"data": values * {"extra": 2, "empty": 0}.get(case, 1)})

    async def generate(work):
        return await images_request(work, cache, model="gpt-image-2.6-sunburst", bearer="test",
                                    transport=httpx.MockTransport(upstream))

    try:
        q.modes["normal"] = Mode(10, True, timeout=0.05 if case == "timeout" else 5)
        job = q.submit("test", "key", Order(prompt="P", n=1))
        await Worker(q, allowed, generate).run_one(q.claim(allowed))
        outcome = "failed" if case == "rejected" else "unknown"
        assert q.status("test", job)["counts"][outcome] == 1
        assert len(calls) == 1 and not list(cache.root.glob("*.png"))
        assert q.claim(allowed) is None
    finally:
        await cache.close()
