from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
import datetime
import io
import logging
import re
from pathlib import Path
from typing import Any, Dict, Optional
from uuid import uuid4

from PIL import Image, ImageOps
from sqlalchemy import desc, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import object_session

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.image_log import ImageGenerationLog
from app.services.image_gen.config import IMAGE_MODEL
from app.services.image_gen.generator import generate_post_image
from app.services.storage import get_storage_backend


logger = logging.getLogger(__name__)

IMAGE_SIGNED_URL_TTL_SECONDS = 3600
IMAGE_STUCK_MINUTES = 5

IMAGE_STATUS_NONE = "none"
IMAGE_STATUS_GENERATING = "generating"
IMAGE_STATUS_READY = "ready"
IMAGE_STATUS_FALLBACK_LAYOUT = "fallback_layout"
IMAGE_STATUS_FAILED = "failed"

IMAGE_STATUSES = frozenset({
    IMAGE_STATUS_NONE,
    IMAGE_STATUS_GENERATING,
    IMAGE_STATUS_READY,
    IMAGE_STATUS_FALLBACK_LAYOUT,
    IMAGE_STATUS_FAILED,
})
IMAGE_READY_STATUSES = frozenset({
    IMAGE_STATUS_READY,
    IMAGE_STATUS_FALLBACK_LAYOUT,
})


def normalize_image_status(status: Optional[str]) -> str:
    if not status:
        return IMAGE_STATUS_NONE
    if status not in IMAGE_STATUSES:
        raise ValueError(f"Invalid image status: {status}")
    return status


def post_has_real_image(post) -> bool:
    status = normalize_image_status(getattr(post, "image_status", None))
    return status in IMAGE_READY_STATUSES and bool(getattr(post, "image_key", None))


def new_image_keys(user_id: str, post_id) -> tuple[str, str]:
    safe_user = re.sub(r"[^a-zA-Z0-9_-]", "_", str(user_id or "user"))[:64]
    base = f"generated-images/{safe_user}/{post_id}/{uuid4().hex}"
    return f"{base}.png", f"{base}_thumb.webp"


def _read_png_bytes(png_bytes_or_path) -> bytes:
    if isinstance(png_bytes_or_path, bytes):
        return png_bytes_or_path
    if isinstance(png_bytes_or_path, bytearray):
        return bytes(png_bytes_or_path)
    return Path(png_bytes_or_path).read_bytes()


def _make_thumbnail(png_bytes: bytes) -> bytes:
    with Image.open(io.BytesIO(png_bytes)) as source:
        source = ImageOps.exif_transpose(source).convert("RGB")
        thumbnail = ImageOps.fit(
            source,
            (256, 256),
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.5),
        )
        output = io.BytesIO()
        thumbnail.save(output, format="WEBP", quality=85)
        return output.getvalue()


def save_generated_image(
    post,
    png_bytes_or_path,
    alt_text: Optional[str],
    *,
    is_fallback_layout: bool = False,
    image_log_id=None,
) -> None:
    db = object_session(post)
    if db is None:
        raise ValueError("post must be attached to a database session")

    png_bytes = _read_png_bytes(png_bytes_or_path)
    thumbnail_bytes = _make_thumbnail(png_bytes)
    image_key, thumb_key = new_image_keys(post.user_id, post.id)
    storage = get_storage_backend()
    old_values = {
        name: getattr(post, name)
        for name in (
            "image_key",
            "image_thumb_key",
            "image_status",
            "image_alt_text",
            "image_log_id",
        )
    }

    try:
        storage.put(image_key, png_bytes, content_type="image/png")
        storage.put(thumb_key, thumbnail_bytes, content_type="image/webp")
        current_status = normalize_image_status(post.image_status)
        post.image_key = image_key
        post.image_thumb_key = thumb_key
        if is_fallback_layout or current_status == IMAGE_STATUS_FALLBACK_LAYOUT:
            post.image_status = IMAGE_STATUS_FALLBACK_LAYOUT
        else:
            post.image_status = IMAGE_STATUS_READY
        post.image_alt_text = alt_text
        if image_log_id is not None:
            post.image_log_id = image_log_id
        db.commit()
    except Exception:
        db.rollback()
        for name, value in old_values.items():
            setattr(post, name, value)
        for key in (image_key, thumb_key):
            try:
                storage.delete(key)
            except Exception:
                logger.warning("Could not clean up an uploaded post image")
        raise


def get_post_image_urls(post, expires_seconds: int = IMAGE_SIGNED_URL_TTL_SECONDS) -> dict:
    result = {"image_url": None, "thumb_url": None}
    if normalize_image_status(getattr(post, "image_status", None)) not in IMAGE_READY_STATUSES:
        return result

    storage = get_storage_backend()
    for attribute, result_name in (
        ("image_key", "image_url"),
        ("image_thumb_key", "thumb_url"),
    ):
        key = getattr(post, attribute, None)
        if not key:
            continue
        try:
            result[result_name] = storage.presigned_get(
                key,
                expires_in=expires_seconds,
                inline=True,
            )
        except Exception:
            logger.warning("Could not sign a post image URL")
    return result


def reconcile_stale_image(post) -> bool:
    if normalize_image_status(getattr(post, "image_status", None)) != IMAGE_STATUS_GENERATING:
        return False

    db = object_session(post)
    if db is None:
        raise ValueError("post must be attached to a database session")
    log_row = db.get(ImageGenerationLog, post.image_log_id) if post.image_log_id else None
    now = datetime.datetime.now(datetime.timezone.utc)
    ref_time = log_row.created_at if log_row is not None else (post.updated_at or post.created_at)
    if ref_time is None:
        is_stale = True
    else:
        if ref_time.tzinfo is None:
            ref_time = ref_time.replace(tzinfo=datetime.timezone.utc)
        is_stale = ref_time < now - datetime.timedelta(minutes=IMAGE_STUCK_MINUTES)

    if not is_stale:
        return False
    post.image_status = IMAGE_STATUS_FAILED
    db.commit()
    return True


def sweep_stale_images() -> int:
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=IMAGE_STUCK_MINUTES)
    statement = text(
        "UPDATE posts SET image_status = :failed_status "
        "WHERE image_status = :generating_status "
        "AND ("
        "  (image_log_id IS NOT NULL AND EXISTS ("
        "    SELECT 1 FROM image_generation_log "
        "    WHERE image_generation_log.id = posts.image_log_id "
        "    AND image_generation_log.created_at < :cutoff"
        "  )) "
        "  OR (image_log_id IS NULL AND COALESCE(updated_at, created_at) < :cutoff)"
        ")"
    )
    with SessionLocal() as db:
        try:
            result = db.execute(
                statement,
                {
                    "failed_status": IMAGE_STATUS_FAILED,
                    "generating_status": IMAGE_STATUS_GENERATING,
                    "cutoff": cutoff,
                },
            )
            db.commit()
            return result.rowcount or 0
        except DBAPIError as exc:
            db.rollback()
            original = exc.orig
            code = getattr(original, "pgcode", None) or getattr(original, "sqlstate", None)
            if code in {"42703", "42P01"}:
                logger.warning("Skipping stale image sweep because image columns are not migrated")
                return 0
            raise


def _run_generate_in_thread(
    *,
    post_text: str,
    user_id: str,
    post_id: str,
    headline: Optional[str],
) -> Dict[str, Any]:
    with SessionLocal() as thread_db:
        return generate_post_image(
            post_text=post_text,
            user_id=user_id,
            post_id=post_id,
            headline=headline,
            template="brand_layout",
            db=thread_db,
        )


def attach_image_to_post(
    post,
    *,
    emitter=None,
    headline: Optional[str] = None,
    timeout_seconds: Optional[int] = None,
    preupload_to_slack: bool = False,
) -> Dict[str, Any]:
    """Generate, store, and link an image for `post` with a hard timeout and idempotency."""
    db = object_session(post)
    if db is None:
        raise ValueError("post must be attached to a database session")

    if post_has_real_image(post):
        urls = get_post_image_urls(post)
        brand_warning = post.image_spec.get("brand_warning") if isinstance(post.image_spec, dict) else None
        return {
            "image_status": normalize_image_status(post.image_status),
            "image_url": urls["image_url"],
            "thumb_url": urls["thumb_url"],
            "image_alt_text": post.image_alt_text,
            "brand_warning": brand_warning,
            "skipped_duplicate": True,
        }

    if not headline and isinstance(post.image_spec, dict):
        headline = post.image_spec.get("headline") or None

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    post.image_status = IMAGE_STATUS_GENERATING
    post.updated_at = now_utc
    db.commit()

    if emitter is not None:
        emitter.emit(
            "image_started",
            "Creating your image",
            agent="image",
            status="running",
            payload={"image_status": IMAGE_STATUS_GENERATING},
            flush_now=True,
        )

    effective_timeout = float(timeout_seconds or settings.IMAGE_STEP_TIMEOUT_SECONDS or 60)
    res: Optional[Dict[str, Any]] = None
    failure_reason: Optional[str] = None

    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(
        _run_generate_in_thread,
        post_text=post.caption,
        user_id=post.user_id,
        post_id=str(post.id),
        headline=headline,
    )
    try:
        res = future.result(timeout=effective_timeout)
    except FuturesTimeoutError:
        future.cancel()
        failure_reason = "image_timeout"
        logger.warning(f"Image generation timed out after {effective_timeout}s for post {post.id}")
    except Exception as exc:
        failure_reason = f"{type(exc).__name__}: {str(exc)[:180]}"
        logger.warning(f"Image generation failed for post {post.id}: {failure_reason}")
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    if not isinstance(res, dict) or res.get("status") == "failed" or not res.get("image_path"):
        post.image_status = IMAGE_STATUS_FAILED
        post.updated_at = datetime.datetime.now(datetime.timezone.utc)
        db.commit()
        tech_details = {
            "model": IMAGE_MODEL,
            "cost_usd": float((res or {}).get("cost_usd") or 0.0),
            "attempts": int((res or {}).get("attempts") or 1),
            "reason": failure_reason or (res or {}).get("failure_reason") or "image_generation_failed",
        }
        if emitter is not None:
            emitter.emit(
                "image_failed",
                f"Image failed: {tech_details['reason']}",
                agent="image",
                status="failed",
                payload={"image_status": IMAGE_STATUS_FAILED, "details": tech_details},
                flush_now=True,
            )
        return {
            "image_status": IMAGE_STATUS_FAILED,
            "image_url": None,
            "thumb_url": None,
            "image_alt_text": None,
            "brand_warning": None,
            "details": tech_details,
        }

    is_fallback_layout = bool(
        res.get("used_fallback_layout")
        or res.get("used_fallback_card")
        or res.get("status") in {IMAGE_STATUS_FALLBACK_LAYOUT, "fallback_card"}
    )
    content = res.get("content") if isinstance(res.get("content"), dict) else {}
    alt_text = (
        str(content.get("headline") or headline or post.topic_title or "Post visual")
        .strip()[:300]
    )

    latest_log = (
        db.query(ImageGenerationLog)
        .filter(ImageGenerationLog.post_id == str(post.id))
        .order_by(desc(ImageGenerationLog.created_at))
        .first()
    )

    try:
        save_generated_image(
            post,
            res["image_path"],
            alt_text,
            is_fallback_layout=is_fallback_layout,
            image_log_id=latest_log.id if latest_log else None,
        )
    except Exception as exc:
        logger.warning(f"Failed saving generated image for post {post.id}: {exc}")
        post.image_status = IMAGE_STATUS_FAILED
        post.updated_at = datetime.datetime.now(datetime.timezone.utc)
        db.commit()
        tech_details = {
            "model": IMAGE_MODEL,
            "cost_usd": float(res.get("cost_usd") or 0.0),
            "attempts": int(res.get("attempts") or 1),
            "reason": f"storage_error: {type(exc).__name__}",
        }
        if emitter is not None:
            emitter.emit(
                "image_failed",
                f"Image failed: {tech_details['reason']}",
                agent="image",
                status="failed",
                payload={"image_status": IMAGE_STATUS_FAILED, "details": tech_details},
                flush_now=True,
            )
        return {
            "image_status": IMAGE_STATUS_FAILED,
            "image_url": None,
            "thumb_url": None,
            "image_alt_text": None,
            "brand_warning": None,
            "details": tech_details,
        }

    brand_warning = res.get("brand_warning")
    if brand_warning:
        spec = dict(post.image_spec or {})
        spec["brand_warning"] = brand_warning
        post.image_spec = spec
        db.commit()

    if preupload_to_slack:
        try:
            from app.services.slack import preupload_post_image_to_slack
            preupload_post_image_to_slack(db, post)
        except Exception as exc:
            logger.warning(f"Non-fatal Slack preupload failed for post {post.id}: {exc}")

    urls = get_post_image_urls(post)
    final_status = normalize_image_status(post.image_status)
    tech_details = {
        "model": IMAGE_MODEL,
        "cost_usd": float(res.get("cost_usd") or 0.0),
        "attempts": int(res.get("attempts") or 1),
    }
    done_msg = "Image ready (simple layout)" if is_fallback_layout else "Image ready"

    if emitter is not None:
        emitter.emit(
            "image_completed",
            done_msg,
            agent="image",
            status="done",
            payload={
                "image_status": final_status,
                "image_url": urls["image_url"],
                "thumb_url": urls["thumb_url"],
                "image_alt_text": post.image_alt_text,
                "brand_warning": brand_warning,
                "details": tech_details,
            },
            flush_now=True,
        )

    return {
        "image_status": final_status,
        "image_url": urls["image_url"],
        "thumb_url": urls["thumb_url"],
        "image_alt_text": post.image_alt_text,
        "brand_warning": brand_warning,
        "details": tech_details,
    }


def get_median_image_generation_seconds(db) -> Optional[int]:
    """Compute median image generation duration in whole seconds from RunEvent pairs."""
    try:
        rows = db.execute(
            text(
                "SELECT EXTRACT(EPOCH FROM (c.created_at - s.created_at)) AS sec "
                "FROM run_events s "
                "JOIN run_events c ON c.run_id = s.run_id "
                "WHERE s.type = 'image_started' AND c.type = 'image_completed' "
                "AND c.created_at >= s.created_at "
                "ORDER BY c.created_at DESC LIMIT 50"
            )
        ).scalars().all()
        durations = sorted(float(x) for x in rows if x is not None and 0 < float(x) <= 120)
        if not durations:
            return None
        mid = len(durations) // 2
        med = durations[mid] if len(durations) % 2 == 1 else (durations[mid - 1] + durations[mid]) / 2.0
        return max(1, int(round(med)))
    except Exception:
        return None

