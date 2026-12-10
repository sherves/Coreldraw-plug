#!/usr/bin/env python3
"""Render or validate the standalone shop Xray configuration."""

import argparse
import json
import os
from pathlib import Path
import re
import tempfile


TEMPLATE = Path(__file__).resolve().parent.parent / "proxy-routing-templates" / "xray-shop.json"
PLACEHOLDERS = (
    "CDR_SHOP_UUID",
    "CDR_REALITY_TARGET",
    "CDR_REALITY_SERVER_NAME",
    "CDR_REALITY_PRIVATE_KEY",
    "CDR_REALITY_SHORT_ID",
)
PLACEHOLDER = re.compile(r"\$\{([A-Z_][A-Z_0-9]*)\}")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def load_object(path):
    with path.open(encoding="utf-8") as source:
        data = json.load(source, object_pairs_hook=unique_object)
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


def render(template, values):
    for name in PLACEHOLDERS:
        value = values.get(name)
        if not isinstance(value, str) or not value.strip() or PLACEHOLDER.search(value):
            raise ValueError(f"missing or invalid value for {name}")

    found = set()

    def substitute(match):
        name = match[1]
        if name not in PLACEHOLDERS:
            raise ValueError(f"unexpected placeholder {name}")
        found.add(name)
        return values[name]

    def replace(node):
        if isinstance(node, str):
            return PLACEHOLDER.sub(substitute, node)
        if isinstance(node, list):
            return [replace(item) for item in node]
        if isinstance(node, dict):
            return {key: replace(value) for key, value in node.items()}
        return node

    rendered = replace(template)
    missing = set(PLACEHOLDERS) - found
    if missing:
        raise ValueError(f"template is missing: {', '.join(sorted(missing))}")
    return rendered


def check_shop_config(path):
    """Accept the checked-in policy with values substituted in its five slots."""
    data = load_object(path)
    try:
        inbound = data["inbounds"][0]
        reality = inbound["streamSettings"]["realitySettings"]
        values = {
            "CDR_SHOP_UUID": inbound["settings"]["clients"][0]["id"],
            "CDR_REALITY_TARGET": reality["target"],
            "CDR_REALITY_SERVER_NAME": reality["serverNames"][0],
            "CDR_REALITY_PRIVATE_KEY": reality["privateKey"],
            "CDR_REALITY_SHORT_ID": reality["shortIds"][0],
        }
    except (IndexError, KeyError, TypeError) as exc:
        raise ValueError("invalid shop inbound structure") from exc
    if data != render(load_object(TEMPLATE), values):
        raise ValueError("shop configuration differs from the checked-in routing template")


def write_private_json(path, data):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}.", delete=False) as output:
            temporary = Path(output.name)
            os.fchmod(output.fileno(), 0o600)
            json.dump(data, output, indent=2, ensure_ascii=False)
            output.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="write rendered JSON with mode 0600")
    mode.add_argument("--check", type=Path, help="check against the repository shop policy")
    parser.add_argument("--template", type=Path, default=TEMPLATE)
    parser.add_argument("--credentials", type=Path, help="JSON from gen_credentials.sh (default: environment)")
    args = parser.parse_args()
    try:
        if args.check is not None:
            check_shop_config(args.check)
        else:
            if args.out.resolve() in {args.template.resolve(), TEMPLATE}:
                raise ValueError("output must be separate from the source template")
            values = load_object(args.credentials) if args.credentials is not None else os.environ
            write_private_json(args.out, render(load_object(args.template), values))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    main()
