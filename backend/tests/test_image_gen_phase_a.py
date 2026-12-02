"""Phase A unit tests for the AutoPulse image generation skeleton."""

import sys
from pathlib import Path
from unittest.mock import patch

from PIL import Image

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.image_gen import (
    calculate_cost_usd,
    generate_post_image,
)
from app.services.image_gen.config import WORST_CASE_COST_USD


def test_mock_mode_default_returns_fallback_card_with_user_brand_colors(tmp_path, monkeypatch):
    monkeypatch.delenv("IMAGE_LIVE", raising=False)
    monkeypatch.setattr("app.services.image_gen.fallback_card.GENERATED_IMAGES_DIR", tmp_path)

    logged = []
    with patch("app.services.image_gen.generator.log_image_event", side_effect=lambda r, db=None: logged.append(r)):
        res = generate_post_image(
            post_text="A customer called your shop at 7 PM.\n\nNobody picked up.",
            user_id="user_1",
            post_id="post_mock_1",
            brand_details={
                "brand_name": "ComfortFirst",
                "website_domain": "comfortfirst.example",
                "brand_primary_hex": "#1E293B",
                "brand_accent_hex": "#F97316",
            },
            template="default",
        )

    assert res["status"] == "fallback_card"
    assert res["cost_usd"] == 0.0
    assert res["used_fallback_card"] is True
    assert res["failure_reason"] == "mock_mode"
    assert Path(res["image_path"]).exists()

    img = Image.open(res["image_path"])
    assert img.size == (1080, 1080)
    # Top-left background pixel must match user's brand_primary_hex (#1E293B -> (30, 41, 59))
    assert img.getpixel((10, 10)) == (30, 41, 59)
    # Accent bar pixel at (100, 224) must match user's brand_accent_hex (#F97316 -> (249, 115, 22))
    assert img.getpixel((100, 224)) == (249, 115, 22)

    assert len(logged) == 1
    assert logged[0]["is_mock"] is True
    assert logged[0]["cost_usd"] == 0.0


def test_budget_guard_blocks_before_api_call(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_LIVE", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-never-logged")
    monkeypatch.setattr("app.services.image_gen.fallback_card.GENERATED_IMAGES_DIR", tmp_path)

    logged = []
    with patch("app.services.image_gen.generator.get_total_live_spend", return_value=4.50), \
         patch("app.services.image_gen.generator.log_image_event", side_effect=lambda r, db=None: logged.append(r)):
        res = generate_post_image(
            post_text="Test post",
            user_id="user_2",
            post_id="post_budget_1",
            brand_details={},
            template="default",
        )

    assert res["status"] == "fallback_card"
    assert res["failure_reason"] == "budget_blocked"
    assert res["used_fallback_card"] is True
    assert res["cost_usd"] == 0.0
    assert len(logged) == 1
    assert logged[0]["is_mock"] is False
    assert logged[0]["failure_reason"] == "budget_blocked"


def test_calculate_cost_usd_from_tokens_and_missing_usage():
    in_tok, out_tok, cost, worst = calculate_cost_usd(
        {"input_tokens": 1000, "output_tokens": 500},
        model="gpt-image-2.5-flare",
    )
    assert in_tok == 1000
    assert out_tok == 500
    assert worst is False
    # (1000/1e6)*5.00 + (500/1e6)*30.00 = 0.005 + 0.015 = 0.02
    assert cost == 0.02

    in_tok2, out_tok2, cost2, worst2 = calculate_cost_usd(None, model="gpt-image-2.5-flare")
    assert worst2 is True
    assert cost2 == WORST_CASE_COST_USD
