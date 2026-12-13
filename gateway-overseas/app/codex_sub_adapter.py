"""Serialize generation requests to the local Codex subscription bridge."""

import asyncio

import anyio
import httpx

from .config import Settings
from .errors import GatewayError
from .models import GenerateRequest
from .stream_cache import CacheEntry, StreamCache
from .upstream_images import save_provider_response

CODEX_SIZES = {"1:1": "1024x1024", "3:2": "1536x1024", "2:3": "1024x1536"}
CODEX_BATCH_TIMEOUT_SECONDS = 180
CAPABILITIES = {
    "operations": ["generate"],
    "generation_counts": [1, 2, 4],
    "quality": "medium",
    "supports_transparent_background": False,
    "supports_image_edits": False,
    "aspect_ratios": list(CODEX_SIZES),
}


class CodexSubscriptionAdapter:
    def __init__(self, settings: Settings, client: httpx.AsyncClient, cache: StreamCache):
        self.settings = settings
        self.client = client
        self.cache = cache
        # The lifespan creates one adapter for the entire single-worker gateway.
        self._generation_slot = asyncio.Semaphore(1)
        self._next_call_at = 0.0

    @property
    def enabled(self) -> bool:
        token = self.settings.codex_proxy_bearer
        return bool(token and token.get_secret_value().strip())

    async def generate(self, request: GenerateRequest) -> list[CacheEntry]:
        if request.operation != "generate" or request.source_cache_id:
            raise GatewayError(400, "Codex only supports text-to-image generation")
        if request.background == "transparent":
            raise GatewayError(400, "Codex cannot generate a transparent background")
        if request.thinking_level is not None or request.layer_count is not None:
            raise GatewayError(400, "Codex does not support thinking or layer settings")
        if request.resolution not in (None, "1K"):
            raise GatewayError(400, "Codex does not support the requested resolution")
        size = CODEX_SIZES.get(request.aspect_ratio, "auto")
        if request.aspect_ratio and size == "auto":
            raise GatewayError(400, "Codex does not support the requested aspect ratio")
        if not self.enabled:
            raise GatewayError(503, "Codex bridge is disabled")

        try:
            async with self.cache.generation_batch() as entries:
                await self._generate_batch(request, size, entries)
                return entries
        except (TimeoutError, httpx.TimeoutException):
            raise GatewayError(504, "Codex generation timed out") from None
        except httpx.HTTPError:
            raise GatewayError(502, "Codex image bridge is unavailable") from None

    async def _generate_batch(
        self, request: GenerateRequest, size: str, entries: list[CacheEntry],
    ) -> None:
        loop = asyncio.get_running_loop()
        acquired = False
        try:
            try:
                with anyio.fail_after(self.settings.codex_queue_timeout_seconds):
                    await self._generation_slot.acquire()
                    acquired = True
                    await asyncio.sleep(max(0.0, self._next_call_at - loop.time()))
            except TimeoutError:
                raise GatewayError(429, "Codex generation queue is busy") from None

            with anyio.fail_after(CODEX_BATCH_TIMEOUT_SECONDS):
                for index in range(request.n):
                    if index:
                        await asyncio.sleep(max(0.0, self._next_call_at - loop.time()))
                    try:
                        with anyio.fail_after(self.settings.codex_timeout_seconds):
                            await self._generate(request.prompt, size, entries)
                            await anyio.lowlevel.checkpoint_if_cancelled()
                    finally:
                        self._next_call_at = loop.time() + self.settings.codex_min_interval_seconds
        finally:
            if acquired:
                self._generation_slot.release()

    async def _generate(self, prompt: str, size: str, entries: list[CacheEntry]) -> None:
        token = self.settings.codex_proxy_bearer
        if not token:
            raise GatewayError(503, "Codex bridge is disabled")
        headers = {"Authorization": f"Bearer {token.get_secret_value()}"}
        payload = {
            "model": self.settings.codex_image_model,
            "prompt": prompt,
            "size": size,
            "quality": "medium",
            "n": 1,
            "output_format": "png",
        }
        async with self.client.stream(
            "POST", f"{self.settings.codex_base_url}/v1/images/generations",
            headers=headers, json=payload,
        ) as response:
            entries.extend(await save_provider_response(
                response, self.cache, ("data", None, "b64_json"), allow_binary=True, max_images=1,
            ))
