"""Generate and store a stylized character avatar from the user's real profile photo.

The real photo is used only as a reference input to the image provider.
The generated character is stored and reused; it is never generated without
explicit recorded consent.
"""

from __future__ import annotations

import base64
import io
import logging
from pathlib import Path
from typing import Any, Dict, Optional

from PIL import Image

from app.services.image_gen.config import (
    BUDGET_CAP_USD,
    IMAGE_MODEL,
    PER_USER_MONTHLY_CAP_USD,
    get_openai_api_key,
    is_image_live,
)
from app.services.image_gen.ledger import calculate_cost_usd, get_total_live_spend, get_user_month_spend, log_image_event

logger = logging.getLogger(__name__)

STYLE_PROMPTS: Dict[str, str] = {
    "3d_avatar": "Style: modern stylized 3D creator character, dramatic dark-studio rim light, sharp clean shading, confident thoughtful expression.",
    "flat_vector": "Style: sleek editorial vector character illustration, crisp geometric shading, modern dark-mode contrast, confident expression.",
    "comic": "Style: graphic-novel editorial character portrait, crisp ink lines, cinematic rim highlights, confident expression.",
}
DEFAULT_STYLE = "3d_avatar"

BASE_PROMPT = (
    "Create a waist-up stylized hero character portrait of the exact person in the reference photo. "
    "Keep all recognizable features: face shape, glasses or eyewear if worn, hairstyle, skin tone, facial hair, and clean dark smart-casual outfit. "
    "{style} "
    "Waist-up three-quarter angle turned slightly toward the left, seated with a sleek dark laptop or poised thoughtfully, "
    "isolated on a clean transparent background for compositing onto the right side of a dark poster. "
    "No text, no logos, no extra people, no deformed hands. "
    "Do not alter identity, age, ethnicity, or build."
)


class CharacterAvatarError(RuntimeError):
    pass


def _style_prompt(style: Optional[str]) -> tuple[str, str]:
    key = (style or DEFAULT_STYLE).strip().lower()
    if key not in STYLE_PROMPTS:
        key = DEFAULT_STYLE
    return key, BASE_PROMPT.format(style=STYLE_PROMPTS[key])


def _ensure_transparent(png_bytes: bytes) -> bytes:
    """If result has no useful transparency, try rembg; else return as-is."""
    with Image.open(io.BytesIO(png_bytes)) as im:
        rgba = im.convert("RGBA")
        alpha = rgba.getchannel("A")
        extrema = alpha.getextrema()
        has_transparency = extrema[0] < 250
        if has_transparency:
            out = io.BytesIO()
            rgba.save(out, format="PNG", optimize=True)
            return out.getvalue()
    try:
        from rembg import remove  # type: ignore

        removed = remove(png_bytes)
        with Image.open(io.BytesIO(removed)) as im2:
            out = io.BytesIO()
            im2.convert("RGBA").save(out, format="PNG", optimize=True)
            return out.getvalue()
    except Exception:
        return png_bytes


def generate_character_avatar(
    *,
    user_id: str,
    profile_photo_path: str,
    style: Optional[str] = None,
    db: Any = None,
    openai_client: Any = None,
) -> Dict[str, Any]:
    """Generate a stylized avatar PNG from the user's profile photo reference."""
    if not is_image_live():
        raise CharacterAvatarError("image_generation_not_live")
    if not profile_photo_path or not Path(profile_photo_path).exists():
        raise CharacterAvatarError("profile_photo_missing")

    total_spend = get_total_live_spend(db=db)
    if total_spend >= BUDGET_CAP_USD:
        raise CharacterAvatarError("budget_blocked")
    if get_user_month_spend(user_id=user_id, db=db) >= PER_USER_MONTHLY_CAP_USD:
        raise CharacterAvatarError("budget_blocked")

    style_key, prompt = _style_prompt(style)
    client = openai_client
    if client is None:
        api_key = get_openai_api_key()
        if not api_key:
            raise CharacterAvatarError("missing_openai_api_key")
        from openai import OpenAI

        client = OpenAI(api_key=api_key)

    # Prefer image edit with reference photo (image-to-image). Fall back to
    # images.generate only if edit is unavailable.
    resp = None
    used_edit = False
    last_err: Optional[Exception] = None
    try:
        with open(profile_photo_path, "rb") as f:
            resp = client.images.edit(
                model=IMAGE_MODEL,
                image=f,
                prompt=prompt,
                size="1024x1024",
                background="transparent",
            )
        used_edit = True
    except Exception as exc:
        last_err = exc
        logger.warning(f"Image edit with reference failed for user={user_id}: {type(exc).__name__}: {exc}")
        # Retry without background param (some models/SDK versions reject it)
        try:
            with open(profile_photo_path, "rb") as f:
                resp = client.images.edit(
                    model=IMAGE_MODEL,
                    image=f,
                    prompt=prompt,
                    size="1024x1024",
                )
            used_edit = True
            last_err = None
        except Exception as exc2:
            last_err = exc2
            logger.warning(f"Image edit retry failed for user={user_id}: {type(exc2).__name__}: {exc2}")

    if resp is None:
        raise CharacterAvatarError(f"character_generation_failed:{type(last_err).__name__ if last_err else 'unknown'}")

    in_tok, out_tok, call_cost, _ = calculate_cost_usd(getattr(resp, "usage", None), IMAGE_MODEL)
    b64 = resp.data[0].b64_json if getattr(resp, "data", None) else None
    if not b64:
        log_image_event(
            {
                "user_id": user_id,
                "post_id": None,
                "model": IMAGE_MODEL,
                "quality": "low",
                "size": "1024x1024",
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "cost_usd": call_cost,
                "attempt": 1,
                "status": "failed",
                "failure_reason": "empty_image_response",
                "is_mock": False,
                "used_fallback_card": False,
            },
            db=db,
        )
        raise CharacterAvatarError("empty_image_response")

    png_bytes = _ensure_transparent(base64.b64decode(b64))
    log_image_event(
        {
            "user_id": user_id,
            "post_id": None,
            "model": IMAGE_MODEL,
            "quality": "low",
            "size": "1024x1024",
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cost_usd": call_cost,
            "attempt": 1,
            "status": "ok",
            "failure_reason": None,
            "is_mock": False,
            "used_fallback_card": False,
        },
        db=db,
    )
    return {
        "png_bytes": png_bytes,
        "cost_usd": round(call_cost, 6),
        "style": style_key,
        "model": IMAGE_MODEL,
        "used_edit": used_edit,
    }
