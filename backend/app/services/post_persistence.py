"""Unified helper to persist a pipeline-generated Post and link its FormatDecisionLog."""

import datetime
from typing import Any, Dict, Optional
import uuid

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.post import Post
from app.services.format_selector import FormatDecisionResult, persist_format_decision_log
from app.services.image import build_post_image_spec
from app.services.prompts import PROMPT_VERSION


def persist_generated_post(
    db: Session,
    *,
    user_id: str,
    run_date: datetime.date,
    final_state: Dict[str, Any],
    draft: Optional[Dict[str, Any]] = None,
    profile: Optional[Any] = None,
    run_id: Optional[str] = None,
    publish_at: Optional[datetime.datetime] = None,
    approval_send_at: Optional[datetime.datetime] = None,
    approval_source: Optional[str] = None,
    needs_review: Optional[bool] = None,
    commit: bool = True,
) -> Post:
    """Create and persist a Post from pipeline output with image_spec, original_caption, and decision log."""
    effective_draft = draft if draft is not None else (final_state.get("draft") or {})
    chosen = final_state.get("chosen") or final_state.get("chosen_topic") or {}
    finder_out = final_state.get("finder_output") or {}
    candidates = final_state.get("candidates") or []

    raw_sources = final_state.get("sources") or finder_out.get("sources") or []
    if candidates:
        sources_list = [
            {
                "title": c.get("title"),
                "url": c.get("url"),
                "published_at": c.get("published_at"),
            }
            for c in candidates[:5]
        ]
    elif isinstance(raw_sources, list):
        sources_list = raw_sources
    else:
        sources_list = []

    caption = (effective_draft.get("post_text") or effective_draft.get("caption") or "").strip()
    media_format = final_state.get("media_format") or (
        "branded_card" if settings.AUTO_IMAGE_ENABLED else "text_only"
    )
    generated_image = final_state.get("generated_image")

    image_spec = build_post_image_spec(
        draft=effective_draft,
        chosen=chosen,
        profile=profile,
        auto_image_enabled=settings.AUTO_IMAGE_ENABLED,
        media_format=media_format,
        generated_image=generated_image,
    )

    topic_title = (
        chosen.get("title")
        or finder_out.get("topic_title")
        or effective_draft.get("image_headline")
        or "Industry Update"
    )
    hashtags_raw = effective_draft.get("hashtags")
    hashtags = hashtags_raw if isinstance(hashtags_raw, list) else []

    post = Post(
        user_id=user_id,
        run_date=run_date,
        status="draft",
        approval_source=approval_source,
        publish_at=publish_at,
        approval_send_at=approval_send_at,
        topic_title=str(topic_title),
        topic_label=final_state.get("topic_label") or finder_out.get("topic_label"),
        topic_url=str(chosen.get("url") or ""),
        key_facts=final_state.get("key_facts") or finder_out.get("key_facts"),
        angle=final_state.get("angle") or finder_out.get("angle"),
        hook_type=final_state.get("hook_type"),
        hook_style=final_state.get("hook_style") or final_state.get("hook_type"),
        post_format=final_state.get("post_format"),
        media_format=media_format if media_format in ("text_only", "branded_card", "ai_image") else "text_only",
        ai_score=final_state.get("ai_score"),
        needs_review=bool(final_state.get("needs_review", False) if needs_review is None else needs_review),
        sources=sources_list,
        caption=caption,
        original_caption=caption,
        removed_paragraph_indices=[],
        hashtags=hashtags,
        image_spec=image_spec,
        llm_model=settings.LLM_MODEL,
        prompt_version=PROMPT_VERSION,
    )
    db.add(post)
    db.flush()

    fmt_dec = final_state.get("format_decision")
    if isinstance(fmt_dec, dict) and fmt_dec.get("post_format"):
        decision_obj = FormatDecisionResult(
            post_format=str(fmt_dec.get("post_format")),
            media_format=str(fmt_dec.get("chosen_media_format_final") or fmt_dec.get("media_format") or media_format),
            candidate_scores=fmt_dec.get("candidate_scores") or {},
            context_features=fmt_dec.get("context_features") or {},
            exploration_flag=bool(fmt_dec.get("exploration_flag", False)),
            algorithm_version=str(fmt_dec.get("algorithm_version") or "v1"),
        )
        decision_id = persist_format_decision_log(
            db,
            user_id=user_id,
            run_id=run_id,
            decision=decision_obj,
            post_id=post.id,
            fallback_reason=final_state.get("image_fallback_reason"),
        )
        if decision_id is not None:
            post.format_decision_id = decision_id

    if commit:
        db.commit()
        db.refresh(post)
    return post
