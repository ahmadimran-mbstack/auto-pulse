"""Comprehensive unit tests for AutoPulse image generation (Phases A–F).

Saves generated card and overlay images to `backend/generated_images/test_cards/`
for visual inspection.
"""

import base64
import io
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.image_gen import calculate_cost_usd, generate_post_image
from app.services.image_gen.config import TEST_CARDS_DIR, WORST_CASE_COST_USD
from app.services.image_gen.fallback_card import draw_fallback_card, format_card_title
from app.services.image_gen.overlay import apply_footer_overlay, post_mentions_business, run_illustration_checks
from app.services.image_gen.prompt_builder import is_post_too_vague

SAMPLE_POST = (
    "A customer called your shop at 7 PM.\n\n"
    "Nobody picked up because everyone had gone home for the night.\n\n"
    "By the next morning, they booked with another shop down the street."
)


def _make_nonblank_png_b64() -> str:
    """Create a 1024x1024 non-blank gradient/shape PNG encoded as base64."""
    img = Image.new("RGB", (1024, 1024), (240, 245, 250))
    draw = ImageDraw.Draw(img)
    draw.rectangle([120, 120, 900, 750], fill=(30, 80, 160))
    draw.ellipse([300, 220, 700, 620], fill=(249, 115, 22))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _fake_openai_client(usage=None, raise_exc=None):
    b64 = _make_nonblank_png_b64()
    calls = {"count": 0}

    class FakeImages:
        def generate(self, **kwargs):
            calls["count"] += 1
            if raise_exc is not None:
                raise raise_exc
            return SimpleNamespace(
                data=[SimpleNamespace(b64_json=b64)],
                usage=usage,
            )

    return SimpleNamespace(images=FakeImages(), calls=calls)


def test_1_mock_mode_20_calls_zero_dollars_all_logged_is_mock(monkeypatch):
    monkeypatch.delenv("IMAGE_LIVE", raising=False)
    TEST_CARDS_DIR.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("app.services.image_gen.fallback_card.GENERATED_IMAGES_DIR", TEST_CARDS_DIR)

    logged = []
    with patch("app.services.image_gen.generator.log_image_event", side_effect=lambda r, db=None: logged.append(r)):
        for i in range(20):
            res = generate_post_image(
                post_text=SAMPLE_POST,
                user_id="mock_user",
                post_id=f"test1_mock_{i}",
                brand_details={
                    "brand_name": "ComfortFirst",
                    "website_domain": "comfortfirst.com",
                    "brand_primary_hex": "#1E293B",
                    "brand_accent_hex": "#F97316",
                },
                template="default",
            )
            assert res["status"] == "fallback_card"
            assert res["cost_usd"] == 0.0
            assert res["used_fallback_card"] is True

    assert len(logged) == 20
    assert all(r["is_mock"] is True for r in logged)
    assert all(r["cost_usd"] == 0.0 for r in logged)


def test_2_budget_guard_cap_0_05_blocks_third_live_call(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_LIVE", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-never-logged")
    monkeypatch.setattr("app.services.image_gen.generator.GENERATED_IMAGES_DIR", tmp_path)
    monkeypatch.setattr("app.services.image_gen.fallback_card.GENERATED_IMAGES_DIR", TEST_CARDS_DIR)
    monkeypatch.setattr("app.services.image_gen.prompt_builder.PROMPT_CACHE_DIR", tmp_path / "cache")

    # 2500 input ($0.0125) + 500 output ($0.015) = $0.0275 per call; 2 calls = $0.055 >= $0.05
    usage = {"input_tokens": 2500, "output_tokens": 500}
    client = _fake_openai_client(usage=usage)
    logged = []

    def _fake_log(r, db=None):
        logged.append(r)

    def _total_spend(db=None):
        return sum(r["cost_usd"] for r in logged if not r["is_mock"])

    with patch("app.services.image_gen.generator.log_image_event", side_effect=_fake_log), \
         patch("app.services.image_gen.generator.get_total_live_spend", side_effect=_total_spend), \
         patch("app.services.image_gen.generator.get_user_month_spend", return_value=0.0), \
         patch("app.services.image_gen.generator.get_post_live_generation_count", return_value=0):
        r1 = generate_post_image("First call: " + SAMPLE_POST, "u1", "test2_p1", {}, "default", budget_cap_usd=0.05, openai_client=client)
        r2 = generate_post_image("Second call: " + SAMPLE_POST, "u1", "test2_p2", {}, "default", budget_cap_usd=0.05, openai_client=client)
        r3 = generate_post_image("Third call: " + SAMPLE_POST, "u1", "test2_p3", {}, "default", budget_cap_usd=0.05, openai_client=client)

    assert r1["status"] == "ok"
    assert r2["status"] == "ok"
    assert r3["status"] == "fallback_card"
    assert r3["failure_reason"] == "budget_blocked"
    assert client.calls["count"] == 2  # Third call NEVER hit OpenAI


def test_3_missing_usage_uses_worst_case_0_05():
    in_tok, out_tok, cost, worst = calculate_cost_usd(None, model="gpt-image-2.5-flare")
    assert in_tok == 0
    assert out_tok == 0
    assert worst is True
    assert cost == WORST_CASE_COST_USD == 0.05


def test_4_same_prompt_twice_costs_once(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_LIVE", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-never-logged")
    monkeypatch.setattr("app.services.image_gen.generator.GENERATED_IMAGES_DIR", tmp_path)
    monkeypatch.setattr("app.services.image_gen.prompt_builder.PROMPT_CACHE_DIR", tmp_path / "cache")

    client = _fake_openai_client(usage={"input_tokens": 37, "output_tokens": 196})
    logged = []

    with patch("app.services.image_gen.generator.log_image_event", side_effect=lambda r, db=None: logged.append(r)), \
         patch("app.services.image_gen.generator.get_total_live_spend", return_value=0.0), \
         patch("app.services.image_gen.generator.get_user_month_spend", return_value=0.0), \
         patch("app.services.image_gen.generator.get_post_live_generation_count", return_value=0):
        r1 = generate_post_image(SAMPLE_POST, "u1", "test4_p1", {}, "default", openai_client=client)
        r2 = generate_post_image(SAMPLE_POST, "u1", "test4_p2", {}, "default", openai_client=client)

    assert r1["status"] == "ok" and r1["cost_usd"] > 0
    assert r2["status"] == "ok" and r2["cost_usd"] == 0.0
    assert client.calls["count"] == 1


def test_5_forced_openai_error_returns_fallback_card_and_logs(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_LIVE", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-never-logged")
    monkeypatch.setattr("app.services.image_gen.generator.GENERATED_IMAGES_DIR", tmp_path)
    monkeypatch.setattr("app.services.image_gen.fallback_card.GENERATED_IMAGES_DIR", TEST_CARDS_DIR)
    monkeypatch.setattr("app.services.image_gen.prompt_builder.PROMPT_CACHE_DIR", tmp_path / "cache")

    client = _fake_openai_client(raise_exc=RuntimeError("Simulated OpenAI 500"))
    logged = []

    with patch("app.services.image_gen.generator.log_image_event", side_effect=lambda r, db=None: logged.append(r)), \
         patch("app.services.image_gen.generator.get_total_live_spend", return_value=0.0), \
         patch("app.services.image_gen.generator.get_user_month_spend", return_value=0.0), \
         patch("app.services.image_gen.generator.get_post_live_generation_count", return_value=0):
        res = generate_post_image(SAMPLE_POST, "u1", "test5_err", {}, "default", openai_client=client)

    assert res["status"] == "fallback_card"
    assert res["used_fallback_card"] is True
    assert "openai_error" in (res["failure_reason"] or "")
    assert len(logged) >= 1


def test_6_title_over_8_words_trimmed_and_jargon_removed():
    raw = "Orchestration latency pipeline makes your small shop wait way too long every single day"
    title = format_card_title(raw)
    assert len(title.split()) <= 8
    for jargon in ("orchestration", "latency", "pipeline"):
        assert jargon not in title.lower()


def test_7_no_brand_details_gives_empty_footer_never_autopulse():
    out_path = TEST_CARDS_DIR / "test7_no_brand_footer.png"
    draw_fallback_card(
        post_text=SAMPLE_POST,
        user_id="u7",
        post_id="test7_no_brand",
        brand_details={},
        output_path=out_path,
    )
    assert out_path.exists()
    img = Image.open(out_path)
    assert img.size == (1080, 1080)
    # Bottom footer band at y=920..1079 should be pure background color #0F172A -> (15, 23, 42)
    footer_crop = img.crop((96, 915, 984, 1050))
    extrema = footer_crop.getextrema()
    assert extrema == ((15, 15), (23, 23), (42, 42))


def test_8_very_long_title_fits_inside_margins():
    out_path = TEST_CARDS_DIR / "test8_long_title.png"
    long_headline = "Supercalifragilisticexpialidocious extraordinary improvements happen when owners answer phones"
    draw_fallback_card(
        post_text=SAMPLE_POST,
        user_id="u8",
        post_id="test8_long",
        brand_details={"brand_name": "TestShop", "brand_primary_hex": "#0F172A", "brand_accent_hex": "#29B6F6"},
        headline=long_headline,
        output_path=out_path,
    )
    assert out_path.exists()
    img = Image.open(out_path)
    assert img.size == (1080, 1080)
    # Right margin (x >= 1000) in title zone (y=220..700) must remain pure background color
    right_margin = img.crop((1000, 220, 1080, 700))
    assert right_margin.getextrema() == ((15, 15), (23, 23), (42, 42))


def test_9_post_with_no_business_info_gets_no_business_text_in_ai_image(tmp_path):
    raw_img = tmp_path / "raw.png"
    Image.new("RGB", (1024, 1024), (100, 140, 180)).save(raw_img)
    out_img = TEST_CARDS_DIR / "test9_ai_no_biz.png"

    # Even if brand_details has a business name, post_text does NOT mention any business
    meta = apply_footer_overlay(
        raw_image_path=raw_img,
        output_path=out_img,
        post_text=SAMPLE_POST,
        brand_details={"brand_name": "SecretCorp", "website_domain": "secretcorp.com"},
    )
    assert post_mentions_business(SAMPLE_POST, {"brand_name": "SecretCorp"}) is False
    assert meta["drew_business_name"] is False
    assert meta["drew_domain"] is False
    assert meta["drew_logo"] is False


def test_10_per_user_monthly_cap_blocks_one_user_not_another(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_LIVE", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-never-logged")
    monkeypatch.setattr("app.services.image_gen.generator.GENERATED_IMAGES_DIR", tmp_path)
    monkeypatch.setattr("app.services.image_gen.fallback_card.GENERATED_IMAGES_DIR", TEST_CARDS_DIR)
    monkeypatch.setattr("app.services.image_gen.prompt_builder.PROMPT_CACHE_DIR", tmp_path / "cache")

    client = _fake_openai_client(usage={"input_tokens": 37, "output_tokens": 196})

    def _user_spend(user_id, db=None):
        return 0.50 if user_id == "heavy_user" else 0.0

    with patch("app.services.image_gen.generator.log_image_event"), \
         patch("app.services.image_gen.generator.get_total_live_spend", return_value=0.50), \
         patch("app.services.image_gen.generator.get_user_month_spend", side_effect=_user_spend), \
         patch("app.services.image_gen.generator.get_post_live_generation_count", return_value=0):
        res_heavy = generate_post_image(SAMPLE_POST, "heavy_user", "test10_u1", {}, "default", per_user_monthly_cap_usd=0.50, openai_client=client)
        res_fresh = generate_post_image(SAMPLE_POST, "fresh_user", "test10_u2", {}, "default", per_user_monthly_cap_usd=0.50, openai_client=client)

    assert res_heavy["status"] == "fallback_card"
    assert res_heavy["failure_reason"] == "budget_blocked"
    assert res_fresh["status"] == "ok"
    assert client.calls["count"] == 1


def test_11_illustration_check_accepts_full_frame_character_on_transparent_background(tmp_path):
    """A large character covering ~60% of the canvas is valid when the background is clear."""
    img = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # ~60% of the canvas; corners stay transparent. The old area rule rejected this
    # because transparent area was 39.3% (< 40%) and dark area was 60.7% (< 70%).
    draw.ellipse([62, 62, 962, 962], fill=(15, 23, 42, 255))
    path = tmp_path / "full_frame_character.png"
    img.save(path)

    ok, err = run_illustration_checks(str(path), expected_size=1024)
    assert ok is True, err


def test_12_illustration_check_rejects_light_opaque_background(tmp_path):
    img = Image.new("RGB", (1024, 1024), (240, 245, 250))
    draw = ImageDraw.Draw(img)
    draw.ellipse([300, 300, 724, 724], fill=(15, 23, 42))
    path = tmp_path / "light_background.png"
    img.save(path)

    ok, err = run_illustration_checks(str(path), expected_size=1024)
    assert ok is False
    assert "background_not_clear" in (err or "")


def test_13_failed_character_attempt_logs_cost_once(tmp_path, monkeypatch):
    """One failed API attempt must not be counted twice (attempt row + fallback row)."""
    monkeypatch.setenv("IMAGE_LIVE", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-never-logged")
    monkeypatch.setattr("app.services.image_gen.generator.GENERATED_IMAGES_DIR", tmp_path)
    monkeypatch.setattr("app.services.image_gen.fallback_card.GENERATED_IMAGES_DIR", tmp_path)
    monkeypatch.setattr("app.services.image_gen.prompt_builder.PROMPT_CACHE_DIR", tmp_path / "cache")

    client = _fake_openai_client(usage={"input_tokens": 2500, "output_tokens": 500})
    logged = []
    with patch("app.services.image_gen.generator.log_image_event", side_effect=lambda r, db=None: logged.append(r)), \
         patch("app.services.image_gen.generator.get_total_live_spend", return_value=0.0), \
         patch("app.services.image_gen.generator.get_user_month_spend", return_value=0.0), \
         patch("app.services.image_gen.generator.get_post_live_generation_count", return_value=0):
        res = generate_post_image(
            SAMPLE_POST,
            "u13",
            "test13_cost_once",
            {"brand_name": "Northstar", "domain": "northstar.io", "primary": "#2F80FF", "secondary": "#60A5FA"},
            "character",
            character_description="a friendly tester",
            max_attempts=1,
            openai_client=client,
        )

    assert res["status"] == "fallback_layout"
    assert res["cost_usd"] > 0
    assert len(logged) == 2
    assert logged[0]["status"] == "failed"
    assert logged[1]["status"] == "fallback_layout"
    assert logged[1]["cost_usd"] == 0.0
    assert round(sum(r["cost_usd"] for r in logged), 6) == round(res["cost_usd"], 6)
