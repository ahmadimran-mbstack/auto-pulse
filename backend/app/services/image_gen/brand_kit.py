"""Brand kit resolution, logo validation/resizing, domain cleaning, and brand warnings."""

import io
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

from PIL import Image
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.customization import CustomizationDocument, CustomizationSettings
from app.models.profile import Profile
from app.services.image_gen.config import GENERATED_IMAGES_DIR
from app.services.storage import get_storage_backend

logger = logging.getLogger(__name__)

DEFAULT_PRIMARY_HEX = "#2F80FF"
MAX_LOGO_BYTES = 2 * 1024 * 1024  # 2 MB
LOGO_MAX_SIDE_PX = 512
PROFILE_PHOTO_MAX_SIDE_PX = 512
PROFILE_PHOTO_MIN_SHORT_SIDE_PX = 800
PROFILE_PHOTO_CONSENT_VERSION = 1
BUSINESS_TAB_PATH = "/app/customize?tab=business"
HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


class BrandValidationError(ValueError):
    """Raised when logo upload, hex color, or website URL validation fails."""


def normalize_hex(val: Optional[str]) -> Optional[str]:
    s = (val or "").strip()
    if not s:
        return None
    if not s.startswith("#"):
        s = "#" + s
    if not HEX_RE.match(s):
        return None
    return s.upper()


def validate_hex_or_raise(val: Optional[str], field_name: str = "color") -> Optional[str]:
    if val is None or not str(val).strip():
        return None
    norm = normalize_hex(str(val))
    if not norm:
        raise BrandValidationError(f"Invalid {field_name}: must be a #RRGGBB hex color.")
    return norm


def lighten_hex(hex_color: str, factor: float = 0.35) -> str:
    """Blend hex_color toward white by `factor` (0..1) to produce a lighter tint."""
    clean = normalize_hex(hex_color) or DEFAULT_PRIMARY_HEX
    r = int(clean[1:3], 16)
    g = int(clean[3:5], 16)
    b = int(clean[5:7], 16)
    nr = min(255, int(round(r + (255 - r) * factor)))
    ng = min(255, int(round(g + (255 - g) * factor)))
    nb = min(255, int(round(b + (255 - b) * factor)))
    return f"#{nr:02X}{ng:02X}{nb:02X}"


def extract_clean_domain(raw_url: Optional[str]) -> str:
    """Return clean domain (no https://, no www., no path), or empty string if invalid."""
    raw = (raw_url or "").strip()
    if not raw:
        return ""
    candidate = raw if "://" in raw else f"https://{raw}"
    try:
        parsed = urlparse(candidate)
        host = (parsed.netloc or "").split("@")[-1].split(":")[0].strip().lower()
        if host.startswith("www."):
            host = host[4:]
        if not host or "." not in host or any(c.isspace() for c in host):
            return ""
        return host
    except Exception:
        return ""


def validate_website_url_or_raise(raw_url: Optional[str]) -> Optional[str]:
    """Validate a website URL without fetching it and return normalized https:// URL or None."""
    raw = (raw_url or "").strip()
    if not raw:
        return None
    if any(c.isspace() for c in raw):
        raise BrandValidationError("Website URL cannot contain spaces.")
    candidate = raw if "://" in raw else f"https://{raw}"
    parsed = urlparse(candidate)
    if parsed.scheme not in ("http", "https"):
        raise BrandValidationError("Website URL must use http or https.")
    domain = extract_clean_domain(candidate)
    if not domain or not re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", domain):
        raise BrandValidationError("Please enter a valid website domain (e.g. yourcompany.com).")
    return candidate


def _detect_image_signature(data: bytes) -> Optional[Tuple[str, str]]:
    """Verify magic bytes for PNG, JPEG, or WebP. Rejects SVG, executables, and other types."""
    if not data:
        return None
    head_lower = data[:512].lstrip().lower()
    if head_lower.startswith(b"<svg") or b"<svg" in head_lower or head_lower.startswith(b"<?xml"):
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("image/png", "png")
    if data.startswith(b"\xff\xd8\xff"):
        return ("image/jpeg", "jpg")
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ("image/webp", "webp")
    return None


def validate_and_process_logo(data: bytes, filename: str = "") -> Tuple[bytes, str, str, bytes]:
    """Validate logo bytes (PNG/JPG/WebP, max 2 MB) and produce a <=512px PNG copy.

    Returns (original_bytes, mime_type, ext, thumb_png_bytes).
    """
    if not data:
        raise BrandValidationError("Uploaded logo file is empty.")
    if len(data) > MAX_LOGO_BYTES:
        raise BrandValidationError("Logo file exceeds the 2 MB maximum size.")
    if (filename or "").lower().endswith(".svg"):
        raise BrandValidationError("SVG logos are not allowed. Please upload PNG, JPG, or WebP.")

    sig = _detect_image_signature(data)
    if not sig:
        raise BrandValidationError("Invalid logo file. Only PNG, JPG, and WebP images are accepted.")
    mime_type, ext = sig

    try:
        with Image.open(io.BytesIO(data)) as img:
            img.verify()
        with Image.open(io.BytesIO(data)) as img:
            rgba = img.convert("RGBA")
            w, h = rgba.size
            if w <= 0 or h <= 0:
                raise BrandValidationError("Logo image has invalid dimensions.")
            long_side = max(w, h)
            if long_side > LOGO_MAX_SIDE_PX:
                scale = LOGO_MAX_SIDE_PX / float(long_side)
                new_size = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
                rgba = rgba.resize(new_size, Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            rgba.save(buf, format="PNG", optimize=True)
            thumb_bytes = buf.getvalue()
    except BrandValidationError:
        raise
    except Exception as exc:
        raise BrandValidationError(f"Could not decode logo image: {exc}") from exc

    return data, mime_type, ext, thumb_bytes


def validate_and_process_profile_photo(
    data: bytes, filename: str = ""
) -> Tuple[bytes, str, str, bytes, int]:
    """Validate a profile picture (PNG/JPG/WebP, max 2 MB) and produce a square PNG copy.

    Returns (original_bytes, mime_type, ext, thumb_png_bytes, source_short_side_px).
    """
    if not data:
        raise BrandValidationError("Uploaded profile picture is empty.")
    if len(data) > MAX_LOGO_BYTES:
        raise BrandValidationError("Profile picture exceeds the 2 MB maximum size.")
    if (filename or "").lower().endswith(".svg"):
        raise BrandValidationError("SVG profile pictures are not allowed. Please upload PNG, JPG, or WebP.")

    sig = _detect_image_signature(data)
    if not sig:
        raise BrandValidationError(
            "Invalid profile picture file. Only PNG, JPG, and WebP images are accepted."
        )
    mime_type, ext = sig
    source_short_side_px = 0

    try:
        with Image.open(io.BytesIO(data)) as img:
            img.verify()
        with Image.open(io.BytesIO(data)) as img:
            rgba = img.convert("RGBA")
            w, h = rgba.size
            if w <= 0 or h <= 0:
                raise BrandValidationError("Profile picture has invalid dimensions.")
            source_short_side_px = min(w, h)
            side = source_short_side_px
            left = (w - side) // 2
            top = (h - side) // 2
            rgba = rgba.crop((left, top, left + side, top + side))
            if side > PROFILE_PHOTO_MAX_SIDE_PX:
                rgba = rgba.resize(
                    (PROFILE_PHOTO_MAX_SIDE_PX, PROFILE_PHOTO_MAX_SIDE_PX),
                    Image.Resampling.LANCZOS,
                )
            buf = io.BytesIO()
            rgba.save(buf, format="PNG", optimize=True)
            thumb_bytes = buf.getvalue()
    except BrandValidationError:
        raise
    except Exception as exc:
        raise BrandValidationError(f"Could not decode profile picture: {exc}") from exc

    return data, mime_type, ext, thumb_bytes, source_short_side_px


PLACEHOLDER_BRAND_NAMES = {"ai", "autopulse", "not provided", "none"}


def resolve_brand_mark(
    *,
    brand_name: Optional[str] = None,
    logo_path: Optional[str] = None,
    logo_paths: Optional[Sequence[Optional[str]]] = None,
    logo_configured: Optional[bool] = None,
    allow_autopulse: bool = False,
) -> Dict[str, Any]:
    """Single source of truth for top-left brand mark resolution (logo vs. brand name vs. none)."""
    raw_brand = str(brand_name or "").strip()
    lower_brand = raw_brand.lower()
    is_placeholder = (not raw_brand) or (
        lower_brand in PLACEHOLDER_BRAND_NAMES
        and not (lower_brand == "autopulse" and allow_autopulse)
    )
    clean_brand = "" if is_placeholder else raw_brand

    candidates: List[str] = []
    seen_candidates: set[str] = set()
    raw_list: Sequence[Optional[str]] = logo_paths if logo_paths is not None else [logo_path]
    for p in raw_list:
        s = str(p or "").strip()
        if s and s not in seen_candidates:
            seen_candidates.add(s)
            candidates.append(s)

    configured = bool(logo_configured) if logo_configured is not None else bool(candidates)
    logo_usable = False
    loaded_logo: Optional[Image.Image] = None
    used_logo_path: Optional[str] = None

    for cand in candidates:
        cand_path = Path(cand)
        if not cand_path.exists():
            logger.warning(f"Brand logo file missing at {cand}")
            continue
        try:
            with Image.open(cand_path) as raw_logo:
                rgba = raw_logo.convert("RGBA")
            if rgba.width <= 0 or rgba.height <= 0:
                logger.warning(f"Brand logo has invalid dimensions at {cand}")
                continue
            logo_usable = True
            loaded_logo = rgba
            used_logo_path = cand
            break
        except Exception as exc:
            logger.warning(f"Could not decode brand logo {cand}: {exc}")

    logo_load_failed = bool(configured and not logo_usable)

    if logo_usable:
        case = "logo_only"
    elif clean_brand:
        case = "brand_name_fallback" if logo_load_failed else "brand_name_only"
    else:
        case = "none"

    return {
        "logo_usable": logo_usable,
        "logo_image": loaded_logo,
        "logo_path": used_logo_path,
        "logo_load_failed": logo_load_failed,
        "brand_name": clean_brand,
        "case": case,
    }


def build_brand_warning(
    missing: List[str],
    *,
    logo_load_failed: bool = False,
    has_brand_name: bool = False,
) -> Optional[Dict[str, Any]]:
    """Build a stable brand_warning payload or None when nothing is missing."""
    labels = {
        "logo": "logo",
        "colors": "brand colors",
        "website": "website",
        "brand_name": "brand name",
    }
    missing_clean = [m for m in ("logo", "colors", "website", "brand_name") if m in (missing or [])]

    if logo_load_failed:
        lead = (
            "Your logo could not be loaded, so your brand name was used instead."
            if has_brand_name
            else "Your logo could not be loaded, so no brand mark was added."
        )
        other_missing = [m for m in missing_clean if m in ("colors", "website")]
        if other_missing:
            joined = " and ".join(labels[m] for m in other_missing)
            msg = f"{lead} Add your {joined} to get images that look like your brand."
        else:
            msg = lead
        return {
            "missing": missing_clean or ["logo"],
            "message": msg,
            "action_label": "Add brand details",
            "action_path": BUSINESS_TAB_PATH,
        }

    if not missing_clean:
        return None

    has_neither_mark = "logo" in missing_clean and "brand_name" in missing_clean
    if has_neither_mark and set(missing_clean) == {"logo", "brand_name"}:
        return {
            "missing": missing_clean,
            "message": "Your image has no logo or brand name. Add a logo or brand name to get images that look like your brand.",
            "action_label": "Add brand details",
            "action_path": BUSINESS_TAB_PATH,
        }

    parts: List[str] = []
    if "colors" in missing_clean and has_neither_mark:
        parts.append("Your image uses default colors and has no logo or brand name.")
    elif "colors" in missing_clean and "logo" in missing_clean:
        parts.append("Your image uses default colors and has no logo.")
    elif "colors" in missing_clean:
        parts.append("Your image uses default colors.")
    elif has_neither_mark:
        parts.append("Your image has no logo or brand name.")
    elif "logo" in missing_clean:
        parts.append("Your image has no logo.")
    elif "brand_name" in missing_clean:
        parts.append("Your image has no brand name.")
    elif "website" in missing_clean:
        parts.append("Your image has no website.")

    human_items: List[str] = []
    if has_neither_mark:
        human_items.append("logo or brand name")
    else:
        for m in missing_clean:
            if m in ("logo", "brand_name"):
                human_items.append(labels[m])
    for m in missing_clean:
        if m in ("colors", "website"):
            human_items.append(labels[m])

    if len(human_items) == 1:
        joined = human_items[0]
    elif len(human_items) == 2:
        joined = f"{human_items[0]} and {human_items[1]}"
    else:
        joined = ", ".join(human_items[:-1]) + f", and {human_items[-1]}"

    parts.append(f"Add your {joined} to get images that look like your brand.")
    return {
        "missing": missing_clean,
        "message": " ".join(parts),
        "action_label": "Add brand details",
        "action_path": BUSINESS_TAB_PATH,
    }


def _fetch_logo_key_to_local(user_id: str, key: Optional[str]) -> Optional[str]:
    """Fetch a single storage key to a local cache path, or return None on failure."""
    if not key:
        return None
    cache_dir = GENERATED_IMAGES_DIR / "brand_logos_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    safe_uid = re.sub(r"[^a-zA-Z0-9_-]", "_", str(user_id))[:48]
    local_path = cache_dir / f"{safe_uid}_{Path(key).name}"
    try:
        storage = get_storage_backend()
        data = storage.get(key)
        local_path.write_bytes(data)
        return str(local_path)
    except Exception as exc:
        logger.warning(f"Could not load brand logo key={key} for user={user_id}: {exc}")
        return None


def _resolve_logo_candidate_paths(
    user_id: str,
    thumb_key: Optional[str],
    orig_key: Optional[str],
) -> List[str]:
    """Fetch thumb and original logo keys in order so broken/missing thumb falls back to full logo."""
    paths: List[str] = []
    for k in (thumb_key, orig_key):
        if k and (not paths or k != thumb_key):
            p = _fetch_logo_key_to_local(user_id, k)
            if p and p not in paths:
                paths.append(p)
    return paths


def _resolve_logo_local_path(user_id: str, thumb_key: Optional[str], orig_key: Optional[str]) -> Optional[str]:
    """Resolve storage key to a local readable PNG path for Pillow."""
    paths = _resolve_logo_candidate_paths(user_id, thumb_key, orig_key)
    return paths[0] if paths else None


def _resolve_profile_photo_local_path(
    user_id: str, thumb_key: Optional[str], orig_key: Optional[str]
) -> Optional[str]:
    """Resolve the stored profile picture to a local readable path, preferring full-res orig_key."""
    key = orig_key or thumb_key
    if not key:
        return None
    cache_dir = GENERATED_IMAGES_DIR / "profile_photos_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    safe_uid = re.sub(r"[^a-zA-Z0-9_-]", "_", str(user_id))[:48]
    local_path = cache_dir / f"{safe_uid}_{Path(key).name}"
    try:
        storage = get_storage_backend()
        data = storage.get(key)
        local_path.write_bytes(data)
        return str(local_path)
    except Exception as exc:
        logger.warning(f"Could not load profile photo key={key} for user={user_id}: {exc}")
        return None


def get_brand_kit(user_id: str, db: Optional[Session] = None) -> Dict[str, Any]:
    """Return resolved brand kit + missing list + brand_warning for user_id."""
    should_close = False
    if db is None:
        db = SessionLocal()
        should_close = True

    try:
        profile = db.query(Profile).filter(Profile.user_id == user_id).first()
        cust_settings = (
            db.query(CustomizationSettings)
            .filter(CustomizationSettings.user_id == user_id)
            .first()
        )
        overrides = dict(cust_settings.overrides or {}) if cust_settings else {}

        raw_brand = str(getattr(profile, "brand_name", None) or "").strip()
        is_placeholder_brand = (not raw_brand) or (raw_brand.lower() in {"ai", "autopulse", "not provided", "none"})
        brand_name = "" if is_placeholder_brand else raw_brand

        raw_primary = normalize_hex(getattr(profile, "brand_primary_hex", None))
        raw_secondary = normalize_hex(getattr(profile, "brand_accent_hex", None))
        has_custom_colors = raw_primary is not None
        primary = raw_primary or DEFAULT_PRIMARY_HEX
        secondary = raw_secondary or lighten_hex(primary, 0.35)

        raw_site = str(overrides.get("brand_website_url") or "").strip()
        if not raw_site:
            url_doc = (
                db.query(CustomizationDocument)
                .filter(
                    CustomizationDocument.user_id == user_id,
                    CustomizationDocument.deleted_at.is_(None),
                    CustomizationDocument.source_url.isnot(None),
                    CustomizationDocument.enabled.is_(True),
                )
                .order_by(desc(CustomizationDocument.created_at))
                .first()
            )
            if url_doc and url_doc.source_url:
                raw_site = url_doc.source_url.strip()
        domain = extract_clean_domain(raw_site)

        orig_key = getattr(profile, "brand_logo_key", None)
        thumb_key = getattr(profile, "brand_logo_thumb_key", None)
        logo_configured = bool(thumb_key or orig_key)
        logo_candidates = _resolve_logo_candidate_paths(user_id, thumb_key, orig_key)
        mark = resolve_brand_mark(
            brand_name=raw_brand,
            logo_paths=logo_candidates,
            logo_configured=logo_configured,
        )
        logo_path = mark["logo_path"]
        brand_name = mark["brand_name"]
        if mark["logo_image"] is not None:
            mark["logo_image"].close()
        logger.info(
            f"[BRAND_MARK] user={user_id} case={mark['case']} logo_path={logo_path} logo_load_failed={mark['logo_load_failed']}"
        )
        photo_orig_key = getattr(profile, "profile_photo_key", None)
        photo_thumb_key = getattr(profile, "profile_photo_thumb_key", None)
        photo_path = _resolve_profile_photo_local_path(user_id, photo_thumb_key, photo_orig_key)
        photo_short_side = getattr(profile, "profile_photo_short_side_px", None)
        photo_consent_at = getattr(profile, "profile_photo_consent_at", None)
        photo_consent_version = getattr(profile, "profile_photo_consent_version", None)
        use_photo_in_posts = bool(getattr(profile, "use_profile_photo_in_posts", False))
        photo_mode = str(getattr(profile, "profile_photo_mode", "real_cutout") or "real_cutout")
        character_consent_at = getattr(profile, "profile_photo_character_consent_at", None)
        character_key = getattr(profile, "profile_photo_character_key", None)
        character_style = getattr(profile, "profile_photo_character_style", None)
        character_version = int(getattr(profile, "profile_photo_character_version", 0) or 0)
        scene_consent_at = getattr(profile, "profile_photo_scene_consent_at", None)
        scene_key = getattr(profile, "profile_photo_scene_key", None)
        scene_style = getattr(profile, "profile_photo_scene_style", None)
        scene_version = int(getattr(profile, "profile_photo_scene_version", 0) or 0)
        scene_face_box = getattr(profile, "profile_photo_scene_face_box", None)
        effective_consent_at = (
            photo_consent_at
            or (scene_consent_at if photo_mode == "ai_scene" else None)
            or (character_consent_at if photo_mode == "character_avatar" else None)
        )

        missing: List[str] = []
        if not mark["logo_usable"] and not brand_name:
            missing.extend(["logo", "brand_name"])
        if not has_custom_colors:
            missing.append("colors")
        if not domain:
            missing.append("website")

        return {
            "brand_name": brand_name,
            "domain": domain,
            "website_url": raw_site,
            "logo_path": logo_path,
            "logo_paths": logo_candidates,
            "logo_configured": logo_configured,
            "logo_usable": mark["logo_usable"],
            "logo_load_failed": mark["logo_load_failed"],
            "brand_mark_case": mark["case"],
            "logo_key": orig_key,
            "logo_thumb_key": thumb_key,
            "profile_photo_key": photo_orig_key,
            "profile_photo_thumb_key": photo_thumb_key,
            "profile_photo_path": photo_path,
            "profile_photo_short_side_px": photo_short_side,
            "profile_photo_consent_at": effective_consent_at,
            "profile_photo_consent_version": photo_consent_version,
            "use_profile_photo_in_posts": use_photo_in_posts,
            "profile_photo_mode": photo_mode,
            "profile_photo_character_consent_at": character_consent_at,
            "profile_photo_character_key": character_key,
            "profile_photo_character_style": character_style,
            "profile_photo_character_version": character_version,
            "profile_photo_scene_consent_at": scene_consent_at,
            "profile_photo_scene_key": scene_key,
            "profile_photo_scene_style": scene_style,
            "profile_photo_scene_version": scene_version,
            "profile_photo_scene_face_box": scene_face_box,
            "primary": primary,
            "secondary": secondary,
            "has_custom_colors": has_custom_colors,
            "missing": missing,
            "brand_warning": build_brand_warning(
                missing,
                logo_load_failed=mark["logo_load_failed"],
                has_brand_name=bool(brand_name),
            ),
        }
    finally:
        if should_close:
            db.close()
