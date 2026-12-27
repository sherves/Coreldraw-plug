"""Production /api/v2/codex/* async order queue backed by the local loopback bridge."""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import os
import sqlite3
import stat
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

import anyio
import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .codex_sub_adapter import CODEX_SIZES
from .config import Settings
from .errors import GatewayError, UpstreamProtocolError
from .stream_cache import CACHE_TTL_SECONDS, CacheEntry, StreamCache, range_response
from .upstream_images import save_provider_response

PREFIX = "/api/v2/codex"
MAX_ORDER_REQUEST_BYTES = 64 * 1024
QUEUE_TTL_SECONDS = 900
MAX_QUEUED_ITEMS = 128
QUICK_COUNTS = (1, 2, 3)


class CodexV2Error(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


class NotSubmitted(Exception):
    """The bridge could not acquire a lease. No provider request was made."""

    def __init__(self, response: httpx.Response):
        hint = response.headers.get("retry-after", "")
        seconds = int(hint) if hint.isascii() and hint.isdigit() and len(hint) <= 9 else 1
        self.delay = max(1, min(seconds, QUEUE_TTL_SECONDS))


async def _account_busy(response: httpx.Response) -> bool:
    data = bytearray()
    async for chunk in response.aiter_bytes():
        if len(data) + len(chunk) > 4096:
            return False
        data.extend(chunk)
    try:
        payload = json.loads(data)
    except ValueError:
        return False
    if not isinstance(payload, dict):
        return False
    error = payload.get("error", payload)
    return isinstance(error, dict) and error.get("code") == "account_busy"


class ConfirmedFailure(Exception):
    """Explicit upstream/bridge rejection where no image was produced."""


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    speed: Literal["normal", "fast"] = "normal"
    n: int = Field(gt=0)
    prompt: str = Field(min_length=1, max_length=8000)
    aspect_ratio: Literal["1:1", "3:2", "2:3"] = "1:1"


@dataclass(frozen=True)
class Work:
    job_id: str
    index: int
    lane: str
    speed: str
    prompt: str
    aspect_ratio: str

    @property
    def reference(self) -> str:
        return f"{self.job_id}-{self.index}"


class CodexV2Store:
    """Single-owner durable SQLite order store for /api/v2/codex/*."""

    def __init__(
        self,
        root: Path,
        *,
        max_concurrent: int,
        max_n_normal: int,
        max_n_fast: int,
        fast_enabled: bool,
        cooldown: float,
        unknown_quarantine: float,
        clock: Callable[[], float] = time.time,
    ):
        self.lanes = tuple(f"lane-{i + 1}" for i in range(max_concurrent))
        self.max_concurrent = max_concurrent
        self.modes = {
            "normal": {"enabled": True, "max_n": max_n_normal, "default_n": 1},
            "fast": {"enabled": fast_enabled, "max_n": max_n_fast, "default_n": 1},
        }
        self.cooldown = cooldown
        self.unknown_quarantine = unknown_quarantine
        self.clock = clock

        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise RuntimeError("Private 0700 state directory required for codex_v2")
        self._lock = (root / ".lock").open("a")
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.db = sqlite3.connect(root / "orders.db")
        except BaseException:
            self._lock.close()
            raise
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            PRAGMA synchronous=FULL;
            PRAGMA secure_delete=ON;
            CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, owner TEXT, key TEXT, fingerprint TEXT, speed TEXT,
                prompt TEXT, aspect TEXT, created REAL, turn INTEGER DEFAULT 0,
                UNIQUE(owner, key)
            );
            CREATE TABLE IF NOT EXISTS items(
                job TEXT, idx INTEGER, state TEXT DEFAULT 'queued', lane TEXT,
                started REAL, ended REAL, cache_id TEXT, size INTEGER,
                media TEXT, expires REAL, PRIMARY KEY(job, idx)
            );
            CREATE INDEX IF NOT EXISTS codex_v2_states ON items(state);
            """
        )
        with self.db:
            if "retry_at" not in {r[1] for r in self.db.execute("PRAGMA table_info(items)")}:
                self.db.execute("ALTER TABLE items ADD COLUMN retry_at REAL")
            self.db.execute(
                "UPDATE items SET state='unknown', ended=COALESCE(ended, ?) WHERE state='running'",
                (self.clock(),),
            )
            self.sweep()

    def close(self) -> None:
        self.db.close()
        self._lock.close()

    def sweep(self) -> None:
        now = self.clock()
        with self.db:
            self.db.execute(
                """UPDATE items SET state='not_submitted' WHERE state='queued'
                   AND job IN (SELECT id FROM jobs WHERE created <= ?)""",
                (now - QUEUE_TTL_SECONDS,),
            )
            self.db.execute(
                """UPDATE jobs SET prompt=NULL WHERE prompt IS NOT NULL AND
                   NOT EXISTS (SELECT 1 FROM items WHERE job=jobs.id AND state IN ('queued','running'))"""
            )

    def _busy_lanes(self, *, for_dispatch: bool) -> set[str]:
        now = self.clock()
        quarantined = {
            r[0]
            for r in self.db.execute(
                "SELECT lane FROM items WHERE state='unknown' AND lane IS NOT NULL AND ended > ?",
                (now - self.unknown_quarantine,),
            )
        }
        if not for_dispatch:
            return quarantined
        running = {
            r[0]
            for r in self.db.execute("SELECT lane FROM items WHERE state='running' AND lane IS NOT NULL")
        }
        cooling = set()
        if self.cooldown > 0:
            cooling = {
                r[0]
                for r in self.db.execute(
                    "SELECT lane FROM items WHERE lane IS NOT NULL AND ended > ?",
                    (now - self.cooldown,),
                )
            }
        return running | quarantined | cooling

    def available_lanes(self, speed: str, *, for_dispatch: bool = False) -> tuple[list[str], str | None]:
        mode = self.modes[speed]
        if not mode["enabled"]:
            return [], "disabled"
        blocked = self._busy_lanes(for_dispatch=for_dispatch)
        ready = [lane for lane in self.lanes if lane not in blocked]
        if ready:
            return ready, None
        return [], "busy" if for_dispatch else "check_original"

    def capabilities(self) -> dict:
        modes_payload = {}
        for speed, mode in self.modes.items():
            lanes, reason = self.available_lanes(speed, for_dispatch=False)
            quick = [c for c in QUICK_COUNTS if c <= mode["max_n"]]
            modes_payload[speed] = {
                "available": bool(lanes),
                "reason": reason,
                "default_n": mode["default_n"],
                "quick_counts": quick,
                "max_n": mode["max_n"],
                "custom": True,
            }
        return {
            "default_speed": "normal",
            "supports_image_edits": False,
            "aspect_ratios": list(CODEX_SIZES),
            "modes": modes_payload,
        }

    def submit(self, owner: str, key: str, order: Order) -> str:
        fingerprint = hashlib.sha256(order.model_dump_json().encode()).hexdigest()
        with self.db:
            prior = self.db.execute(
                "SELECT id, fingerprint FROM jobs WHERE owner=? AND key=?", (owner, key)
            ).fetchone()
            if prior:
                if prior["fingerprint"] != fingerprint:
                    raise CodexV2Error(409, "key_conflict")
                return prior["id"]
            if order.n > self.modes[order.speed]["max_n"]:
                raise CodexV2Error(422, "invalid_count")
            _, reason = self.available_lanes(order.speed, for_dispatch=False)
            if reason:
                raise CodexV2Error(503, reason)
            queued = self.db.execute("SELECT count(*) FROM items WHERE state='queued'").fetchone()[0]
            if queued + order.n > MAX_QUEUED_ITEMS:
                raise CodexV2Error(429, "queue_full")
            job_id = uuid4().hex
            self.db.execute(
                """INSERT INTO jobs(id, owner, key, fingerprint, speed, prompt, aspect, created)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
                (job_id, owner, key, fingerprint, order.speed, order.prompt, order.aspect_ratio, self.clock()),
            )
            self.db.executemany(
                "INSERT INTO items(job, idx) VALUES(?, ?)",
                ((job_id, idx + 1) for idx in range(order.n)),
            )
            return job_id

    def claim(self, is_authorized: Callable[[str], bool]) -> Work | None:
        with self.db:
            now = self.clock()
            candidates = self.db.execute(
                """SELECT jobs.*, min(idx) AS idx FROM jobs
                   JOIN items ON jobs.id = items.job
                   WHERE items.state = 'queued' AND (retry_at IS NULL OR retry_at <= ?)
                     AND NOT EXISTS (SELECT 1 FROM items u WHERE u.job = jobs.id AND u.state = 'unknown')
                   GROUP BY jobs.id
                   ORDER BY turn, created, jobs.rowid""", (now,)
            ).fetchall()
            for row in candidates:
                job_id, speed = row["id"], row["speed"]
                if now - row["created"] >= QUEUE_TTL_SECONDS or not is_authorized(row["owner"]):
                    self.db.execute(
                        "UPDATE items SET state='not_submitted' WHERE job=? AND state='queued'",
                        (job_id,),
                    )
                    continue
                lanes, _ = self.available_lanes(speed, for_dispatch=True)
                if not lanes:
                    continue
                lane = lanes[0]
                self.db.execute(
                    "UPDATE items SET state='running', lane=?, started=? WHERE job=? AND idx=?",
                    (lane, now, job_id, row["idx"]),
                )
                self.db.execute(
                    "UPDATE jobs SET turn=(SELECT COALESCE(max(turn), 0) + 1 FROM jobs) WHERE id=?",
                    (job_id,),
                )
                return Work(job_id, row["idx"], lane, speed, row["prompt"], row["aspect"])
        return None

    def requeue(self, work: Work, delay: int) -> None:
        # Keep the original order, candidate ID and queue deadline across restarts.
        with self.db:
            now = self.clock()
            changed = self.db.execute(
                """UPDATE items SET state=CASE
                       WHEN (SELECT prompt FROM jobs WHERE id=items.job) IS NULL THEN 'cancelled'
                       WHEN (SELECT created FROM jobs WHERE id=items.job) <= ? THEN 'not_submitted'
                       ELSE 'queued' END,
                       lane=NULL, started=NULL, retry_at=?
                   WHERE job=? AND idx=? AND state='running'""",
                (now - QUEUE_TTL_SECONDS, now + delay, work.job_id, work.index),
            )
            if not changed.rowcount:
                raise ValueError("Unexpected item state transition")

    def finish(self, job_id: str, index: int, state: str, entry: CacheEntry | None = None) -> None:
        if state not in ("ready", "failed", "unknown", "not_submitted") or (state == "ready") != bool(entry):
            raise ValueError("Invalid candidate outcome")
        with self.db:
            changed = self.db.execute(
                """UPDATE items SET state=?, ended=?, cache_id=?, size=?, media=?, expires=?
                   WHERE job=? AND idx=? AND state='running'""",
                (
                    state,
                    self.clock(),
                    entry.cache_id if entry else None,
                    entry.size if entry else None,
                    entry.media_type if entry else None,
                    int(entry.created_at + CACHE_TTL_SECONDS) if entry else None,
                    job_id,
                    index,
                ),
            )
            if not changed.rowcount:
                raise ValueError("Unexpected item state transition")

    def _owned(self, owner: str, job_id: str) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM jobs WHERE id=? AND owner=?", (job_id, owner)).fetchone()
        if not row:
            raise CodexV2Error(404, "not_found")
        return row

    def cancel(self, owner: str, job_id: str) -> dict:
        self._owned(owner, job_id)
        with self.db:
            self.db.execute("UPDATE jobs SET prompt=NULL WHERE id=?", (job_id,))
            self.db.execute("UPDATE items SET state='cancelled' WHERE job=? AND state='queued'", (job_id,))
        return self.status(owner, job_id)

    def lookup(self, owner: str, key: str) -> dict:
        row = self.db.execute("SELECT id FROM jobs WHERE owner=? AND key=?", (owner, key)).fetchone()
        if not row:
            raise CodexV2Error(404, "not_found")
        return self.status(owner, row["id"])

    def status(self, owner: str, job_id: str) -> dict:
        speed = self._owned(owner, job_id)["speed"]
        now = self.clock()
        items = []
        for row in self.db.execute("SELECT * FROM items WHERE job=? ORDER BY idx", (job_id,)):
            item: dict = {"index": row["idx"], "state": row["state"]}
            if row["state"] == "ready":
                if row["expires"] <= now:
                    item["state"] = "expired"
                else:
                    item.update(
                        size=row["size"],
                        content_type=row["media"],
                        expires_at=int(row["expires"]),
                        download_url=f"{PREFIX}/jobs/{job_id}/images/{row['idx']}",
                    )
            items.append(item)
        counts = {
            st: sum(i["state"] == st for i in items)
            for st in ("queued", "running", "ready", "expired", "cancelled", "unknown", "failed", "not_submitted")
        }
        wait_reason = None
        if counts["queued"]:
            wait_reason = "check_original" if counts["unknown"] else self.available_lanes(speed, for_dispatch=True)[1]
        return {
            "job_id": job_id,
            "speed": speed,
            "n": len(items),
            "counts": counts,
            "wait_reason": wait_reason,
            "items": items,
        }

    def image_cache_id(self, owner: str, job_id: str, index: int) -> str:
        self._owned(owner, job_id)
        row = self.db.execute(
            "SELECT state, cache_id, expires FROM items WHERE job=? AND idx=?", (job_id, index)
        ).fetchone()
        if not row or row["state"] != "ready":
            raise CodexV2Error(404, "not_ready")
        if row["expires"] <= self.clock():
            raise CodexV2Error(410, "expired")
        return row["cache_id"]


class CodexV2Service:
    """Runs the background worker dispatching queued items to the loopback bridge."""

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient,
        cache: StreamCache,
        is_owner_authorized: Callable[[str], bool],
        *,
        clock: Callable[[], float] = time.time,
    ):
        self.settings = settings
        self.client = client
        self.cache = cache
        self.is_owner_authorized = is_owner_authorized
        self.store = CodexV2Store(
            settings.codex_v2_state_dir,
            max_concurrent=settings.codex_v2_max_concurrent,
            max_n_normal=settings.codex_v2_max_n_normal,
            max_n_fast=settings.codex_v2_max_n_fast,
            fast_enabled=settings.codex_v2_fast_enabled,
            cooldown=settings.codex_v2_lane_cooldown_seconds,
            unknown_quarantine=settings.codex_v2_unknown_quarantine_seconds,
            clock=clock,
        )
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="codex-v2-worker")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self.store.close()

    async def _call_bridge(self, work: Work) -> CacheEntry:
        token = self.settings.codex_v2_bridge_bearer
        if not token or not token.get_secret_value().strip():
            raise ConfirmedFailure("Bridge credential missing")
        size = CODEX_SIZES[work.aspect_ratio]
        payload = {
            "model": self.settings.codex_v2_model,
            "prompt": work.prompt,
            "size": size,
            "quality": "medium",
            "n": 1,
            "output_format": "png",
        }
        headers = {
            "Authorization": f"Bearer {token.get_secret_value()}",
            "Accept-Encoding": "identity",
            "X-Client-Request-Id": work.reference,
        }
        async with self.client.stream(
            "POST",
            f"{self.settings.codex_base_url}/v1/images/generations",
            headers=headers,
            json=payload,
        ) as response:
            submission = response.headers.get("x-cdr-submission")
            if (response.status_code == 429 and submission == "not-submitted") or (
                response.status_code == 409 and submission in (None, "not-submitted")
                and await _account_busy(response)
            ):
                raise NotSubmitted(response)
            if response.status_code in (400, 401, 403, 404, 422, 429, 503):
                raise ConfirmedFailure(f"Bridge rejected with HTTP {response.status_code}")
            if response.status_code != 200:
                raise UpstreamProtocolError()
            entries = await save_provider_response(
                response,
                self.cache,
                ("data", None, "b64_json"),
                allow_binary=True,
                max_images=1,
            )
            if entries[0].media_type != "image/png":
                await self.cache.discard(entries[0].cache_id)
                raise UpstreamProtocolError()
            return entries[0]

    async def _run_one(self, work: Work) -> None:
        state, entry = "unknown", None
        retry_delay = None
        try:
            with anyio.fail_after(self.settings.codex_v2_item_timeout_seconds):
                result = await self._call_bridge(work)
            if isinstance(result, CacheEntry):
                state, entry = "ready", result
        except NotSubmitted as busy:
            retry_delay = busy.delay
        except ConfirmedFailure:
            state = "failed"
        except Exception:
            pass
        finally:
            if retry_delay is not None:
                self.store.requeue(work, retry_delay)
            else:
                self.store.finish(work.job_id, work.index, state, entry)

    async def _loop(self) -> None:
        async with asyncio.TaskGroup() as tasks:
            while not self._stop.is_set():
                while not self._stop.is_set() and (work := self.store.claim(self.is_owner_authorized)):
                    tasks.create_task(self._run_one(work))
                self.store.sweep()
                try:
                    await asyncio.wait_for(self._stop.wait(), 0.1)
                except TimeoutError:
                    pass


def _reply(data: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store"})


def _parse_idempotency_key(request: Request) -> str:
    keys = request.headers.getlist("idempotency-key")
    try:
        if len(keys) == 1:
            parsed = UUID(keys[0])
            if str(parsed) == keys[0] and parsed.version == 4:
                return keys[0]
    except ValueError:
        pass
    raise CodexV2Error(422, "invalid_key")


def build_router(require_owner: Callable[[Request], Awaitable[str]]) -> APIRouter:
    router = APIRouter(prefix=PREFIX)

    def _service(request: Request) -> CodexV2Service:
        svc = getattr(request.app.state, "codex_v2", None)
        if svc is None:
            raise CodexV2Error(404, "not_found")
        return svc

    @router.get("/capabilities")
    async def capabilities(request: Request, _owner: str = Depends(require_owner)):
        return _reply(_service(request).store.capabilities())

    @router.get("/lookup")
    async def lookup(request: Request, owner: str = Depends(require_owner)):
        svc = _service(request)
        return _reply(svc.store.lookup(owner, _parse_idempotency_key(request)))

    @router.post("/jobs")
    async def submit(request: Request, owner: str = Depends(require_owner)):
        svc = _service(request)
        key = _parse_idempotency_key(request)
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_ORDER_REQUEST_BYTES:
                raise CodexV2Error(413, "too_large")
            body.extend(chunk)
        try:
            order = Order.model_validate_json(body)
        except ValueError:
            raise CodexV2Error(422, "invalid_order") from None
        if not svc.is_owner_authorized(owner):
            raise CodexV2Error(401, "unauthorized")
        job_id = svc.store.submit(owner, key, order)
        return _reply(svc.store.status(owner, job_id), status=202)

    @router.get("/jobs/{job_id}")
    async def status(job_id: str, request: Request, owner: str = Depends(require_owner)):
        return _reply(_service(request).store.status(owner, job_id))

    @router.post("/jobs/{job_id}/cancel")
    async def cancel(job_id: str, request: Request, owner: str = Depends(require_owner)):
        return _reply(_service(request).store.cancel(owner, job_id))

    async def _open_image(job_id: str, index: int, request: Request, owner: str = Depends(require_owner)):
        svc = _service(request)
        cache_id = svc.store.image_cache_id(owner, job_id, index)
        try:
            async with request.app.state.cache.open(cache_id) as opened:
                yield opened
        except (GatewayError, FileNotFoundError):
            raise CodexV2Error(410, "expired") from None

    @router.get("/jobs/{job_id}/images/{index}")
    async def download(request: Request, opened=Depends(_open_image)):
        ranges = request.headers.getlist("Range")
        return range_response(opened, ",".join(ranges) if ranges else None)

    return router
