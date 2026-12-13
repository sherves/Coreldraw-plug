"""Single-owner durable scheduler for the isolated Codex experiments."""

import fcntl
import hashlib
import os
import sqlite3
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from app.errors import GatewayError
from app.stream_cache import CACHE_TTL_SECONDS, CacheEntry


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    speed: Literal["normal", "fast"] = "normal"
    n: int = Field(gt=0)
    prompt: str = Field(min_length=1, max_length=8000)
    aspect_ratio: Literal["1:1", "3:2", "2:3"] = "1:1"


@dataclass(frozen=True)
class Mode:
    max_n: int
    enabled: bool = False
    default_n: int = 1
    quick_counts: tuple[int, ...] = (1, 2, 3)
    timeout: float = 240

    def __post_init__(self):
        if not 1 <= self.default_n <= self.max_n or self.timeout <= 0:
            raise ValueError("Invalid order settings")
        if any(n < 1 or n > self.max_n for n in self.quick_counts):
            raise ValueError("Invalid shortcuts")


@dataclass(frozen=True)
class Snapshot:
    observed: float
    expires: float  # earliest of freshness deadline and either window's reset
    five_hour: int
    weekly: int
    images_available: bool | None
    source: str

    def __post_init__(self):
        if not self.source or not self.observed < self.expires or any(
            type(p) is not int or not 0 <= p <= 100 for p in (self.five_hour, self.weekly)
        ):
            raise ValueError("Invalid quota data")


@dataclass(frozen=True)
class Lane:
    pool: str  # distinct billing pool; several authorized slots may share it
    speeds: tuple[str, ...]


@dataclass(frozen=True)
class Work:
    job_id: str
    index: int
    lane: str
    speed: str
    prompt: str
    aspect_ratio: str

    @property
    def reference(self):
        return f"{self.job_id}-{self.index}"


class Orders:
    """Run all mutators on one event loop. No await between check and reservation."""

    def __init__(self, root: Path, modes: dict[str, Mode], lanes: dict[str, Lane],
                 *, limit=1, floor=100, reserve=2, cooldown=5, clock=time.time):
        if limit < 1 or reserve <= 0 or floor < 0 or cooldown < 0:
            raise ValueError("Invalid scheduling limits")
        self.limit, self.floor, self.reserve = limit, floor, reserve
        self.clock, self.cooldown = clock, cooldown
        self.modes, self.lanes = modes, lanes
        self.snapshots: dict[str, Snapshot] = {}
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise RuntimeError("Private state directory required")
        self.lock = (root / ".lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.db = sqlite3.connect(root / "orders.db")
        except BaseException:
            self.lock.close()
            raise
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA synchronous=FULL;
            PRAGMA secure_delete=ON;
            CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, owner TEXT, key TEXT, fingerprint TEXT, speed TEXT,
                prompt TEXT, aspect TEXT, created REAL, turn INTEGER DEFAULT 0,
                UNIQUE(owner,key));
            CREATE TABLE IF NOT EXISTS items(
                job TEXT, idx INTEGER, state TEXT DEFAULT 'queued', lane TEXT, pool TEXT,
                held INTEGER DEFAULT 0, started REAL, ended REAL, cache_id TEXT,
                size INTEGER, media TEXT, expires REAL, PRIMARY KEY(job,idx));
            CREATE INDEX IF NOT EXISTS states ON items(state);
        """)
        with self.db:
            # Crash after the durable claim may have happened on either side of POST.
            self.db.execute("UPDATE items SET state='unknown' WHERE state='running'")
            self.sweep()

    def close(self):
        self.db.close()
        self.lock.close()

    def sweep(self):
        now = self.clock()
        with self.db:
            self.db.execute("""UPDATE items SET state='not_submitted' WHERE state='queued'
                AND job IN (SELECT id FROM jobs WHERE created<=?)""", (now - 900,))
            self.db.execute("""UPDATE jobs SET prompt=NULL WHERE prompt IS NOT NULL AND
                NOT EXISTS (SELECT 1 FROM items WHERE job=jobs.id AND state='queued')""")

    def observe(self, pool: str, sample: Snapshot, *, settled=()):
        """Only a trusted reconciliation can attribute consumption to specific items."""
        if pool not in {lane.pool for lane in self.lanes.values()}:
            raise ValueError("Unregistered pool")
        old = self.snapshots.get(pool)
        if sample.observed > self.clock() or (old and sample.observed <= old.observed):
            raise ValueError("Out-of-order snapshot")
        with self.db:
            for job, index in settled:
                updated = self.db.execute("""UPDATE items SET held=0
                    WHERE job=? AND idx=? AND pool=? AND held>0 AND ended<?
                    AND state IN ('ready','failed')""", (job, index, pool, sample.observed))
                if not updated.rowcount:
                    raise ValueError("Unconfirmed charge")
        self.snapshots[pool] = sample

    def balances(self):
        now = self.clock()
        held = dict(self.db.execute("SELECT pool,sum(held) FROM items WHERE held>0 GROUP BY pool"))
        return {p: max(0, min(s.five_hour, s.weekly) - held.get(p, 0))
                for p, s in self.snapshots.items() if s.observed <= now < s.expires}

    def available(self, speed, *, dispatch=False):
        if not self.modes[speed].enabled:
            return [], "disabled"
        balances = self.balances()
        if not balances:
            return [], "quota_unavailable"
        if speed == "fast" and sum(balances.values()) - self.reserve < self.floor:
            return [], "reserve_protected"
        # Normal is only for a separately verified non-shared path.
        possible = [name for name, lane in self.lanes.items()
                    if speed in lane.speeds and lane.pool in balances
                    and self.snapshots[lane.pool].images_available is True
                    and (speed == "normal" or balances[lane.pool] >= self.reserve)]
        if not possible:
            return [], "no_resource"
        active = {r[0] for r in self.db.execute(
            "SELECT lane FROM items WHERE state IN ('running','unknown')")}
        if dispatch and len(active) >= self.limit:
            return [], "busy"
        if dispatch:
            active.update(r[0] for r in self.db.execute(
                "SELECT lane FROM items WHERE ended>?", (self.clock() - self.cooldown,)))
        else:
            active = {r[0] for r in self.db.execute("SELECT lane FROM items WHERE state='unknown'")}
            if len(active) >= self.limit:
                return [], "check_original"
        names = [name for name in possible if name not in active]
        return names, None if names else "busy"

    def capabilities(self):
        result = {}
        for speed, mode in self.modes.items():
            names, reason = self.available(speed)
            result[speed] = dict(available=bool(names), reason=reason, default_n=mode.default_n,
                                 quick_counts=list(mode.quick_counts), max_n=mode.max_n, custom=True)
        return dict(default_speed="normal", modes=result, aspect_ratios=["1:1", "3:2", "2:3"])

    def submit(self, owner: str, key: str, order: Order):
        fingerprint = hashlib.sha256(order.model_dump_json().encode()).hexdigest()
        with self.db:
            prior = self.db.execute("SELECT * FROM jobs WHERE owner=? AND key=?", (owner, key)).fetchone()
            if prior:
                if prior["fingerprint"] != fingerprint:
                    raise GatewayError(409, "key_conflict")
                return prior["id"]
            if order.n > self.modes[order.speed].max_n:
                raise GatewayError(422, "invalid_count")
            _, reason = self.available(order.speed)
            if reason:
                raise GatewayError(503, reason)
            if self.db.execute("SELECT count(*) FROM items WHERE state='queued'").fetchone()[0] + order.n > 128:
                raise GatewayError(429, "queue_full")
            job = uuid4().hex
            self.db.execute("""INSERT INTO jobs(id,owner,key,fingerprint,speed,prompt,aspect,created)
                VALUES(?,?,?,?,?,?,?,?)""", (job, owner, key, fingerprint, order.speed,
                                             order.prompt, order.aspect_ratio, self.clock()))
            self.db.executemany("INSERT INTO items(job,idx) VALUES(?,?)",
                                ((job, i + 1) for i in range(order.n)))
            return job

    def claim(self, authorized):
        """Round-robin among eligible orders, one independent upstream n=1 per call."""
        with self.db:
            candidates = self.db.execute("""SELECT jobs.*,min(idx) AS idx FROM jobs
                JOIN items ON jobs.id=items.job WHERE items.state='queued'
                AND NOT EXISTS (SELECT 1 FROM items u WHERE u.job=jobs.id AND u.state='unknown')
                GROUP BY jobs.id ORDER BY turn,created,jobs.rowid""").fetchall()
            for row in candidates:
                job, speed = row["id"], row["speed"]
                if self.clock() - row["created"] >= 900 or not authorized(row["owner"]):
                    self.db.execute("""UPDATE items SET state='not_submitted'
                        WHERE job=? AND state='queued'""", (job,))
                    continue
                names, _ = self.available(speed, dispatch=True)
                if not names:
                    continue
                lane = names[0]
                self.db.execute("""UPDATE items SET state='running',lane=?,pool=?,held=?,started=?
                    WHERE job=? AND idx=?""", (lane, self.lanes[lane].pool,
                    self.reserve if speed == "fast" else 0, self.clock(), job, row["idx"]))
                self.db.execute("UPDATE jobs SET turn=(SELECT max(turn)+1 FROM jobs) WHERE id=?", (job,))
                return Work(job, row["idx"], lane, speed, row["prompt"], row["aspect"])

    def finish(self, job, index, state, entry: CacheEntry | None = None, *, reconcile=False):
        if state not in ("ready", "failed", "unknown", "not_submitted") or (state == "ready") != bool(entry):
            raise ValueError("Invalid candidate outcome")
        with self.db:
            changed = self.db.execute("""UPDATE items SET state=?,ended=?,cache_id=?,size=?,media=?,
                expires=?,held=CASE WHEN ?='not_submitted' THEN 0 ELSE held END
                WHERE job=? AND idx=? AND state=?""", (
                state, self.clock(), entry and entry.cache_id, entry and entry.size,
                entry and entry.media_type, entry and entry.created_at + CACHE_TTL_SECONDS,
                state, job, index, "unknown" if reconcile else "running"))
            if not changed.rowcount:
                raise ValueError("Unexpected state change")

    def cancel(self, owner, job):
        self.owned(owner, job)
        with self.db:
            self.db.execute("UPDATE items SET state='cancelled' WHERE job=? AND state='queued'", (job,))

    def lookup(self, owner, key):
        row = self.db.execute("SELECT id FROM jobs WHERE owner=? AND key=?", (owner, key)).fetchone()
        if not row:
            raise GatewayError(404, "not_found")
        return self.status(owner, row["id"])

    def owned(self, owner, job):
        row = self.db.execute("SELECT * FROM jobs WHERE id=? AND owner=?", (job, owner)).fetchone()
        if not row:
            raise GatewayError(404, "not_found")
        return row

    def status(self, owner, job):
        speed = self.owned(owner, job)["speed"]
        items = []
        for row in self.db.execute("SELECT * FROM items WHERE job=? ORDER BY idx", (job,)):
            item = dict(index=row["idx"], state=row["state"])
            if row["state"] == "ready":
                if row["expires"] <= self.clock():
                    item["state"] = "expired"
                else:
                    item.update(size=row["size"], content_type=row["media"], expires_at=row["expires"],
                                download_url=f"/api/v2/codex/jobs/{job}/images/{row['idx']}")
            items.append(item)
        counts = {state: sum(i["state"] == state for i in items)
                  for state in ("queued", "running", "ready", "expired", "cancelled",
                                "unknown", "failed", "not_submitted")}
        reason = None
        if counts["queued"]:
            reason = "check_original" if counts["unknown"] else self.available(speed, dispatch=True)[1]
        return dict(job_id=job, speed=speed, n=len(items), counts=counts, wait_reason=reason, items=items)

    def image(self, owner, job, index):
        self.owned(owner, job)
        row = self.db.execute("SELECT * FROM items WHERE job=? AND idx=?", (job, index)).fetchone()
        if not row or row["state"] != "ready":
            raise GatewayError(404, "not_ready")
        if row["expires"] <= self.clock():
            raise GatewayError(410, "expired")
        return row["cache_id"]

    def stats(self, since, until):
        return [dict(row) for row in self.db.execute("""SELECT owner,speed,state,count(*) AS images,
            avg(ended-started) AS mean_seconds FROM items JOIN jobs ON id=job
            WHERE created>=? AND created<? GROUP BY owner,speed,state""", (since, until))]
