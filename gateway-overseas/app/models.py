from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

AspectRatio = Literal[
    "1:1", "1:4", "1:8", "2:3", "3:2", "3:4", "4:1", "4:3",
    "4:5", "5:4", "8:1", "9:16", "16:9", "21:9",
]
Resolution = Literal["1K", "2K", "4K", "8K"]


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    channel: Literal["codex", "nanobanana"]
    operation: Literal["generate", "decompose", "upscale", "vector_cleanup"] = "generate"
    n: int = Field(1, strict=True)
    prompt: str = Field("", max_length=8000)
    source_cache_id: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    resolution: Resolution | None = None
    aspect_ratio: AspectRatio | None = None
    background: Literal["opaque", "transparent"] | None = None
    thinking_level: Literal["low", "high"] | None = None
    layer_count: int | None = Field(None, ge=3, le=6)
    vector_style: Literal["monochrome", "flat_color"] | None = None
    upscale_style: Literal["preserve", "redraw"] | None = None

    @field_validator("n")
    @classmethod
    def validate_count(cls, value: int) -> int:
        if value not in (1, 2, 4):
            raise ValueError("n must be 1, 2 or 4")
        return value

    @model_validator(mode="after")
    def validate_operation_options(self) -> "GenerateRequest":
        if self.n != 1 and self.operation != "generate":
            raise ValueError("Only ordinary generation supports multiple candidates")
        if (self.vector_style is not None) != (self.operation == "vector_cleanup"):
            raise ValueError("vector_style is required for vector_cleanup only")
        if self.upscale_style is not None and self.operation != "upscale":
            raise ValueError("upscale_style applies only to upscaling")
        return self
