"""OpenAI image generation and object-storage persistence for LinkedIn posts."""

import base64
import io
import logging
from typing import Any, Dict, Optional
import uuid

import httpx
from PIL import Image

from app.core.config import settings
from app.services.storage import get_storage_backend
from app.services.usage_logger import log_image_call

logger = logging.getLogger(__name__)


def build_image_prompt(
    *,
    post_text: str,
    topic_label: str,
    angle: str = "",
    brand_primary_hex: Optional[str] = None,
    brand_accent_hex: Optional[str] = None,
) -> str:
    """Build a clean, text-free editorial illustration prompt for LinkedIn."""
    primary = brand_primary_hex or "#0F172A"
    accent = brand_accent_hex or "#38BDF8"
    subject = (topic_label or angle or post_text[:120] or "software engineering architecture").strip()
    angle_snippet = angle.strip()[:160] if angle else ""
    focus = f"{subject} ({angle_snippet})" if angle_snippet and angle_snippet.lower() not in subject.lower() else subject
    return (
        f"Minimalist modern editorial illustration for a LinkedIn technical post about: {focus}. "
        f"Clean geometric shapes, subtle depth, color palette anchored by {primary} and accent {accent}. "
        "No text, no words, no letters, no numbers, no watermarks, no logos."
    )


def _normalize_png_bytes(raw_bytes: bytes) -> tuple[bytes, str]:
    """Validate image bytes with Pillow and normalize to PNG."""
    with Image.open(io.BytesIO(raw_bytes)) as img:
        fmt = (img.format or "PNG").upper()
        if fmt == "PNG":
            return raw_bytes, "image/png"
        out = io.BytesIO()
        converted = img.convert("RGBA") if img.mode in ("P", "LA") else img.convert("RGB")
        converted.save(out, format="PNG")
        return out.getvalue(), "image/png"


def generate_and_store_ai_image(
    *,
    user_id: str,
    post_text: str,
    topic_label: str,
    angle: str = "",
    profile: Optional[Any] = None,
    openai_client: Optional[Any] = None,
) -> Dict[str, Any]:
    """Generate an AI image via OpenAI Images API, store in StorageBackend, and log cost."""
    api_key = (settings.OPENAI_API_KEY or "").strip()
    if openai_client is None:
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured")
        from openai import OpenAI
        client = OpenAI(api_key=api_key, timeout=60.0)
    else:
        client = openai_client

    if isinstance(profile, dict):
        primary_hex = profile.get("brand_primary_hex")
        accent_hex = profile.get("brand_accent_hex")
    else:
        primary_hex = getattr(profile, "brand_primary_hex", None)
        accent_hex = getattr(profile, "brand_accent_hex", None)

    prompt = build_image_prompt(
        post_text=post_text,
        topic_label=topic_label,
        angle=angle,
        brand_primary_hex=primary_hex,
        brand_accent_hex=accent_hex,
    )
    model_id = (settings.OPENAI_IMAGE_MODEL or "gpt-image-1").strip()
    size = (settings.OPENAI_IMAGE_SIZE or "1024x1024").strip()

    kwargs: Dict[str, Any] = {
        "model": model_id,
        "prompt": prompt,
        "size": size,
    }
    if model_id.startswith("gpt-image"):
        kwargs["quality"] = (settings.OPENAI_IMAGE_QUALITY or "medium").strip()

    resp = client.images.generate(**kwargs)
    data_list = getattr(resp, "data", None) or []
    if not data_list:
        raise RuntimeError("OpenAI image generation returned no image data")

    item = data_list[0]
    b64_data = getattr(item, "b64_json", None)
    url_data = getattr(item, "url", None)

    raw_bytes: Optional[bytes] = None
    if b64_data:
        raw_bytes = base64.b64decode(b64_data)
    elif url_data:
        with httpx.Client(timeout=30.0) as http:
            dl = http.get(url_data)
            dl.raise_for_status()
            raw_bytes = dl.content

    if not raw_bytes:
        raise RuntimeError("OpenAI image response contained neither b64_json nor downloadable url")

    png_bytes, content_type = _normalize_png_bytes(raw_bytes)
    storage_key = f"post_images/{user_id}/{uuid.uuid4().hex}.png"
    get_storage_backend().put(storage_key, png_bytes, content_type=content_type)

    try:
        log_image_call(model_id)
    except Exception as log_exc:
        logger.warning(f"Image cost logging skipped for {model_id}: {log_exc}")

    alt_text = (topic_label or angle or "LinkedIn post illustration").strip()[:300]
    return {
        "kind": "ai_image",
        "storage_key": storage_key,
        "content_type": content_type,
        "model": model_id,
        "prompt": prompt,
        "alt_text": alt_text,
    }
