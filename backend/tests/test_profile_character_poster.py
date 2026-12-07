"""Tests for the AhmiXen-style editorial profile character poster, preset exports, and ai_scene consent."""

import datetime
import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from PIL import Image, ImageDraw

from app.api.routes.customization import update_profile_photo_settings
from app.services.image import render_profile_card_export, store_profile_card_image
from app.services.image_gen.content_extractor import build_profile_poster_copy
from app.services.image_gen.profile_card import render_profile_card, sanitize_profile_headline


def _make_character_cutout_png() -> bytes:
    """Create a synthetic transparent character portrait (person + laptop silhouette on right)."""
    im = Image.new("RGBA", (800, 1000), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    # Torso & shoulders
    d.rounded_rectangle([180, 420, 660, 980], radius=90, fill=(24, 22, 32, 255))
    # Head
    d.ellipse([280, 140, 540, 440], fill=(216, 168, 140, 255))
    # Hair
    d.pieslice([265, 110, 555, 320], start=180, end=360, fill=(28, 22, 24, 255))
    # Glasses
    d.ellipse([320, 250, 395, 310], outline=(210, 200, 235, 240), width=4)
    d.ellipse([420, 250, 495, 310], outline=(210, 200, 235, 240), width=4)
    d.line([(395, 280), (420, 280)], fill=(210, 200, 235, 240), width=3)
    # Laptop lid in lower foreground
    d.polygon([(80, 650), (540, 650), (590, 970), (130, 970)], fill=(62, 56, 86, 255))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _make_scene_png() -> bytes:
    """Create a synthetic 4:5 dark studio scene portrait."""
    im = Image.new("RGB", (1080, 1350), (9, 6, 18))
    d = ImageDraw.Draw(im)
    d.rectangle([620, 0, 1080, 900], fill=(64, 28, 128))
    char_im = Image.open(io.BytesIO(_make_character_cutout_png()))
    im.paste(char_im, (410, 220), char_im)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def test_poster_copy_parses_three_tier_hook_and_distinct_icons():
    cleaned = sanitize_profile_headline("Stop! Why you need to learn Xen AI Batch?")
    assert cleaned.endswith("?")

    spec = build_profile_poster_copy(
        headline=cleaned,
        feature_rows=[
            "AI in E-commerce",
            "AI in Digital Marketing",
            "AI in Graphic Designing",
            "AI in Each Industry",
        ],
        closing_line="AI will never lose the Game of AI.",
        subline="Your job will never be replaced if you watch the\nXen AI Workshop.",
        brand_name="AhmiXen",
        domain="ahmixen.ai",
    )
    assert spec["kicker"] == "Stop!"
    assert spec["lead_line"] == "Why you need to learn"
    assert spec["accent_line"] == "Xen AI Batch?"
    assert len(spec["cards"]) == 4
    icons = [c["icon"] for c in spec["cards"]]
    assert len(set(icons)) == 4
    assert spec["highlight_word"] == "lose"


def test_render_profile_card_all_modes_and_presets():
    brand_kit = {
        "brand_name": "AhmiXen",
        "domain": "ahmixen.ai",
        "primary": "#5B21B6",
        "secondary": "#A78BFA",
        "logo_path": None,
    }
    rows = [
        "AI in E-commerce",
        "AI in Digital Marketing",
        "AI in Graphic Designing",
        "AI in Each Industry",
    ]
    char_png = _make_character_cutout_png()
    scene_png = _make_scene_png()

    for mode, src in (("ai_scene", scene_png), ("character_avatar", char_png), ("real_cutout", char_png)):
        for preset, expected_size in (("linkedin_4x5", (1080, 1350)), ("linkedin_square", (1080, 1080))):
            out_bytes = render_profile_card(
                headline="Stop! Why you need to learn Xen AI Batch?",
                brand_kit=brand_kit,
                photo_path=src,
                preset=preset,
                photo_mode=mode,
                feature_rows=rows,
                closing_line="AI will never lose the Game of AI.",
                subline="Your job will never be replaced if you watch the\nXen AI Workshop.",
            )
            assert 10_000 < len(out_bytes) < 4_500_000
            with Image.open(io.BytesIO(out_bytes)) as rendered:
                assert rendered.size == expected_size


def test_profile_card_export_preserves_photo_mode_and_feature_rows():
    stored_objects = {}

    class FakeStorage:
        def put(self, key: str, data: bytes, content_type: str = "image/png"):
            stored_objects[key] = data

        def get(self, key: str) -> bytes:
            return stored_objects[key]

    scene_bytes = _make_scene_png()
    brand_kit = {
        "brand_name": "AhmiXen",
        "domain": "ahmixen.ai",
        "primary": "#5B21B6",
        "secondary": "#A78BFA",
        "profile_photo_mode": "ai_scene",
    }
    rows = ["AI in E-commerce", "AI in Digital Marketing", "AI in Graphic Designing"]
    initial_png = render_profile_card(
        headline="Stop! Why you need to learn Xen AI Batch?",
        brand_kit=brand_kit,
        photo_path=scene_bytes,
        preset="linkedin_4x5",
        photo_mode="ai_scene",
        feature_rows=rows,
    )

    with patch("app.services.storage.get_storage_backend", return_value=FakeStorage()), \
         patch("app.services.image_gen.brand_kit._resolve_logo_local_path", return_value=None):
        spec = store_profile_card_image(
            png_bytes=initial_png,
            photo_bytes=scene_bytes,
            user_id="u_ahmi",
            generation_id="gen_1",
            brand_kit=brand_kit,
            headline="Stop! Why you need to learn Xen AI Batch?",
            preset="linkedin_4x5",
            alt_text="Profile poster",
            photo_mode="ai_scene",
            feature_rows=rows,
        )
        assert spec["photo_mode"] == "ai_scene"
        assert spec["feature_rows"] == rows

        square_png = render_profile_card_export(spec, "linkedin_square")
        with Image.open(io.BytesIO(square_png)) as sq:
            assert sq.size == (1080, 1080)


def test_ai_scene_consent_enforced_and_accepted_in_settings_route():
    fake_profile = SimpleNamespace(
        user_id="u_scene",
        profile_photo_key="profile_photos/u_scene/orig.png",
        profile_photo_thumb_key="profile_photos/u_scene/thumb.png",
        profile_photo_mode="ai_scene",
        profile_photo_consent_at=None,
        profile_photo_character_consent_at=None,
        profile_photo_scene_consent_at=None,
        use_profile_photo_in_posts=False,
        updated_at=None,
    )

    class FakeQuery:
        def filter(self, *args, **kwargs):
            return self

        def first(self):
            return fake_profile

    class FakeDB:
        def query(self, model):
            return FakeQuery()

        def commit(self):
            pass

    fake_user = SimpleNamespace(id="u_scene")
    fake_db = FakeDB()

    # Without scene consent -> 403 scene_consent_required
    with pytest.raises(HTTPException) as exc_info:
        update_profile_photo_settings({"use_in_posts": True}, user=fake_user, db=fake_db)
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail["code"] == "scene_consent_required"

    # With scene consent -> succeeds even if real-photo consent_at was not separately ticked
    fake_profile.profile_photo_scene_consent_at = datetime.datetime.now(datetime.timezone.utc)
    with patch("app.api.routes.customization._brand_kit_response", return_value={"ok": True}):
        resp = update_profile_photo_settings({"use_in_posts": True}, user=fake_user, db=fake_db)
    assert resp == {"ok": True}
    assert fake_profile.use_profile_photo_in_posts is True
