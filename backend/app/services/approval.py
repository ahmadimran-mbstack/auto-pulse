import datetime
import hashlib
import logging
import secrets
from typing import Any, Dict, Optional, Tuple
import uuid
import zoneinfo
from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.approval import Approval
from app.models.post import Post
from app.models.profile import Profile
from app.models.publication import PostPublication
from app.services.email import send_approval_email

logger = logging.getLogger(__name__)


# Fetch the user email address from neon_auth.user table
def get_user_email(db: Session, user_id: str) -> Optional[str]:
    try:
        stmt = text("SELECT email FROM neon_auth.user WHERE id::text = :user_id LIMIT 1")
        result = db.execute(stmt, {"user_id": user_id}).scalar()
        if result:
            return str(result)
    except Exception as exc:
        logger.warning(f"Could not retrieve email from neon_auth.user: {exc}")
    return None


# Helper to create a new approval record or rotate the token on retry
def create_or_rotate_approval(db: Session, post: Post) -> Tuple[Approval, str]:
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    # Rotate token on retry using UPDATE ... WHERE sent_at IS NULL
    stmt = text(
        "UPDATE approvals "
        "SET token_hash = :token_hash "
        "WHERE post_id = :post_id AND sent_at IS NULL "
        "RETURNING id"
    )
    res = db.execute(stmt, {"token_hash": token_hash, "post_id": post.id}).fetchone()
    if res:
        db.commit()
        existing = db.query(Approval).filter(Approval.id == res.id).first()
        return existing, raw_token

    # Create fresh approval record
    approval = Approval(
        user_id=post.user_id,
        post_id=post.id,
        channel="email",
        token_hash=token_hash,
        expires_at=post.publish_at,
        send_attempts=0,
    )
    db.add(approval)
    db.commit()
    db.refresh(approval)
    return approval, raw_token


# Request user approval by email for a draft post
def request_approval(
    db: Session,
    post: Post,
    recipient_email: Optional[str] = None,
) -> bool:
    now_utc = datetime.datetime.now(datetime.timezone.utc)

    # If post has no publish_at or it has already passed, ensure a minimum 30-minute review window
    if not post.publish_at or post.publish_at <= now_utc:
        post.publish_at = now_utc + datetime.timedelta(minutes=30)
        db.execute(
            text("UPDATE posts SET publish_at = :new_pub, updated_at = now() WHERE id = :id"),
            {"new_pub": post.publish_at, "id": post.id},
        )
        db.commit()

    # Do not attempt send if publication window has fully expired (older than 6 hours)
    if post.publish_at and post.publish_at < now_utc - datetime.timedelta(hours=6):
        logger.info(f"Skipping approval send for post {post.id}: publish deadline expired > 6 hours ago")
        return False

    # Check existing approval status and attempts
    approval = db.query(Approval).filter(Approval.post_id == post.id).first()
    if approval and approval.sent_at is not None:
        # Even if email already sent, ensure Slack notification was dispatched if enabled
        try:
            from app.models.slack import SlackApprovalMessage
            existing_slack = db.query(SlackApprovalMessage).filter(SlackApprovalMessage.post_id == post.id).first()
            if not existing_slack or existing_slack.status == "failed":
                from app.services.slack import notify_slack_approval
                notify_slack_approval(db, post)
        except Exception as slack_exc:
            logger.warning(f"Slack catch-up approval failed for post {post.id}: {slack_exc}")
        return True
    if approval and approval.send_attempts >= 3:
        logger.warning(f"Max approval send attempts reached for post {post.id}")
        return False

    # Create new approval or rotate token for retry
    approval, raw_token = create_or_rotate_approval(db, post)

    # Determine destination email address
    to_email = recipient_email or get_user_email(db, post.user_id)

    # Load profile details for display formatting
    profile = db.query(Profile).filter(Profile.user_id == post.user_id).first()
    display_name = (profile.display_name if profile and profile.display_name else "Creator")
    tz_str = profile.timezone if profile and profile.timezone else "UTC"

    try:
        user_tz = zoneinfo.ZoneInfo(tz_str)
    except Exception:
        user_tz = datetime.timezone.utc

    local_publish = post.publish_at.astimezone(user_tz) if post.publish_at else now_utc.astimezone(user_tz)
    weekday = local_publish.strftime("%A")
    time_str = local_publish.strftime("%H:%M")
    local_deadline = local_publish.strftime("%A at %H:%M %Z")

    idempotency_key = f"{approval.id}-{approval.send_attempts + 1}"

    slack_dispatched = False
    email_dispatched = False

    # 1. Dispatch interactive Slack Block Kit DM approval if Slack is connected
    try:
        from app.services.slack import notify_slack_approval
        slack_route = notify_slack_approval(db, post)
        if slack_route:
            slack_dispatched = True
            logger.info(f"Slack approval dispatched for post {post.id} via {slack_route}")
    except Exception as slack_exc:
        logger.warning(f"Slack approval dispatch failed for post {post.id}: {slack_exc}")

    # 2. Dispatch email approval if recipient email is available
    publish_notice = None
    if post.publish_at:
        from app.services.schedule_timeline import compute_post_timeline

        tl = compute_post_timeline(
            publish_at_utc=post.publish_at,
            approval_lead_minutes=getattr(profile, "approval_lead_minutes", 180) if profile else 180,
            tz_name=tz_str,
        )
        publish_notice = (
            f"This post will publish on {tl.publish_date_str} at {tl.publish_time_str} {tl.timezone} ({tl.timezone_offset}) if you approve. "
            f"If you do not approve before then, it will be skipped and not published."
        )

    if to_email:
        try:
            from app.services.image import post_has_image
            from app.services.post_images import post_has_real_image
            send_approval_email(
                to_email=to_email,
                display_name=display_name,
                weekday=weekday,
                time_str=time_str,
                local_deadline=local_deadline,
                topic_title=post.topic_title,
                caption=post.caption,
                raw_token=raw_token,
                idempotency_key=idempotency_key,
                needs_review=getattr(post, "needs_review", False),
                first_comment=(getattr(post, "image_spec", None) or {}).get("first_comment"),
                publish_notice=publish_notice,
                has_image=post_has_real_image(post) or post_has_image(getattr(post, "image_spec", None)),
                image_alt_text=(getattr(post, "image_spec", None) or {}).get("alt_text"),
                can_regenerate=getattr(post, "media_format", None) == "ai_image",
            )
            email_dispatched = True
            logger.info(f"Approval email dispatched for post {post.id} to {to_email}")
        except Exception as email_exc:
            logger.warning(f"Approval email dispatch failed for post {post.id}: {email_exc}")
            approval.send_error = str(email_exc)[:200]
    else:
        logger.info(f"No recipient email address for user {post.user_id}; email dispatch skipped")

    # 3. If either Slack or Email succeeded, advance post to awaiting_approval
    if slack_dispatched or email_dispatched:
        approval.sent_at = datetime.datetime.now(datetime.timezone.utc)
        approval.send_attempts += 1
        approval.send_error = None

        db.execute(
            text("UPDATE posts SET status = 'awaiting_approval', updated_at = now() WHERE id = :id AND status = 'draft'"),
            {"id": post.id},
        )
        db.commit()
        from app.services.analytics import invalidate_analytics_cache
        invalidate_analytics_cache(str(post.user_id))
        return True
    else:
        approval.send_attempts += 1
        db.commit()
        logger.warning(f"Both Slack and Email approval dispatches failed for post {post.id}")
        return False


# Centralized decision function shared by public link and dashboard routes
def decide_approval(
    db: Session,
    decision: str,
    decided_via: str,
    token_hash: Optional[str] = None,
    post_id: Optional[uuid.UUID] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    # Block approval decisions when the user's account is suspended, disabled, or deleted
    owner_id = user_id
    if not owner_id and token_hash:
        owner_id = db.execute(
            text("SELECT user_id FROM approvals WHERE token_hash = :th LIMIT 1"),
            {"th": token_hash},
        ).scalar_one_or_none()
    if owner_id:
        from app.services.account_status import ensure_user_active_or_403
        ensure_user_active_or_403(str(owner_id), db=db)

    # Block approval publishing when the user's account/subscription is expired
    if decision == "approved":
        if owner_id:
            from app.services.entitlements import get_entitlements
            ent = get_entitlements(db, str(owner_id))
            if ent["status"] == "expired":
                code = "trial_expired" if ent["plan_id"] == "trial" else "subscription_expired"
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "code": code,
                        "message": "Your plan has expired. Upgrade to publish posts.",
                        "upgrade_to": "starter" if ent["plan_id"] == "trial" else ent["plan_id"],
                    },
                )

    # Atomically claim the approval where no decision has been recorded yet and deadline is active
    if token_hash:
        claim_stmt = text(
            "UPDATE approvals "
            "SET decision = :decision, decided_at = now(), decided_via = :decided_via "
            "WHERE token_hash = :token_hash AND decision IS NULL AND expires_at > now() "
            "RETURNING id, post_id, user_id"
        )
        params = {"decision": decision, "decided_via": decided_via, "token_hash": token_hash}
    elif post_id and user_id:
        claim_stmt = text(
            "UPDATE approvals "
            "SET decision = :decision, decided_at = now(), decided_via = :decided_via "
            "WHERE post_id = :post_id AND user_id = :user_id AND decision IS NULL AND expires_at > now() "
            "RETURNING id, post_id, user_id"
        )
        params = {"decision": decision, "decided_via": decided_via, "post_id": post_id, "user_id": user_id}
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "bad_request", "message": "Missing token or post identifier"},
        )

    result = db.execute(claim_stmt, params).fetchone()

    if result:
        claimed_post_id = result.post_id
        claimed_user_id = result.user_id

        # Update post state, audit columns, and create publication row on approval
        if decision == "approved":
            db.execute(
                text(
                    "UPDATE posts "
                    "SET status = 'approved', approval_source = :approval_source, decided_at = now(), updated_at = now() "
                    "WHERE id = :id AND status = 'awaiting_approval'"
                ),
                {"id": claimed_post_id, "approval_source": decided_via},
            )
            # Create exactly one pending publication record for LinkedIn
            pub = PostPublication(
                user_id=claimed_user_id,
                post_id=claimed_post_id,
                platform="linkedin",
                status="pending",
                attempts=0,
            )
            db.add(pub)
        elif decision == "rejected":
            db.execute(
                text(
                    "UPDATE posts "
                    "SET status = 'rejected', approval_source = :approval_source, decided_at = now(), updated_at = now() "
                    "WHERE id = :id AND status = 'awaiting_approval'"
                ),
                {"id": claimed_post_id, "approval_source": decided_via},
            )

        db.commit()

        # Record format feedback event (best-effort)
        try:
            from app.services.format_selector import record_feedback_event

            decided_post = db.query(Post).filter(Post.id == claimed_post_id).first()
            removed_indices = getattr(decided_post, "removed_paragraph_indices", None) or [] if decided_post else []
            record_feedback_event(
                db,
                user_id=str(claimed_user_id),
                post_id=claimed_post_id,
                event_type=decision,
                channel=decided_via,
                decision_log_id=getattr(decided_post, "format_decision_id", None) if decided_post else None,
                payload={
                    "had_paragraph_edits": bool(removed_indices),
                    "removed_count": len(removed_indices),
                    "media_format": (getattr(decided_post, "media_format", None) or "text_only") if decided_post else "text_only",
                    "post_format": getattr(decided_post, "post_format", None) if decided_post else None,
                },
            )
        except Exception as fb_exc:
            logger.debug(f"Feedback event skipped on {decision}: {fb_exc}")

        # Best-effort update of Slack message to show decision and remove buttons
        try:
            from app.models.slack import SlackApprovalMessage, SlackIntegration
            from app.core.crypto import decrypt_text
            from app.services.slack import update_message_after_decision

            slack_msg = db.query(SlackApprovalMessage).filter(
                SlackApprovalMessage.post_id == claimed_post_id,
                SlackApprovalMessage.status == "sent",
            ).first()
            if slack_msg and slack_msg.message_ts:
                integration = db.query(SlackIntegration).filter(
                    SlackIntegration.user_id == claimed_user_id,
                    SlackIntegration.status == "connected",
                ).first()
                if integration and integration.bot_token_encrypted:
                    token = decrypt_text(integration.bot_token_encrypted)
                    decided_label = (
                        "Email" if "email" in decided_via.lower()
                        else ("Slack" if "slack" in decided_via.lower() else "Dashboard")
                    )
                    update_message_after_decision(
                        bot_token=token,
                        channel_id=slack_msg.channel_id,
                        message_ts=slack_msg.message_ts,
                        decision=decision,
                        decided_via=decided_label,
                    )
        except Exception as update_exc:
            logger.debug(f"Slack message update after decision skipped: {update_exc}")

        from app.services.analytics import invalidate_analytics_cache
        invalidate_analytics_cache(str(claimed_user_id))

        return {"status": "ok", "decision": decision}

    # If atomic update returned nothing, determine the exact failure reason
    query = db.query(Approval)
    if token_hash:
        query = query.filter(Approval.token_hash == token_hash)
    elif post_id and user_id:
        query = query.filter(Approval.post_id == post_id, Approval.user_id == user_id)

    approval_record = query.first()

    if not approval_record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Approval not found"},
        )

    # Already decided conflict
    if approval_record.decision is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "already_decided",
                "message": "Post has already been decided",
                "state": approval_record.decision,
            },
        )

    # Deadline has expired
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    if approval_record.expires_at <= now_utc:
        # Mark post as expired if still in draft or awaiting_approval
        db.execute(
            text("UPDATE posts SET status = 'expired', updated_at = now() WHERE id = :id AND status IN ('draft', 'awaiting_approval')"),
            {"id": approval_record.post_id},
        )
        db.commit()
        try:
            from app.models.feedback import PostFeedbackEvent
            from app.services.format_selector import record_feedback_event

            exp_post = db.query(Post).filter(Post.id == approval_record.post_id).first()
            already_logged = (
                db.query(PostFeedbackEvent.id)
                .filter(
                    PostFeedbackEvent.post_id == approval_record.post_id,
                    PostFeedbackEvent.event_type == "expired",
                )
                .first()
            )
            if exp_post and not already_logged:
                record_feedback_event(
                    db,
                    user_id=str(exp_post.user_id),
                    post_id=exp_post.id,
                    event_type="expired",
                    channel="system",
                    decision_log_id=getattr(exp_post, "format_decision_id", None),
                    payload={
                        "media_format": getattr(exp_post, "media_format", None) or "text_only",
                        "post_format": getattr(exp_post, "post_format", None),
                    },
                )
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail={"code": "expired", "message": "Approval deadline has passed"},
        )

    # Default fallback if state changed concurrently
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"code": "conflict", "message": "Could not complete approval decision"},
    )
