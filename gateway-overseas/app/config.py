from ipaddress import ip_address
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Read the process environment. Loading a dotenv file is the deployer's choice.
    model_config = SettingsConfigDict(hide_input_in_errors=True)

    gateway_port: int = Field(8000, ge=1, le=65535)
    shop_tokens: list[SecretStr] = Field(default_factory=list)
    shop_revoked_token_hashes_file: Path | None = None

    cache_dir: Path = Path("/tmp/cdr_cache")
    cache_max_bytes: int = Field(1024**3, gt=0)
    source_max_bytes: int = Field(12 * 1024**2, gt=0)

    codex_base_url: str = "http://127.0.0.1:8787"
    codex_proxy_bearer: SecretStr | None = None
    codex_image_model: str = Field("gpt-image-2", min_length=1)
    codex_min_interval_seconds: float = Field(5, ge=1, allow_inf_nan=False)
    codex_timeout_seconds: float = Field(40, ge=15, le=40)
    codex_queue_timeout_seconds: float = Field(90, ge=1, allow_inf_nan=False)

    codex_v2_enabled: bool = False
    codex_v2_bridge_bearer: SecretStr | None = None
    codex_v2_state_dir: Path = Path("/var/lib/gateway-overseas/codex_v2")
    codex_v2_model: str = Field("gpt-image-2", min_length=1)
    codex_v2_max_concurrent: int = Field(3, ge=1, le=3)
    codex_v2_max_n_normal: int = Field(8, ge=1, le=12)
    codex_v2_max_n_fast: int = Field(3, ge=1, le=8)
    codex_v2_fast_enabled: bool = False
    codex_v2_item_timeout_seconds: float = Field(180, ge=15, le=360, allow_inf_nan=False)
    codex_v2_lane_cooldown_seconds: float = Field(3, ge=0, le=60, allow_inf_nan=False)
    codex_v2_unknown_quarantine_seconds: float = Field(60, ge=5, le=600, allow_inf_nan=False)

    gemini_mode: Literal["api_key", "vertex"] = "api_key"
    gemini_api_key: SecretStr | None = None
    gemini_image_model: str = Field(
        "gemini-nano-banana-3", pattern=r"^[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*$"
    )
    vertex_project: str | None = Field(None, pattern=r"^[a-zA-Z0-9_-]+$")
    vertex_access_token: SecretStr | None = None
    gemini_timeout_seconds: float = Field(240, ge=1, allow_inf_nan=False)
    gemini_max_concurrent: int = Field(1, ge=1, le=2)

    @field_validator("shop_tokens")
    @classmethod
    def validate_shop_tokens(cls, tokens: list[SecretStr]) -> list[SecretStr]:
        if any(
            not token.get_secret_value()
            or any(not 33 <= ord(char) <= 126 for char in token.get_secret_value())
            for token in tokens
        ):
            raise ValueError("Shop tokens must be nonempty, visible ASCII strings")
        return tokens

    @field_validator("codex_base_url")
    @classmethod
    def validate_codex_url(cls, value: str) -> str:
        try:
            url = urlsplit(value)
            if url.scheme in ("http", "https") and url.hostname:
                if (
                    ip_address(url.hostname).is_loopback
                    and url.username is None
                    and url.password is None
                    and not url.query
                    and not url.fragment
                    and (url.port is None or url.port > 0)
                ):
                    return value.rstrip("/")
        except ValueError:
            pass
        raise ValueError("Codex base URL must use a numeric loopback address")
