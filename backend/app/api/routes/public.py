import datetime
import hashlib
import logging
import uuid
from typing import Any, Dict
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.approval import Approval
from app.models.post import Post
from app.models.profile import Profile
from app.schemas.post import (
    DecisionRequest,
    ParagraphItem,
    PublicApprovalDetail,
    PublicParagraphUpdateRequest,
)
from app.services.approval import decide_approval
from app.services.image import (
    build_image_etag,
    post_has_image,
    regenerate_approval_image,
    render_post_image,
    verify_signed_image_signature,
)
from app.services.paragraphs import apply_paragraph_edits, build_paragraph_items
from app.services.post_images import post_has_real_image
from app.services.storage import StorageError, get_storage_backend

# DAY 6: rate limit these routes
router = APIRouter(prefix="/public/approvals", tags=["public-approvals"])
posts_public_router = APIRouter(prefix="/public/posts", tags=["public-posts"])
logger = logging.getLogger(__name__)


# Dependency to inject required security headers on public approval responses
def set_public_security_headers(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Robots-Tag"] = "noindex"


# Helper to lookup approval and post by raw token string
def get_approval_and_post_by_token(db: Session, token: str):
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    approval = db.query(Approval).filter(Approval.token_hash == token_hash).first()
    if not approval:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "This post no longer exists"},
        )
    post = db.query(Post).filter(Post.id == approval.post_id).first()
    if not post:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "This post no longer exists"},
        )
    return approval, post, token_hash


# GET /public/approvals/{token}: returns post preview and approval state
@router.get("/{token}", response_model=PublicApprovalDetail, dependencies=[Depends(set_public_security_headers)])
def get_public_approval(
    token: str,
    db: Session = Depends(get_db),
) -> PublicApprovalDetail:
    approval, post, _ = get_approval_and_post_by_token(db, token)

    # Calculate current state
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    if approval.decision == "approved":
        state_str = "approved"
    elif approval.decision == "rejected":
        state_str = "rejected"
    elif approval.expires_at <= now_utc:
        state_str = "expired"
    else:
        state_str = "pending"

    # Load author profile for user display settings
    profile = db.query(Profile).filter(Profile.user_id == post.user_id).first()
    display_name = profile.display_name if profile and profile.display_name else "Creator"
    tz_str = profile.timezone if profile and profile.timezone else "UTC"

    base_caption = getattr(post, "original_caption", None) or post.caption
    removed_indices = getattr(post, "removed_paragraph_indices", None) or []
    paragraph_items = [
        ParagraphItem(**item)
        for item in build_paragraph_items(base_caption, removed_indices)
    ]

    return PublicApprovalDetail(
        state=state_str,
        caption=post.caption,
        hashtags=post.hashtags,
        topic_title=post.topic_title,
        topic_url=post.topic_url,
        display_name=display_name,
        timezone=tz_str,
        publish_at=post.publish_at.isoformat() if post.publish_at else None,
        expires_at=approval.expires_at.isoformat(),
        has_image=post_has_real_image(post) or post_has_image(post.image_spec),
        media_format=getattr(post, "media_format", None) or "text_only",
        image_alt_text=(post.image_spec or {}).get("alt_text"),
        paragraphs=paragraph_items,
    )


# GET /public/approvals/{token}/image.png: dynamically renders the post image with width validation and ETag caching
@router.get("/{token}/image.png", dependencies=[Depends(set_public_security_headers)])
def get_public_approval_image(
    token: str,
    request: Request,
    w: int = Query(default=1200),
    db: Session = Depends(get_db),
) -> Response:
    if w not in {240, 480, 1200}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_width", "message": "Width must be 240, 480, or 1200"},
        )

    _, post, _ = get_approval_and_post_by_token(db, token)
    if post_has_real_image(post) and post.image_key:
        try:
            png_data = get_storage_backend().get(post.image_key)
            return Response(
                content=png_data,
                media_type="image/png",
                headers={"Cache-Control": "no-store"},
            )
        except StorageError:
            pass

    if not post_has_image(post.image_spec):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "no_image", "message": "Post has no image"},
        )
    etag = build_image_etag(post.image_spec, w)

    if_none_match = request.headers.get("if-none-match")
    if if_none_match and if_none_match.strip() == etag:
        return Response(
            status_code=status.HTTP_304_NOT_MODIFIED,
            headers={
                "ETag": etag,
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Robots-Tag": "noindex",
            },
        )

    png_bytes = render_post_image(post.image_spec, width_target=w)
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            "ETag": etag,
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Robots-Tag": "noindex",
        },
    )


# POST /public/approvals/{token}/regenerate: regenerate a pending character image
@router.post("/{token}/regenerate", dependencies=[Depends(set_public_security_headers)])
def post_public_approval_regenerate(
    token: str,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    approval, post, token_hash = get_approval_and_post_by_token(db, token)
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    if approval.decision is not None or post.status != "awaiting_approval":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "already_decided", "message": "This post is no longer pending approval"},
        )
    if approval.expires_at <= now_utc:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail={"code": "expired", "message": "The approval deadline has passed"},
        )
    if getattr(post, "media_format", None) != "ai_image":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "no_character_image", "message": "This post has no character image to regenerate"},
        )

    from app.core.limiter import is_rate_limited

    if is_rate_limited(f"approval_regenerate:{token_hash[:16]}", max_requests=3, window_seconds=60):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"code": "rate_limited", "message": "Please wait before trying again"},
        )

    try:
        result = regenerate_approval_image(post, db)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "regeneration_limit", "message": str(exc)},
        ) from exc
    except Exception as exc:
        logger.error("Approval image regeneration failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": "regeneration_failed", "message": "Could not regenerate the image"},
        ) from exc

    return {
        "status": result["status"],
        "media_format": result["media_format"],
        "has_image": post_has_image(post.image_spec),
        "image_alt_text": (post.image_spec or {}).get("alt_text"),
    }


# PATCH /public/approvals/{token}/paragraphs: remove or restore paragraphs while approval is pending
@router.patch("/{token}/paragraphs", response_model=PublicApprovalDetail, dependencies=[Depends(set_public_security_headers)])
def patch_public_approval_paragraphs(
    token: str,
    payload: PublicParagraphUpdateRequest,
    db: Session = Depends(get_db),
) -> PublicApprovalDetail:
    approval, post, _ = get_approval_and_post_by_token(db, token)
    now_utc = datetime.datetime.now(datetime.timezone.utc)

    if approval.decision is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "already_decided",
                "message": "Post has already been decided",
                "state": approval.decision,
            },
        )
    if approval.expires_at <= now_utc:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail={"code": "expired", "message": "Approval deadline has passed"},
        )
    if post.status != "awaiting_approval":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "invalid_state", "message": "Post can no longer be edited"},
        )

    try:
        edit_res = apply_paragraph_edits(
            db,
            post,
            remove_index=payload.remove_index,
            restore_index=payload.restore_index,
            removed_indices=payload.removed_indices,
            channel="email_link",
        )
        db.commit()
        db.refresh(post)
    except ValueError as val_err:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_paragraph_edit", "message": str(val_err)},
        )

    try:
        from app.services.slack import refresh_slack_approval_message
        refresh_slack_approval_message(db, post)
    except Exception:
        pass

    profile = db.query(Profile).filter(Profile.user_id == post.user_id).first()
    display_name = profile.display_name if profile and profile.display_name else "Creator"
    tz_str = profile.timezone if profile and profile.timezone else "UTC"

    return PublicApprovalDetail(
        state="pending",
        caption=post.caption,
        hashtags=post.hashtags,
        topic_title=post.topic_title,
        topic_url=post.topic_url,
        display_name=display_name,
        timezone=tz_str,
        publish_at=post.publish_at.isoformat() if post.publish_at else None,
        expires_at=approval.expires_at.isoformat(),
        has_image=post_has_image(post.image_spec),
        media_format=getattr(post, "media_format", None) or "text_only",
        image_alt_text=(post.image_spec or {}).get("alt_text"),
        paragraphs=[ParagraphItem(**item) for item in edit_res["paragraphs"]],
    )


# POST /public/approvals/{token}/decision: records approved or rejected decision
@router.post("/{token}/decision", dependencies=[Depends(set_public_security_headers)])
def post_public_approval_decision(
    token: str,
    payload: DecisionRequest,
    db: Session = Depends(get_db),
):
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    if payload.removed_paragraph_indices is not None and payload.decision == "approved":
        approval, post, _ = get_approval_and_post_by_token(db, token)
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        if approval.decision is None and approval.expires_at > now_utc and post.status == "awaiting_approval":
            try:
                apply_paragraph_edits(
                    db,
                    post,
                    removed_indices=payload.removed_paragraph_indices,
                    channel="email_link",
                )
                db.commit()
            except ValueError as val_err:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={"code": "invalid_paragraph_edit", "message": str(val_err)},
                )
    return decide_approval(
        db=db,
        decision=payload.decision,
        decided_via="email_link",
        token_hash=token_hash,
    )


# GET /public/posts/{post_id}/image.png: serves post image via HMAC SHA-256 signed URL valid for 7 days
@posts_public_router.get("/{post_id}/image.png")
def get_public_post_signed_image(
    post_id: uuid.UUID,
    exp: int = Query(...),
    sig: str = Query(...),
    request: Request = None,
    w: int = Query(default=1200),
    db: Session = Depends(get_db),
) -> Response:
    if w not in {240, 480, 1200}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_width", "message": "Width must be 240, 480, or 1200"},
        )

    import time
    if time.time() > exp:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail={"code": "expired", "message": "Image signature has expired"},
        )

    if not verify_signed_image_signature(post_id=post_id, exp=exp, sig=sig):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "invalid_signature", "message": "Image signature is invalid"},
        )

    post = db.query(Post).filter(Post.id == post_id).first()
    if not post:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Post not found"},
        )

    if not post_has_image(post.image_spec):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "no_image", "message": "Post has no image"},
        )

    etag = build_image_etag(post.image_spec, w)
    if_none_match = request.headers.get("if-none-match") if request else None
    if if_none_match and if_none_match.strip() == etag:
        return Response(
            status_code=status.HTTP_304_NOT_MODIFIED,
            headers={
                "ETag": etag,
                "Cache-Control": "public, max-age=604800",
                "X-Robots-Tag": "noindex",
            },
        )

    png_bytes = render_post_image(post.image_spec, width_target=w)
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            "ETag": etag,
            "Cache-Control": "public, max-age=604800",
            "X-Robots-Tag": "noindex",
        },
    )

