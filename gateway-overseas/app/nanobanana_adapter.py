"""Gemini and Vertex image generation with disk-backed reference images."""

import asyncio
import base64
import json
from collections.abc import AsyncIterator
from functools import partial

import anyio
import httpx

from .config import Settings
from .errors import GatewayError
from .image_formats import Dimensions, source_dimensions
from .models import GenerateRequest, Resolution
from .stream_cache import CacheEntry, OpenImage, StreamCache
from .upstream_images import save_provider_response

EIGHT_K_TIMEOUT_SECONDS = 360
CAPABILITIES = {
    "operations": ["generate", "decompose", "upscale", "vector_cleanup"],
    "generation_counts": [1, 2, 4],
    "supports_transparent_background": True,
    "decompose_max_resolution": "2K",
    "decompose_thinking_level": "high",
    "upscale_8k_timeout_seconds": EIGHT_K_TIMEOUT_SECONDS,
    "upscale_styles": ["preserve", "redraw"],
    "vector_cleanup_resolution": "2K",
    "vector_styles": ["monochrome", "flat_color"],
}
GEMINI_IMAGE_PATH = ("candidates", None, "content", "parts", None, "inlineData", "data")
MIN_DIRECT_8K_SHORT_EDGE = 2048
# Include UHD sizes and retain the provider's wider canvases within each tier.
UPSCALE_MIN_LONG_EDGE = {"2K": 2048, "4K": 3840, "8K": 7680}
UPSCALE_NEXT_TIER = {"2K": "4K", "4K": "8K"}
VECTOR_PROMPTS = {
    "monochrome": (
        "Reconstruct this artwork for laser cutting and vector tracing. Use only pure black "
        "and pure white at maximum contrast with solid fills and sharp closed edges. "
        "No gray, gradients, shadows, halftones, or textures."
    ),
    "flat_color": (
        "Reconstruct this logo as flat vector-ready artwork. Use distinct high-contrast solid "
        "color shapes, sharp closed edges, and a clean white or transparent background. "
        "No gradients, shadows, textures, or color transitions within a shape."
    ),
}
UPSCALE_PROMPTS = {
    "preserve": "Preserve framing, layout, text, and proportions. Restore detail without adding objects.",
    "redraw": "Preserve framing and layout. Redraw blurred materials with crisp high-resolution textures.",
}


def _json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode()


def _reaches_upscale_tier(width: int, height: int, resolution: Resolution) -> bool:
    minimum = UPSCALE_MIN_LONG_EDGE[resolution]
    # A long but very thin result may still belong to the preceding tier.
    return max(width, height) >= minimum and 2 * width * height >= minimum**2


def _check_upscale_dimensions(
    width: int, height: int, *, resolution: Resolution, aspect: Dimensions,
) -> None:
    next_tier = UPSCALE_NEXT_TIER.get(resolution)
    if not _reaches_upscale_tier(width, height, resolution) or (
        next_tier and _reaches_upscale_tier(width, height, next_tier)
    ):
        raise ValueError("Image dimensions do not match the upscale tier")
    # Allow up to 2% deviation for the provider's dimension rounding.
    aspect_width, aspect_height = aspect
    scaled_width, expected_width = width * aspect_height, height * aspect_width
    if 100 * abs(scaled_width - expected_width) > 2 * expected_width:
        raise ValueError("Image dimensions do not match the upscale aspect ratio")


class NanoBananaAdapter:
    def __init__(self, settings: Settings, client: httpx.AsyncClient, cache: StreamCache):
        self.settings = settings
        self.client = client
        self.cache = cache
        self._generation_slot = asyncio.Semaphore(settings.gemini_max_concurrent)

    @property
    def enabled(self) -> bool:
        try:
            self._target()
        except GatewayError:
            return False
        return True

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
            "generate": "1K", "decompose": "2K", "upscale": "4K", "vector_cleanup": "2K",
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
        if request.operation == "vector_cleanup" and resolution != "2K":
            raise GatewayError(400, "Vector cleanup uses a fixed 2K resolution")
        if request.operation != "generate" and request.source_cache_id is None:
            raise GatewayError(400, "Upload a source image and supply its source_cache_id")

        timeout = EIGHT_K_TIMEOUT_SECONDS if resolution == "8K" else self.settings.gemini_timeout_seconds
        try:
            async with self.cache.generation_batch() as entries:
                with anyio.fail_after(timeout):
                    async with self._generation_slot:
                        await self._generate(request, resolution, entries)
                    await anyio.lowlevel.checkpoint_if_cancelled()
                return entries
        except (TimeoutError, httpx.TimeoutException):
            raise GatewayError(504, "Gemini image generation timed out") from None
        except httpx.HTTPError:
            raise GatewayError(502, "Gemini image provider is unavailable") from None

    async def _generate(
        self, request: GenerateRequest, resolution: Resolution, entries: list[CacheEntry],
    ) -> None:
        if request.source_cache_id is None:
            for _ in range(request.n):
                await self._render(request, resolution, entries)
            return
        async with self.cache.open(request.source_cache_id) as source:
            if request.operation == "decompose":
                await self._decompose(request, resolution, source, entries)
            elif request.operation == "upscale":
                await self._upscale(request, resolution, source, entries)
            elif request.operation == "vector_cleanup":
                assert request.vector_style is not None  # Validated by GenerateRequest.
                instructions = VECTOR_PROMPTS[request.vector_style]
                cleanup = request.model_copy(update={"prompt": f"{instructions}\n{request.prompt}"})
                await self._render(cleanup, resolution, entries, source)
            else:
                for _ in range(request.n):
                    await self._render(request, resolution, entries, source)

    async def _decompose(
        self, request: GenerateRequest, resolution: Resolution, source: OpenImage,
        entries: list[CacheEntry],
    ) -> None:
        layer_count = request.layer_count or 4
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
            await self._render(layer_request, resolution, entries, source)

    async def _upscale(
        self, request: GenerateRequest, resolution: Resolution, source: OpenImage,
        entries: list[CacheEntry],
    ) -> None:
        instructions = UPSCALE_PROMPTS[request.upscale_style or "preserve"]
        dimensions = await source_dimensions(source)
        aspect = dimensions
        if request.aspect_ratio:
            width, height = request.aspect_ratio.split(":")
            aspect = int(width), int(height)
        target = request.model_copy(update={
            "prompt": f"Re-render in {resolution} for print. {instructions}\n{request.prompt}",
        })
        if resolution != "8K" or min(dimensions) >= MIN_DIRECT_8K_SHORT_EDGE:
            await self._render(target, resolution, entries, source, expected_aspect=aspect)
            return

        reference = request.model_copy(update={
            "prompt": f"Re-render as a 2K reference for upscaling. {instructions}\n{request.prompt}",
        })
        intermediate: list[CacheEntry] = []
        try:
            await self._render(reference, "2K", intermediate, source, expected_aspect=aspect)
            async with self.cache.open(intermediate[0].cache_id) as redrawn_source:
                await self._render(target, "8K", entries, redrawn_source, expected_aspect=aspect)
        finally:
            with anyio.CancelScope(shield=True):
                for entry in intermediate:
                    await self.cache.discard(entry.cache_id)

    async def _render(
        self, request: GenerateRequest, resolution: Resolution, entries: list[CacheEntry],
        source: OpenImage | None = None, *, expected_aspect: Dimensions | None = None,
    ) -> None:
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
        check_dimensions = None if expected_aspect is None else partial(
            _check_upscale_dimensions, resolution=resolution, aspect=expected_aspect,
        )
        async with self.client.stream("POST", url, headers=headers, content=body()) as response:
            entries.extend(await save_provider_response(
                response, self.cache, GEMINI_IMAGE_PATH, max_images=1,
                require_alpha=request.background == "transparent", check_dimensions=check_dimensions,
            ))
