"""The supported 2K text-to-image subset of the China CLI catalog."""

import hashlib
import secrets
import time

DEFAULT_MODEL = "high_aes_general_v50_flash"
NAMES = {
    DEFAULT_MODEL: "Seedream 5.0 Flash",
    "seedream_5.5": "Seedream 5.5",
    "seedream_5.0_pro": "Seedream 5.0 Pro",
    "seedream_5.0_lite": "Seedream 5.0 Lite",
    "seedream_4.7": "Seedream 4.7",
    "seedream_4.5": "Seedream 4.5",
    "jimeng_smart_image_v1": "即梦 ImageMax 1.0",
    "jm_image_model_anycook": "Anycook 1.0",
    "jm_image_model_gg_bp": "图片模型 N-Pro",
    "jm_image_model_gg_bp_21": "图片模型 N-2.1",
    "jm_image_model_gg_bp_3": "图片模型 N-3.0",
    "jm_image_model_lib_26_f": "图片模型 2.6 Flash",
    "jm_image_model_lib_26_s": "图片模型 2.6 Pro",
    "jm_image_model_lib_f": "图片模型 2.5 Flash",
    "jm_image_model_lib_s": "图片模型 2.5 Pro",
    "jm_image_model_oa_it": "图片模型 2",
    "jm_image_model_yc_mj82": "图片美学模型 V8.2",
}
SINGLE = {"jm_image_model_lib_f", "jm_image_model_lib_s", "jm_image_model_oa_it"}
FOUR = "jm_image_model_yc_mj82"
MODELS = {
    key: {
        "id": key, "name": name,
        "generation_counts": [1] if key in SINGLE else [4] if key == FOUR else [1, 2, 4],
        "max_prompt_length": 1024 if key == FOUR else 2000,
    }
    for key, name in NAMES.items()
}
TTL = 300


class Quotes:
    """Single gateway worker: issue and redeem atomically without retaining staff secrets or prompts."""

    def __init__(self):
        self.pending = {}

    def issue(self, token: str, job: bytes, cost: int) -> dict:
        now = time.monotonic()
        self.pending = {k: v for k, v in self.pending.items() if v[0] > now}
        if len(self.pending) >= 512:
            del self.pending[next(iter(self.pending))]
        key = secrets.token_hex(24)
        self.pending[key] = (now + TTL, hashlib.sha256(token.encode() + job).digest(), cost)
        return {"quote_id": key, "max_credits": cost, "expires_in": TTL}

    def redeem(self, key: str, token: str, job: bytes, cost: int) -> bool:
        entry = self.pending.get(key)
        if (not entry or entry[0] <= time.monotonic()
                or entry[1:] != (hashlib.sha256(token.encode() + job).digest(), cost)):
            return False
        del self.pending[key]
        return True
