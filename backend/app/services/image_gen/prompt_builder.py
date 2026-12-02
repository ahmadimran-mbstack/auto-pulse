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
