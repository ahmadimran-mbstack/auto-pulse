"""Profile-card renderer: dark-mode editorial character hero poster for LinkedIn (4:5 & 1:1).

No generative model is involved in compositing. The face is never retouched.
"""

from __future__ import annotations

import hashlib
import io
import logging
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from app.services.image_gen.brand_kit import DEFAULT_PRIMARY_HEX, lighten_hex, normalize_hex
from app.services.image_gen.composer import (
    _load_tinted_icon,
    ensure_contrast_on_black,
)
from app.services.image_gen.config import GENERATED_IMAGES_DIR
from app.services.image_gen.content_extractor import build_profile_poster_copy

logger = logging.getLogger(__name__)

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
FONTS_DIR = ASSETS_DIR / "fonts"
FONT_HEAVY_PATH = FONTS_DIR / "Poppins-ExtraBold.ttf"
FONT_MEDIUM_PATH = FONTS_DIR / "Poppins-Medium.ttf"
SERIF_CANDIDATE_PATHS: Tuple[Path, ...] = (
    Path("C:/Windows/Fonts/georgia.ttf"),
    Path("C:/Windows/Fonts/times.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf"),
)

SAFE_MARGIN = 60
MIN_HEADLINE_PX = 36
MAX_PNG_BYTES = 4_500_000
HIGHLIGHT_CORAL_RGB: Tuple[int, int, int] = (239, 68, 68)

PRESET_ALIASES = {
    "linkedin_4x5": "linkedin_4x5",
    "4x5": "linkedin_4x5",
    "linkedin_4_5": "linkedin_4x5",
    "linkedin_square": "linkedin_square",
    "square": "linkedin_square",
}

LAYOUTS: Dict[str, Dict[str, Any]] = {
    "linkedin_4x5": {
        "size": (1080, 1350),
        "photo_box": (460, 175, 1080, 1190),
        "headline_top": 156,
        "headline_max_width": 548,
        "headline_bottom": 1060,
        "footer_top": 1110,
        "footer_bottom": 1286,
        "header_box": (60, 52, 540, 112),
        "kicker_px": 84,
        "lead_px": 46,
        "accent_px": 56,
        "card_width": 484,
        "card_height": 64,
        "card_gap": 14,
        "closing_px": 42,
        "subline_px": 23,
    },
    "linkedin_square": {
        "size": (1080, 1080),
        "photo_box": (510, 135, 1080, 935),
        "headline_top": 126,
        "headline_max_width": 485,
        "headline_bottom": 850,
        "footer_top": 886,
        "footer_bottom": 1020,
        "header_box": (60, 42, 520, 96),
        "kicker_px": 68,
        "lead_px": 38,
        "accent_px": 46,
        "card_width": 464,
        "card_height": 54,
        "card_gap": 10,
        "closing_px": 36,
        "subline_px": 20,
    },
}

INSTRUCTION_PHRASES_RE = re.compile(
    r"\b(?:"
    r"write\s+(?:a\s+)?(?:linkedin\s+)?post\s+(?:about\s+me|about|on|for)"
    r"|write\s+about\s+me"
    r"|post\s+about\s+me"
    r"|make\s+(?:a\s+)?(?:linkedin\s+)?post(?:\s+(?:about\s+me|about|on|for))?"
    r"|create\s+(?:a\s+)?(?:linkedin\s+)?post(?:\s+(?:about\s+me|about|on|for))?"
    r"|add\s+(?:my\s+)?(?:image|photo|picture|character|avatar|profile\s+(?:photo|image|character)|headshot|portrait)(?:\s+also)?"
    r"|use\s+(?:my\s+)?(?:image|photo|picture|character|avatar|profile\s+(?:photo|image|character)|headshot|portrait)"
    r"|include\s+(?:my\s+)?(?:image|photo|picture|character|avatar|profile\s+(?:photo|image|character)|headshot|portrait)"
    r"|with\s+(?:my\s+)?(?:image|photo|picture|character|avatar|profile\s+(?:photo|image|character)|headshot|portrait)"
    r"|my\s+(?:image|photo|picture|character|avatar|profile\s+(?:photo|image|character)|headshot|portrait)\s+also"
    r"|put\s+(?:my\s+)?(?:image|photo|picture|character|avatar|profile\s+(?:photo|image|character)|headshot|portrait)"
    r"|attach\s+(?:my\s+)?(?:image|photo|picture|character|avatar|profile\s+(?:photo|image|character)|headshot|portrait)"
    r"|also\s+add\s+(?:my\s+)?(?:image|photo|picture|character|avatar)"
    r")\b",
    re.IGNORECASE,
)


class ProfileCardError(ValueError):
    pass


def normalize_preset(preset: Optional[str]) -> str:
    key = (preset or "linkedin_4x5").strip().lower()
    return PRESET_ALIASES.get(key, "linkedin_4x5")


def is_supported_preset(preset: Optional[str]) -> bool:
    return (preset or "").strip().lower() in PRESET_ALIASES


def get_profile_layout(preset: str) -> Dict[str, Any]:
    return LAYOUTS[normalize_preset(preset)]


def sanitize_profile_headline(text: str) -> str:
    raw = (text or "").strip()
    keep_question = raw.endswith("?")
    cleaned = INSTRUCTION_PHRASES_RE.sub(" ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -:,.")
    if keep_question and cleaned and not cleaned.endswith("?"):
        cleaned = cleaned.rstrip("!") + "?"
    return cleaned


def assert_layout_valid(preset: str) -> None:
    layout = get_profile_layout(preset)
    width, height = layout["size"]
    if width != 1080 or height not in (1080, 1350):
        raise ProfileCardError("Unsupported preset size.")
    if layout["headline_top"] < SAFE_MARGIN or layout["footer_bottom"] > height - SAFE_MARGIN:
        raise ProfileCardError("Layout violates safe margins.")


def _load_font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    try:
        if path.exists():
            return ImageFont.truetype(str(path), size=size)
    except Exception:
        pass
    fallback = Path("C:/Windows/Fonts/arialbd.ttf" if "ExtraBold" in path.name else "C:/Windows/Fonts/arial.ttf")
    if fallback.exists():
        return ImageFont.truetype(str(fallback), size=size)
    return ImageFont.load_default()  # type: ignore[return-value]


def _load_editorial_serif_font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in SERIF_CANDIDATE_PATHS:
        if candidate.exists():
            try:
                return ImageFont.truetype(str(candidate), size=size)
            except Exception:
                continue
    return _load_font(FONT_MEDIUM_PATH, size)


def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    clean = normalize_hex(hex_color) or DEFAULT_PRIMARY_HEX
    return (int(clean[1:3], 16), int(clean[3:5], 16), int(clean[5:7], 16))


def _darken(rgb: Tuple[int, int, int], factor: float) -> Tuple[int, int, int]:
    return tuple(max(0, int(round(c * (1.0 - factor)))) for c in rgb)  # type: ignore[return-value]


def _lerp(a: Tuple[int, int, int], b: Tuple[int, int, int], t: float) -> Tuple[int, int, int]:
    return tuple(int(round(a[i] * (1 - t) + b[i] * t)) for i in range(3))  # type: ignore[return-value]


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    t = max(0.0, min(1.0, (x - edge0) / max(1e-6, edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def _draw_studio_backdrop(
    canvas: Image.Image,
    primary_rgb: Tuple[int, int, int],
    accent_rgb: Tuple[int, int, int],
) -> None:
    """Render pitch-dark obsidian left negative space + brand-colored ambient studio backlight on right."""
    w, h = canvas.size
    base_left = (5, 4, 11)
    base_right = _lerp((10, 8, 22), _darken(primary_rgb, 0.62), 0.65)
    draw = ImageDraw.Draw(canvas)
    for x in range(w):
        t = _smoothstep(0.28, 0.95, x / max(1, w - 1))
        col = _lerp(base_left, base_right, t)
        draw.line([(x, 0), (x, h)], fill=col + (255,))

    # Vertical studio rim-light panel & radial halo behind right-side hero
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([int(w * 0.44), int(h * 0.04), int(w * 1.10), int(h * 0.78)], fill=primary_rgb + (135,))
    gd.rounded_rectangle(
        [int(w * 0.68), int(h * 0.02), int(w * 0.96), int(h * 0.56)],
        radius=48,
        fill=accent_rgb + (125,),
    )
    canvas.alpha_composite(glow.filter(ImageFilter.GaussianBlur(105)))


def _draw_left_and_bottom_vignette(canvas: Image.Image, *, strong_left: bool = True) -> None:
    """Blend left text zone and bottom centered CTA smoothly into deep dark shadow."""
    w, h = canvas.size
    if strong_left:
        left_ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ld = ImageDraw.Draw(left_ov)
        for x in range(int(w * 0.70)):
            fade = 1.0 - _smoothstep(w * 0.24, w * 0.68, float(x))
            alpha = int(242 * fade)
            if alpha > 0:
                ld.line([(x, 0), (x, h)], fill=(5, 4, 11, alpha))
        canvas.alpha_composite(left_ov)

    bot_ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bot_ov)
    start_y = int(h * 0.66)
    for y in range(start_y, h):
        t = _smoothstep(float(start_y), float(h * 0.94), float(y))
        alpha = int(242 * t)
        bd.line([(0, y), (w, y)], fill=(5, 4, 11, alpha))
    canvas.alpha_composite(bot_ov)


def _photo_hash(photo_bytes: bytes) -> str:
    return hashlib.sha256(photo_bytes).hexdigest()[:24]


def _cutout_cache_path(photo_bytes: bytes) -> Path:
    cache_dir = GENERATED_IMAGES_DIR / "profile_cutout_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{_photo_hash(photo_bytes)}.png"


def _has_usable_alpha(cutout: Image.Image) -> bool:
    if "A" not in cutout.getbands():
        return False
    alpha = cutout.getchannel("A")
    if alpha.getbbox() is None:
        return False
    extrema = alpha.getextrema()
    if extrema[0] >= 250:
        return False
    visible = 0
    step = max(1, min(alpha.width, alpha.height) // 120)
    for y in range(0, alpha.height, step):
        for x in range(0, alpha.width, step):
            if alpha.getpixel((x, y)) > 16:
                visible += 1
    sampled = ((alpha.width + step - 1) // step) * ((alpha.height + step - 1) // step)
    ratio = visible / max(1, sampled)
    return 0.05 <= ratio <= 0.96


def _remove_uniform_backdrop_pillow(image: Image.Image) -> Optional[Image.Image]:
    """Pure-Pillow border flood-fill cutout for studio/passport headshots when rembg is unavailable."""
    rgb = image.convert("RGB")
    w, h = rgb.size
    if w < 64 or h < 64:
        return None

    samples: List[Tuple[int, int, int]] = []
    step_x = max(1, w // 32)
    step_y = max(1, int(h * 0.72) // 24)
    for sx in range(2, w - 2, step_x):
        samples.append(rgb.getpixel((sx, 2)))
    for sy in range(2, int(h * 0.72), step_y):
        samples.append(rgb.getpixel((2, sy)))
        samples.append(rgb.getpixel((w - 3, sy)))
    if len(samples) < 12:
        return None

    rs = sorted(c[0] for c in samples)
    gs = sorted(c[1] for c in samples)
    bs = sorted(c[2] for c in samples)
    mid = len(samples) // 2
    bg = (rs[mid], gs[mid], bs[mid])

    def _dist(c1: Tuple[int, int, int], c2: Tuple[int, int, int]) -> float:
        return math.sqrt((c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2 + (c1[2] - c2[2]) ** 2)

    inliers = sum(1 for c in samples if _dist(c, bg) <= 40.0)
    if inliers / len(samples) < 0.68:
        return None

    # Guard against white-shirt-on-white-wall bleed by checking lower-center torso contrast
    torso_samples = [
        rgb.getpixel((tx, ty))
        for tx in range(int(w * 0.36), int(w * 0.64), max(1, w // 16))
        for ty in range(int(h * 0.68), int(h * 0.92), max(1, h // 16))
    ]
    torso_close = (
        sum(1 for c in torso_samples if _dist(c, bg) <= 32.0) / max(1, len(torso_samples))
        if torso_samples
        else 0.0
    )
    thresh = 18 if torso_close > 0.35 else 42

    sentinel = (255, 0, 254) if _dist((255, 0, 254), bg) > 80 else (0, 255, 1)
    work = rgb.copy()
    seeds: List[Tuple[int, int]] = [(x, 0) for x in range(0, w, max(1, w // 24))]
    seeds += [(0, y) for y in range(0, int(h * 0.85), max(1, h // 24))]
    seeds += [(w - 1, y) for y in range(0, int(h * 0.85), max(1, h // 24))]
    for sx, sy in seeds:
        if _dist(work.getpixel((sx, sy)), bg) <= thresh:
            ImageDraw.floodfill(work, (sx, sy), sentinel, thresh=thresh)

    # Build anti-aliased alpha mask (erode 1px + slight blur) and defringe backdrop color spill
    raw_mask = Image.new("L", (w, h), 255)
    wpx = work.load()
    mpx = raw_mask.load()
    for y in range(h):
        for x in range(w):
            if wpx[x, y] == sentinel:
                mpx[x, y] = 0

    choked = raw_mask.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1.2))
    out = rgb.convert("RGBA")
    opx = out.load()
    cpx = choked.load()
    for y in range(h):
        for x in range(w):
            a = cpx[x, y]
            r, g, b, _ = opx[x, y]
            if 0 < a < 245:
                # Pull edge fringe away from bright backdrop color toward dark studio tone
                opx[x, y] = (int(r * 0.45), int(g * 0.45), int(b * 0.50), a)
            else:
                opx[x, y] = (r, g, b, a)

    return out if _has_usable_alpha(out) else None


def _try_cutout(image: Image.Image, photo_bytes: bytes) -> Optional[Image.Image]:
    if image.mode in ("RGBA", "LA") or "A" in image.getbands():
        rgba = image.convert("RGBA")
        if _has_usable_alpha(rgba):
            return rgba
    cache_path = _cutout_cache_path(photo_bytes)
    if cache_path.exists():
        try:
            with Image.open(cache_path) as cached:
                out = cached.convert("RGBA")
            if _has_usable_alpha(out):
                return out
        except Exception:
            pass
    cutout: Optional[Image.Image] = None
    try:
        from rembg import remove  # type: ignore

        cutout = remove(image).convert("RGBA")
    except Exception:
        cutout = _remove_uniform_backdrop_pillow(image)
    if cutout is None or not _has_usable_alpha(cutout):
        cutout = _remove_uniform_backdrop_pillow(image)
    if cutout is None or not _has_usable_alpha(cutout):
        logger.info("Cutout unavailable; using feathered editorial portrait blend")
        return None
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cutout.save(cache_path, format="PNG", optimize=True)
    except Exception:
        pass
    return cutout


def _apply_bottom_fade(image: Image.Image, fade_px: int = 160) -> Image.Image:
    rgba = image.convert("RGBA")
    alpha = rgba.getchannel("A")
    w, h = rgba.size
    fade_px = max(24, min(fade_px, h // 2))
    fade = Image.new("L", (w, h), 255)
    draw = ImageDraw.Draw(fade)
    for i in range(fade_px):
        y = h - fade_px + i
        value = int(255 * (1.0 - _smoothstep(0.0, float(max(1, fade_px - 1)), float(i))))
        draw.line([(0, y), (w, y)], fill=value)
    rgba.putalpha(ImageChops.multiply(alpha, fade))
    return rgba


def _draw_scene_background(canvas: Image.Image, scene_bytes: bytes) -> bool:
    try:
        with Image.open(io.BytesIO(scene_bytes)) as raw:
            scene = ImageOps.fit(
                raw.convert("RGBA"),
                canvas.size,
                method=Image.Resampling.LANCZOS,
                centering=(0.66, 0.38),
            )
        canvas.alpha_composite(scene, (0, 0))
        _draw_left_and_bottom_vignette(canvas, strong_left=True)
        return True
    except Exception as exc:
        logger.warning(f"Scene background render failed: {exc}")
        return False


def _draw_feathered_portrait_hero(
    canvas: Image.Image,
    photo: Image.Image,
    photo_box: Tuple[int, int, int, int],
    accent_rgb: Tuple[int, int, int],
) -> str:
    """Seamless right-side editorial hero blend when an opaque photo has no cutout mask."""
    x1, y1, x2, y2 = photo_box
    zw, zh = x2 - x1, y2 - y1
    fitted = ImageOps.fit(
        photo.convert("RGBA"),
        (zw, zh),
        method=Image.Resampling.LANCZOS,
        centering=(0.5, 0.25),
    )
    # Soft 3-edge alpha feather (left, top, bottom) so there is never a harsh box or circle crop
    mask = Image.new("L", (zw, zh), 255)
    px = mask.load()
    left_fade = max(1, int(zw * 0.34))
    top_fade = max(1, int(zh * 0.16))
    bot_fade = max(1, int(zh * 0.24))
    for y in range(zh):
        ay = 1.0
        if y < top_fade:
            ay = _smoothstep(0.0, float(top_fade), float(y))
        elif y > zh - bot_fade:
            ay = 1.0 - _smoothstep(float(zh - bot_fade), float(zh - 1), float(y))
        for x in range(zw):
            ax = _smoothstep(0.0, float(left_fade), float(x)) if x < left_fade else 1.0
            px[x, y] = int(255 * ax * ay)

    # Subtle colored studio rim tint on upper-right
    tint_overlay = Image.new("RGBA", (zw, zh), accent_rgb + (26,))
    fitted = Image.alpha_composite(fitted, tint_overlay)
    fitted.putalpha(mask)
    canvas.alpha_composite(fitted, (x1, y1))
    return "editorial_blend"


def _draw_hero_subject(
    canvas: Image.Image,
    photo: Image.Image,
    photo_bytes: bytes,
    photo_box: Tuple[int, int, int, int],
    accent_rgb: Tuple[int, int, int],
    *,
    mode_label: str,
) -> str:
    """Composite a transparent character avatar or real-photo cutout as the right-side hero."""
    cutout = _try_cutout(photo, photo_bytes)
    if cutout is None:
        return _draw_feathered_portrait_hero(canvas, photo, photo_box, accent_rgb)

    # Crop transparent padding tightly around the character/person so they scale to full hero size
    bbox = cutout.getchannel("A").getbbox()
    if bbox:
        cutout = cutout.crop(bbox)

    x1, y1, x2, y2 = photo_box
    zw, zh = x2 - x1, y2 - y1
    scale = max(zw / max(1, cutout.width), (zh * 0.88) / max(1, cutout.height))
    scale = min(scale, (zh * 1.04) / max(1, cutout.height))
    target_w = max(1, int(round(cutout.width * scale)))
    target_h = max(1, int(round(cutout.height * scale)))
    resized = cutout.resize((target_w, target_h), Image.Resampling.LANCZOS)
    resized = _apply_bottom_fade(resized, fade_px=int(target_h * 0.20))

    # Rim highlight behind silhouette edges
    alpha = resized.getchannel("A")
    rim_alpha = alpha.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(6))
    rim = Image.new("RGBA", resized.size, accent_rgb + (0,))
    rim.putalpha(rim_alpha)

    dest_x = x2 - target_w + max(0, (target_w - zw) // 3)
    dest_y = y2 - target_h
    canvas.alpha_composite(rim, (dest_x - 3, dest_y - 2))
    canvas.alpha_composite(resized, (dest_x, dest_y))
    return mode_label


def _split_brand_wordmark(brand_name: str) -> Tuple[str, str]:
    """Split brand wordmark into white prefix + accent suffix (e.g. 'AhmiXen' -> ('Ahmi', 'Xen'))."""
    clean = brand_name.strip()
    if not clean:
        return "", ""
    parts = clean.split()
    if len(parts) >= 2:
        return parts[0] + " ", " ".join(parts[1:])
    camel = re.search(r"(?<=[a-z])(?=[A-Z])", clean)
    if camel and 2 <= camel.start() <= len(clean) - 2:
        return clean[: camel.start()], clean[camel.start() :]
    return clean, ""


def _draw_header(
    canvas: Image.Image,
    *,
    logo_path: Optional[str],
    brand_name: str,
    header_box: Tuple[int, int, int, int],
    accent_rgb: Tuple[int, int, int],
) -> None:
    hx1, hy1, hx2, hy2 = header_box
    x = hx1
    max_h = hy2 - hy1
    logo = None
    if logo_path:
        try:
            with Image.open(logo_path) as raw:
                logo = raw.convert("RGBA")
        except Exception:
            logo = None

    if logo is not None:
        scale = min(160 / max(1, logo.width), max_h / max(1, logo.height))
        logo = logo.resize(
            (max(1, int(logo.width * scale)), max(1, int(logo.height * scale))),
            Image.Resampling.LANCZOS,
        )
        canvas.alpha_composite(logo, (x, hy1 + (max_h - logo.height) // 2))
        x += logo.width + 14

    if brand_name:
        draw = ImageDraw.Draw(canvas)
        font = _load_font(FONT_HEAVY_PATH, 36 if logo is None else 30)
        part1, part2 = _split_brand_wordmark(brand_name)
        bbox = draw.textbbox((0, 0), brand_name, font=font)
        text_y = hy1 + (max_h - (bbox[3] - bbox[1])) // 2 - bbox[1]
        if part1:
            draw.text((x, text_y), part1, font=font, fill=(255, 255, 255, 248))
            w1 = draw.textbbox((0, 0), part1, font=font)[2]
            x += w1
        if part2:
            draw.text((x, text_y), part2, font=font, fill=accent_rgb + (248,))


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> List[str]:
    words = (text or "").split()
    if not words:
        return []
    lines: List[str] = []
    cur: List[str] = []
    for w in words:
        cand = " ".join(cur + [w])
        if cur and draw.textbbox((0, 0), cand, font=font)[2] > max_width:
            lines.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))
    return lines


def _fit_lines_with_loader(
    draw: ImageDraw.ImageDraw,
    text: str,
    *,
    font_loader,
    max_width: int,
    max_height: int,
    start_px: int,
    max_lines: int,
    min_px: int = MIN_HEADLINE_PX,
    line_spacing: float = 1.16,
):
    for size in range(start_px, min_px - 1, -2):
        font = font_loader(size)
        lines = _wrap_text(draw, text, font, max_width)
        if not lines or len(lines) > max_lines:
            continue
        bbox = draw.textbbox((0, 0), "Ag", font=font)
        line_h = int((bbox[3] - bbox[1]) * line_spacing)
        if len(lines) * line_h <= max_height:
            return font, lines, line_h
    font = font_loader(min_px)
    lines = _wrap_text(draw, text, font, max_width)[:max_lines]
    bbox = draw.textbbox((0, 0), "Ag", font=font)
    line_h = int((bbox[3] - bbox[1]) * line_spacing)
    return font, lines, line_h


def _draw_feature_cards(
    canvas: Image.Image,
    *,
    cards: List[Dict[str, str]],
    connector_label: str,
    start_y: int,
    max_bottom_y: int,
    card_w: int,
    card_h: int,
    card_gap: int,
    primary_rgb: Tuple[int, int, int],
    accent_rgb: Tuple[int, int, int],
) -> int:
    if not cards or start_y + 40 + card_h > max_bottom_y:
        return start_y

    draw = ImageDraw.Draw(canvas)
    y = start_y + 18
    label_font = _load_font(FONT_MEDIUM_PATH, 21)
    lbl = connector_label or "Because"
    lbl_bb = draw.textbbox((0, 0), lbl, font=label_font)
    lbl_w = lbl_bb[2] - lbl_bb[0]
    lbl_h = lbl_bb[3] - lbl_bb[1]

    # Subtle connector rule + "Because" + fading right rule
    rule_y = y + lbl_h // 2
    draw.line([(SAFE_MARGIN, rule_y), (SAFE_MARGIN + 42, rule_y)], fill=(255, 255, 255, 70), width=1)
    draw.text((SAFE_MARGIN + 56, y - lbl_bb[1]), lbl, font=label_font, fill=(225, 226, 238, 225))
    right_rule_start = SAFE_MARGIN + 70 + lbl_w
    if right_rule_start < SAFE_MARGIN + card_w - 40:
        draw.line(
            [(right_rule_start, rule_y), (SAFE_MARGIN + card_w - 30, rule_y)],
            fill=accent_rgb + (55,),
            width=1,
        )
    y += lbl_h + 18

    glass_fill = _lerp((14, 10, 26), primary_rgb, 0.16) + (205,)
    glass_border = _lerp(accent_rgb, (255, 255, 255), 0.25) + (90,)
    badge_fill = _lerp((20, 14, 38), accent_rgb, 0.28) + (235,)
    badge_border = accent_rgb + (155,)
    row_font = _load_font(FONT_MEDIUM_PATH, 23 if card_h >= 60 else 20)
    badge_size = card_h - 20
    icon_px = max(18, int(round(badge_size * 0.54)))

    for item in cards[:4]:
        if y + card_h > max_bottom_y:
            break
        card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
        cd = ImageDraw.Draw(card)
        cd.rounded_rectangle(
            [0, 0, card_w - 1, card_h - 1],
            radius=14,
            fill=glass_fill,
            outline=glass_border,
            width=1,
        )
        bx1, by1 = 10, 10
        bx2, by2 = bx1 + badge_size, by1 + badge_size
        cd.rounded_rectangle(
            [bx1, by1, bx2, by2],
            radius=10,
            fill=badge_fill,
            outline=badge_border,
            width=1,
        )
        icon_img = _load_tinted_icon(item.get("icon", ""), icon_px, accent_rgb)
        card.alpha_composite(
            icon_img,
            (bx1 + (badge_size - icon_px) // 2, by1 + (badge_size - icon_px) // 2),
        )

        label_text = item.get("label", "")
        text_x = bx2 + 18
        max_label_w = card_w - text_x - 42
        while label_text and cd.textbbox((0, 0), label_text, font=row_font)[2] > max_label_w:
            label_text = label_text[:-2].rstrip() + "…"
        tbb = cd.textbbox((0, 0), label_text or "Ag", font=row_font)
        text_y = (card_h - (tbb[3] - tbb[1])) // 2 - tbb[1]
        cd.text((text_x, text_y), label_text, font=row_font, fill=(246, 246, 252, 245))

        # Crisp vector right chevron ›
        cx = card_w - 24
        cy = card_h // 2
        chev_col = (210, 206, 232, 195)
        cd.line([(cx - 5, cy - 7), (cx + 2, cy), (cx - 5, cy + 7)], fill=chev_col, width=2)

        canvas.alpha_composite(card, (SAFE_MARGIN, y))
        y += card_h + card_gap
    return y


def _draw_centered_closing_block(
    canvas: Image.Image,
    *,
    closing_line: str,
    highlight_word: str,
    subline: str,
    brand_cta: str,
    footer_top: int,
    footer_bottom: int,
    closing_px: int,
    subline_px: int,
    accent_rgb: Tuple[int, int, int],
) -> None:
    """Render centered bold closing punchline (with highlighted word) + 2-line centered sub-CTA."""
    draw = ImageDraw.Draw(canvas)
    w, _ = canvas.size
    max_w = w - 2 * SAFE_MARGIN

    # Fit closing headline ideally onto 1 centered line (or 2 if needed)
    close_font = _load_font(FONT_HEAVY_PATH, closing_px)
    for px in range(closing_px, 25, -2):
        cand_font = _load_font(FONT_HEAVY_PATH, px)
        if draw.textbbox((0, 0), closing_line, font=cand_font)[2] <= max_w:
            close_font = cand_font
            break

    close_lines = _wrap_text(draw, closing_line, close_font, max_w)[:2]
    ag_bb = draw.textbbox((0, 0), "Ag", font=close_font)
    close_lh = int((ag_bb[3] - ag_bb[1]) * 1.2)
    y = footer_top

    hi_target = (highlight_word or "").strip().lower()
    used_hi = False
    for ln in close_lines:
        tokens = ln.split()
        space_w = draw.textbbox((0, 0), " ", font=close_font)[2]
        token_widths = [draw.textbbox((0, 0), tok, font=close_font)[2] for tok in tokens]
        total_w = sum(token_widths) + space_w * max(0, len(tokens) - 1)
        cur_x = (w - total_w) // 2
        for idx, tok in enumerate(tokens):
            bare = tok.strip(".,!?;:'\"").lower()
            if hi_target and not used_hi and bare == hi_target:
                color = HIGHLIGHT_CORAL_RGB + (255,)
                used_hi = True
            elif idx == len(tokens) - 1 and len(tokens) >= 4 and bare in {"ai"}:
                color = accent_rgb + (255,)
            else:
                color = (255, 255, 255, 250)
            draw.text((cur_x, y - ag_bb[1]), tok, font=close_font, fill=color)
            cur_x += token_widths[idx] + space_w
        y += close_lh

    # Centered 2-line subline underneath
    if subline and y + 28 <= footer_bottom:
        y += 12
        sub_reg_font = _load_font(FONT_MEDIUM_PATH, subline_px)
        sub_bold_font = _load_font(FONT_HEAVY_PATH, subline_px + 1)
        raw_parts = [p.strip() for p in subline.splitlines() if p.strip()]
        if len(raw_parts) == 1:
            wrapped = _wrap_text(draw, raw_parts[0], sub_reg_font, int(max_w * 0.86))[:2]
        else:
            wrapped = raw_parts[:2]

        sub_bb = draw.textbbox((0, 0), "Ag", font=sub_reg_font)
        sub_lh = int((sub_bb[3] - sub_bb[1]) * 1.32)
        for idx, sln in enumerate(wrapped):
            if y + sub_lh > footer_bottom + 18:
                break
            is_brand_line = len(wrapped) == 2 and idx == 1
            fnt = sub_bold_font if is_brand_line else sub_reg_font
            col = _lerp(accent_rgb, (255, 255, 255), 0.35) + (248,) if is_brand_line else (206, 208, 222, 232)
            sbb = draw.textbbox((0, 0), sln, font=fnt)
            sw = sbb[2] - sbb[0]
            draw.text(((w - sw) // 2, y - sbb[1]), sln, font=fnt, fill=col)
            y += sub_lh


def render_profile_card(
    *,
    headline: str,
    brand_kit: Dict[str, Any],
    photo_path: str | Path | bytes,
    preset: str = "linkedin_4x5",
    photo_mode: str = "real_cutout",
    feature_rows: Optional[List[str]] = None,
    closing_line: str = "",
    subline: str = "",
) -> bytes:
    preset_key = normalize_preset(preset)
    assert_layout_valid(preset_key)
    layout = LAYOUTS[preset_key]
    width, height = layout["size"]

    if isinstance(photo_path, (bytes, bytearray)):
        source_bytes = bytes(photo_path)
        if not source_bytes:
            raise ProfileCardError("Profile photo bytes are empty.")
    else:
        if not photo_path or not Path(photo_path).exists():
            raise ProfileCardError("Profile photo file is missing.")
        source_bytes = Path(photo_path).read_bytes()

    brand_name = str(brand_kit.get("brand_name") or "").strip()
    if brand_name.lower() in {"ai", "autopulse", "not provided", "none"}:
        brand_name = ""
    domain = str(brand_kit.get("domain") or "").strip()

    primary_hex = normalize_hex(brand_kit.get("primary")) or DEFAULT_PRIMARY_HEX
    raw_accent_hex = normalize_hex(brand_kit.get("secondary")) or lighten_hex(primary_hex, 0.35)
    bright_accent_hex = ensure_contrast_on_black(raw_accent_hex, min_ratio=5.2)
    primary_rgb = _hex_to_rgb(primary_hex)
    accent_rgb = _hex_to_rgb(bright_accent_hex)

    canvas = Image.new("RGBA", (width, height), (5, 4, 11, 255))
    _draw_studio_backdrop(canvas, primary_rgb, accent_rgb)

    with Image.open(io.BytesIO(source_bytes)) as raw:
        photo = raw.convert("RGBA")

    photo_box = tuple(layout["photo_box"])  # type: ignore[arg-type]
    if photo_mode == "ai_scene":
        if not _draw_scene_background(canvas, source_bytes):
            _draw_hero_subject(canvas, photo, source_bytes, photo_box, accent_rgb, mode_label="real_cutout")
            _draw_left_and_bottom_vignette(canvas, strong_left=False)
    elif photo_mode == "character_avatar":
        _draw_hero_subject(canvas, photo, source_bytes, photo_box, accent_rgb, mode_label="character_avatar")
        _draw_left_and_bottom_vignette(canvas, strong_left=False)
    else:
        _draw_hero_subject(canvas, photo, source_bytes, photo_box, accent_rgb, mode_label="real_cutout")
        _draw_left_and_bottom_vignette(canvas, strong_left=False)

    # Zone 1: Brand header top-left
    _draw_header(
        canvas,
        logo_path=brand_kit.get("logo_path"),
        brand_name=brand_name,
        header_box=tuple(layout["header_box"]),  # type: ignore[arg-type]
        accent_rgb=accent_rgb,
    )

    # Parse structured 5-zone poster copy
    headline_text = sanitize_profile_headline(headline or "") or "Why Modern Workflows Win"
    poster_copy = build_profile_poster_copy(
        headline=headline_text,
        feature_rows=feature_rows,
        closing_line=closing_line,
        subline=subline,
        brand_name=brand_name,
        domain=domain,
    )

    draw = ImageDraw.Draw(canvas)
    max_w = int(layout["headline_max_width"])
    y = int(layout["headline_top"])

    # Zone 2a: Optional punchy kicker (e.g. "Stop!" with accent punctuation)
    kicker = poster_copy["kicker"]
    if kicker:
        k_font = _load_font(FONT_HEAVY_PATH, int(layout["kicker_px"]))
        stem = kicker.rstrip("!?:.")
        punct = kicker[len(stem) :]
        k_bb = draw.textbbox((0, 0), kicker, font=k_font)
        draw.text((SAFE_MARGIN, y - k_bb[1]), stem, font=k_font, fill=(255, 255, 255, 255))
        if punct:
            stem_w = draw.textbbox((0, 0), stem, font=k_font)[2]
            draw.text((SAFE_MARGIN + stem_w + 2, y - k_bb[1]), punct, font=k_font, fill=accent_rgb + (255,))
        y += int((k_bb[3] - k_bb[1]) * 1.22)

    # Zone 2b: Bold white lead line ("Why you need to learn")
    lead_line = poster_copy["lead_line"]
    if lead_line:
        preferred_lead_lines = 1 if len(lead_line.split()) <= 5 else 2
        lead_font, lead_lines, lead_lh = _fit_lines_with_loader(
            draw,
            lead_line,
            font_loader=lambda px: _load_font(FONT_HEAVY_PATH, px),
            max_width=max_w,
            max_height=160,
            start_px=int(layout["lead_px"]),
            max_lines=preferred_lead_lines,
            min_px=34,
        )
        for ln in lead_lines:
            lbb = draw.textbbox((0, 0), ln, font=lead_font)
            draw.text((SAFE_MARGIN, y - lbb[1]), ln, font=lead_font, fill=(255, 255, 255, 252))
            y += lead_lh

    # Zone 2c: Editorial serif accent subject line ("Xen AI Batch?")
    accent_line = poster_copy["accent_line"]
    if accent_line:
        y += 4
        acc_font, acc_lines, acc_lh = _fit_lines_with_loader(
            draw,
            accent_line,
            font_loader=_load_editorial_serif_font,
            max_width=max_w,
            max_height=170,
            start_px=int(layout["accent_px"]),
            max_lines=2,
            min_px=34,
            line_spacing=1.14,
        )
        for ln in acc_lines:
            abb = draw.textbbox((0, 0), ln, font=acc_font)
            draw.text((SAFE_MARGIN, y - abb[1]), ln, font=acc_font, fill=accent_rgb + (252,))
            y += acc_lh

    # Zone 3: "Because" connector + glassmorphic icon feature cards
    _draw_feature_cards(
        canvas,
        cards=poster_copy["cards"],
        connector_label=poster_copy["connector_label"],
        start_y=y,
        max_bottom_y=int(layout["footer_top"]) - 28,
        card_w=int(layout["card_width"]),
        card_h=int(layout["card_height"]),
        card_gap=int(layout["card_gap"]),
        primary_rgb=primary_rgb,
        accent_rgb=accent_rgb,
    )

    # Zone 4: Full-width centered bottom closing punchline + 2-line subline
    _draw_centered_closing_block(
        canvas,
        closing_line=poster_copy["closing_line"],
        highlight_word=poster_copy["highlight_word"],
        subline=poster_copy["subline"],
        brand_cta=poster_copy["brand_cta"],
        footer_top=int(layout["footer_top"]),
        footer_bottom=int(layout["footer_bottom"]),
        closing_px=int(layout["closing_px"]),
        subline_px=int(layout["subline_px"]),
        accent_rgb=accent_rgb,
    )

    result = canvas.convert("RGB")
    if result.size != (width, height):
        result = result.resize((width, height), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    result.save(buf, format="PNG", optimize=True, compress_level=9)
    data = buf.getvalue()
    if len(data) > MAX_PNG_BYTES:
        q = result.convert("P", palette=Image.Palette.ADAPTIVE, colors=256)
        buf = io.BytesIO()
        q.save(buf, format="PNG", optimize=True)
        data = buf.getvalue()
    return data
