"""Isolated ASGI contract. Never imported by app.main; no network listener."""

import asyncio
import hashlib
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from app.errors import GatewayError
from app.stream_cache import StreamCache, range_response
from .orders import Order
from .worker import Worker

PREFIX = "/api/v2/codex"


def create_lab(worker: Worker, cache: StreamCache):
    orders = worker.orders

    @asynccontextmanager
    async def lifespan(_):
        stop = asyncio.Event()
        async with asyncio.TaskGroup() as group:
            group.create_task(worker.run(stop))
            cleanup = group.create_task(cache.cleanup_loop())
            try:
                yield
            finally:
                stop.set()
                cleanup.cancel()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def reply(data, status=200):
        return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store"})

    @app.exception_handler(GatewayError)
    async def failed(_request, exc):
        response = reply({"code": exc.detail}, exc.status)
        if _request.method == "POST" and _request.url.path == PREFIX + "/jobs" and exc.status in (
            401, 413, 422, 429, 503,
        ):
            response.headers["X-CDR-Submission"] = "not-submitted"
        return response

    async def auth(request: Request):
        values = request.headers.getlist("authorization")
        if len(values) == 1 and values[0].startswith("Bearer ") and values[0][7:]:
            owner = hashlib.sha256(values[0][7:].encode()).hexdigest()
            if worker.authorized(owner):
                return owner
        raise GatewayError(401, "unauthorized")

    @app.get(PREFIX + "/capabilities")
    async def capabilities(owner=Depends(auth)):
        return reply(orders.capabilities())

    def submission_key(request):
        keys = request.headers.getlist("idempotency-key")
        try:
            if len(keys) == 1:
                key = UUID(keys[0])
                if str(key) == keys[0] and key.version == 4:
                    return keys[0]
        except ValueError:
            pass
        raise GatewayError(422, "invalid_key")

    @app.get(PREFIX + "/lookup")
    async def lookup(request: Request, owner=Depends(auth)):
        return reply(orders.lookup(owner, submission_key(request)))

    @app.post(PREFIX + "/jobs")
    async def submit(request: Request, owner=Depends(auth)):
        key = submission_key(request)
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 64 * 1024:
                raise GatewayError(413, "too_large")
            body.extend(chunk)
        try:
            order = Order.model_validate_json(body)
        except ValueError:
            raise GatewayError(422, "invalid_order") from None
        if not worker.authorized(owner):
            raise GatewayError(401, "unauthorized")
        job = orders.submit(owner, key, order)
        return reply(orders.status(owner, job), 202)

    @app.get(PREFIX + "/jobs/{job}")
    async def status(job: str, owner=Depends(auth)):
        return reply(orders.status(owner, job))

    @app.post(PREFIX + "/jobs/{job}/cancel")
    async def cancel(job: str, owner=Depends(auth)):
        orders.cancel(owner, job)
        return reply(orders.status(owner, job))

    async def image(job: str, index: int, owner=Depends(auth)):
        cache_id = orders.image(owner, job, index)
        try:
            async with cache.open(cache_id) as opened:
                yield opened
        except (GatewayError, FileNotFoundError):
            raise GatewayError(410, "expired") from None

    @app.get(PREFIX + "/jobs/{job}/images/{index}")
    async def download(request: Request, opened=Depends(image)):
        ranges = request.headers.getlist("Range")
        return range_response(opened, ",".join(ranges) if ranges else None)

    return app
