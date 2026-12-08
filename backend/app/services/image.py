import io
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple
from PIL import Image, ImageDraw, ImageFont

import hashlib
import hmac
import json
import time
import uuid

from app.core.config import settings

# Path to font assets
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
FONTS_DIR = BACKEND_DIR / "assets" / "fonts"
DISPLAY_FONT_PATH = FONTS_DIR / "BricolageGrotesque-Bold.ttf"
BODY_FONT_PATH = FONTS_DIR / "DMSans-Medium.ttf"
# Load font bytes into memory once at startup to avoid repeated disk reads
_DISPLAY_FONT_BYTES: bytes = b""
_BODY_FONT_BYTES: bytes = b""

if DISPLAY_FONT_PATH.exists():
    with open(DISPLAY_FONT_PATH, "rb") as f:
        _DISPLAY_FONT_BYTES = f.read()

if BODY_FONT_PATH.exists():
    with open(BODY_FONT_PATH, "rb") as f:
        _BODY_FONT_BYTES = f.read()

# Font object cache mapping (font_type, size) to loaded ImageFont instance
_FONT_CACHE: Dict[Tuple[str, int], ImageFont.FreeTypeFont] = {}


def get_display_font(size: int) -> ImageFont.FreeTypeFont:
    key = ("display", size)
    font = _FONT_CACHE.get(key)
    if font is None:
        font = ImageFont.truetype(io.BytesIO(_DISPLAY_FONT_BYTES), size)
        _FONT_CACHE[key] = font
    return font


def get_body_font(size: int) -> ImageFont.FreeTypeFont:
    key = ("body", size)
    font = _FONT_CACHE.get(key)
    if font is None:
        font = ImageFont.truetype(io.BytesIO(_BODY_FONT_BYTES), size)
        _FONT_CACHE[key] = font
    return font


# Preload commonly used font sizes at startup
if _DISPLAY_FONT_BYTES and _BODY_FONT_BYTES:
    for sz in range(36, 82, 2):
        get_display_font(sz)
    get_body_font(32)


# Build a deterministic ETag from canonical JSON of image_spec and requested width
def build_image_etag(image_spec: Dict[str, Any], width: int) -> str:
    payload = image_spec or {}
    canonical_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    spec_hash = hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()[:16]
    return f'"{spec_hash}-{width}"'


def post_has_image(image_spec: Any) -> bool:
    """Return True when image_spec describes a renderable image."""
    if not isinstance(image_spec, dict) or not image_spec:
        return False
    return bool(
        image_spec.get("storage_key")
        or image_spec.get("headline")
        or image_spec.get("template_version")
    )


def build_post_image_spec(
    draft: Dict[str, Any],
    chosen: Dict[str, Any],
    profile: Any,
    auto_image_enabled: bool,
    media_format: str = "text_only",
    generated_image: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build Post.image_spec for either branded-image or text-only posts."""
    first_comment = draft.get("first_comment") or ""
    if media_format not in ("branded_card", "ai_image"):
        return {"first_comment": first_comment} if first_comment else {}
    if generated_image and generated_image.get("storage_key"):
        return {**generated_image, "first_comment": first_comment}
    if not auto_image_enabled or media_format == "ai_image":
        return {"first_comment": first_comment} if first_comment else {}

    def profile_value(name: str, default: Any) -> Any:
        if isinstance(profile, dict):
            return profile.get(name) or default
        return getattr(profile, name, None) or default

    return {
        "headline": draft.get("image_headline", chosen.get("title", "")),
        "brand_name": profile_value("brand_name", "AutoPulse"),
        "brand_primary_hex": profile_value("brand_primary_hex", "#0F172A"),
        "brand_accent_hex": profile_value("brand_accent_hex", "#38BDF8"),
        "template_version": "v1",
        "first_comment": first_comment,
    }


def store_generated_image(
    *,
    image_path: str | Path,
    user_id: str,
    generation_id: str,
    media_format: str,
    alt_text: str,
    unique_key: bool = False,
    character_description: Optional[str] = None,
) -> Dict[str, Any]:
    """Persist a generated PNG and return its safe Post.image_spec fields."""
    import re

    from app.services.storage import get_storage_backend

    safe_user = re.sub(r"[^a-zA-Z0-9_-]", "_", str(user_id))[:48]
    safe_generation = re.sub(r"[^a-zA-Z0-9_-]", "_", str(generation_id))[:48]
    version = f"_{uuid.uuid4().hex}" if unique_key else ""
    storage_key = f"post_images/{safe_user}/{safe_generation}{version}.png"
    get_storage_backend().put(storage_key, Path(image_path).read_bytes(), content_type="image/png")
    image_spec = {
        "kind": media_format,
        "storage_key": storage_key,
        "content_type": "image/png",
        "alt_text": (alt_text or "LinkedIn post image").strip()[:300],
        "generation_id": str(generation_id),
    }
    if media_format == "ai_image" and character_description:
        image_spec["character_description"] = character_description[:220]
    return image_spec


def store_profile_card_image(
    *,
    png_bytes: bytes,
    photo_bytes: bytes,
    user_id: str,
    generation_id: str,
    brand_kit: Dict[str, Any],
    headline: str,
    preset: str,
    alt_text: str,
    photo_mode: Optional[str] = None,
    feature_rows: Optional[List[str]] = None,
    closing_line: str = "",
    subline: str = "",
) -> Dict[str, Any]:
    """Persist a profile-card PNG plus a photo snapshot used for preset re-renders."""
    import re

    from app.services.storage import get_storage_backend

    safe_user = re.sub(r"[^a-zA-Z0-9_-]", "_", str(user_id))[:48]
    safe_generation = re.sub(r"[^a-zA-Z0-9_-]", "_", str(generation_id))[:48]
    storage = get_storage_backend()
    storage_key = f"post_images/{safe_user}/{safe_generation}_profile_card.png"
    snapshot_key = f"post_images/{safe_user}/{safe_generation}_profile_photo.png"
    storage.put(storage_key, png_bytes, content_type="image/png")
    storage.put(snapshot_key, photo_bytes, content_type="image/png")
    resolved_mode = str(photo_mode or brand_kit.get("profile_photo_mode") or "real_cutout")
    return {
        "kind": "profile_card",
        "storage_key": storage_key,
        "content_type": "image/png",
        "alt_text": (alt_text or "LinkedIn post image").strip()[:300],
        "generation_id": str(generation_id),
        "template_version": "profile_card_v2",
        "profile_preset": preset,
        "profile_photo_snapshot_key": snapshot_key,
        "photo_mode": resolved_mode,
        "headline": headline[:160],
        "feature_rows": [str(r)[:40] for r in (feature_rows or [])[:4] if str(r).strip()],
        "closing_line": (closing_line or "")[:120],
        "subline": (subline or "")[:180],
        "brand_name": brand_kit.get("brand_name") or "",
        "brand_primary_hex": brand_kit.get("primary") or "#0F172A",
        "brand_accent_hex": brand_kit.get("secondary") or "#38BDF8",
        "domain": brand_kit.get("domain") or "",
        "logo_thumb_key": brand_kit.get("logo_thumb_key"),
        "logo_key": brand_kit.get("logo_key"),
        "user_id": str(user_id),
        "profile_photo_short_side_px": brand_kit.get("profile_photo_short_side_px"),
    }


def is_profile_card_spec(image_spec: Any) -> bool:
    return isinstance(image_spec, dict) and image_spec.get("kind") == "profile_card"


def render_profile_card_export(image_spec: Dict[str, Any], preset: str) -> bytes:
    """Re-render a stored profile card for a supported LinkedIn export preset."""
    from app.services.image_gen.profile_card import render_profile_card
    from app.services.image_gen.brand_kit import _resolve_logo_local_path
    from app.services.storage import get_storage_backend

    if not is_profile_card_spec(image_spec):
        raise ValueError("Post does not use a profile card image.")
    snapshot_key = image_spec.get("profile_photo_snapshot_key")
    if not snapshot_key:
        raise ValueError("Profile photo snapshot is missing for this post.")
    try:
        photo_bytes = get_storage_backend().get(str(snapshot_key))
    except Exception as exc:
        raise ValueError("Profile photo snapshot could not be loaded.") from exc

    user_id = str(image_spec.get("user_id") or "")
    logo_path = _resolve_logo_local_path(
        user_id,
        image_spec.get("logo_thumb_key"),
        image_spec.get("logo_key"),
    )
    brand_kit = {
        "brand_name": image_spec.get("brand_name") or "",
        "domain": image_spec.get("domain") or "",
        "primary": image_spec.get("brand_primary_hex") or "#0F172A",
        "secondary": image_spec.get("brand_accent_hex") or "#38BDF8",
        "logo_path": logo_path,
    }
    return render_profile_card(
        headline=str(image_spec.get("headline") or ""),
        brand_kit=brand_kit,
        photo_path=photo_bytes,
        preset=preset,
        photo_mode=str(image_spec.get("photo_mode") or "real_cutout"),
        feature_rows=image_spec.get("feature_rows") if isinstance(image_spec.get("feature_rows"), list) else None,
        closing_line=str(image_spec.get("closing_line") or ""),
        subline=str(image_spec.get("subline") or ""),
    )


def regenerate_approval_image(post: Any, db: Any) -> Dict[str, Any]:
    """Regenerate an awaiting approval character image and replace its stored image spec."""
    if getattr(post, "media_format", None) != "ai_image":
        raise ValueError("Only character images can be regenerated")

    from app.services.image_gen import generate_post_image
    from app.services.image_gen.brand_kit import get_brand_kit

    current_spec = post.image_spec or {}
    generation_id = str(current_spec.get("generation_id") or post.id)
    stored_description = str(current_spec.get("character_description") or "").strip()
    if stored_description:
        character_description = stored_description
    else:
        from app.services.image_gen.content_extractor import describe_character_scene

        character_description = describe_character_scene(
            post_text=post.caption or "",
            headline=post.topic_title or "",
            category=str(getattr(post, "post_type", "") or ""),
        )
    result = generate_post_image(
        post_text=post.caption or "",
        user_id=str(post.user_id),
        post_id=generation_id,
        brand_details=get_brand_kit(str(post.user_id), db=db),
        template="character",
        headline=post.topic_title,
        character_description=character_description,
        db=db,
        regenerate=True,
    )
    if result.get("failure_reason") == "max_regenerates_reached":
        raise ValueError("The image has already been regenerated")
    image_path = result.get("image_path")
    if not image_path or not Path(image_path).is_file():
        raise RuntimeError("Image regeneration did not produce an image")

    media_format = "ai_image" if result.get("status") == "ok" else "branded_card"
    new_spec = store_generated_image(
        image_path=image_path,
        user_id=str(post.user_id),
        generation_id=generation_id,
        media_format=media_format,
        alt_text=str(result.get("alt_text") or f"Branded post card: {post.topic_title}"),
        unique_key=True,
        character_description=character_description if media_format == "ai_image" else None,
    )
    new_spec["first_comment"] = current_spec.get("first_comment", "")
    post.image_spec = new_spec
    post.media_format = media_format
    db.commit()
    db.refresh(post)
    return {"media_format": media_format, "image_spec": new_spec, "status": result.get("status")}


def generate_signed_image_url(post_id: uuid.UUID, expires_in_seconds: int = 7 * 86400) -> str:
    """Generates an HMAC SHA-256 signed public URL valid for 7 days."""
    exp = int(time.time()) + expires_in_seconds
    key = settings.TOKEN_ENCRYPTION_KEY.strip().encode("utf-8")
    msg = f"{post_id}:{exp}".encode("utf-8")
    sig = hmac.new(key, msg, hashlib.sha256).hexdigest()
    base = settings.APP_BASE_URL.rstrip("/")
    return f"{base}/public/posts/{post_id}/image.png?exp={exp}&sig={sig}"


def verify_signed_image_signature(post_id: uuid.UUID, exp: int, sig: str) -> bool:
    """Validates the expiry timestamp and HMAC signature."""
    if time.time() > exp:
        return False
    key = settings.TOKEN_ENCRYPTION_KEY.strip().encode("utf-8")
    msg = f"{post_id}:{exp}".encode("utf-8")
    expected_sig = hmac.new(key, msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected_sig)


def get_post_image_content_type(image_spec: Any) -> str:
    """Return a supported stored-image content type; rendered legacy cards are PNG."""
    content_type = image_spec.get("content_type") if isinstance(image_spec, dict) else None
    return content_type if content_type in {"image/png", "image/jpeg"} else "image/png"


# Helper to verify font assets exist before rendering
def ensure_fonts_exist():
    if not _DISPLAY_FONT_BYTES:
        raise FileNotFoundError(f"Missing required display font: {DISPLAY_FONT_PATH}")
    if not _BODY_FONT_BYTES:
        raise FileNotFoundError(f"Missing required body font: {BODY_FONT_PATH}")


# Helper to convert hex color string to RGB tuple
def hex_to_rgb(hex_str: str) -> Tuple[int, int, int]:
    cleaned = hex_str.lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(c * 2 for c in cleaned)
    if len(cleaned) != 6:
        return (15, 23, 42)
    return (
        int(cleaned[0:2], 16),
        int(cleaned[2:4], 16),
        int(cleaned[4:6], 16),
    )


# Calculate relative luminance per WCAG 2.1 specifications
def get_relative_luminance(rgb: Tuple[int, int, int]) -> float:
    def channel_linear(c: int) -> float:
        val = c / 255.0
        if val <= 0.03928:
            return val / 12.92
        return ((val + 0.055) / 1.055) ** 2.4

    r, g, b = (channel_linear(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


# Calculate contrast ratio between two colors
def get_contrast_ratio(color_a: Tuple[int, int, int], color_b: Tuple[int, int, int]) -> float:
    lum_a = get_relative_luminance(color_a)
    lum_b = get_relative_luminance(color_b)
    lighter = max(lum_a, lum_b)
    darker = min(lum_a, lum_b)
    return (lighter + 0.05) / (darker + 0.05)


# Pick text color (white or #12141A) with the higher WCAG contrast on the primary color
def pick_optimal_text_color(primary_hex: str) -> Tuple[Tuple[int, int, int], str]:
    primary_rgb = hex_to_rgb(primary_hex)
    white_rgb = (255, 255, 255)
    dark_rgb = hex_to_rgb("#12141A")

    white_contrast = get_contrast_ratio(white_rgb, primary_rgb)
    dark_contrast = get_contrast_ratio(dark_rgb, primary_rgb)

    if white_contrast >= dark_contrast:
        return white_rgb, "#FFFFFF"
    return dark_rgb, "#12141A"


# Wrap text into lines that do not exceed max_width given a font
def wrap_text(text_to_wrap: str, font: ImageFont.FreeTypeFont, max_width: int, draw: ImageDraw.ImageDraw) -> List[str]:
    words = text_to_wrap.split()
    if not words:
        return []

    lines: List[str] = []
    current_line: List[str] = []

    for word in words:
        trial_line = " ".join(current_line + [word])
        bbox = draw.textbbox((0, 0), trial_line, font=font)
        line_width = bbox[2] - bbox[0]
        if line_width <= max_width:
            current_line.append(word)
        else:
            if current_line:
                lines.append(" ".join(current_line))
                current_line = [word]
            else:
                lines.append(word)
                current_line = []

    if current_line:
        lines.append(" ".join(current_line))

    return lines


# Render a stored generated image or the legacy branded-card specification.
def render_post_image(image_spec: Dict[str, Any], width_target: int = 1200) -> bytes:
    storage_key = (image_spec or {}).get("storage_key")
    if storage_key:
        from app.services.storage import get_storage_backend

        img = Image.open(io.BytesIO(get_storage_backend().get(storage_key))).convert("RGB")
        if width_target and img.width != width_target:
            target_h = max(1, round(img.height * (width_target / img.width)))
            img = img.resize((width_target, target_h), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    ensure_fonts_exist()

    # 1200 x 1200 pixels base canvas
    width = 1200
    height = 1200
    margin = 96
    max_content_width = width - (2 * margin)

    primary_hex = image_spec.get("brand_primary_hex") or "#0F172A"
    accent_hex = image_spec.get("brand_accent_hex") or "#38BDF8"
    headline = image_spec.get("headline") or "AutoPulse Industry Insights"
    brand_name = image_spec.get("brand_name") or "AutoPulse"

    primary_rgb = hex_to_rgb(primary_hex)
    accent_rgb = hex_to_rgb(accent_hex)
    text_rgb, _ = pick_optimal_text_color(primary_hex)

    # Accent bar color fallback if contrast against primary is below 3
    if get_contrast_ratio(accent_rgb, primary_rgb) < 3.0:
        bar_rgb = text_rgb
    else:
        bar_rgb = accent_rgb

    # Create solid background image
    img = Image.new("RGB", (width, height), color=primary_rgb)
    draw = ImageDraw.Draw(img)

    # Headline font sizing: starts large and shrinks until it fits max width and at most 7 lines
    headline_size = 80
    min_size = 36
    chosen_lines: List[str] = []
    chosen_font = get_display_font(headline_size)

    while headline_size >= min_size:
        test_font = get_display_font(headline_size)
        lines = wrap_text(headline, test_font, max_content_width, draw)
        if len(lines) <= 7:
            # Check individual line widths
            all_fit = True
            for l in lines:
                bbox = draw.textbbox((0, 0), l, font=test_font)
                if (bbox[2] - bbox[0]) > max_content_width:
                    all_fit = False
                    break
            if all_fit:
                chosen_lines = lines
                chosen_font = test_font
                break
        headline_size -= 2

    if not chosen_lines:
        chosen_font = get_display_font(min_size)
        chosen_lines = wrap_text(headline, chosen_font, max_content_width, draw)

    # Compute line height and total headline height
    line_spacing = int(chosen_font.size * 0.28)
    sample_bbox = draw.textbbox((0, 0), "Ajgq", font=chosen_font)
    single_line_h = sample_bbox[3] - sample_bbox[1]
    total_text_h = (len(chosen_lines) * single_line_h) + ((len(chosen_lines) - 1) * line_spacing)

    # Middle third placement: vertically centered around y=550 to 650
    # Middle third is y=400 to y=800
    headline_top_y = 600 - (total_text_h // 2)
    headline_top_y = max(380, min(520, headline_top_y))

    # Draw accent bar (120 x 10) above headline
    bar_w = 120
    bar_h = 10
    bar_y = headline_top_y - 48
    draw.rectangle([margin, bar_y, margin + bar_w, bar_y + bar_h], fill=bar_rgb)

    # Draw headline lines
    curr_y = headline_top_y
    for line in chosen_lines:
        draw.text((margin, curr_y), line, font=chosen_font, fill=text_rgb)
        curr_y += single_line_h + line_spacing

    # Bottom left brand section: thin rule and brand name
    brand_font = get_body_font(32)
    rule_y = height - margin - 60
    rule_rgb = text_rgb
    draw.line([(margin, rule_y), (margin + 240, rule_y)], fill=rule_rgb, width=2)

    brand_y = rule_y + 16
    draw.text((margin, brand_y), brand_name, font=brand_font, fill=text_rgb)

    # Resize to requested target width if not default 1200
    if width_target != 1200:
        img = img.resize((width_target, width_target), Image.Resampling.LANCZOS)

    # Export PNG bytes
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
