import base64
import datetime
import logging
from typing import Any, Dict, List, Optional
import uuid
import zoneinfo
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
http_status = status
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.auth import User, current_user
from app.core.config import settings
from app.core.limiter import rate_limit
from app.db.session import get_db
from app.models.approval import Approval
from app.models.post import GenerationRun, Post
from app.models.publication import PostPublication
from app.repositories import connection as connection_repo
from app.repositories import post as post_repo
from app.repositories import profile as profile_repo
from app.schemas.post import (
    DecisionRequest,
    PaginatedPostsResponse,
    PostAgentTraceResponse,
    PostApprovalInfo,
    PostDetail,
    PostListItem,
    PostPublicationInfo,
    ProfileCardExportInfo,
    ProfileCardExportRequest,
    PublicationRetryRequest,
    ScheduleResponse,
)
from app.services.approval import decide_approval, request_approval
from app.services.content_profile import get_content_profile
from app.services.image import (
    build_image_etag,
    build_post_image_spec,
    is_profile_card_spec,
    post_has_image,
    render_post_image,
    render_profile_card_export,
)
from app.services.post_images import (
    get_post_image_urls,
    normalize_image_status,
    post_has_real_image,
    reconcile_stale_image,
)
from app.services.storage import StorageError, get_storage_backend
from app.services.pipeline import execute_pipeline
from app.services.prompts import PROMPT_VERSION
from app.services.search import get_search_adapter

router = APIRouter(prefix="/posts", tags=["posts"])
logger = logging.getLogger(__name__)


# Helper to compute publish_at in UTC from user run_date, post_time, and timezone
def compute_publish_at(
    run_date: datetime.date,
    post_time: Optional[datetime.time],
    tz_name: Optional[str],
) -> datetime.datetime:
    target_time = post_time or datetime.time(9, 0)
    try:
        user_tz = zoneinfo.ZoneInfo(tz_name or "UTC")
    except Exception:
        user_tz = datetime.timezone.utc
    local_dt = datetime.datetime.combine(run_date, target_time, tzinfo=user_tz)
    publish_dt = local_dt.astimezone(datetime.timezone.utc)
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    # If the scheduled time for today has already passed, give a 30-minute review window from now
    if publish_dt <= now_utc:
        publish_dt = now_utc + datetime.timedelta(minutes=30)
    return publish_dt


# Helper to compute upcoming post, approval, and draft timestamps in user timezone
def calculate_next_schedule(profile) -> ScheduleResponse:
    if not profile or not profile.onboarding_complete or not profile.timezone or not profile.post_time or not profile.post_days:
        return ScheduleResponse(
            next_draft_at=None,
            next_approval_at=None,
            next_post_at=None,
            approval_lead_minutes=getattr(profile, "approval_lead_minutes", 180) or 180 if profile else 180,
            timezone=profile.timezone if profile else None,
        )

    from app.services.schedule_timeline import compute_next_schedule_timeline

    tl = compute_next_schedule_timeline(profile)
    if not tl:
        return ScheduleResponse(
            next_draft_at=None,
            next_approval_at=None,
            next_post_at=None,
            approval_lead_minutes=getattr(profile, "approval_lead_minutes", 180) or 180,
            timezone=profile.timezone,
        )

    return ScheduleResponse(
        next_draft_at=tl.draft_local_iso,
        next_approval_at=tl.approval_local_iso,
        next_post_at=tl.publish_local_iso,
        approval_lead_minutes=getattr(profile, "approval_lead_minutes", 180) or 180,
        timezone=tl.timezone,
        timezone_offset=tl.timezone_offset,
        too_close=tl.too_close,
        minutes_before_publish=tl.minutes_before_publish,
    )


# GET /posts: list caller's posts with keyset cursor pagination and optional status filter
@router.get("", response_model=PaginatedPostsResponse)
def list_posts(
    limit: int = Query(default=20, ge=1, le=50),
    cursor: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PaginatedPostsResponse:
    cursor_dt = None
    cursor_id = None
    if cursor:
        try:
            raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
            dt_str, id_str = raw.split("|", 1)
            cursor_dt = datetime.datetime.fromisoformat(dt_str)
            cursor_id = uuid.UUID(id_str)
        except Exception:
            raise HTTPException(
                status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "invalid_cursor", "message": "Invalid pagination cursor"},
            )

    posts, has_more = post_repo.get_caller_posts(
        db=db,
        user_id=user.id,
        limit=limit,
        cursor_dt=cursor_dt,
        cursor_id=cursor_id,
        status=status,
    )

    next_cursor = None
    if has_more and posts:
        last_item = posts[-1]
        next_raw = f"{last_item.created_at.isoformat()}|{str(last_item.id)}"
        next_cursor = base64.urlsafe_b64encode(next_raw.encode("utf-8")).decode("ascii")

    post_ids = [p.id for p in posts]
    approvals_map = {}
    if post_ids:
        appr_list = db.query(Approval).filter(Approval.post_id.in_(post_ids)).all()
        approvals_map = {a.post_id: a for a in appr_list}

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    items = []
    for p in posts:
        appr = approvals_map.get(p.id)
        appr_info = None
        if appr:
            channel = None
            if appr.decided_via == "slack":
                channel = "slack"
            elif appr.decided_via in ("email_link", "email"):
                channel = "email"
            state_str = appr.decision or ("expired" if appr.expires_at <= now_utc else "pending")
            appr_info = PostApprovalInfo(
                state=state_str,
                decision=appr.decision,
                channel=channel,
                expires_at=appr.expires_at.isoformat() if appr.expires_at else None,
                decided_at=appr.decided_at.isoformat() if appr.decided_at else None,
            )
        reconcile_stale_image(p)
        urls = get_post_image_urls(p)
        img_status = normalize_image_status(p.image_status)
        items.append(
            PostListItem(
                id=p.id,
                status=p.status,
                run_date=p.run_date.isoformat(),
                topic_title=p.topic_title,
                caption_preview=p.caption[:140],
                created_at=p.created_at.isoformat(),
                approval=appr_info,
                angle=p.angle,
                hook_type=p.hook_type,
                hook_style=getattr(p, "hook_style", None) or p.hook_type,
                post_format=p.post_format,
                media_format=getattr(p, "media_format", None) or "text_only",
                ai_score=p.ai_score,
                needs_review=p.needs_review,
                topic=None,
                has_image=post_has_real_image(p) or post_has_image(p.image_spec),
                image_url=urls["image_url"],
                thumb_url=urls["thumb_url"],
                image_status=img_status,
                image_alt_text=p.image_alt_text,
            )
        )

    return PaginatedPostsResponse(
        items=items,
        next_cursor=next_cursor,
    )


# GET /posts/schedule: caller's next draft and post time
@router.get("/schedule", response_model=ScheduleResponse)
def get_post_schedule(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ScheduleResponse:
    profile = profile_repo.get_profile(db=db, user_id=user.id)
    return calculate_next_schedule(profile)


# GET /posts/{id}: single post detail owned by caller
@router.get("/{post_id}", response_model=PostDetail)
def get_post(
    post_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PostDetail:
    # Query post, approval, and publications in a single database round trip
    stmt = (
        select(Post, Approval, PostPublication)
        .outerjoin(Approval, Approval.post_id == Post.id)
        .outerjoin(PostPublication, PostPublication.post_id == Post.id)
        .where(Post.id == post_id, Post.user_id == user.id)
    )
    rows = db.execute(stmt).all()
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Post not found"},
        )

    p = rows[0][0]
    approval = rows[0][1]

    # Collect unique publications from joined rows
    seen_pub_ids = set()
    publication_infos = []
    for r in rows:
        pub = r[2]
        if pub is not None and pub.id not in seen_pub_ids:
            seen_pub_ids.add(pub.id)
            publication_infos.append(
                PostPublicationInfo(
                    platform=pub.platform,
                    status=pub.status,
                    external_url=f"https://www.linkedin.com/feed/update/{pub.external_id}/" if pub.external_id else None,
                    error_code=pub.error_code,
                    published_at=pub.published_at.isoformat() if pub.published_at else None,
                )
            )

    approval_info = None
    if approval:
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        if approval.decision:
            state_str = approval.decision
        elif approval.expires_at <= now_utc:
            state_str = "expired"
        else:
            state_str = "pending"

        channel = None
        if approval.decided_via == "slack":
            channel = "slack"
        elif approval.decided_via in ("email_link", "email"):
            channel = "email"

        approval_info = PostApprovalInfo(
            state=state_str,
            decision=approval.decision,
            channel=channel,
            expires_at=approval.expires_at.isoformat() if approval.expires_at else None,
            decided_at=approval.decided_at.isoformat() if approval.decided_at else None,
        )

    reconcile_stale_image(p)
    urls = get_post_image_urls(p)
    img_status = normalize_image_status(p.image_status)
    brand_warning = p.image_spec.get("brand_warning") if isinstance(p.image_spec, dict) else None

    profile_card_info = None
    if is_profile_card_spec(p.image_spec):
        short_side = p.image_spec.get("profile_photo_short_side_px")
        profile_card_info = ProfileCardExportInfo(
            preset=str(p.image_spec.get("profile_preset") or "linkedin_4x5"),
            source_short_side_px=short_side,
            low_resolution=bool(short_side and int(short_side) < 800),
        )

    return PostDetail(
        id=p.id,
        status=p.status,
        run_date=p.run_date.isoformat(),
        publish_at=p.publish_at.isoformat() if p.publish_at else None,
        topic_title=p.topic_title,
        topic_url=p.topic_url,
        sources=p.sources,
        caption=p.caption,
        hashtags=p.hashtags,
        created_at=p.created_at.isoformat(),
        approval=approval_info,
        publications=publication_infos,
        angle=p.angle,
        hook_type=p.hook_type,
        hook_style=getattr(p, "hook_style", None) or p.hook_type,
        post_format=p.post_format,
        media_format=getattr(p, "media_format", None) or "text_only",
        ai_score=p.ai_score,
        needs_review=p.needs_review,
        topic=p.topic_label or p.topic_title,
        topic_label=p.topic_label,
        key_facts=p.key_facts,
        has_image=post_has_real_image(p) or post_has_image(p.image_spec),
        image_url=urls["image_url"],
        thumb_url=urls["thumb_url"],
        image_status=img_status,
        image_alt_text=p.image_alt_text,
        brand_warning=brand_warning,
        image_kind=(
            p.image_spec.get("kind") if isinstance(p.image_spec, dict) else None
        ),
        profile_card=profile_card_info,
    )


@router.delete("/{post_id}")
def delete_post(
    post_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Atomically delete a caller-owned post unless it is currently publishing."""
    deleted_row = db.execute(
        text(
            "DELETE FROM posts "
            "WHERE id = :id AND user_id = :user_id AND status NOT IN ('publishing') "
            "RETURNING id, status, image_spec"
        ),
        {"id": post_id, "user_id": user.id},
    ).fetchone()

    if not deleted_row:
        existing = db.execute(
            text("SELECT status FROM posts WHERE id = :id AND user_id = :user_id"),
            {"id": post_id, "user_id": user.id},
        ).fetchone()
        if existing and existing.status == "publishing":
            raise HTTPException(
                status_code=http_status.HTTP_409_CONFLICT,
                detail={
                    "code": "post_publishing",
                    "message": "This post is being published right now. Try again in a minute.",
                },
            )
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Post not found"},
        )

    # Clean up post-scoped dependent records while preserving billing/usage logs
    db.execute(text("DELETE FROM approvals WHERE post_id = :id"), {"id": post_id})
    db.execute(text("DELETE FROM post_publications WHERE post_id = :id"), {"id": post_id})
    db.execute(text("DELETE FROM slack_approval_messages WHERE post_id = :id"), {"id": post_id})
    db.execute(text("DELETE FROM post_feedback_events WHERE post_id = :id"), {"id": post_id})
    db.execute(text("UPDATE format_decision_logs SET post_id = NULL WHERE post_id = :id"), {"id": post_id})
    db.execute(text("UPDATE generation_runs SET post_id = NULL WHERE post_id = :id"), {"id": post_id})
    try:
        db.execute(text("UPDATE test_lab_runs SET post_id = NULL WHERE post_id = :id"), {"id": post_id})
    except Exception:
        pass
    db.commit()

    # Best-effort object storage cleanup for AI-generated post image
    img_spec = getattr(deleted_row, "image_spec", None)
    if isinstance(img_spec, dict):
        try:
            from app.services.storage import get_storage_backend

            storage = get_storage_backend()
            for key_name in ("storage_key", "profile_photo_snapshot_key"):
                key = img_spec.get(key_name)
                if key:
                    storage.delete(str(key))
        except Exception as storage_exc:
            logger.warning(f"Best-effort image storage delete failed for post {post_id}: {storage_exc}")

    from app.services.analytics import invalidate_analytics_cache
    invalidate_analytics_cache(str(user.id))

    logger.info(f"Post deleted user_id={user.id} post_id={post_id} status={deleted_row.status}")
    return {"deleted": True, "id": str(post_id)}


# GET /posts/{id}/agent-trace: agent execution trace for caller's post
@router.get("/{post_id}/agent-trace", response_model=PostAgentTraceResponse)
def get_post_agent_trace(
    post_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    p = post_repo.get_caller_post(db=db, user_id=user.id, post_id=post_id)
    if not p:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Post not found"},
        )
    gen_run = (
        db.query(GenerationRun)
        .filter(GenerationRun.post_id == post_id, GenerationRun.user_id == user.id)
        .first()
    )
    trace_data = gen_run.agent_trace if gen_run else None
    return PostAgentTraceResponse(
        post_id=post_id,
        trace=trace_data,
        agent_trace=trace_data,
    )


# POST /posts/{id}/decision: dashboard user decision route
@router.post("/{post_id}/decision")
def make_post_decision(
    post_id: uuid.UUID,
    payload: DecisionRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    # Verify post belongs to caller
    p = post_repo.get_caller_post(db=db, user_id=user.id, post_id=post_id)
    if not p:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Post not found"},
        )
    return decide_approval(
        db=db,
        decision=payload.decision,
        decided_via="dashboard",
        post_id=post_id,
        user_id=user.id,
    )


# POST /posts/{id}/publications/linkedin/retry: retry failed publication
@router.post("/{post_id}/publications/linkedin/retry")
def retry_linkedin_publication(
    post_id: uuid.UUID,
    payload: PublicationRetryRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    # Verify post belongs to caller
    p = post_repo.get_caller_post(db=db, user_id=user.id, post_id=post_id)
    if not p:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Post not found"},
        )

    pub = db.query(PostPublication).filter(
        PostPublication.post_id == post_id,
        PostPublication.platform == "linkedin",
        PostPublication.user_id == user.id,
    ).first()

    if not pub or pub.status != "failed":
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail={"code": "not_retryable", "message": "Publication is not in failed status"},
        )

    if pub.error_code == "outcome_unknown" and not payload.confirm_not_posted:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail={"code": "confirmation_required", "message": "Confirmation that post was not published is required"},
        )

    # Reset publication to pending without not_before and reset post to approved
    pub.status = "pending"
    pub.not_before = None
    pub.claimed_at = None
    pub.error_code = None
    pub.error_detail = None

    db.execute(
        text("UPDATE posts SET status = 'approved', updated_at = now() WHERE id = :id AND user_id = :user_id"),
        {"id": post_id, "user_id": user.id},
    )
    db.commit()
    db.refresh(pub)

    return {"status": "ok", "message": "Publication retry queued"}


# POST /posts/{id}/publish-now: atomically claim a draft/failed post and publish immediately via LinkedIn pipeline
@router.post("/{post_id}/publish-now")
def publish_draft_post_now(
    post_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    from app.services.entitlements import get_entitlements
    from app.services.linkedin_publisher import (
        LinkedInNotConnectedError,
        LinkedInReconnectRequiredError,
        LinkedInTokenExpiredError,
        publish_post_to_linkedin,
    )
    from app.services.quota import raise_blocked_403

    p = post_repo.get_caller_post(db=db, user_id=user.id, post_id=post_id)
    if not p:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Post not found"},
        )

    # Respect existing plan status / limits
    ent = get_entitlements(db, user.id)
    if ent["status"] == "expired":
        raise_blocked_403(
            "subscription_expired",
            "Your plan has ended. Choose a plan to publish posts.",
            upgrade_to="starter",
        )

    # Check LinkedIn connection before claiming so we don't strand the post in publishing
    try:
        connection_repo.get_valid_linkedin_connection_token(db=db, user_id=user.id)
    except LinkedInNotConnectedError:
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail={
                "code": "LINKEDIN_NOT_CONNECTED",
                "message": "LinkedIn account is not connected. Please connect LinkedIn to publish.",
            },
        )
    except LinkedInTokenExpiredError:
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail={
                "code": "LINKEDIN_TOKEN_EXPIRED",
                "message": "LinkedIn token is expired. Please reconnect your account.",
            },
        )
    except LinkedInReconnectRequiredError:
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail={
                "code": "LINKEDIN_RECONNECT_REQUIRED",
                "message": "LinkedIn token refresh failed. Please reconnect your account.",
            },
        )

    # Never auto/re-publish a post with outcome_unknown
    existing_pub = (
        db.query(PostPublication)
        .filter(
            PostPublication.post_id == post_id,
            PostPublication.platform == "linkedin",
            PostPublication.user_id == user.id,
        )
        .first()
    )
    if existing_pub and existing_pub.error_code == "outcome_unknown":
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail={
                "code": "outcome_unknown",
                "message": "LinkedIn outcome is unknown for this post. Please confirm it was not posted before retrying.",
            },
        )

    # Atomic claim: single UPDATE moving draft/failed -> publishing
    claim_res = db.execute(
        text(
            "UPDATE posts "
            "SET status = 'publishing', updated_at = now() "
            "WHERE id = :id AND user_id = :user_id AND status IN ('draft', 'failed') "
            "RETURNING id"
        ),
        {"id": post_id, "user_id": user.id},
    )
    if not claim_res.fetchone():
        db.rollback()
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail={
                "code": "already_claimed",
                "message": "This post is already publishing or has already been published.",
            },
        )

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    if existing_pub:
        existing_pub.status = "publishing"
        existing_pub.claimed_at = now_utc
        existing_pub.attempts = (existing_pub.attempts or 0) + 1
        existing_pub.error_code = None
        existing_pub.error_detail = None
        existing_pub.updated_at = now_utc
        pub = existing_pub
    else:
        pub = PostPublication(
            post_id=post_id,
            user_id=user.id,
            platform="linkedin",
            status="publishing",
            attempts=1,
            claimed_at=now_utc,
            created_at=now_utc,
            updated_at=now_utc,
        )
        db.add(pub)
    db.commit()
    db.refresh(p)
    db.refresh(pub)

    try:
        success, external_id, err_code, err_detail = publish_post_to_linkedin(db, p)
    except Exception as exc:
        err_code = "step_failed"
        err_detail = str(exc)[:200]
        success = False
        external_id = None

    if success:
        db.execute(
            text(
                "UPDATE post_publications "
                "SET status = 'published', external_id = :ext_id, published_at = now(), "
                "    error_code = NULL, error_detail = NULL, updated_at = now() "
                "WHERE id = :id"
            ),
            {"id": pub.id, "ext_id": external_id},
        )
        db.execute(
            text("UPDATE posts SET status = 'published', updated_at = now() WHERE id = :id"),
            {"id": post_id},
        )
        db.commit()
        return {
            "status": "published",
            "external_id": external_id,
            "external_url": f"https://www.linkedin.com/feed/update/{external_id}" if external_id else None,
        }

    # Failure or outcome_unknown: record status and error without auto-retry
    db.execute(
        text(
            "UPDATE post_publications "
            "SET status = 'failed', error_code = :err_code, error_detail = :err_detail, updated_at = now() "
            "WHERE id = :id"
        ),
        {"id": pub.id, "err_code": err_code, "err_detail": err_detail},
    )
    db.execute(
        text("UPDATE posts SET status = 'failed', updated_at = now() WHERE id = :id"),
        {"id": post_id},
    )
    db.commit()

    if err_code == "connection_inactive":
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail={
                "code": "LINKEDIN_TOKEN_EXPIRED",
                "message": err_detail or "LinkedIn connection is missing or expired. Please reconnect.",
            },
        )
    if err_code == "rate_limited":
        raise HTTPException(
            status_code=http_status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "rate_limited",
                "message": err_detail or "LinkedIn rate limit reached. Please try again later.",
            },
        )
    raise HTTPException(
        status_code=http_status.HTTP_502_BAD_GATEWAY,
        detail={
            "code": err_code or "publish_failed",
            "message": err_detail or "Failed to publish post to LinkedIn.",
        },
    )


# GET /posts/{id}/image/file: stream stored PNG image bytes after ownership check
@router.get("/{post_id}/image/file")
def get_post_image_file(
    post_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    p = post_repo.get_caller_post(db=db, user_id=user.id, post_id=post_id)
    if not p:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Post not found"},
        )

    reconcile_stale_image(p)
    if not post_has_real_image(p) or not p.image_key:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={"code": "no_image", "message": "Post has no generated image"},
        )

    try:
        png_bytes = get_storage_backend().get(p.image_key)
    except StorageError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={"code": "no_image", "message": "Image file not found"},
        ) from exc

    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=3600"},
    )


# GET /posts/{id}/image.png: render branded PNG image with width scaling and ETag caching
@router.get("/{post_id}/image.png")
def get_post_image(
    post_id: uuid.UUID,
    request: Request,
    w: int = Query(default=1200),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if w not in {240, 480, 1200}:
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_width", "message": "Width must be 240, 480, or 1200"},
        )

    p = post_repo.get_caller_post(db=db, user_id=user.id, post_id=post_id)
    if not p:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Post not found"},
        )

    if not post_has_image(p.image_spec):
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={"code": "no_image", "message": "Post has no image"},
        )

    etag = build_image_etag(p.image_spec, w)
    if_none_match = request.headers.get("if-none-match")
    if if_none_match and if_none_match.strip() == etag:
        return Response(
            status_code=status.HTTP_304_NOT_MODIFIED,
            headers={"ETag": etag, "Cache-Control": "private, max-age=3600"},
        )

    try:
        png_data = render_post_image(p.image_spec, width_target=w)
        return Response(
            content=png_data,
            media_type="image/png",
            headers={"ETag": etag, "Cache-Control": "private, max-age=3600"},
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "image_render_failed", "message": "Failed to render image"},
        ) from exc


# GET /posts/{id}/preview.png: rendered profile-card preview for a LinkedIn preset
@router.get("/{post_id}/preview.png")
def get_profile_card_preview(
    post_id: uuid.UUID,
    preset: str = Query(default="linkedin_4x5"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    from app.services.image_gen.profile_card import is_supported_preset, normalize_preset

    if not is_supported_preset(preset):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_preset", "message": "Unsupported LinkedIn export preset."},
        )

    p = post_repo.get_caller_post(db=db, user_id=user.id, post_id=post_id)
    if not p:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Post not found"},
        )
    if not is_profile_card_spec(p.image_spec):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "not_profile_card", "message": "This post does not use a profile card image."},
        )

    try:
        png_data = render_profile_card_export(p.image_spec, normalize_preset(preset))
    except Exception as exc:
        logger.warning(f"Profile card preview failed for post {post_id}: {exc}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": "image_render_failed", "message": "Failed to render the profile card."},
        ) from exc
    return Response(
        content=png_data,
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


# POST /posts/{id}/export: PNG export with explicit photo-permission confirmation
@router.post("/{post_id}/export")
def export_profile_card(
    post_id: uuid.UUID,
    payload: ProfileCardExportRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    from app.services.image_gen.profile_card import is_supported_preset, normalize_preset

    if not payload.permission_confirmed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "photo_permission_required",
                "message": "Confirm that you own this photo or have permission to use it.",
            },
        )
    if not is_supported_preset(payload.preset):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_preset", "message": "Unsupported LinkedIn export preset."},
        )

    p = post_repo.get_caller_post(db=db, user_id=user.id, post_id=post_id)
    if not p:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Post not found"},
        )
    if not is_profile_card_spec(p.image_spec):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "not_profile_card", "message": "This post does not use a profile card image."},
        )

    preset_key = normalize_preset(payload.preset)
    try:
        png_data = render_profile_card_export(p.image_spec, preset_key)
    except Exception as exc:
        logger.warning(f"Profile card export failed for post {post_id}: {exc}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": "image_render_failed", "message": "Failed to render the profile card."},
        ) from exc

    try:
        db.execute(
            text(
                "INSERT INTO image_export_log (user_id, post_id, preset, permission_confirmed) "
                "VALUES (:user_id, :post_id, :preset, :confirmed)"
            ),
            {
                "user_id": user.id,
                "post_id": post_id,
                "preset": preset_key,
                "confirmed": True,
            },
        )
        db.commit()
    except Exception as log_exc:
        db.rollback()
        logger.warning(f"Image export log write failed for post {post_id}: {log_exc}")

    filename = f"linkedin-{preset_key.replace('linkedin_', '').replace('_', '-')}.png"
    return Response(
        content=png_data,
        media_type="image/png",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


# POST /posts/generate: development-only instant generation route
@router.post("/generate", response_model=PostDetail, dependencies=[Depends(rate_limit("generate"))])
def generate_draft_now(
    replace: bool = Query(default=False),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PostDetail:
    # Verify generation is enabled
    if not settings.GENERATION_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "generation_disabled", "message": "Content generation is currently disabled"},
        )

    profile = profile_repo.get_profile(db=db, user_id=user.id)
    if not profile:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "profile_not_found", "message": "Profile not found"},
        )
    if not profile.onboarding_complete:
        if profile.timezone and profile.post_time:
            from app.services.entitlements import mark_onboarding_completed
            mark_onboarding_completed(db, profile)
            db.commit()
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "onboarding_incomplete", "message": "Please finish setup before generating drafts"},
            )

    try:
        user_tz = zoneinfo.ZoneInfo(profile.timezone or "UTC")
    except Exception:
        user_tz = datetime.timezone.utc

    today_local = datetime.datetime.now(user_tz).date()

    if replace:
        post_repo.delete_draft_and_run_for_date(db=db, user_id=user.id, run_date=today_local)

    from app.services.quota import check_and_reserve_run

    # Always create a brand new generation run with fresh UUID and run_type='manual', usage_kind='scheduled'
    new_run_id = uuid.uuid4()
    run, blocked = check_and_reserve_run(
        db,
        user_id=user.id,
        usage_kind="scheduled",
        run_id=new_run_id,
        run_type="manual",
        run_date=today_local,
        boot_id=settings.BOOT_ID,
        create_playground_row=False,
        initial_status="started",
        search_provider=settings.SEARCH_PROVIDER,
    )
    if blocked:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=blocked)

    db.commit()
    db.refresh(run)

    # Prepare pipeline inputs
    search_tool = get_search_adapter(settings.SEARCH_PROVIDER)
    history = post_repo.get_user_post_history(db, user.id, limit=30)
    profile_dict = get_content_profile(user_id=user.id, db=db)

    def _step_callback(step_name: str, round_num: int, state: dict):
        run.current_step = step_name
        run.round = round_num
        db.commit()

    final_state = execute_pipeline(
        user_id=user.id,
        profile_dict=profile_dict,
        history=history,
        search_tool=search_tool,
        step_callback=_step_callback,
        is_manual=True,
        run_id=str(new_run_id),
        entry_point="posts_generate",
    )

    counters = final_state.get("counters", {})
    run.entry_point = "posts_generate"
    run.search_calls = counters.get("search_calls", 0)
    run.llm_calls = counters.get("llm_calls", 0)
    run.tokens_in = counters.get("tokens_in", 0)
    run.tokens_out = counters.get("tokens_out", 0)
    run.agent_trace = final_state.get("agent_trace")
    run.round = final_state.get("round", 0)
    run.current_step = "completed"

    err_code = final_state.get("error_code")
    if err_code:
        from app.services.run_errors import ERROR_CATEGORY_TEMPORARY_PROBLEM, MSG_TEMPORARY_PROBLEM
        run.status = "failed_error"
        run.error_code = err_code
        run.error_category = final_state.get("error_category") or ERROR_CATEGORY_TEMPORARY_PROBLEM
        run.failed_stage = final_state.get("failed_stage") or final_state.get("last_node")
        run.real_error = final_state.get("real_error") or final_state.get("error_detail")
        run.error_detail = MSG_TEMPORARY_PROBLEM
        run.finished_at = datetime.datetime.now(datetime.timezone.utc)
        if run.started_at:
            run.duration = round((run.finished_at - run.started_at).total_seconds(), 2)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "code": err_code,
                "error_category": run.error_category,
                "message": MSG_TEMPORARY_PROBLEM,
                "run_id": str(run.id),
            },
        )

    from app.services.post_persistence import persist_generated_post

    draft = final_state.get("draft", {})
    publish_at = compute_publish_at(today_local, profile.post_time, profile.timezone)

    post = persist_generated_post(
        db,
        user_id=user.id,
        run_date=today_local,
        final_state=final_state,
        draft=draft,
        profile=profile,
        run_id=str(run.id),
        publish_at=publish_at,
        commit=True,
    )

    run.status = "succeeded"
    run.post_id = post.id
    run.result = draft
    run.error_code = None
    run.error_category = None
    run.error_detail = None
    run.error_reason = None
    run.real_error = None
    run.failed_stage = None
    run.finished_at = datetime.datetime.now(datetime.timezone.utc)
    if run.started_at:
        run.duration = round((run.finished_at - run.started_at).total_seconds(), 2)
    db.commit()

    # Trigger approval request email
    request_approval(db=db, post=post, recipient_email=user.email)
    db.refresh(post)

    return PostDetail(
        id=post.id,
        status=post.status,
        run_date=post.run_date.isoformat(),
        publish_at=post.publish_at.isoformat() if post.publish_at else None,
        topic_title=post.topic_title,
        topic_label=post.topic_label,
        topic=post.topic_label or post.topic_title,
        topic_url=post.topic_url,
        key_facts=post.key_facts,
        sources=post.sources,
        caption=post.caption,
        hashtags=post.hashtags,
        created_at=post.created_at.isoformat(),
        angle=post.angle,
        hook_type=post.hook_type,
        hook_style=post.hook_style or post.hook_type,
        post_format=post.post_format,
        media_format=getattr(post, "media_format", None) or "text_only",
        ai_score=post.ai_score,
        needs_review=post.needs_review,
        has_image=post_has_image(post.image_spec),
    )


@router.get("/{post_id}/agent-trace", response_model=PostAgentTraceResponse)
def get_post_agent_trace(
    post_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Retrieves full multi-agent trace for a specific post.
    Strictly scoped to current_user.
    """
    post = db.query(Post).filter(Post.id == post_id, Post.user_id == user.id).first()
    if not post:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="Post not found",
        )

    run = db.query(GenerationRun).filter(GenerationRun.post_id == post_id, GenerationRun.user_id == user.id).first()
    return PostAgentTraceResponse(
        post_id=post.id,
        agent_trace=run.agent_trace if run else None,
    )


@router.get("/generated-image/{user_id}/{filename}")
def get_generated_post_image(user_id: str, filename: str):
    """Serve a generated post PNG from object storage."""
    import re
    from app.services.storage import get_storage_backend

    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", user_id) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}\.png", filename):
        raise HTTPException(status_code=http_status.HTTP_404_NOT_FOUND, detail="Image not found")
    storage_key = f"post_images/{user_id}/{filename}"
    try:
        data = get_storage_backend().get(storage_key)
    except Exception as exc:
        raise HTTPException(status_code=http_status.HTTP_404_NOT_FOUND, detail="Image not found") from exc
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

