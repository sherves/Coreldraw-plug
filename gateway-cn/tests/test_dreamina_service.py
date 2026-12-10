import asyncio
from pathlib import Path
import sys

import pytest

from app.dreamina_service import (
    DreaminaError,
    DreaminaService,
    DreaminaTimeout,
    ReferenceFaceDetected,
    detect_reference_face,
    extract_cdn_links,
    parse_credit,
)

FIXTURES = Path(__file__).parent / "fixtures"
GENERATE_ARGS = (
    "text2image", "--prompt={prompt}", "--ratio={aspect_ratio}", "--submit_poll=120",
)


def fake_executable(tmp_path):
    executable = tmp_path / "dreamina"
    script = (FIXTURES / "fake_dreamina.py").read_text()
    executable.write_text(f"#!{sys.executable}\n{script}")
    executable.chmod(0o700)
    return executable


def test_extract_cdn_links_from_mixed_fixture():
    assert extract_cdn_links((FIXTURES / "dreamina-output.txt").read_text()) == [
        "https://p3-dreamina.byteimg.com/example/a.webp?sig=A%2FB&x=1",
        "https://p9-dreamina.byteimg.com/path/b.image?sign=SIGNED&expires=100",
    ]


def test_extract_cdn_links_from_escaped_json():
    fixture = r'{"image_url":"https:\/\/p3-dreamina.byteimg.com\/a.image?x=1\u0026y=2"}'
    expected = ["https://p3-dreamina.byteimg.com/a.image?x=1&y=2"]
    assert extract_cdn_links(fixture) == expected
    assert extract_cdn_links("INFO: done\n" + fixture) == expected
    assert extract_cdn_links('{"image_url":"data:image/png;base64,iVBORw0KGgo="}') == []


@pytest.mark.parametrize(("output", "remaining"), [
    ('{"data":{"credit":{"creditTotal":125,"used_credit":7}}}', 125),
    ('{"data":{"availableCredits":"8653"}}', 8653),
    ('{"data":{"balance":0}}', 0),
    ("DEBUG: logged in\n剩余积分：1,250\n", 1250),
    ("Total credits = 55", 55),
])
def test_parse_credit(output, remaining):
    assert parse_credit(output) == remaining


def test_invalid_credit_and_reference_detection():
    with pytest.raises(DreaminaError):
        parse_credit('{"code":0,"used_credit":25}')
    assert detect_reference_face('{"result":{"face_detected":true}}')
    assert detect_reference_face("生成失败：检测到真人肖像")
    assert not detect_reference_face('{"result":{"face_detected":false}}')


def test_cli_generates_and_queries_credit(tmp_path):
    async def run():
        service = DreaminaService(
            str(fake_executable(tmp_path)), GENERATE_ARGS, timeout_seconds=3,
            credit_cache_seconds=60, max_concurrent=1,
        )
        assert await service.generate("--flag ; echo {aspect_ratio}", "16:9") == [
            "https://p9-dreamina.byteimg.com/result.image?x=1"
        ]
        assert await service.user_credit() == 125
        Path(service.executable).unlink()
        assert await service.user_credit() == 125

    asyncio.run(run())


def test_credit_args_override(tmp_path):
    async def run():
        service = DreaminaService(
            str(fake_executable(tmp_path)), GENERATE_ARGS, timeout_seconds=3,
            credit_cache_seconds=60, max_concurrent=1,
            credit_args=(
                "--profile", "gateway-cn", "--region", "cn", "--format", "json",
                "--non-interactive", "auth", "account",
            ),
        )
        assert await service.user_credit() == 125

    asyncio.run(run())


def test_cli_timeout_output_limit_and_face_error(tmp_path):
    async def run():
        service = DreaminaService(
            str(fake_executable(tmp_path)), GENERATE_ARGS, timeout_seconds=1,
            credit_cache_seconds=0, max_concurrent=1,
        )
        with pytest.raises(DreaminaTimeout):
            await asyncio.wait_for(service.generate("slow", "1:1"), timeout=5)
        with pytest.raises(DreaminaError, match="output exceeded"):
            await asyncio.wait_for(service.generate("oversize", "1:1"), timeout=5)
        with pytest.raises(ReferenceFaceDetected):
            await service.generate("face", "1:1")

    asyncio.run(run())
