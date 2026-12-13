"""Offline, accelerated order replay. No credentials, listeners or network I/O."""

import asyncio
import base64
import json
import resource
import struct
import sys
import tempfile
import time
import zlib
from pathlib import Path

import httpx

from app.stream_cache import StreamCache
from .orders import Lane, Mode, Order, Orders, Snapshot
from .worker import Worker, images_request


class Fixture(httpx.AsyncByteStream):
    """Stream a valid encoded monochrome PNG, padded to ~1.5 MiB without decoding."""

    async def __aiter__(self):
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

        header = struct.pack(">IIBBBBB", 1024, 1024, 1, 0, 0, 0, 0)
        prefix = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
        data = zlib.compress(bytes(129 * 1024), 9)
        # Each non-final input fragment has a byte count divisible by three.
        pad = chunk(b"tEXt", b"Comment\0 " + b" " * (96 * 1024))
        yield b'{"data":[{"b64_json":"' + base64.b64encode(prefix)
        for _ in range(16):
            yield base64.b64encode(pad)
            await asyncio.sleep(0)
        yield base64.b64encode(chunk(b"IDAT", data) + chunk(b"IEND", b"")) + b'"}]}'


async def bench(root, speed, n, limit):
    modes = {s: Mode(max_n=10, enabled=True) for s in ("normal", "fast")}
    lanes = {p: Lane(p, tuple(modes)) for p in "ABC"}
    cache = StreamCache(root / "cache", 64 * 1024**2)
    await cache.start()
    orders = Orders(root / "state", modes, lanes, limit=limit, cooldown=0.05)
    now = time.time()
    for pool in lanes:
        orders.observe(pool, Snapshot(now, now + 120, 100, 100, True, "fixture"))
    active = peak = calls = 0
    ready = []
    spans = []
    # Deliberately heterogeneous fake latencies to exercise backfill, not a forecast.
    delays = (0.48, 0.15, 0.32, 0.15, 0.22, 0.29, 0.19, 0.23, 0.18, 0.28)

    async def upstream(request):
        nonlocal active, peak, calls
        assert json.loads(request.content)["n"] == 1
        index = int(request.headers["x-client-request-id"].split("-")[-1])
        calls += 1
        active += 1
        peak = max(peak, active)
        started = time.monotonic() - start
        await asyncio.sleep(delays[index - 1])
        active -= 1
        spans.append((index, round(started, 3), round(time.monotonic() - start, 3)))
        return httpx.Response(200, headers={"Content-Type": "application/json"}, stream=Fixture())

    async def run(work):
        model = "gpt-image-2.6-" + ("flare" if work.speed == "fast" else "sunburst")
        result = await images_request(work, cache, model=model, bearer="offline",
                                      transport=httpx.MockTransport(upstream))
        ready.append((work.index, time.monotonic() - start, result.size))
        return result

    try:
        worker = Worker(orders, lambda owner: owner == "test", run)
        stop = asyncio.Event()
        start, cpu = time.monotonic(), time.process_time()
        job = orders.submit("test", "one", Order(speed=speed, n=n, prompt="synthetic"))
        async with asyncio.TaskGroup() as group:
            group.create_task(worker.run(stop))
            async with asyncio.timeout(20):
                while True:
                    counts = orders.status("test", job)["counts"]
                    if counts["unknown"] or counts["failed"]:
                        raise AssertionError(counts)
                    if counts["ready"] == n:
                        break
                    await asyncio.sleep(0.02)
            stop.set()
        assert peak == min(limit, n) and calls == len(ready) == n
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return dict(speed=speed, n=n, peak=peak, calls=calls, first=round(ready[0][1], 3),
                    last=round(ready[-1][1], 3), cpu_s=round(time.process_time() - cpu, 3),
                    peak_rss_mib=round(rss / (1024**2 if sys.platform == "darwin" else 1024), 1),
                    bytes=sum(i[2] for i in ready), spans=sorted(spans))
    finally:
        orders.close()
        await cache.close()


async def main():
    for speed in ("normal", "fast"):
        for n, limit in ((1, 1), (3, 1), (3, 2), (3, 3), (8, 3)):
            with tempfile.TemporaryDirectory() as path:
                print(json.dumps(await bench(Path(path), speed, n, limit)), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
