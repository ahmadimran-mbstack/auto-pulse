"""Phase D & Phase F: Pillow footer overlay (logo, domain, hook) and free code checks."""

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from PIL import Image, ImageDraw, ImageStat

from app.services.image_gen.config import OUTPUT_SIZE_PX
from app.services.image_gen.fallback_card import (
    BODY_FONT_PATH,
    BOLD_FONT_PATH,
    DEFAULT_CYAN,
    DEFAULT_NAVY,
    _hex_to_rgb,
    _is_dark,
    _load_font,
    _normalize_hex,
    format_card_title,
)


def post_mentions_business(post_text: str, brand_details: Optional[Dict[str, Any]] = None) -> bool:
    """Return True only when the post actually mentions a business or stored brand/domain."""
    brand = brand_details or {}
    biz_name = (brand.get("brand_name") or brand.get("business_name") or "").strip()
    domain = (brand.get("website_domain") or brand.get("domain") or "").strip()
    lower = (post_text or "").lower()

    if biz_name and biz_name.lower() != "not provided":
        if biz_name.lower() in lower:
            return True
    if domain and domain.lower() in lower:
        return True
    # Also check explicit business self-reference cues when brand details are stored
    if (biz_name and biz_name.lower() != "not provided") or domain:
        if re.search(r"\b(our business|our company|our shop|our team|we help|visit us)\b", lower):
            return True
    return False


def apply_footer_overlay(
    raw_image_path: Path,
    output_path: Path,
    post_text: str,
    brand_details: Optional[Dict[str, Any]] = None,
    headline: Optional[str] = None,
) -> Dict[str, Any]:
    """Resize raw AI image to 1080x1080 and draw code-rendered footer band.

    Returns metadata dict: {output_path, drew_logo, drew_domain, drew_business_name, hook_line}.
    """
    brand = brand_details or {}
    img = Image.open(raw_image_path).convert("RGB")
    if img.size != (OUTPUT_SIZE_PX, OUTPUT_SIZE_PX):
        img = img.resize((OUTPUT_SIZE_PX, OUTPUT_SIZE_PX), Image.Resampling.LANCZOS)

    primary_hex = _normalize_hex(brand.get("brand_primary_hex") or brand.get("primary_color"), DEFAULT_NAVY)
    accent_hex = _normalize_hex(brand.get("brand_accent_hex") or brand.get("accent_color"), DEFAULT_CYAN)
    band_rgb = _hex_to_rgb(primary_hex)
    accent_rgb = _hex_to_rgb(accent_hex)
    dark_band = _is_dark(band_rgb)
    text_rgb = (248, 250, 252) if dark_band else (15, 23, 42)
    muted_rgb = (203, 213, 225) if dark_band else (71, 85, 105)

    band_h = 190
    band_top = OUTPUT_SIZE_PX - band_h

    draw = ImageDraw.Draw(img)
    draw.rectangle([0, band_top, OUTPUT_SIZE_PX, OUTPUT_SIZE_PX], fill=band_rgb)
    draw.rectangle([0, band_top, OUTPUT_SIZE_PX, band_top + 6], fill=accent_rgb)

    margin_x = 48
    hook_line = format_card_title(post_text, headline=headline)
    hook_font = _load_font(BOLD_FONT_PATH, 38)
    draw.text((margin_x, band_top + 28), hook_line, font=hook_font, fill=text_rgb)

    include_biz = post_mentions_business(post_text, brand)
    biz_name = (brand.get("brand_name") or brand.get("business_name") or "").strip() if include_biz else ""
    if biz_name.lower() == "not provided":
        biz_name = ""
    domain = (brand.get("website_domain") or brand.get("domain") or "").strip() if include_biz else ""

    drew_logo = False
    logo_x = margin_x
    meta_y = band_top + 104
    logo_path_str = (brand.get("logo_path") or "").strip() if include_biz else ""
    if logo_path_str and Path(logo_path_str).exists():
        try:
            logo_img = Image.open(logo_path_str).convert("RGBA")
            logo_img.thumbnail((48, 48), Image.Resampling.LANCZOS)
            img.paste(logo_img, (logo_x, meta_y - 4), logo_img)
            logo_x += logo_img.width + 16
            drew_logo = True
        except Exception:
            drew_logo = False

    meta_parts = [p for p in (biz_name, domain) if p]
    if meta_parts:
        meta_font = _load_font(BODY_FONT_PATH, 26)
        draw.text((logo_x, meta_y), "  •  ".join(meta_parts), font=meta_font, fill=muted_rgb)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path, format="PNG")

    return {
        "output_path": str(output_path),
        "drew_logo": drew_logo,
        "drew_domain": bool(domain),
        "drew_business_name": bool(biz_name),
        "hook_line": hook_line,
    }


def run_free_image_checks(
    image_path: str,
    expect_logo: bool = False,
    expect_domain: bool = False,
    overlay_meta: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, Optional[str]]:
    """Phase F: Free deterministic code checks (no vision LLM).

    Checks:
    1. File exists and is readable.
    2. Size is exactly 1080x1080.
    3. Image is not blank or a single solid color.
    4. Logo and domain are present when expected.
    """
    p = Path(image_path)
    if not p.exists() or p.stat().st_size == 0:
        return False, "image_file_missing"

    try:
        img = Image.open(p).convert("RGB")
    except Exception:
        return False, "image_unreadable"

    if img.size != (OUTPUT_SIZE_PX, OUTPUT_SIZE_PX):
        return False, f"wrong_size_{img.size[0]}x{img.size[1]}"

    # Check top illustration area (above footer band) is not blank / single color
    top_crop = img.crop((0, 0, OUTPUT_SIZE_PX, OUTPUT_SIZE_PX - 190))
    stat = ImageStat.Stat(top_crop)
    if max(stat.stddev) < 2.0:
        return False, "blank_or_single_color"

    meta = overlay_meta or {}
    if expect_logo and not meta.get("drew_logo"):
        return False, "missing_expected_logo"
    if expect_domain and not meta.get("drew_domain"):
        return False, "missing_expected_domain"

    # TODO(vision-check): Optional future vision LLM quality check hook goes here.
    return True, None


def run_illustration_checks(image_path: str, expected_size: int = 1024) -> Tuple[bool, Optional[str]]:
    """Part 4 free checks for AI illustration: exists, size, not blank, clear background, dark edges."""
    p = Path(image_path)
    if not p.exists() or p.stat().st_size < 1024:
        return False, "illustration_missing_or_empty"
    try:
        with Image.open(p) as raw:
            rgba = raw.convert("RGBA")
    except Exception as exc:
        return False, f"illustration_corrupt: {exc}"

    w, h = rgba.size
    if w != expected_size or h != expected_size:
        return False, f"illustration_wrong_size: {w}x{h}"

    rgb = rgba.convert("RGB")
    stat = ImageStat.Stat(rgb)
    if max(stat.stddev) < 3.0:
        return False, "illustration_blank"

    # Downsample to 128x128 for fast pixel/edge checks
    small = rgba.resize((128, 128), Image.Resampling.BILINEAR)
    px = small.load()
    edge_total = 0
    edge_dark = 0
    for y in range(128):
        for x in range(128):
            r, g, b, a = px[x, y]
            luma = 0.299 * r + 0.587 * g + 0.114 * b
            is_dark = a < 25 or luma < 40
            if x < 6 or x >= 122 or y < 6 or y >= 122:
                edge_total += 1
                if is_dark:
                    edge_dark += 1

    corner_background = 0
    for x, y in ((2, 2), (125, 2), (2, 125), (125, 125)):
        r, g, b, a = px[x, y]
        if a < 25 or (0.299 * r + 0.587 * g + 0.114 * b) < 40:
            corner_background += 1

    edge_dark_ratio = edge_dark / max(1, edge_total)
    # The background must blend into the dark layout: at least 3 corners and 85% of
    # edges must be transparent or dark. Area ratios are deliberately not used: a
    # full-frame character legitimately covers most of the canvas.
    if corner_background < 3:
        return False, f"illustration_background_not_clear ({corner_background}/4 corners)"
    if edge_dark_ratio < 0.85:
        return False, f"illustration_edges_not_dark ({edge_dark_ratio:.2f})"
    return True, None
