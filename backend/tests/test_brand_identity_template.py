import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw

from app.services.image_gen import brand_kit as bk
from app.services.image_gen.composer import compose_post_image


def _make_solid_png(path: Path, size=(200, 200), color=(255, 80, 40, 255)) -> Path:
    img = Image.new("RGBA", size, color)
    img.save(path, format="PNG")
    return path


def _make_png_bytes(size=(200, 200), color=(255, 80, 40, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _sample_content():
    return {
        "headline": "Build Better Workflows",
        "highlight": "Better",
        "bullets": [
            {"text": "Clear Daily Steps", "icon": "check-circle"},
            {"text": "Faster Team Output", "icon": "zap"},
            {"text": "Consistent Quality", "icon": "shield-check"},
        ],
    }


def test_logo_and_name_draws_only_logo_and_no_warning(tmp_path):
    logo_p = _make_solid_png(tmp_path / "logo.png", size=(200, 200))
    ill_p = _make_solid_png(tmp_path / "ill.png", size=(400, 400), color=(40, 160, 255, 255))

    drawn_texts = []
    orig_text = ImageDraw.ImageDraw.text

    def _spy_text(self, xy, text, *args, **kwargs):
        drawn_texts.append((xy, text))
        return orig_text(self, xy, text, *args, **kwargs)

    kit = {
        "brand_name": "Acme Corp",
        "logo_path": str(logo_p),
        "domain": "acme.io",
        "primary": "#2F80FF",
        "secondary": "#7CC4FF",
        "post_id": "p-logo-name",
        "user_id": "u-1",
    }
    with patch.object(ImageDraw.ImageDraw, "text", _spy_text):
        png = compose_post_image(_sample_content(), kit, illustration_path=str(ill_p))

    assert len(png) > 1000
    all_drawn = " ".join(t for _, t in drawn_texts)
    assert "Acme Corp" not in all_drawn
    assert "acme.io" in all_drawn

    warn = bk.build_brand_warning([], logo_load_failed=False, has_brand_name=True)
    assert warn is None


def test_logo_only_draws_logo_and_no_warning(tmp_path):
    logo_p = _make_solid_png(tmp_path / "logo_only.png", size=(240, 120))
    ill_p = _make_solid_png(tmp_path / "ill.png", size=(400, 400), color=(40, 160, 255, 255))

    mark = bk.resolve_brand_mark(brand_name="", logo_path=str(logo_p))
    assert mark["case"] == "logo_only"
    assert mark["logo_usable"] is True
    if mark["logo_image"] is not None:
        mark["logo_image"].close()

    png = compose_post_image(
        _sample_content(),
        {"brand_name": "", "logo_path": str(logo_p), "domain": "acme.io", "post_id": "p-logo"},
        illustration_path=str(ill_p),
    )
    assert len(png) > 1000
    assert bk.build_brand_warning([], logo_load_failed=False, has_brand_name=False) is None


def test_name_only_draws_name_and_no_logo_warning(tmp_path):
    ill_p = _make_solid_png(tmp_path / "ill.png", size=(400, 400), color=(40, 160, 255, 255))
    drawn_texts = []
    orig_text = ImageDraw.ImageDraw.text

    def _spy_text(self, xy, text, *args, **kwargs):
        drawn_texts.append((xy, text))
        return orig_text(self, xy, text, *args, **kwargs)

    mark = bk.resolve_brand_mark(brand_name="Acme Corp", logo_path=None)
    assert mark["case"] == "brand_name_only"
    assert mark["logo_load_failed"] is False

    with patch.object(ImageDraw.ImageDraw, "text", _spy_text):
        compose_post_image(
            _sample_content(),
            {"brand_name": "Acme Corp", "logo_path": None, "domain": "acme.io", "post_id": "p-name"},
            illustration_path=str(ill_p),
        )

    assert any(t == "Acme Corp" for _, t in drawn_texts)
    assert bk.build_brand_warning([], logo_load_failed=False, has_brand_name=True) is None


def test_neither_draws_nothing_moves_headline_up_and_warns(tmp_path):
    ill_p = _make_solid_png(tmp_path / "ill.png", size=(400, 400), color=(40, 160, 255, 255))

    def _capture_headline_y(kit):
        ys = []
        orig_text = ImageDraw.ImageDraw.text

        def _spy_text(self, xy, text, *args, **kwargs):
            if text.strip() == "Build":
                ys.append(xy[1])
            return orig_text(self, xy, text, *args, **kwargs)

        with patch.object(ImageDraw.ImageDraw, "text", _spy_text):
            compose_post_image(_sample_content(), kit, illustration_path=str(ill_p))
        return ys[0]

    y_with_name = _capture_headline_y({"brand_name": "Acme", "logo_path": None, "post_id": "p-1"})
    y_with_neither = _capture_headline_y({"brand_name": "", "logo_path": None, "post_id": "p-2"})

    assert y_with_neither < y_with_name
    assert y_with_neither == 78

    warn = bk.build_brand_warning(["logo", "brand_name"], logo_load_failed=False, has_brand_name=False)
    assert warn is not None
    assert warn["message"] == (
        "Your image has no logo or brand name. Add a logo or brand name to get images that look like your brand."
    )


def test_broken_logo_with_name_falls_back_to_name_and_warns(tmp_path):
    broken_p = tmp_path / "broken.png"
    broken_p.write_bytes(b"not-a-valid-png")
    ill_p = _make_solid_png(tmp_path / "ill.png", size=(400, 400), color=(40, 160, 255, 255))

    mark = bk.resolve_brand_mark(
        brand_name="Acme Corp",
        logo_paths=[str(broken_p)],
        logo_configured=True,
    )
    assert mark["logo_usable"] is False
    assert mark["logo_load_failed"] is True
    assert mark["case"] == "brand_name_fallback"

    drawn_texts = []
    orig_text = ImageDraw.ImageDraw.text

    def _spy_text(self, xy, text, *args, **kwargs):
        drawn_texts.append(text)
        return orig_text(self, xy, text, *args, **kwargs)

    with patch.object(ImageDraw.ImageDraw, "text", _spy_text):
        compose_post_image(
            _sample_content(),
            {
                "brand_name": "Acme Corp",
                "logo_paths": [str(broken_p)],
                "logo_configured": True,
                "post_id": "p-broken-name",
            },
            illustration_path=str(ill_p),
        )
    assert "Acme Corp" in drawn_texts

    warn = bk.build_brand_warning([], logo_load_failed=True, has_brand_name=True)
    assert warn is not None
    assert warn["message"] == "Your logo could not be loaded, so your brand name was used instead."


def test_broken_logo_without_name_draws_nothing_and_warns():
    mark = bk.resolve_brand_mark(
        brand_name="",
        logo_paths=["/nonexistent/logo.png"],
        logo_configured=True,
    )
    assert mark["logo_usable"] is False
    assert mark["logo_load_failed"] is True
    assert mark["case"] == "none"

    warn = bk.build_brand_warning(["logo", "brand_name"], logo_load_failed=True, has_brand_name=False)
    assert warn is not None
    assert warn["message"] == "Your logo could not be loaded, so no brand mark was added."


def test_thumb_broken_full_logo_fine_uses_full_logo_and_no_warning(tmp_path, monkeypatch):
    valid_bytes = _make_png_bytes((220, 220))
    storage_map = {
        "brand_logos/u1/thumb.png": b"corrupted-bytes",
        "brand_logos/u1/original.png": valid_bytes,
    }

    class _FakeStorage:
        def get(self, key):
            return storage_map[key]

    class _FakeQuery:
        def __init__(self, row):
            self._row = row

        def filter(self, *args, **kwargs):
            return self

        def order_by(self, *args, **kwargs):
            return self

        def first(self):
            return self._row

    profile = SimpleNamespace(
        user_id="u1",
        brand_name="Acme Corp",
        brand_primary_hex="#2F80FF",
        brand_accent_hex="#7CC4FF",
        brand_logo_thumb_key="brand_logos/u1/thumb.png",
        brand_logo_key="brand_logos/u1/original.png",
        profile_photo_key=None,
        profile_photo_thumb_key=None,
        profile_photo_short_side_px=None,
        profile_photo_consent_at=None,
        profile_photo_consent_version=None,
        use_profile_photo_in_posts=False,
        profile_photo_mode="real_cutout",
        profile_photo_character_consent_at=None,
        profile_photo_character_key=None,
        profile_photo_character_style=None,
        profile_photo_character_version=0,
        profile_photo_scene_consent_at=None,
        profile_photo_scene_key=None,
        profile_photo_scene_style=None,
        profile_photo_scene_version=0,
        profile_photo_scene_face_box=None,
    )
    cust_settings = SimpleNamespace(overrides={"brand_website_url": "https://acme.io"})

    class _FakeDB:
        def query(self, model):
            name = getattr(model, "__name__", "")
            if name == "Profile":
                return _FakeQuery(profile)
            if name == "CustomizationSettings":
                return _FakeQuery(cust_settings)
            return _FakeQuery(None)

    monkeypatch.setattr(bk, "GENERATED_IMAGES_DIR", tmp_path)
    monkeypatch.setattr(bk, "get_storage_backend", lambda: _FakeStorage())

    kit = bk.get_brand_kit("u1", db=_FakeDB())
    assert kit["logo_usable"] is True
    assert kit["logo_load_failed"] is False
    assert kit["brand_mark_case"] == "logo_only"
    assert kit["logo_path"].endswith("original.png")
    assert kit["brand_warning"] is None


def test_logo_aspect_ratios_wide_square_tall(tmp_path):
    ill_p = _make_solid_png(tmp_path / "ill.png", size=(400, 400), color=(40, 160, 255, 255))
    rendered_sizes = []
    orig_composite = Image.Image.alpha_composite

    def _spy_composite(self, im, dest=(0, 0), *args, **kwargs):
        if dest[0] == 60 and 50 <= dest[1] <= 152 and im.size != (1080, 1080):
            rendered_sizes.append(im.size)
        return orig_composite(self, im, dest, *args, **kwargs)

    for label, sz in (("wide", (400, 100)), ("square", (200, 200)), ("tall", (100, 200))):
        logo_p = _make_solid_png(tmp_path / f"{label}.png", size=sz)
        with patch.object(Image.Image, "alpha_composite", _spy_composite):
            compose_post_image(
                _sample_content(),
                {"brand_name": "", "logo_path": str(logo_p), "post_id": f"p-{label}"},
                illustration_path=str(ill_p),
            )

    # BRAND_LOGO_ZONE is 260x100: wide -> 260x65, square -> 100x100, tall -> 50x100
    assert rendered_sizes == [(260, 65), (100, 100), (50, 100)]
