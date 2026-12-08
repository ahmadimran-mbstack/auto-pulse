"""Phase E: Image prompt builder, vagueness check, and prompt hash cache."""

import hashlib
import logging
import re
from typing import Any, Dict, Optional

from app.services.image_gen.config import PROMPT_CACHE_DIR

logger = logging.getLogger(__name__)

NO_TEXT_DIRECTIVE = "No words, no letters, no numbers, no logos, no watermarks."


def is_post_too_vague(post_text: str, headline: Optional[str] = None) -> bool:
    """Return True when the post is empty or too vague to picture."""
    clean = (post_text or "").strip()
    if not clean:
        return True
    words = re.findall(r"\b[A-Za-z0-9']+\b", clean)
    if len(words) < 6 and not (headline and len(headline.strip().split()) >= 3):
        return True
    vague_only = {"test", "hello", "hi", "post", "draft", "todo", "tbd", "placeholder", "ai", "something"}
    meaningful = [w for w in words if w.lower() not in vague_only and len(w) >= 3]
    return len(meaningful) < 3


def build_image_prompt(
    post_text: str,
    brand_details: Optional[Dict[str, Any]] = None,
    headline: Optional[str] = None,
    text_model: Optional[Any] = None,
) -> str:
    """Build a single-subject, flat-style image prompt with no text.

    Uses at most one cheap text LLM call if text_model is provided;
    otherwise builds a clean deterministic prompt from the post.
    """
    brand = brand_details or {}
    primary = (brand.get("brand_primary_hex") or brand.get("primary_color") or "").strip()
    accent = (brand.get("brand_accent_hex") or brand.get("accent_color") or "").strip()
    color_hint = ""
    if primary or accent:
        parts = [c for c in (primary, accent) if c]
        color_hint = f" Use a palette featuring {', '.join(parts)}."

    subject_source = (headline or "").strip()
    if not subject_source:
        lines = [ln.strip() for ln in (post_text or "").splitlines() if ln.strip()]
        subject_source = " ".join(lines[:2])[:220]

    if text_model is not None:
        try:
            prompt_msg = (
                "Turn this short social post into ONE simple visual scene for a flat editorial illustration.\n"
                "Rules: one clear subject, simple flat style, plain everyday wording, NO text/letters/numbers/logos.\n"
                "Reply with 1 short sentence describing the scene only.\n\n"
                f"Post: {(post_text or '')[:500]}"
            )
            resp = text_model.invoke(prompt_msg)
            content = getattr(resp, "content", None) or str(resp)
            scene = " ".join(str(content).strip().split())[:220]
            if scene:
                return f"Simple flat editorial illustration of {scene}.{color_hint} {NO_TEXT_DIRECTIVE}".strip()
        except Exception as exc:
            logger.warning(f"Cheap text model prompt build failed, using deterministic prompt: {exc}")

    return (
        f"Simple flat editorial illustration showing the everyday scene from: {subject_source}."
        f"{color_hint} {NO_TEXT_DIRECTIVE}"
    ).strip()


def compute_prompt_cache_key(final_prompt: str, model: str, quality: str, size: str) -> str:
    """Compute SHA-256 cache key of (final_prompt, model, quality, size)."""
    payload = f"{final_prompt}||{model}||{quality}||{size}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def get_cached_prompt_image(cache_key: str) -> Optional[str]:
    """Return cached image file path if it exists on disk."""
    path = PROMPT_CACHE_DIR / f"{cache_key}.png"
    if path.exists() and path.stat().st_size > 0:
        return str(path)
    return None


def save_cached_prompt_image(cache_key: str, src_path: str) -> str:
    """Copy or write image bytes into the prompt cache directory."""
    PROMPT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    dst = PROMPT_CACHE_DIR / f"{cache_key}.png"
    with open(src_path, "rb") as f_in:
        dst.write_bytes(f_in.read())
    return str(dst)


_NAMED_COLORS = (
    ("black", (0, 0, 0)),
    ("white", (255, 255, 255)),
    ("navy blue", (16, 24, 64)),
    ("royal blue", (47, 128, 255)),
    ("sky blue", (56, 189, 248)),
    ("teal", (20, 184, 166)),
    ("emerald green", (16, 185, 129)),
    ("green", (34, 197, 94)),
    ("amber gold", (245, 158, 11)),
    ("orange", (249, 115, 22)),
    ("red", (239, 68, 68)),
    ("pink", (236, 72, 153)),
    ("purple", (139, 92, 246)),
    ("indigo", (99, 102, 241)),
    ("slate", (100, 116, 139)),
)


def hex_to_color_name(hex_color: str) -> str:
    """Convert a #RRGGBB hex color to a simple English color name."""
    s = (hex_color or "").strip().lstrip("#")
    if len(s) != 6:
        return "royal blue"
    try:
        r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return "royal blue"
    best_name = "royal blue"
    best_dist = 10**9
    for name, (cr, cg, cb) in _NAMED_COLORS:
        d = (r - cr) ** 2 + (g - cg) ** 2 + (b - cb) ** 2
        if d < best_dist:
            best_dist = d
            best_name = name
    return best_name


def _format_hex(hex_color: Optional[str]) -> str:
    s = (hex_color or "").strip().lstrip("#")
    if len(s) == 6 and all(ch in "0123456789abcdefABCDEF" for ch in s):
        return f"#{s.upper()}"
    return ""


def build_illustration_prompt(
    subject: str,
    primary_hex: str,
    secondary_hex: Optional[str] = None,
) -> str:
    """Build a glossy 3D studio object illustration prompt on a transparent background."""
    clean_subj = " ".join((subject or "glowing lightbulb").strip().split())[:100]
    p_hex = _format_hex(primary_hex) or "#2F80FF"
    s_hex = _format_hex(secondary_hex)
    primary_name = hex_to_color_name(p_hex)
    secondary_name = hex_to_color_name(s_hex) if s_hex else ""
    if s_hex and s_hex != p_hex:
        palette_phrase = (
            f"dominant brand color {primary_name} ({p_hex}) and secondary accent {secondary_name} ({s_hex}) "
            "with crisp white highlights"
        )
    else:
        palette_phrase = f"dominant brand color {primary_name} ({p_hex}) with crisp white highlights"

    return (
        f"A single centered glossy 3D studio render of {clean_subj}, "
        f"smooth volumetric 3D icon style with clean studio rim lighting, subtle soft glow, and {palette_phrase}. "
        "Stick strictly to this brand color palette and white; avoid unrelated off-brand colors. "
        "Isolated object on a pure transparent background, high contrast for a dark canvas, clean composition with no clutter. "
        "No text, no letters, no numbers, no logos, no watermarks, no realistic human faces."
    )


def build_character_illustration_prompt(
    description: str,
    primary_hex: str,
    secondary_hex: Optional[str] = None,
) -> str:
    """Build the fixed flat-vector character prompt with explicit brand colors and text exclusions."""
    safe_description = " ".join((description or "a friendly professional explaining an idea").split())[:220]
    p_hex = _format_hex(primary_hex) or "#2F80FF"
    s_hex = _format_hex(secondary_hex)
    color_name = hex_to_color_name(p_hex)
    secondary_name = hex_to_color_name(s_hex) if s_hex else ""
    palette = (
        f"{color_name} ({p_hex}) and {secondary_name} ({s_hex}) with white"
        if s_hex and s_hex != p_hex
        else f"{color_name} ({p_hex}) with white"
    )
    return (
        "Create one original character-driven editorial illustration in a fixed, clean flat-vector style. "
        "Use simple geometric shapes, crisp vector edges, minimal details, and a limited brand palette "
        f"featuring {palette}. Stick strictly to these brand colors. Scene description: {safe_description}. "
        "Use a transparent background and leave the character silhouette clear. "
        "Negative list: no text, logos, watermarks, real-person likeness, existing or famous fictional "
        "characters, photorealism, or extra characters."
    )


def compute_illustration_cache_key(
    subject: str,
    color_name: str,
    model: str,
    quality: str,
    size: str,
    secondary_color_name: str = "",
    primary_hex: str = "",
    secondary_hex: str = "",
) -> str:
    """Compute SHA-256 cache key of (version, subject, brand colors/hex, model, quality, size)."""
    payload = (
        f"3d_v3||{subject.strip().lower()}||{color_name.strip().lower()}||{primary_hex.strip().upper()}||"
        f"{secondary_color_name.strip().lower()}||{secondary_hex.strip().upper()}||{model}||{quality}||{size}"
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
