"""Zero-cost Pillow fallback card renderer using the user's stored brand colors."""

import io
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from PIL import Image, ImageDraw, ImageFont

from app.services.image_gen.config import BACKEND_DIR, GENERATED_IMAGES_DIR, OUTPUT_SIZE_PX

FONTS_DIR = BACKEND_DIR / "assets" / "fonts"
BOLD_FONT_PATH = FONTS_DIR / "BricolageGrotesque-Bold.ttf"
BODY_FONT_PATH = FONTS_DIR / "DMSans-Medium.ttf"

DEFAULT_NAVY = "#0F172A"
DEFAULT_CYAN = "#29B6F6"

JARGON_STRIP = {
    "orchestration", "inference", "latency", "throughput", "pipeline",
    "architecture", "scalable", "framework", "deterministic", "quantization",
    "embeddings", "infrastructure", "microservices", "kubernetes",
}


def _normalize_hex(val: Optional[str], default: str) -> str:
    s = (val or "").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", s):
        return s.upper()
    if re.fullmatch(r"#[0-9a-fA-F]{3}", s):
        return "#" + "".join(c * 2 for c in s[1:]).upper()
    return default


def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _is_dark(rgb: Tuple[int, int, int]) -> bool:
    r, g, b = rgb
    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    return luminance < 0.5


def _load_font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    if path.exists():
        return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def format_card_title(post_text: str, headline: Optional[str] = None) -> str:
    """Use headline or first line of post_text, strip jargon, trim to max 8 plain words."""
    raw = (headline or "").strip()
    if not raw:
        lines = [ln.strip() for ln in (post_text or "").splitlines() if ln.strip()]
        raw = lines[0] if lines else "Practical business insight"

    words = re.findall(r"[A-Za-z0-9'’-]+|[.,!?]", raw)
    # Remove jargon words while keeping punctuation attached cleanly
    cleaned_words: List[str] = []
    for w in raw.split():
        bare = re.sub(r"[^a-zA-Z]", "", w).lower()
        if bare in JARGON_STRIP:
            continue
        cleaned_words.append(w)

    if not cleaned_words:
        cleaned_words = raw.split()

    trimmed = cleaned_words[:8]
    title = " ".join(trimmed).rstrip(",;:")
    if title and title[0].islower():
        title = title[0].upper() + title[1:]
    return title or "Practical business insight"


def _wrap_lines(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int, max_lines: int = 3) -> Optional[List[str]]:
    words = text.split()
    if not words:
        return [""]
    lines: List[str] = []
    current = words[0]
    for w in words[1:]:
        candidate = f"{current} {w}"
        bbox = draw.textbbox((0, 0), candidate, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = w
            if len(lines) >= max_lines:
                return None
    lines.append(current)
    if len(lines) > max_lines:
        return None
    return lines


def draw_fallback_card(
    post_text: str,
    user_id: str,
    post_id: str,
    brand_details: Optional[Dict[str, Any]] = None,
    headline: Optional[str] = None,
    output_path: Optional[Path] = None,
) -> Path:
    """Draw a 1080x1080 branded fallback card using the user's stored brand colors."""
    brand = brand_details or {}
    primary_hex = _normalize_hex(brand.get("brand_primary_hex") or brand.get("primary_color"), DEFAULT_NAVY)
    accent_hex = _normalize_hex(brand.get("brand_accent_hex") or brand.get("accent_color"), DEFAULT_CYAN)

    bg_rgb = _hex_to_rgb(primary_hex)
    accent_rgb = _hex_to_rgb(accent_hex)
    dark_bg = _is_dark(bg_rgb)
    text_rgb = (248, 250, 252) if dark_bg else (15, 23, 42)
    muted_rgb = (148, 163, 184) if dark_bg else (71, 85, 105)
    rule_rgb = (51, 65, 85) if dark_bg else (203, 213, 225)

    img = Image.new("RGB", (OUTPUT_SIZE_PX, OUTPUT_SIZE_PX), bg_rgb)
    draw = ImageDraw.Draw(img)

    margin_x = 96
    max_text_w = OUTPUT_SIZE_PX - 2 * margin_x

    # Short accent bar above the title
    bar_y = 220
    draw.rectangle([margin_x, bar_y, margin_x + 96, bar_y + 10], fill=accent_rgb)

    # Auto-fit bold title (up to 3 lines, inside margins)
    title = format_card_title(post_text, headline=headline)
    chosen_font = _load_font(BOLD_FONT_PATH, 48)
    chosen_lines = [title]
    for sz in range(78, 34, -2):
        fnt = _load_font(BOLD_FONT_PATH, sz)
        wrapped = _wrap_lines(draw, title, fnt, max_text_w, max_lines=3)
        if wrapped is not None:
            chosen_font = fnt
            chosen_lines = wrapped
            break

    y = bar_y + 44
    line_gap = 18
    for ln in chosen_lines:
        draw.text((margin_x, y), ln, font=chosen_font, fill=text_rgb)
        bbox = draw.textbbox((margin_x, y), ln, font=chosen_font)
        y = bbox[3] + line_gap

    # Thin line near the bottom + footer (never write AutoPulse unless it's user's own business)
    biz_name = (brand.get("brand_name") or brand.get("business_name") or "").strip()
    if biz_name.lower() == "not provided":
        biz_name = ""
    domain = (brand.get("website_domain") or brand.get("domain") or "").strip()

    footer_parts = [p for p in (biz_name, domain) if p]
    if footer_parts:
        rule_y = OUTPUT_SIZE_PX - 160
        draw.line([(margin_x, rule_y), (OUTPUT_SIZE_PX - margin_x, rule_y)], fill=rule_rgb, width=2)
        footer_text = "  •  ".join(footer_parts)
        footer_font = _load_font(BODY_FONT_PATH, 28)
        draw.text((margin_x, rule_y + 28), footer_text, font=footer_font, fill=muted_rgb)

    if output_path is None:
        GENERATED_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        safe_post = re.sub(r"[^a-zA-Z0-9_-]", "_", str(post_id or "card"))[:48]
        output_path = GENERATED_IMAGES_DIR / f"fallback_{safe_post}.png"
    else:
        output_path.parent.mkdir(parents=True, exist_ok=True)

    img.save(output_path, format="PNG")
    return output_path
