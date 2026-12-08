"""Generate an AI editorial scene portrait from the user's own profile photo reference."""

from __future__ import annotations

import base64
import io
import logging
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from PIL import Image

from app.services.image_gen.config import BUDGET_CAP_USD, IMAGE_MODEL, PER_USER_MONTHLY_CAP_USD, get_openai_api_key, is_image_live
from app.services.image_gen.ledger import calculate_cost_usd, get_total_live_spend, get_user_month_spend, log_image_event

logger = logging.getLogger(__name__)

SCENE_STYLES: Dict[str, str] = {
    "laptop_desk": (
        "seated at a sleek dark desk looking thoughtfully toward an open dark laptop in the lower-right foreground, "
        "hand resting near chin, dark studio room with vibrant {brand_color} ambient backlight and rim lighting"
    ),
    "studio": "standing in a dark editorial studio, angled slightly left, soft key light and {brand_color} rim glow",
    "stage_talk": "on a dark keynote stage with soft bokeh spotlight and {brand_color} rim light",
    "outdoor": "night city studio terrace at dusk, deep dark bokeh lights with {brand_color} accent glow",
}
DEFAULT_SCENE_STYLE = "laptop_desk"

PROMPT_TEMPLATE = (
    "Edit the reference photo into a high-contrast dark-mode editorial creator poster portrait of the SAME person: "
    "preserve the exact facial identity, face shape, glasses or eyewear if present, hairstyle, skin tone, and facial hair. "
    "Dress in a clean dark minimal outfit. Scene: {scene_description}. "
    "Composition: vertical 4:5 poster frame. Position the person and any laptop/desk strictly in the RIGHT 52 percent of the frame, "
    "head and upper torso filling the right side from 18 percent down to 82 percent height, angled slightly toward the center-left. "
    "Keep the entire LEFT 48 percent of the frame pitch-dark (#070510) clean negative space for typography and cards, "
    "and keep the bottom 16 percent dark low-clutter shadow so centered bottom text stays crisp. "
    "Dramatic {brand_color} rim lighting along hair and shoulders with a soft vertical {brand_color} glow behind the subject on the right. "
    "No text, no logos, no watermarks, no extra people, no distorted or duplicated hands or fingers. "
    "Do not alter the face, age, ethnicity, or build."
)


class SceneGenerationError(RuntimeError):
    pass


def _detect_face_box(image: Image.Image) -> Optional[Tuple[int, int, int, int]]:
    """Return (x1,y1,x2,y2) of the single detected face, or None if unavailable/fail."""
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception:
        logger.warning("cv2/numpy not installed; skipping face-zone validation")
        return (-1, -1, -1, -1)  # sentinel: unavailable
    arr = np.array(image.convert("RGB"))
    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(80, 80))
    if len(faces) != 1:
        return None
    x, y, w, h = faces[0]
    return (int(x), int(y), int(x + w), int(y + h))


def _face_in_zone(face_box: Tuple[int, int, int, int], size: Tuple[int, int]) -> bool:
    if face_box == (-1, -1, -1, -1):
        return True  # detector unavailable
    x1, y1, x2, y2 = face_box
    w, h = size
    # face should be in right half and roughly upper-middle
    cx = (x1 + x2) / 2
    cy = (y1 + y2) / 2
    return cx >= w * 0.45 and cy <= h * 0.65 and cy >= h * 0.15


def generate_profile_scene(
    *,
    user_id: str,
    profile_photo_path: str,
    style: Optional[str] = None,
    brand_primary: str = "#1F4D3A",
    db: Any = None,
    openai_client: Any = None,
) -> Dict[str, Any]:
    if not is_image_live():
        raise SceneGenerationError("image_generation_not_live")
    if not profile_photo_path or not Path(profile_photo_path).exists():
        raise SceneGenerationError("profile_photo_missing")
    if get_total_live_spend(db=db) >= BUDGET_CAP_USD or get_user_month_spend(user_id=user_id, db=db) >= PER_USER_MONTHLY_CAP_USD:
        raise SceneGenerationError("budget_blocked")

    style_key = (style or DEFAULT_SCENE_STYLE).strip().lower()
    if style_key not in SCENE_STYLES:
        style_key = DEFAULT_SCENE_STYLE
    prompt = PROMPT_TEMPLATE.format(scene_description=SCENE_STYLES[style_key].format(brand_color=brand_primary), brand_color=brand_primary)

    client = openai_client
    if client is None:
        api_key = get_openai_api_key()
        if not api_key:
            raise SceneGenerationError("missing_openai_api_key")
        from openai import OpenAI
        client = OpenAI(api_key=api_key)

    last_reason = "scene_generation_failed"
    total_cost = 0.0
    for attempt in range(2):
        try:
            with open(profile_photo_path, "rb") as f:
                resp = client.images.edit(
                    model=IMAGE_MODEL,
                    image=f,
                    prompt=prompt,
                    size="1024x1536",
                )
        except Exception as exc:
            last_reason = f"openai_error:{type(exc).__name__}"
            logger.warning(f"Scene generation attempt failed user={user_id}: {last_reason}")
            continue
        in_tok, out_tok, call_cost, _ = calculate_cost_usd(getattr(resp, "usage", None), IMAGE_MODEL)
        total_cost += call_cost
        b64 = resp.data[0].b64_json if getattr(resp, "data", None) else None
        if not b64:
            last_reason = "empty_image_response"
            continue
        img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
        # resize/crop to exact 1080x1350
        from PIL import ImageOps as _IO
        img = _IO.fit(img, (1080, 1350), method=Image.Resampling.LANCZOS, centering=(0.65, 0.4))
        face_box = _detect_face_box(img)
        if face_box is None or not _face_in_zone(face_box, img.size):
            last_reason = "face_zone_check_failed"
            log_image_event({"user_id": user_id, "post_id": None, "model": IMAGE_MODEL, "quality": "low", "size": "1024x1536", "input_tokens": in_tok, "output_tokens": out_tok, "cost_usd": call_cost, "attempt": attempt+1, "status": "failed", "failure_reason": last_reason, "is_mock": False, "used_fallback_card": False}, db=db)
            continue
        out = io.BytesIO(); img.save(out, format="PNG", optimize=True)
        log_image_event({"user_id": user_id, "post_id": None, "model": IMAGE_MODEL, "quality": "low", "size": "1024x1536", "input_tokens": in_tok, "output_tokens": out_tok, "cost_usd": call_cost, "attempt": attempt+1, "status": "ok", "failure_reason": None, "is_mock": False, "used_fallback_card": False}, db=db)
        return {"png_bytes": out.getvalue(), "cost_usd": round(total_cost, 6), "style": style_key, "face_box": None if face_box == (-1,-1,-1,-1) else {"x1":face_box[0],"y1":face_box[1],"x2":face_box[2],"y2":face_box[3]}, "model": IMAGE_MODEL}
    raise SceneGenerationError(last_reason)
