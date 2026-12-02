"""Single spend ledger, event logger, and token-based cost calculator for image generation."""

import datetime
import logging
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.image_log import ImageGenerationLog
from app.services.image_gen.config import WORST_CASE_COST_USD, get_token_prices

logger = logging.getLogger(__name__)


def log_image_event(record: Dict[str, Any], db: Optional[Session] = None) -> None:
    """Write a single row to image_generation_log."""
    should_close = False
    if db is None:
        db = SessionLocal()
        should_close = True
    try:
        row = ImageGenerationLog(
            user_id=str(record["user_id"]),
            post_id=str(record["post_id"]) if record.get("post_id") is not None else None,
            model=str(record.get("model") or "fallback_card"),
            quality=str(record.get("quality") or "low"),
            size=str(record.get("size") or "1024x1024"),
            input_tokens=int(record.get("input_tokens") or 0),
            output_tokens=int(record.get("output_tokens") or 0),
            cost_usd=float(record.get("cost_usd") or 0.0),
            attempt=int(record.get("attempt") or 1),
            status=str(record.get("status") or "fallback_card"),
            failure_reason=record.get("failure_reason"),
            is_mock=bool(record.get("is_mock", True)),
            used_fallback_card=bool(record.get("used_fallback_card", False)),
        )
        db.add(row)
        db.commit()
    except Exception as exc:
        logger.warning(f"Failed to write image_generation_log row: {exc}")
        try:
            db.rollback()
        except Exception:
            pass
    finally:
        if should_close:
            db.close()


def get_total_live_spend(db: Optional[Session] = None) -> float:
    """Return total live USD spend across all non-mock rows in image_generation_log."""
    should_close = False
    if db is None:
        db = SessionLocal()
        should_close = True
    try:
        total = db.scalar(
            select(func.coalesce(func.sum(ImageGenerationLog.cost_usd), 0)).where(
                ImageGenerationLog.is_mock.is_(False)
            )
        )
        return round(float(total or 0.0), 6)
    except Exception as exc:
        logger.warning(f"Failed to query get_total_live_spend: {exc}")
        return 0.0
    finally:
        if should_close:
            db.close()


def get_user_month_spend(user_id: str, db: Optional[Session] = None) -> float:
    """Return current-month live USD spend for user_id (non-mock rows only)."""
    now = datetime.datetime.now(datetime.timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    should_close = False
    if db is None:
        db = SessionLocal()
        should_close = True
    try:
        total = db.scalar(
            select(func.coalesce(func.sum(ImageGenerationLog.cost_usd), 0)).where(
                ImageGenerationLog.user_id == str(user_id),
                ImageGenerationLog.is_mock.is_(False),
                ImageGenerationLog.created_at >= month_start,
            )
        )
        return round(float(total or 0.0), 6)
    except Exception as exc:
        logger.warning(f"Failed to query get_user_month_spend for {user_id}: {exc}")
        return 0.0
    finally:
        if should_close:
            db.close()


def get_post_live_generation_count(post_id: str, db: Optional[Session] = None) -> int:
    """Count successful live image generations for post_id (used to enforce max_regenerates_per_post)."""
    should_close = False
    if db is None:
        db = SessionLocal()
        should_close = True
    try:
        cnt = db.scalar(
            select(func.count(ImageGenerationLog.id)).where(
                ImageGenerationLog.post_id == str(post_id),
                ImageGenerationLog.is_mock.is_(False),
                ImageGenerationLog.status == "ok",
            )
        )
        return int(cnt or 0)
    except Exception as exc:
        logger.warning(f"Failed to query get_post_live_generation_count for {post_id}: {exc}")
        return 0
    finally:
        if should_close:
            db.close()


def calculate_cost_usd(usage: Any, model: str) -> Tuple[int, int, float, bool]:
    """Compute (input_tokens, output_tokens, cost_usd, used_worst_case) from API usage.

    If usage is missing or has zero tokens, logs a warning and returns WORST_CASE_COST_USD ($0.05).
    """
    if usage is None:
        logger.warning(f"OpenAI image response missing usage for model={model}; using worst-case ${WORST_CASE_COST_USD:.2f}")
        return 0, 0, WORST_CASE_COST_USD, True

    def _get(obj: Any, key: str, default: Any = 0) -> Any:
        if isinstance(obj, dict):
            return obj.get(key, default)
        return getattr(obj, key, default)

    input_tokens = int(_get(usage, "input_tokens", 0) or 0)
    output_tokens = int(_get(usage, "output_tokens", 0) or 0)
    if input_tokens == 0 and output_tokens == 0:
        logger.warning(f"OpenAI image usage reported 0 tokens for model={model}; using worst-case ${WORST_CASE_COST_USD:.2f}")
        return 0, 0, WORST_CASE_COST_USD, True

    prices = get_token_prices(model)
    details = _get(usage, "input_tokens_details", None)
    text_in = int(_get(details, "text_tokens", input_tokens) or 0) if details else input_tokens
    image_in = int(_get(details, "image_tokens", 0) or 0) if details else 0

    cost = (
        (text_in / 1_000_000.0) * prices["text_input"]
        + (image_in / 1_000_000.0) * prices["image_input"]
        + (output_tokens / 1_000_000.0) * prices["image_output"]
    )
    return input_tokens, output_tokens, round(cost, 6), False
