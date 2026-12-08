"""Shared paragraph splitting, validation, reconstruction, and feedback logging."""

import datetime
import re
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from app.models.feedback import PostFeedbackEvent
from app.models.post import Post


def split_paragraphs(caption: str) -> List[str]:
    """Split a post caption into non-empty paragraphs separated by blank lines."""
    if not caption or not caption.strip():
        return []
    normalized = caption.replace("\r\n", "\n").replace("\r", "\n").strip()
    parts = [p.strip() for p in re.split(r"\n\s*\n+", normalized) if p.strip()]
    if not parts and normalized:
        return [normalized]
    return parts


def validate_removed_indices(total_paragraphs: int, removed_indices: List[int]) -> List[int]:
    """Validate, deduplicate, and sort removed paragraph indices, keeping >= 1 paragraph."""
    if total_paragraphs <= 0:
        return []
    cleaned = sorted({int(i) for i in removed_indices})
    for idx in cleaned:
        if idx < 0 or idx >= total_paragraphs:
            raise ValueError(f"Paragraph index {idx} is out of range (0..{total_paragraphs - 1}).")
    if len(cleaned) >= total_paragraphs:
        raise ValueError("At least one paragraph must remain.")
    return cleaned


def build_paragraph_items(
    original_caption: str,
    removed_indices: Optional[List[int]] = None,
) -> List[Dict[str, Any]]:
    """Return structured paragraph descriptors with removal status."""
    paragraphs = split_paragraphs(original_caption)
    removed_set = set(removed_indices or [])
    return [
        {
            "index": i,
            "text": text,
            "removed": i in removed_set,
        }
        for i, text in enumerate(paragraphs)
    ]


def reconstruct_caption(
    original_caption: str,
    removed_indices: Optional[List[int]] = None,
) -> str:
    """Rebuild post caption deterministically from original paragraphs minus removed indices."""
    paragraphs = split_paragraphs(original_caption)
    if not paragraphs:
        return ""
    removed_set = set(removed_indices or [])
    kept = [p for i, p in enumerate(paragraphs) if i not in removed_set]
    if not kept:
        raise ValueError("At least one paragraph must remain.")
    return "\n\n".join(kept)


def _paragraph_position(idx: int, total: int) -> str:
    if idx == 0:
        return "first"
    if idx == total - 1:
        return "last"
    return "middle"


def apply_paragraph_edits(
    db: Session,
    post: Post,
    *,
    remove_index: Optional[int] = None,
    restore_index: Optional[int] = None,
    removed_indices: Optional[List[int]] = None,
    channel: str = "dashboard",
    log_feedback: bool = True,
) -> Dict[str, Any]:
    """Apply lossless paragraph remove/restore edits to a Post and optionally log feedback."""
    if getattr(post, "original_caption", None) is None:
        post.original_caption = post.caption or ""

    base_caption = post.original_caption or ""
    paragraphs = split_paragraphs(base_caption)
    total = len(paragraphs)
    current_removed = list(getattr(post, "removed_paragraph_indices", None) or [])

    changed_events: List[tuple[str, int]] = []

    if removed_indices is not None:
        next_removed = validate_removed_indices(total, removed_indices)
        prev_set = set(current_removed)
        next_set = set(next_removed)
        for idx in sorted(next_set - prev_set):
            changed_events.append(("paragraph_removed", idx))
        for idx in sorted(prev_set - next_set):
            changed_events.append(("paragraph_restored", idx))
    elif remove_index is not None:
        candidate = list(current_removed) + [int(remove_index)]
        next_removed = validate_removed_indices(total, candidate)
        if int(remove_index) not in set(current_removed):
            changed_events.append(("paragraph_removed", int(remove_index)))
    elif restore_index is not None:
        target = int(restore_index)
        if target < 0 or target >= total:
            raise ValueError(f"Paragraph index {target} is out of range (0..{total - 1}).")
        next_removed = [i for i in current_removed if i != target]
        next_removed = validate_removed_indices(total, next_removed)
        if target in set(current_removed):
            changed_events.append(("paragraph_restored", target))
    else:
        next_removed = validate_removed_indices(total, current_removed)

    post.removed_paragraph_indices = next_removed
    post.caption = reconstruct_caption(base_caption, next_removed) if paragraphs else (post.caption or "")
    post.updated_at = datetime.datetime.now(datetime.timezone.utc)

    if log_feedback and changed_events:
        safe_channel = channel if channel in ("slack", "email_link", "dashboard", "system") else "system"
        for event_type, idx in changed_events:
            db.add(
                PostFeedbackEvent(
                    user_id=str(post.user_id),
                    post_id=post.id,
                    decision_log_id=getattr(post, "format_decision_id", None),
                    event_type=event_type,
                    channel=safe_channel,
                    payload={
                        "paragraph_index": idx,
                        "paragraph_position": _paragraph_position(idx, total),
                        "removed_count": len(next_removed),
                        "total_paragraphs": total,
                        "media_format": getattr(post, "media_format", "text_only") or "text_only",
                        "post_format": getattr(post, "post_format", None),
                    },
                )
            )

    return {
        "caption": post.caption,
        "original_caption": post.original_caption,
        "removed_paragraph_indices": next_removed,
        "paragraphs": build_paragraph_items(base_caption, next_removed),
    }
