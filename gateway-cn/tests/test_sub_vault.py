import base64
import json
from pathlib import Path
from uuid import UUID

import pytest

from app.sub_vault import (
    MAX_PAYLOAD_BYTES,
    MIN_ITERATIONS,
    SubscriptionError,
    decrypt_subscription,
    encrypt_subscription,
    parse_subscription,
)

EXAMPLE = json.loads((Path(__file__).resolve().parents[1] / "config.example.json").read_text())
UUID_SHOP = UUID(EXAMPLE["shop_uuid"])
URI = EXAMPLE["subscription_source"]["inline"]
KEY = b"test master key with thirty-two bytes or more"
NODE = {
    "server": "tunnel.example.invalid",
    "port": 10443,
    "uuid": str(UUID_SHOP),
    "publicKey": "A" * 43,
    "shortId": "1234ab",
    "serverName": "cover.example.invalid",
    "fingerprint": "chrome",
    "flow": "xtls-rprx-vision",
}


def test_uri_and_base64_subscription_choose_shop_only():
    personal = URI.replace(str(UUID_SHOP), "00000000-0000-4000-8000-000000000002")
    source = personal + "\n" + URI
    encoded = base64.urlsafe_b64encode(source.encode()).decode().rstrip("=")
    assert parse_subscription(source, UUID_SHOP) == NODE
    assert parse_subscription(encoded, UUID_SHOP) == NODE
    with pytest.raises(SubscriptionError, match="UUID absent"):
        parse_subscription(personal, UUID_SHOP)
    with pytest.raises(SubscriptionError, match="conflicting"):
        parse_subscription(URI + "\n" + URI.replace(":10443", ":11344"), UUID_SHOP)


def test_clash_subscription_minimizes_fields():
    source = f"""
proxies:
  - type: vless
    name: private node
    uuid: 00000000-0000-4000-8000-000000000002
  - name: opaque shop label
    type: vless
    server: tunnel.example.invalid
    port: 10443
    uuid: {UUID_SHOP}
    tls: true
    network: tcp
    client-fingerprint: chrome
    servername: cover.example.invalid
    flow: xtls-rprx-vision
    reality-opts:
      public-key: {'A' * 43}
      short-id: 1234ab
proxy-providers:
  other:
    url: https://subscriptions.example.invalid/secret
"""
    assert parse_subscription(source, UUID_SHOP) == NODE


@pytest.mark.parametrize("change", [
    ("security=reality", "security=tls"),
    ("type=tcp", "type=ws"),
    ("sid=1234ab", "sid=zz"),
    ("fp=chrome", "fp=chrome&fp=firefox"),
])
def test_invalid_node_is_rejected(change):
    with pytest.raises(SubscriptionError):
        parse_subscription(URI.replace(*change), UUID_SHOP)


def test_aes256_gcm_round_trip_and_encoded_size():
    payload = encrypt_subscription(NODE, KEY, MIN_ITERATIONS)
    assert len(payload.encode("ascii")) < 2_000
    assert len(payload) < MAX_PAYLOAD_BYTES
    assert decrypt_subscription(payload, KEY) == NODE
    assert encrypt_subscription(NODE, KEY, MIN_ITERATIONS) != payload


def test_encrypted_size_boundary():
    # A one-key JSON object adds eight bytes of syntax. The binary framing adds 49.
    assert len(encrypt_subscription({"x": "A" * 1442}, KEY, MIN_ITERATIONS)) == 1999
    with pytest.raises(SubscriptionError, match="less than 2000"):
        encrypt_subscription({"x": "A" * 1443}, KEY, MIN_ITERATIONS)


def test_wrong_key_tampered_ciphertext_and_tampered_header_rejected():
    payload = encrypt_subscription(NODE, KEY, MIN_ITERATIONS)
    with pytest.raises(SubscriptionError, match="unauthenticated"):
        decrypt_subscription(payload, b"x" * 32)
    for index in (5, -1):
        altered = bytearray(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        altered[index] ^= 1
        tampered = base64.urlsafe_b64encode(altered).decode().rstrip("=")
        with pytest.raises(SubscriptionError, match="unauthenticated"):
            decrypt_subscription(tampered, KEY)
