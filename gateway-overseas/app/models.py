from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

AspectRatio = Literal[
    "1:1", "1:4", "1:8", "2:3", "3:2", "3:4", "4:1", "4:3",
    "4:5", "5:4", "8:1", "9:16", "16:9", "21:9",
]
Resolution = Literal["1K", "2K", "4K", "8K"]


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    channel: Literal["codex", "nanobanana"]
    operation: Literal["generate", "decompose", "upscale"] = "generate"
    prompt: str = Field("", max_length=8000)
    source_cache_id: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    resolution: Resolution | None = None
    aspect_ratio: AspectRatio | None = None
    background: Literal["opaque", "transparent"] | None = None
    thinking_level: Literal["low", "high"] | None = None
    layer_count: int | None = Field(None, ge=3, le=6)
