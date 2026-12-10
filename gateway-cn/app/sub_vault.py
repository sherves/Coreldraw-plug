"""Extract the shop's VLESS + REALITY node and encrypt it for bootstrap."""
from __future__ import annotations

import base64
import binascii
import hashlib
import ipaddress
import json
import os
import re
import struct
from collections.abc import Mapping
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import UUID

import yaml
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAX_PAYLOAD_BYTES = 2_000
MAX_SOURCE_BYTES = 128 * 1024
MIN_ITERATIONS = 100_000
MAX_ITERATIONS = 2_000_000
DEFAULT_ITERATIONS = 600_000

# Version, PBKDF2 iteration count, salt, AES-GCM nonce.
_HEADER = struct.Struct(">BI16s12s")
_VERSION = 1
_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_BASE64URL = re.compile(r"[A-Za-z0-9_-]+")


class SubscriptionError(ValueError):
    pass


def valid_dns_name(value: str) -> bool:
    return len(value) <= 253 and all(_LABEL.fullmatch(part) for part in value.split("."))


def _valid_server(value: str) -> bool:
    if "%" in value:
        return False
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return valid_dns_name(value)
    return True


def _decode_base64(value: str) -> bytes:
    return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)


def _node(
    *,
    server: str,
    port: int | str,
    uuid: str,
    public_key: str,
    short_id: str,
    server_name: str,
    fingerprint: str,
    flow: str,
    spider_x: str = "",
) -> dict[str, str | int]:
    values = (server, uuid, public_key, short_id, server_name, fingerprint, flow, spider_x)
    if not all(isinstance(value, str) for value in values):
        raise SubscriptionError("invalid node field types")
    if not _valid_server(server) or not valid_dns_name(server_name):
        raise SubscriptionError("invalid server or SNI")
    if type(port) not in (int, str) or not str(port).isascii() or not str(port).isdigit():
        raise SubscriptionError("invalid port")
    port = int(port)
    if not 1 <= port <= 65535:
        raise SubscriptionError("invalid port")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", public_key) or len(_decode_base64(public_key)) != 32:
        raise SubscriptionError("invalid REALITY public key")
    if not re.fullmatch(r"(?:[0-9a-fA-F]{2}){0,8}", short_id):
        raise SubscriptionError("invalid REALITY short ID")
    if flow not in ("", "xtls-rprx-vision") or not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", fingerprint):
        raise SubscriptionError("invalid VLESS flow or TLS fingerprint")
    if spider_x and (not spider_x.startswith("/") or re.search(r"[\x00-\x20\x7f]", spider_x)):
        raise SubscriptionError("invalid REALITY spider path")
    node = {
        "server": server,
        "port": port,
        "uuid": str(UUID(uuid)),
        "publicKey": public_key,
        "shortId": short_id.lower(),
        "serverName": server_name,
        "fingerprint": fingerprint,
        "flow": flow,
    }
    if spider_x:
        node["spiderX"] = spider_x
    return node


def _uri_node(uri: str, shop_uuid: UUID) -> dict[str, str | int] | None:
    try:
        parsed = urlsplit(uri)
        username = unquote(parsed.username or "")
        if UUID(username) != shop_uuid:
            return None
    except ValueError:
        return None
    query = parse_qs(parsed.query, keep_blank_values=True)
    if any(len(values) != 1 for values in query.values()):
        raise SubscriptionError("ambiguous VLESS query parameter")
    params = {name: values[0] for name, values in query.items()}
    if (
        parsed.password is not None
        or parsed.path not in ("", "/")
        or params.get("security") != "reality"
        or params.get("type", "tcp") not in ("tcp", "raw")
        or params.get("encryption", "none") != "none"
        or params.get("headerType", "none") != "none"
    ):
        raise SubscriptionError("shop node must use VLESS + REALITY over TCP")
    return _node(
        server=parsed.hostname or "",
        port=parsed.port or 0,
        uuid=username,
        public_key=params.get("pbk", ""),
        short_id=params.get("sid", ""),
        server_name=params.get("sni", ""),
        fingerprint=params.get("fp", "chrome"),
        flow=params.get("flow", ""),
        spider_x=params.get("spx", ""),
    )


def _clash_node(proxy: object, shop_uuid: UUID) -> dict[str, str | int] | None:
    if not isinstance(proxy, Mapping) or proxy.get("type") != "vless":
        return None
    try:
        candidate_uuid = UUID(str(proxy.get("uuid", "")))
    except ValueError:
        return None
    if candidate_uuid != shop_uuid:
        return None
    reality = proxy.get("reality-opts")
    if (
        proxy.get("tls") is not True
        or proxy.get("network", "tcp") not in ("tcp", "raw")
        or proxy.get("encryption", "none") != "none"
        or not isinstance(reality, Mapping)
    ):
        raise SubscriptionError("shop node must use VLESS + REALITY over TCP")
    return _node(
        server=proxy.get("server", ""),
        port=proxy.get("port", 0),
        uuid=str(candidate_uuid),
        public_key=reality.get("public-key", ""),
        short_id=reality.get("short-id", ""),
        server_name=proxy.get("servername") or proxy.get("sni", ""),
        fingerprint=proxy.get("client-fingerprint") or "chrome",
        flow=proxy.get("flow", ""),
        spider_x=reality.get("spider-x", ""),
    )


def parse_subscription(text: str, shop_uuid: UUID) -> dict[str, str | int]:
    """Accept URI lists, base64 URI lists, or the Clash proxies collection."""
    if len(text.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise SubscriptionError("subscription source exceeds the size limit")
    text = text.lstrip("\ufeff").strip()
    links = [line.strip() for line in text.splitlines() if line.strip().startswith("vless://")]
    if not links:
        try:
            decoded = _decode_base64("".join(text.split())).decode("utf-8-sig")
        except (ValueError, binascii.Error):
            decoded = ""
        links = [line.strip() for line in decoded.splitlines() if line.strip().startswith("vless://")]
    try:
        if links:
            nodes = (_uri_node(link, shop_uuid) for link in links)
        else:
            document = yaml.safe_load(text)
            proxies = document.get("proxies") if isinstance(document, Mapping) else None
            if not isinstance(proxies, list):
                raise SubscriptionError("expected a VLESS URI list or a Clash proxy list")
            nodes = (_clash_node(proxy, shop_uuid) for proxy in proxies)
        selected = None
        for node in nodes:
            if node is not None:
                if selected is not None and selected != node:
                    raise SubscriptionError("conflicting entries for the shop UUID")
                selected = node
        if selected is None:
            raise SubscriptionError("shop UUID absent from the VLESS subscription")
        return selected
    except SubscriptionError:
        raise
    except (ValueError, yaml.YAMLError, RecursionError) as exc:
        raise SubscriptionError("invalid subscription") from exc


def _derive_key(master_key: bytes, salt: bytes, iterations: int) -> bytes:
    if len(master_key) < 32:
        raise SubscriptionError("master key must be at least 32 bytes")
    if not MIN_ITERATIONS <= iterations <= MAX_ITERATIONS:
        raise SubscriptionError("PBKDF2 iterations outside supported bounds")
    return hashlib.pbkdf2_hmac("sha256", master_key, salt, iterations, dklen=32)


def encrypt_subscription(
    node: Mapping[str, str | int], master_key: bytes, iterations: int = DEFAULT_ITERATIONS
) -> str:
    plaintext = json.dumps(dict(node), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    # Check the size before doing any key derivation.
    raw_size = _HEADER.size + len(plaintext) + 16
    if (raw_size * 4 + 2) // 3 >= MAX_PAYLOAD_BYTES:
        raise SubscriptionError("encoded subscription must be less than 2000 bytes")
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_key(master_key, salt, iterations)
    header = _HEADER.pack(_VERSION, iterations, salt, nonce)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, header)
    payload = base64.urlsafe_b64encode(header + ciphertext).rstrip(b"=")
    if len(payload) >= MAX_PAYLOAD_BYTES:
        raise SubscriptionError("encoded subscription must be less than 2000 bytes")
    return payload.decode("ascii")


def decrypt_subscription(payload: str, master_key: bytes) -> dict[str, str | int]:
    if len(payload) >= MAX_PAYLOAD_BYTES or not _BASE64URL.fullmatch(payload):
        raise SubscriptionError("invalid encoded subscription")
    try:
        raw = _decode_base64(payload)
        if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != payload:
            raise SubscriptionError("noncanonical encoded subscription")
        if len(raw) < _HEADER.size + 16:
            raise SubscriptionError("truncated subscription")
        version, iterations, salt, nonce = _HEADER.unpack_from(raw)
        if version != _VERSION:
            raise SubscriptionError("unsupported subscription version")
        key = _derive_key(master_key, salt, iterations)
        plaintext = AESGCM(key).decrypt(nonce, raw[_HEADER.size:], raw[:_HEADER.size])
        node = json.loads(plaintext)
        if not isinstance(node, dict):
            raise SubscriptionError("invalid subscription JSON")
        return node
    except (InvalidTag, binascii.Error, UnicodeError, json.JSONDecodeError) as exc:
        raise SubscriptionError("invalid or unauthenticated subscription") from exc
