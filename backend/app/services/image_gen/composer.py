"""Pillow 1080x1080 brand-kit layout composer for AutoPulse post images."""

import hashlib
import io
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from app.services.image_gen.brand_kit import DEFAULT_PRIMARY_HEX, lighten_hex, normalize_hex
from app.services.image_gen.config import OUTPUT_SIZE_PX
from app.services.image_gen.fallback_card import draw_fallback_card

logger = logging.getLogger(__name__)

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
FONTS_DIR = ASSETS_DIR / "fonts"
ICONS_DIR = ASSETS_DIR / "icons"

FONT_HEAVY_PATH = FONTS_DIR / "Poppins-ExtraBold.ttf"
FONT_MEDIUM_PATH = FONTS_DIR / "Poppins-Medium.ttf"

ALLOWED_ICONS: Tuple[str, ...] = (
    "megaphone", "trending-up", "bar-chart", "target", "shield-check", "clock",
    "users", "handshake", "lightbulb", "search", "rocket", "calendar",
    "message-circle", "mail", "phone", "globe", "star", "heart",
    "lock", "zap", "settings", "check-circle", "file-text", "link",
    "award", "briefcase", "thumbs-up", "eye", "layers", "compass",
    "bell", "bookmark", "cpu", "database", "dollar-sign", "filter",
    "flag", "key", "send", "sparkles",
)
DEFAULT_ICON = "check-circle"

SAFE_MARGIN = 60
RIGHT_TEXT_MAX_X = 640
CHARACTER_HEADLINE_ZONE = (SAFE_MARGIN, 182, 610, 920)
CHARACTER_ILLUSTRATION_ZONE = (645, 220, 1025, 920)
BRAND_LOGO_ZONE = (SAFE_MARGIN, 54, 280, 126)
BRAND_DOMAIN_ZONE = (0, 972, OUTPUT_SIZE_PX, 1026)


def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    c = normalize_hex(hex_color) or DEFAULT_PRIMARY_HEX
    return (int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16))


def _rgb_to_hex(rgb: Tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def _darken_rgb(rgb: Tuple[int, int, int], factor: float = 0.55) -> Tuple[int, int, int]:
    return (
        max(0, int(round(rgb[0] * (1.0 - factor)))),
        max(0, int(round(rgb[1] * (1.0 - factor)))),
        max(0, int(round(rgb[2] * (1.0 - factor)))),
    )


def _lighten_rgb(rgb: Tuple[int, int, int], factor: float = 0.35) -> Tuple[int, int, int]:
    return (
        min(255, int(round(rgb[0] + (255 - rgb[0]) * factor))),
        min(255, int(round(rgb[1] + (255 - rgb[1]) * factor))),
        min(255, int(round(rgb[2] + (255 - rgb[2]) * factor))),
    )


def _relative_luminance(rgb: Tuple[int, int, int]) -> float:
    def _chan(v: int) -> float:
        s = v / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _chan(rgb[0]) + 0.7152 * _chan(rgb[1]) + 0.0722 * _chan(rgb[2])


def contrast_ratio_on_black(hex_color: str) -> float:
    """Return WCAG contrast ratio of hex_color against pure black (#000000)."""
    lum = _relative_luminance(_hex_to_rgb(hex_color))
    return (lum + 0.05) / 0.05


def ensure_contrast_on_black(hex_color: str, min_ratio: float = 4.5) -> str:
    """Lighten hex_color in small steps until WCAG contrast against #000000 is >= min_ratio."""
    rgb = _hex_to_rgb(hex_color)
    for step in range(55):
        candidate = _rgb_to_hex(rgb)
        if contrast_ratio_on_black(candidate) >= min_ratio:
            return candidate
        rgb = _lighten_rgb(rgb, factor=0.05)
    return _rgb_to_hex(rgb)


def has_latin_glyph_coverage(text: str) -> bool:
    """Return False if text contains non-Latin scripts (e.g. Urdu/Arabic/CJK) our bundled font cannot draw."""
    allowed_extra = set(" \t\n\r.,!?;:'\"-–—()[]{}/@#$%&*+=<>|~`^\\")
    allowed_punct_ranges = ((0x2000, 0x206F), (0x2190, 0x21FF))
    for ch in text or "":
        if ch in allowed_extra:
            continue
        cp = ord(ch)
        if cp <= 0x024F:  # Basic Latin + Latin-1 Supplement + Latin Extended-A/B
            continue
        if any(lo <= cp <= hi for lo, hi in allowed_punct_ranges):
            continue
        return False
    return True


def _load_font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    if path.exists():
        return ImageFont.truetype(str(path), size=size)
    # Fallback to Windows Arial if bundled font missing
    fallback = Path("C:/Windows/Fonts/arialbd.ttf" if "ExtraBold" in path.name else "C:/Windows/Fonts/arial.ttf")
    if fallback.exists():
        return ImageFont.truetype(str(fallback), size=size)
    return ImageFont.load_default()  # type: ignore[return-value]


def _draw_gradient_polygon(
    canvas: Image.Image,
    pts: Sequence[Tuple[int, int]],
    c1: Tuple[int, int, int],
    c2: Tuple[int, int, int],
) -> None:
    """Draw a polygon filled with a smooth linear gradient from c1 to c2."""
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    min_x, max_x = max(0, min(xs)), min(canvas.width, max(xs))
    min_y, max_y = max(0, min(ys)), min(canvas.height, max(ys))
    w, h = max(1, max_x - min_x), max(1, max_y - min_y)

    mask = Image.new("L", (w, h), 0)
    mdraw = ImageDraw.Draw(mask)
    local_pts = [(x - min_x, y - min_y) for x, y in pts]
    mdraw.polygon(local_pts, fill=255)

    grad = Image.new("RGBA", (w, h))
    gdraw = ImageDraw.Draw(grad)
    denom = max(1, w + h)
    for y in range(h):
        t = y / max(1, h - 1)
        r = int(round(c1[0] * (1 - t) + c2[0] * t))
        g = int(round(c1[1] * (1 - t) + c2[1] * t))
        b = int(round(c1[2] * (1 - t) + c2[2] * t))
        gdraw.line([(0, y), (w, y)], fill=(r, g, b, 255))
    grad.putalpha(mask)
    canvas.alpha_composite(grad, (min_x, min_y))


CORNER_STYLES: Tuple[str, ...] = (
    "angular_shards",
    "glow_blobs",
    "line_brackets",
    "dot_grid",
    "diagonal_stripes",
    "rounded_arcs",
    "layered_chevrons",
)
_LAST_CORNER_STYLE_BY_USER: Dict[str, str] = {}


def select_corner_style(
    post_id: str,
    user_id: str = "default",
    previous_style: Optional[str] = None,
) -> str:
    """Deterministically pick one of 7 corner styles per post_id without repeating previous_style."""
    prev = previous_style if previous_style is not None else _LAST_CORNER_STYLE_BY_USER.get(user_id)
    candidates = [s for s in CORNER_STYLES if s != prev] or list(CORNER_STYLES)
    digest = hashlib.sha256(str(post_id or "default").encode("utf-8")).hexdigest()
    chosen = candidates[int(digest[:8], 16) % len(candidates)]
    _LAST_CORNER_STYLE_BY_USER[user_id] = chosen
    return chosen


def _draw_corner_shards(
    canvas: Image.Image,
    primary_rgb: Tuple[int, int, int],
    secondary_rgb: Optional[Tuple[int, int, int]] = None,
) -> None:
    """Draw low-poly angular shards in top-right and bottom-left corners only."""
    dark = _darken_rgb(primary_rgb, 0.58)
    mid = primary_rgb
    bright = secondary_rgb or _lighten_rgb(primary_rgb, 0.25)

    # Top-right corner shards (never touching headline area below y=220 or left of x=820)
    _draw_gradient_polygon(canvas, [(890, 0), (1080, 0), (1080, 210)], dark, mid)
    _draw_gradient_polygon(canvas, [(840, 95), (1005, 0), (960, 145)], mid, bright)
    _draw_gradient_polygon(canvas, [(960, 145), (1080, 85), (1080, 225)], dark, bright)

    # Bottom-left corner shards (kept in x<=220, y>=870)
    _draw_gradient_polygon(canvas, [(0, 880), (140, 1080), (0, 1080)], mid, dark)
    _draw_gradient_polygon(canvas, [(0, 950), (195, 1080), (85, 920)], bright, mid)
    _draw_gradient_polygon(canvas, [(75, 1015), (225, 1080), (125, 1080)], dark, bright)


def _draw_corners(
    canvas: Image.Image,
    style: str,
    primary_rgb: Tuple[int, int, int],
    secondary_rgb: Tuple[int, int, int],
) -> None:
    """Draw one of 7 distinct corner accents in brand primary/secondary colors."""
    if style == "angular_shards":
        _draw_corner_shards(canvas, primary_rgb, secondary_rgb)
        return

    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)

    if style == "glow_blobs":
        odraw.ellipse([860, -90, 1170, 220], fill=primary_rgb + (135,))
        odraw.ellipse([930, -30, 1140, 160], fill=secondary_rgb + (145,))
        odraw.ellipse([-90, 860, 220, 1170], fill=primary_rgb + (135,))
        odraw.ellipse([-30, 920, 160, 1130], fill=secondary_rgb + (145,))
        overlay = overlay.filter(ImageFilter.GaussianBlur(22))
        canvas.alpha_composite(overlay)
        return

    if style == "line_brackets":
        odraw.line([(900, 36), (1044, 36), (1044, 180)], fill=primary_rgb + (235,), width=6)
        odraw.line([(940, 60), (1020, 60), (1020, 140)], fill=secondary_rgb + (200,), width=3)
        odraw.line([(36, 900), (36, 1044), (180, 1044)], fill=primary_rgb + (235,), width=6)
        odraw.line([(60, 940), (60, 1020), (140, 1020)], fill=secondary_rgb + (200,), width=3)
    elif style == "dot_grid":
        for row in range(4):
            for col in range(4):
                if row + col > 4:
                    continue
                alpha = max(70, 230 - (row + col) * 35)
                col_rgb = primary_rgb if (row + col) % 2 == 0 else secondary_rgb
                rx = 1044 - col * 34
                ry = 36 + row * 34
                odraw.ellipse([rx - 6, ry - 6, rx + 6, ry + 6], fill=col_rgb + (alpha,))
                lx = 36 + col * 34
                ly = 1044 - row * 34
                odraw.ellipse([lx - 6, ly - 6, lx + 6, ly + 6], fill=col_rgb + (alpha,))
    elif style == "diagonal_stripes":
        for idx, offset in enumerate((0, 46, 92)):
            c = primary_rgb if idx % 2 == 0 else secondary_rgb
            a = 210 - idx * 35
            odraw.polygon([(920 + offset, 0), (948 + offset, 0), (1080, 132 - offset), (1080, 160 - offset)], fill=c + (a,))
            odraw.polygon([(0, 920 + offset), (0, 948 + offset), (132 - offset, 1080), (160 - offset, 1080)], fill=c + (a,))
    elif style == "rounded_arcs":
        for idx, r in enumerate((195, 145, 95)):
            c = primary_rgb if idx % 2 == 0 else secondary_rgb
            w = 7 - idx * 2
            odraw.arc([1080 - r, -r, 1080 + r, r], start=90, end=180, fill=c + (225,), width=w)
            odraw.arc([-r, 1080 - r, r, 1080 + r], start=270, end=360, fill=c + (225,), width=w)
    else:  # layered_chevrons
        for idx, step in enumerate((0, 38, 76)):
            c = primary_rgb if idx % 2 == 0 else secondary_rgb
            a = 230 - idx * 35
            odraw.line([(915 + step, 24), (1056, 24), (1056, 165 - step)], fill=c + (a,), width=6 - idx)
            odraw.line([(24, 915 + step), (24, 1056), (165 - step, 1056)], fill=c + (a,), width=6 - idx)

    canvas.alpha_composite(overlay)


def _load_tinted_icon(icon_name: str, size_px: int, tint_rgb: Tuple[int, int, int]) -> Image.Image:
    name = icon_name if icon_name in ALLOWED_ICONS else DEFAULT_ICON
    icon_path = ICONS_DIR / f"{name}.png"
    if not icon_path.exists():
        icon_path = ICONS_DIR / f"{DEFAULT_ICON}.png"
    with Image.open(icon_path) as raw:
        rgba = raw.convert("RGBA").resize((size_px, size_px), Image.Resampling.LANCZOS)
    alpha = rgba.getchannel("A")
    tinted = Image.new("RGBA", (size_px, size_px), tint_rgb + (255,))
    tinted.putalpha(alpha)
    return tinted


def _wrap_headline_tokens(
    draw: ImageDraw.ImageDraw,
    words: List[str],
    font: ImageFont.FreeTypeFont,
    max_width: int,
) -> List[List[int]]:
    """Wrap word indices into lines fitting max_width."""
    lines: List[List[int]] = []
    cur: List[int] = []
    for idx, w in enumerate(words):
        test_str = " ".join(words[i] for i in cur + [idx])
        bbox = draw.textbbox((0, 0), test_str, font=font)
        if cur and (bbox[2] - bbox[0]) > max_width:
            lines.append(cur)
            cur = [idx]
        else:
            cur.append(idx)
    if cur:
        lines.append(cur)
    return lines


def _find_highlight_indices(words: List[str], highlight_phrase: str) -> set[int]:
    """Find word indices in `words` matching the contiguous highlight phrase (case-insensitive)."""
    h_words = [re_w.strip(".,!?;:'\"") for re_w in (highlight_phrase or "").split() if re_w.strip()]
    if not h_words:
        return set()
    clean_words = [w.strip(".,!?;:'\"").lower() for w in words]
    h_lower = [w.lower() for w in h_words]
    n = len(h_lower)
    for i in range(len(clean_words) - n + 1):
        if clean_words[i : i + n] == h_lower:
            return set(range(i, i + n))
    # Fallback: match individual words if phrase didn't match contiguously
    h_set = set(h_lower)
    return {i for i, cw in enumerate(clean_words) if cw in h_set}


def _wrap_plain_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
    max_lines: int = 2,
) -> List[str]:
    words = (text or "").split()
    lines: List[str] = []
    cur: List[str] = []
    for w in words:
        cand = " ".join(cur + [w])
        bbox = draw.textbbox((0, 0), cand, font=font)
        if cur and (bbox[2] - bbox[0]) > max_width:
            lines.append(" ".join(cur))
            cur = [w]
            if len(lines) >= max_lines:
                break
        else:
            cur.append(w)
    if cur and len(lines) < max_lines:
        lines.append(" ".join(cur))
    return lines[:max_lines]


def _paste_illustration(canvas: Image.Image, illustration_path: str, box: Tuple[int, int, int, int]) -> bool:
    """Place illustration into `box` (x1, y1, x2, y2). Uses screen blend if opaque black bg."""
    p = Path(illustration_path)
    if not p.exists():
        return False
    try:
        with Image.open(p) as raw:
            ill = raw.convert("RGBA")
        bw = box[2] - box[0]
        bh = box[3] - box[1]
        scale = min(bw / max(1, ill.width), bh / max(1, ill.height))
        nw = max(1, int(round(ill.width * scale)))
        nh = max(1, int(round(ill.height * scale)))
        ill = ill.resize((nw, nh), Image.Resampling.LANCZOS)
        dx = box[0] + (bw - nw) // 2
        dy = box[1] + (bh - nh) // 2

        alpha = ill.getchannel("A")
        extrema = alpha.getextrema()
        has_transparency = extrema[0] < 245

        if has_transparency:
            canvas.alpha_composite(ill, (dx, dy))
        else:
            # Pure black background disappears cleanly when screened onto #000000 right region
            region = canvas.crop((dx, dy, dx + nw, dy + nh)).convert("RGB")
            blended = ImageChops.screen(region, ill.convert("RGB")).convert("RGBA")
            canvas.paste(blended, (dx, dy))
        return True
    except Exception as exc:
        logger.warning(f"Failed to composite illustration {illustration_path}: {exc}")
        return False


def _clean_punctuation_spaces(text: str) -> str:
    """Remove stray spaces before punctuation (e.g. 'Voice ?' -> 'Voice?')."""
    cleaned = " ".join((text or "").split())
    return re.sub(r"\s+([?!.,:;])", r"\1", cleaned)


def compose_post_image(
    content: Dict[str, Any],
    brand_kit: Dict[str, Any],
    illustration_path: Optional[str] = None,
    output_path: Optional[str | Path] = None,
    character_layout: bool = False,
) -> bytes:
    """Compose a 1080x1080 brand-styled LinkedIn post PNG and return PNG bytes."""
    headline = _clean_punctuation_spaces(str(content.get("headline") or ""))
    highlight = _clean_punctuation_spaces(str(content.get("highlight") or ""))
    bullets = list(content.get("bullets") or [])
    if not bullets:
        from app.services.image_gen.content_extractor import build_fallback_bullets
        bullets = build_fallback_bullets(str(content.get("post_text") or headline), max_items=3)

    brand_name = str(brand_kit.get("brand_name") or "").strip()
    if brand_name.lower() in {"ai", "autopulse", "not provided", "none"}:
        # Never show AutoPulse unless it's explicitly the user's own brand
        if brand_name.lower() != "autopulse" or not brand_kit.get("allow_autopulse"):
            brand_name = ""

    domain = str(brand_kit.get("domain") or "").strip()
    logo_path = brand_kit.get("logo_path")
    primary_hex = normalize_hex(brand_kit.get("primary")) or DEFAULT_PRIMARY_HEX
    primary_rgb = _hex_to_rgb(primary_hex)
    secondary_hex = normalize_hex(brand_kit.get("secondary")) or lighten_hex(primary_hex, 0.25)
    secondary_rgb = _hex_to_rgb(secondary_hex)
    text_accent_hex = ensure_contrast_on_black(
        secondary_hex,
        min_ratio=4.5,
    )
    text_accent_rgb = _hex_to_rgb(text_accent_hex)

    # Check Latin glyph coverage; if unsupported (e.g. Urdu), fall back to legacy card
    all_text = " ".join([headline, brand_name, domain] + [str(b.get("text") or "") for b in bullets if isinstance(b, dict)])
    if not has_latin_glyph_coverage(all_text):
        fallback_p = draw_fallback_card(
            post_text=headline,
            user_id=str(brand_kit.get("user_id") or "user"),
            post_id=str(brand_kit.get("post_id") or "fallback"),
            brand_details={"brand_name": brand_name, "brand_primary_hex": primary_hex, "brand_accent_hex": text_accent_hex},
            headline=headline,
        )
        png_bytes = Path(fallback_p).read_bytes()
        if output_path:
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            Path(output_path).write_bytes(png_bytes)
        return png_bytes

    canvas = Image.new("RGBA", (OUTPUT_SIZE_PX, OUTPUT_SIZE_PX), (0, 0, 0, 255))
    draw = ImageDraw.Draw(canvas)

    # 1. Corner accents (1 of 7 distinct styles per post_id, never repeating previous user style)
    corner_style = str(
        brand_kit.get("corner_style")
        or select_corner_style(
            post_id=str(brand_kit.get("post_id") or headline or "default"),
            user_id=str(brand_kit.get("user_id") or "default"),
            previous_style=brand_kit.get("previous_corner_style"),
        )
    )
    _draw_corners(canvas, corner_style, primary_rgb, secondary_rgb)

    # 2. Header: logo (max 72px high) + brand name
    header_x, header_y = BRAND_LOGO_ZONE[:2]
    logo_drawn = False
    if logo_path and Path(logo_path).exists():
        try:
            with Image.open(logo_path) as raw_logo:
                logo_img = raw_logo.convert("RGBA")
            logo_max_h = BRAND_LOGO_ZONE[3] - BRAND_LOGO_ZONE[1]
            logo_max_w = BRAND_LOGO_ZONE[2] - BRAND_LOGO_ZONE[0]
            scale = min(logo_max_h / max(1, logo_img.height), logo_max_w / max(1, logo_img.width))
            lw = max(1, int(round(logo_img.width * scale)))
            lh = max(1, int(round(logo_img.height * scale)))
            logo_img = logo_img.resize((lw, lh), Image.Resampling.LANCZOS)
            canvas.alpha_composite(logo_img, (header_x, header_y + (logo_max_h - lh) // 2))
            header_x += lw + 18
            logo_drawn = True
        except Exception as exc:
            logger.warning(f"Could not render brand logo {logo_path}: {exc}")

    if brand_name:
        brand_font = _load_font(FONT_HEAVY_PATH, 40 if logo_drawn else 44)
        bbox = draw.textbbox((0, 0), brand_name, font=brand_font)
        bh = bbox[3] - bbox[1]
        logo_max_h = BRAND_LOGO_ZONE[3] - BRAND_LOGO_ZONE[1]
        draw.text((header_x, header_y + (logo_max_h - bh) // 2 - bbox[1]), brand_name, font=brand_font, fill=(255, 255, 255, 255))

    # 3. Headline (auto-fit 92px down to 56px, max 4 lines; no reserved header space if logo & brand_name absent)
    has_header = logo_drawn or bool(brand_name)
    is_headline_only = len(bullets) == 0
    if has_header:
        headline_y = 280 if is_headline_only else 182
    else:
        headline_y = 160 if is_headline_only else 78
    headline_max_w = (
        CHARACTER_HEADLINE_ZONE[2] - CHARACTER_HEADLINE_ZONE[0]
        if character_layout
        else 960
    )
    words = headline.split()
    hi_indices = _find_highlight_indices(words, highlight)

    chosen_font = _load_font(FONT_HEAVY_PATH, 56)
    wrapped_lines: List[List[int]] = []
    start_size = 96 if is_headline_only else 90
    min_size = 56
    for sz in range(start_size, min_size - 1, -4):
        fnt = _load_font(FONT_HEAVY_PATH, sz)
        lines = _wrap_headline_tokens(draw, words, fnt, headline_max_w)
        if len(lines) <= 4:
            chosen_font = fnt
            wrapped_lines = lines
            break
    else:
        wrapped_lines = _wrap_headline_tokens(draw, words, chosen_font, headline_max_w)[:4]

    line_bbox = draw.textbbox((0, 0), "Ag", font=chosen_font)
    line_h = int((line_bbox[3] - line_bbox[1]) * 1.18)
    cur_y = headline_y
    for line_idx_list in wrapped_lines:
        cur_x = SAFE_MARGIN
        for w_idx in line_idx_list:
            word_txt = words[w_idx] + " "
            fill_col = text_accent_rgb + (255,) if w_idx in hi_indices else (255, 255, 255, 255)
            draw.text((cur_x, cur_y), word_txt, font=chosen_font, fill=fill_col)
            wb = draw.textbbox((0, 0), word_txt, font=chosen_font)
            cur_x += wb[2] - wb[0]
        cur_y += line_h

    # 4. Bullets (no underline bar under headline; cap at 3 bullets if headline took 4 lines)
    max_bullets = 3 if len(wrapped_lines) >= 4 else 4
    active_bullets = [
        {
            "icon": b.get("icon") or DEFAULT_ICON,
            "text": _clean_punctuation_spaces(str(b.get("text") or "")),
        }
        for b in bullets[:max_bullets]
        if isinstance(b, dict) and str(b.get("text") or "").strip()
    ]

    bottom_limit = 935 if domain else 995
    if active_bullets:
        row_start_y = cur_y + 30
        avail_h = bottom_limit - row_start_y
        n_rows = len(active_bullets)
        circle_sz = 104 if n_rows <= 3 else 88
        row_step = min(132, max(circle_sz + 16, avail_h // max(1, n_rows)))
        bullet_font = _load_font(FONT_MEDIUM_PATH, 34 if n_rows <= 3 else 30)
        text_x = SAFE_MARGIN + circle_sz + 24
        text_max_w = max(200, RIGHT_TEXT_MAX_X - text_x)

        ring_fill = _darken_rgb(primary_rgb, 0.78) + (255,)
        for i, b in enumerate(active_bullets):
            cy = row_start_y + i * row_step
            cx = SAFE_MARGIN
            # Circle ring + dark brand fill
            draw.ellipse([cx, cy, cx + circle_sz, cy + circle_sz], fill=ring_fill, outline=primary_rgb + (255,), width=4)
            # Brand-tinted icon centered inside circle
            icon_sz = int(circle_sz * 0.52)
            icon_img = _load_tinted_icon(str(b.get("icon") or DEFAULT_ICON), icon_sz, text_accent_rgb)
            canvas.alpha_composite(icon_img, (cx + (circle_sz - icon_sz) // 2, cy + (circle_sz - icon_sz) // 2))

            # Bullet text (max 2 lines)
            b_lines = _wrap_plain_lines(draw, str(b.get("text") or ""), bullet_font, text_max_w, max_lines=2)
            b_lh = 40 if n_rows <= 3 else 35
            total_th = len(b_lines) * b_lh
            ty = cy + (circle_sz - total_th) // 2 - 4
            for bl in b_lines:
                draw.text((text_x, ty), bl, font=bullet_font, fill=(245, 247, 250, 255))
                ty += b_lh

    # 5. Illustration (layout a) or large icon fallback (layout b)
    ill_bottom = 915 if domain else 975
    ill_box = (
        CHARACTER_ILLUSTRATION_ZONE
        if character_layout
        else (615, max(cur_y + 18, 410 if has_header else 330), 1035, ill_bottom)
    )
    pasted = False
    if illustration_path:
        pasted = _paste_illustration(canvas, illustration_path, ill_box)

    if not pasted and active_bullets:
        # Layout (b): no illustration -> draw first bullet's icon large in right area
        first_icon = str(active_bullets[0].get("icon") or DEFAULT_ICON)
        ix_center = (ill_box[0] + ill_box[2]) // 2
        iy_center = (ill_box[1] + ill_box[3]) // 2
        outer_r = 135
        ring_fill = _darken_rgb(primary_rgb, 0.80) + (255,)
        draw.ellipse(
            [ix_center - outer_r, iy_center - outer_r, ix_center + outer_r, iy_center + outer_r],
            fill=ring_fill,
            outline=primary_rgb + (255,),
            width=6,
        )
        inner_r = 112
        draw.ellipse(
            [ix_center - inner_r, iy_center - inner_r, ix_center + inner_r, iy_center + inner_r],
            outline=_lighten_rgb(primary_rgb, 0.25) + (180,),
            width=2,
        )
        big_icon = _load_tinted_icon(first_icon, 148, text_accent_rgb)
        canvas.alpha_composite(big_icon, (ix_center - 74, iy_center - 74))

    # 6. Footer pill (only when domain is present)
    if domain:
        pill_font = _load_font(FONT_MEDIUM_PATH, 26)
        dbbox = draw.textbbox((0, 0), domain, font=pill_font)
        dw = dbbox[2] - dbbox[0]
        dh = dbbox[3] - dbbox[1]
        pill_w = max(240, dw + 84)
        pill_h = 54
        px1 = (OUTPUT_SIZE_PX - pill_w) // 2
        py1 = BRAND_DOMAIN_ZONE[1]
        px2 = px1 + pill_w
        py2 = py1 + pill_h
        draw.rounded_rectangle([px1, py1, px2, py2], radius=pill_h // 2, fill=(8, 12, 20, 255), outline=primary_rgb + (255,), width=3)
        draw.text((px1 + (pill_w - dw) // 2, py1 + (pill_h - dh) // 2 - dbbox[1]), domain, font=pill_font, fill=(255, 255, 255, 255))

    out_rgb = canvas.convert("RGB")
    buf = io.BytesIO()
    out_rgb.save(buf, format="PNG", optimize=True)
    png_bytes = buf.getvalue()
    if output_path:
        p_out = Path(output_path)
        p_out.parent.mkdir(parents=True, exist_ok=True)
        p_out.write_bytes(png_bytes)
    return png_bytes
