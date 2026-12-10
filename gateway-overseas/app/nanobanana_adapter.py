"""Gemini and Vertex image generation with disk-backed reference images."""

import base64
import json
from collections.abc import AsyncIterator

import anyio
import httpx

from .config import Settings
from .errors import GatewayError
from .image_formats import source_short_edge
from .models import GenerateRequest, Resolution
from .stream_cache import CacheEntry, OpenImage, StreamCache
from .upstream_images import save_provider_response

EIGHT_K_TIMEOUT_SECONDS = 360
CAPABILITIES = {
    "operations": ["generate", "decompose", "upscale"],
    "supports_transparent_background": True,
    "decompose_max_resolution": "2K",
    "decompose_thinking_level": "high",
    "upscale_8k_timeout_seconds": EIGHT_K_TIMEOUT_SECONDS,
}
GEMINI_IMAGE_PATH = ("candidates", None, "content", "parts", None, "inlineData", "data")
MIN_DIRECT_8K_SHORT_EDGE = 2048


def _json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode()


class NanoBananaAdapter:
    def __init__(self, settings: Settings, client: httpx.AsyncClient, cache: StreamCache):
        self.settings = settings
        self.client = client
        self.cache = cache

    def _target(self) -> tuple[str, dict[str, str]]:
        model = self.settings.gemini_image_model
        if self.settings.gemini_mode == "api_key":
            key = self.settings.gemini_api_key
            if not key or not key.get_secret_value():
                raise GatewayError(503, "Gemini API credentials are unavailable")
            return (
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                {"x-goog-api-key": key.get_secret_value()},
            )
        token = self.settings.vertex_access_token
        project = self.settings.vertex_project
        if not project or not token or not token.get_secret_value():
            raise GatewayError(503, "Vertex AI credentials are unavailable")
        return (
            f"https://aiplatform.googleapis.com/v1beta1/projects/{project}"
            f"/locations/global/publishers/google/models/{model}:generateContent",
            {"Authorization": f"Bearer {token.get_secret_value()}"},
        )

    async def generate(self, request: GenerateRequest) -> list[CacheEntry]:
        resolution = request.resolution or {
            "generate": "1K", "decompose": "2K", "upscale": "4K",
        }[request.operation]
        if request.operation == "decompose":
            if resolution not in ("1K", "2K"):
                raise GatewayError(400, "Layer decomposition is limited to 2K")
            if request.thinking_level not in (None, "high"):
                raise GatewayError(400, "Layer decomposition requires thinking_level=high")
        elif request.layer_count is not None:
            raise GatewayError(400, "layer_count applies only to layer decomposition")
        if request.operation == "upscale" and resolution not in ("4K", "8K"):
            raise GatewayError(400, "Upscale resolution must be 4K or 8K")
        if request.operation != "generate" and request.source_cache_id is None:
            raise GatewayError(400, "Upload a source image and supply its source_cache_id")

        timeout = EIGHT_K_TIMEOUT_SECONDS if resolution == "8K" else self.settings.gemini_timeout_seconds
        try:
            with anyio.fail_after(timeout):
                if request.source_cache_id is None:
                    return [await self._render(request, resolution)]
                async with self.cache.open(request.source_cache_id) as source:
                    if request.operation == "decompose":
                        return await self._decompose(request, resolution, source)
                    if request.operation == "upscale":
                        return [await self._upscale(request, resolution, source)]
                    return [await self._render(request, resolution, source)]
        except (TimeoutError, httpx.TimeoutException):
            raise GatewayError(504, "Gemini image generation timed out") from None
        except httpx.HTTPError:
            raise GatewayError(502, "Gemini image provider is unavailable") from None

    async def _decompose(
        self, request: GenerateRequest, resolution: Resolution, source: OpenImage,
    ) -> list[CacheEntry]:
        layer_count = request.layer_count or 4
        entries = []
        try:
            # Request one image per layer so each result has a stable position in the stack.
            for index in range(layer_count):
                instructions = (
                    f"Decompose this poster into exactly {layer_count} raster layers. "
                    "Keep the original framing and coordinates, and omit lettering. "
                    "Layer 0 is a clean background. The remaining layers contain distinct "
                    "foreground objects, ordered back to front, on transparent canvases. "
                    f"Return only layer {index}."
                )
                layer_request = request.model_copy(update={
                    "prompt": f"{instructions}\n{request.prompt}",
                    "thinking_level": "high",
                    "background": "opaque" if index == 0 else "transparent",
                })
                entries.append(await self._render(layer_request, resolution, source))
            return entries
        except BaseException:
            with anyio.CancelScope(shield=True):
                for entry in entries:
                    await self.cache.discard(entry.cache_id)
            raise

    async def _upscale(
        self, request: GenerateRequest, resolution: Resolution, source: OpenImage,
    ) -> CacheEntry:
        target = request.model_copy(update={
            "prompt": f"Re-render in {resolution} for print. Preserve framing, layout, text, "
                      f"and proportions. Restore detail without adding objects.\n{request.prompt}",
        })
        if resolution != "8K" or await source_short_edge(source) >= MIN_DIRECT_8K_SHORT_EDGE:
            return await self._render(target, resolution, source)

        redraw = request.model_copy(update={
            "prompt": "Re-render as a 2K reference for upscaling. Preserve the source framing, "
                      f"layout, text, and proportions.\n{request.prompt}",
        })
        intermediate = await self._render(redraw, "2K", source)
        try:
            async with self.cache.open(intermediate.cache_id) as redrawn_source:
                return await self._render(target, "8K", redrawn_source)
        finally:
            with anyio.CancelScope(shield=True):
                await self.cache.discard(intermediate.cache_id)

    async def _render(
        self, request: GenerateRequest, resolution: Resolution, source: OpenImage | None = None,
    ) -> CacheEntry:
        url, headers = self._target()
        image_config = {"imageSize": resolution}
        if request.aspect_ratio:
            image_config["aspectRatio"] = request.aspect_ratio
        if request.background == "transparent":
            image_config["background"] = "transparent"
        config = {"responseModalities": ["IMAGE"], "imageConfig": image_config}
        if request.thinking_level:
            config["thinkingConfig"] = {"thinkingLevel": request.thinking_level.upper()}

        prefix = b'{"contents":[{"role":"user","parts":[' + _json({"text": request.prompt})
        suffix = b']}],"generationConfig":' + _json(config) + b"}"
        encoded_size = 0
        if source:
            prefix += b',{"inlineData":{"mimeType":' + _json(source.entry.media_type) + b',"data":"'
            suffix = b'"}}' + suffix
            encoded_size = ((source.entry.size + 2) // 3) * 4

        async def body() -> AsyncIterator[bytes]:
            yield prefix
            if source:
                pending = b""
                async for chunk in source.chunks():
                    data = pending + chunk
                    boundary = len(data) // 3 * 3
                    yield base64.b64encode(memoryview(data)[:boundary])
                    pending = data[boundary:]
                if pending:
                    yield base64.b64encode(pending)
            yield suffix

        headers["Content-Type"] = "application/json"
        headers["Content-Length"] = str(len(prefix) + encoded_size + len(suffix))
        async with self.client.stream("POST", url, headers=headers, content=body()) as response:
            entries = await save_provider_response(response, self.cache, GEMINI_IMAGE_PATH)
        return entries[0]
