"""Tests for Part 1-5 brand kit, logo upload validation, composer, content extraction, and pipeline integration."""

import io
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.image_gen import generate_post_image
from app.services.image_gen.brand_kit import (
    BrandValidationError,
    build_brand_warning,
    extract_clean_domain,
    get_brand_kit,
    validate_and_process_logo,
)
from app.services.image_gen.composer import compose_post_image
from app.services.image_gen.content_extractor import extract_image_content
from app.services.pipeline import execute_pipeline


def _make_png_bytes(size=(800, 400)) -> bytes:
    img = Image.new("RGBA", size, (47, 128, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_brand_kit_colors_and_warnings():
    assert build_brand_warning([]) is None
    w_all = build_brand_warning(["logo", "colors", "website", "brand_name"])
    assert w_all is not None
    assert w_all["action_label"] == "Add brand details"
    assert w_all["action_path"] == "/app/customize?tab=business"
    assert "default colors" in w_all["message"]
    assert "no logo" in w_all["message"]

    w_site = build_brand_warning(["website"])
    assert w_site is not None and w_site["missing"] == ["website"]
    assert extract_clean_domain("https://www.mbstack.net/about?x=1") == "mbstack.net"


def test_logo_upload_validation_rules():
    # Valid PNG (>512px wide) -> resized copy <=512px
    raw_png = _make_png_bytes((900, 300))
    orig, mime, ext, thumb = validate_and_process_logo(raw_png, "logo.png")
    assert mime == "image/png" and ext == "png"
    assert len(orig) == len(raw_png)
    with Image.open(io.BytesIO(thumb)) as im:
        assert max(im.size) == 512

    # Renamed .exe rejected
    with pytest.raises(BrandValidationError):
        validate_and_process_logo(b"MZ\x90\x00\x03\x00\x00\x00fake_exe_bytes", "logo.png")

    # SVG rejected
    with pytest.raises(BrandValidationError):
        validate_and_process_logo(b'<svg xmlns="http://www.w3.org/2000/svg"></svg>', "logo.svg")

    # >2 MB rejected
    too_big = b"\x89PNG\r\n\x1a\n" + (b"\x00" * (2 * 1024 * 1024 + 10))
    with pytest.raises(BrandValidationError):
        validate_and_process_logo(too_big, "huge.png")


def test_post_with_no_business_info_gets_clean_image(tmp_path, monkeypatch):
    monkeypatch.delenv("IMAGE_LIVE", raising=False)
    monkeypatch.setattr("app.services.image_gen.generator.GENERATED_IMAGES_DIR", tmp_path)
    with patch("app.services.image_gen.generator.log_image_event"):
        res = generate_post_image(
            post_text="Most teams lose hours chasing manual updates.\n\nA simple workflow fixes it.",
            user_id="no_biz_user",
            post_id="no_biz_post",
            brand_details={"brand_name": "", "domain": "", "logo_path": None, "primary": "#2F80FF", "secondary": "#77ACFF"},
            template="brand_layout",
        )
    assert res["cost_usd"] == 0.0
    assert Path(res["image_path"]).exists()
    with Image.open(res["image_path"]) as im:
        assert im.size == (1080, 1080)


def test_openai_error_returns_fallback_layout_and_logs(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_LIVE", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr("app.services.image_gen.generator.GENERATED_IMAGES_DIR", tmp_path)
    monkeypatch.setattr("app.services.image_gen.prompt_builder.PROMPT_CACHE_DIR", tmp_path / "cache")

    class BoomImages:
        def generate(self, **kwargs):
            raise RuntimeError("openai_down")

    fake_openai = SimpleNamespace(images=BoomImages())
    logged = []
    valid_content = {
        "headline": "Why Fast Replies Win More Leads.",
        "highlight": "Fast Replies",
        "bullets": [
            {"icon": "clock", "text": "Reply Under Two Minutes"},
            {"icon": "phone", "text": "Capture Missed Calls"},
            {"icon": "trending-up", "text": "Book More Jobs"},
        ],
        "illustration_subject": "glossy blue megaphone",
        "used_headline_only_fallback": False,
    }
    with patch("app.services.image_gen.generator.get_total_live_spend", return_value=0.0), \
         patch("app.services.image_gen.generator.get_user_month_spend", return_value=0.0), \
         patch("app.services.image_gen.generator.get_post_live_generation_count", return_value=0), \
         patch("app.services.image_gen.generator.extract_image_content", return_value=valid_content), \
         patch("app.services.image_gen.generator.log_image_event", side_effect=lambda r, db=None: logged.append(r)):
        res = generate_post_image(
            post_text="Why fast replies win more service leads every day.",
            user_id="err_user",
            post_id="err_post",
            brand_details={"brand_name": "Northstar", "domain": "northstar.io", "primary": "#2F80FF", "secondary": "#60A5FA"},
            template="brand_layout",
            openai_client=fake_openai,
        )
    assert res["status"] == "fallback_layout"
    assert res["cost_usd"] == 0.0
    assert res["used_fallback_layout"] is True
    assert Path(res["image_path"]).exists()
    assert len(logged) >= 1


def test_budget_cap_blocks_openai_call_and_uses_fallback_layout(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_LIVE", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr("app.services.image_gen.generator.GENERATED_IMAGES_DIR", tmp_path)

    called = {"n": 0}
    class SpyImages:
        def generate(self, **kwargs):
            called["n"] += 1
            raise AssertionError("Should not be called when budget cap reached")

    logged = []
    with patch("app.services.image_gen.generator.get_total_live_spend", return_value=4.50), \
         patch("app.services.image_gen.generator.extract_image_content", return_value={"headline": "Fast Replies Matter", "highlight": "Fast Replies", "bullets": [{"icon": "clock", "text": "Reply Fast"}], "illustration_subject": "clock", "used_headline_only_fallback": False}), \
         patch("app.services.image_gen.generator.log_image_event", side_effect=lambda r, db=None: logged.append(r)):
        res = generate_post_image(
            post_text="Fast replies win more leads.",
            user_id="cap_user",
            post_id="cap_post",
            brand_details={"brand_name": "Northstar", "domain": "northstar.io", "primary": "#2F80FF", "secondary": "#60A5FA"},
            template="brand_layout",
            openai_client=SimpleNamespace(images=SpyImages()),
        )
    assert called["n"] == 0
    assert res["status"] == "fallback_layout"
    assert res["failure_reason"] == "budget_blocked"
    assert res["cost_usd"] == 0.0
    assert len(logged) == 1


def test_content_call_bad_json_twice_uses_headline_only_layout():
    with patch("app.services.image_gen.content_extractor.call_llm_prompt", side_effect=ValueError("bad json")):
        out = extract_image_content("Why fast replies win more service leads.\n\nMost teams reply too slowly.")
    assert out["used_headline_only_fallback"] is True
    assert out["bullets"] == []
    assert out["headline"] == "Why fast replies win more service leads."


def test_failed_image_does_not_fail_post_run():
    fake_flow = {
        "status": "succeeded",
        "draft": {"post_text": "A clean post that passed the quality gate.", "hashtags": []},
        "best_draft": {"post_text": "A clean post that passed the quality gate.", "hashtags": []},
        "best_clean_draft": {"post_text": "A clean post that passed the quality gate.", "hashtags": []},
        "chosen": {"title": "Fast replies", "url": ""},
        "finder_output": {"topic_label": "Fast replies"},
        "topic_title": "Fast replies",
        "topic_label": "Fast replies",
        "round": 0,
        "counters": {"search_calls": 0, "llm_calls": 8, "tokens_in": 0, "tokens_out": 0},
    }
    with patch("app.services.writing_flow.run_writing_flow", return_value=fake_flow), \
         patch("app.services.image_gen.generate_post_image", side_effect=RuntimeError("boom")), \
         patch("app.services.image_gen.brand_kit.get_brand_kit", return_value={"brand_warning": None}):
        res = execute_pipeline(
            user_id="safe_user",
            profile_dict={"niche_description": "AI automation"},
            history=[],
            use_customization=False,
        )
    assert res["status"] == "succeeded"
    assert res["draft"]["post_text"] == "A clean post that passed the quality gate."
    assert res["image_status"] == "failed"
    assert res["image_url"] is None
