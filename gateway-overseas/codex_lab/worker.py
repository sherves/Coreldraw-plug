"""No live provider by default. The scheduler, not an HTTP client, owns each task."""

import asyncio
from collections.abc import Awaitable, Callable

import anyio
import httpx

from app.codex_sub_adapter import CODEX_SIZES
from app.errors import UpstreamProtocolError
from app.stream_cache import CacheEntry, StreamCache
from app.upstream_images import save_provider_response
from .orders import Orders, Work


class ConfirmedFailure(Exception):
    """Only use after explicit upstream confirmation of a terminal failure."""


class Worker:
    def __init__(self, orders: Orders, authorized: Callable[[str], bool],
                 generate: Callable[[Work], Awaitable[CacheEntry]]):
        self.orders = orders
        self.authorized = authorized
        self.generate = generate

    async def run_one(self, work):
        state, entry = "unknown", None
        try:
            with anyio.fail_after(self.orders.modes[work.speed].timeout):
                result = await self.generate(work)
            if isinstance(result, CacheEntry):
                state, entry = "ready", result
        except ConfirmedFailure:
            state = "failed"
        except Exception:
            # A timeout, bad 200, transport or cache failure is not proof of non-submission.
            # Provider exception text may contain the prompt or credentials.
            pass
        finally:
            self.orders.finish(work.job_id, work.index, state, entry)

    async def run(self, stop: asyncio.Event):
        async with asyncio.TaskGroup() as tasks:
            while not stop.is_set():
                while not stop.is_set() and (work := self.orders.claim(self.authorized)):
                    tasks.create_task(self.run_one(work))
                self.orders.sweep()
                try:
                    await asyncio.wait_for(stop.wait(), 0.1)
                except TimeoutError:
                    pass


async def images_request(work: Work, cache: StreamCache, *, model: str,
                         bearer: str, transport: httpx.AsyncBaseTransport):
    """One Images API request; explicit transport and model, no retry or fallback."""
    if model not in ("gpt-image-2.6-sunburst", "gpt-image-2.6-flare") or not bearer.strip():
        raise ValueError("Missing image model or service credential")
    size = CODEX_SIZES[work.aspect_ratio]
    payload = dict(model=model, n=1, prompt=work.prompt, size=size, quality="medium", output_format="png")
    headers = {"Authorization": f"Bearer {bearer}", "Accept-Encoding": "identity",
               "X-Client-Request-Id": work.reference}

    def verify(width, height):
        if f"{width}x{height}" != size:
            raise UpstreamProtocolError()

    async with httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False,
                                 timeout=httpx.Timeout(240, connect=10)) as client:
        async with client.stream("POST", "https://api.openai.com/v1/images/generations",
                                 json=payload, headers=headers) as response:
            if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
                raise UpstreamProtocolError()
            entries = await save_provider_response(response, cache, ("data", None, "b64_json"),
                                                   check_dimensions=verify, max_images=1)
            if entries[0].media_type != "image/png":
                await cache.discard(entries[0].cache_id)
                raise UpstreamProtocolError()
            return entries[0]
