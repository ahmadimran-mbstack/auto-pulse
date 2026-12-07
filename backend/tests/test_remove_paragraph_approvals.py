import datetime
import hashlib
import json
import types
import uuid
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api.routes.public import (
    patch_public_approval_paragraphs,
    post_public_approval_decision,
    router as public_router,
)
from app.core.crypto import encrypt_text
from app.schemas.post import DecisionRequest, PublicParagraphUpdateRequest
from app.services.email import render_approval_email
from app.services.slack import (
    build_approval_blocks,
    handle_block_action,
    handle_view_submission,
)


def test_build_approval_blocks_renders_remove_and_restore_buttons():
    post_id = uuid.uuid4()
    caption = "First paragraph.\n\nSecond paragraph.\n\nThird paragraph."
    blocks = build_approval_blocks(
        post_id=post_id,
        caption=caption,
        topic_title="Topic",
        original_caption=caption,
        removed_paragraph_indices=[1],
    )
    action_ids = [
        b.get("accessory", {}).get("action_id")
        for b in blocks
        if b.get("type") == "section" and isinstance(b.get("accessory"), dict)
    ]
    assert "remove_paragraph_0" in action_ids
    assert "restore_paragraph_1" in action_ids
    assert "remove_paragraph_2" in action_ids

    # When only 1 paragraph remains active, Remove is hidden on that last paragraph
    blocks_one_left = build_approval_blocks(
        post_id=post_id,
        caption="First paragraph.",
        topic_title="Topic",
        original_caption=caption,
        removed_paragraph_indices=[1, 2],
    )
    one_left_ids = [
        b.get("accessory", {}).get("action_id")
        for b in blocks_one_left
        if b.get("type") == "section" and isinstance(b.get("accessory"), dict)
    ]
    assert "remove_paragraph_0" not in one_left_ids
    assert "restore_paragraph_1" in one_left_ids
    assert "restore_paragraph_2" in one_left_ids


def test_build_approval_blocks_uses_modal_when_more_than_eight_paragraphs():
    post_id = uuid.uuid4()
    long_caption = "\n\n".join(f"Paragraph {i}" for i in range(1, 11))
    blocks = build_approval_blocks(
        post_id=post_id,
        caption=long_caption,
        topic_title="Topic",
        original_caption=long_caption,
        removed_paragraph_indices=[],
    )
    actions_block = [b for b in blocks if b.get("type") == "actions"][-1]
    elem_ids = [e["action_id"] for e in actions_block["elements"]]
    assert "open_paragraph_modal" in elem_ids


def test_slack_handle_block_action_and_view_submission_edit_paragraphs():
    post_id = uuid.uuid4()
    user_id = "u_slack_edit"
    post = types.SimpleNamespace(
        id=post_id,
        user_id=user_id,
        status="awaiting_approval",
        topic_title="Topic",
        caption="P1\n\nP2\n\nP3",
        original_caption="P1\n\nP2\n\nP3",
        removed_paragraph_indices=[],
        media_format="text_only",
        post_format="observer take",
        format_decision_id=None,
        image_spec={},
        needs_review=False,
        publish_at=None,
        updated_at=None,
    )
    approval = types.SimpleNamespace(
        post_id=post_id,
        decision=None,
        expires_at=datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2),
    )
    slack_msg = types.SimpleNamespace(
        post_id=post_id,
        user_id=user_id,
        channel_id="D111",
        message_ts="1700.100",
        status="sent",
    )
    integration = types.SimpleNamespace(
        user_id=user_id,
        status="connected",
        team_id="T111",
        slack_user_id="U111",
        bot_token_encrypted=encrypt_text("xoxb-fake"),
    )

    db = MagicMock()
    db.query.return_value.filter.return_value.first.side_effect = [
        slack_msg,
        integration,
        post,
        approval,
        # modal submission queries:
        slack_msg,
        integration,
        post,
        approval,
    ]

    payload = {
        "type": "block_actions",
        "user": {"id": "U111"},
        "team": {"id": "T111"},
        "channel": {"id": "D111"},
        "container": {"message_ts": "1700.100"},
        "response_url": "https://hooks.slack.com/dummy",
        "actions": [{"action_id": "remove_paragraph_1", "value": f"{post_id}:1"}],
    }

    with patch("app.services.slack.refresh_slack_approval_message") as mock_refresh, patch(
        "app.services.slack.send_ephemeral_response"
    ) as mock_ephemeral:
        res = handle_block_action(payload, db=db)

    assert res["status"] == "ok"
    assert post.caption == "P1\n\nP3"
    assert post.removed_paragraph_indices == [1]
    mock_refresh.assert_called_once()
    assert "Removed paragraph 2" in mock_ephemeral.call_args.args[1]

    # Unauthorized user cannot edit
    db_unauth = MagicMock()
    db_unauth.query.return_value.filter.return_value.first.side_effect = [slack_msg, integration]
    unauth_payload = dict(payload, user={"id": "U_INTRUDER"})
    with patch("app.services.slack.send_ephemeral_response"):
        res_unauth = handle_block_action(unauth_payload, db=db_unauth)
    assert res_unauth["status"] == "unauthorized"

    # Modal view submission keeps index 0 and 1, removes 2
    modal_payload = {
        "type": "view_submission",
        "user": {"id": "U111"},
        "team": {"id": "T111"},
        "view": {
            "callback_id": "edit_paragraphs_modal",
            "private_metadata": json.dumps({
                "post_id": str(post_id),
                "channel_id": "D111",
                "message_ts": "1700.100",
            }),
            "state": {
                "values": {
                    "paragraphs_block": {
                        "selected_paragraphs": {
                            "selected_options": [{"value": "0"}, {"value": "1"}]
                        }
                    }
                }
            },
        },
    }
    with patch("app.services.slack.refresh_slack_approval_message"):
        modal_res = handle_view_submission(modal_payload, db=db)
    assert modal_res["status"] == "ok"
    assert post.removed_paragraph_indices == [2]
    assert post.caption == "P1\n\nP2"


def test_render_approval_email_includes_remove_links_and_respects_has_image():
    _, plain_no_img, html_no_img = render_approval_email(
        display_name="User",
        weekday="Monday",
        time_str="09:00",
        local_deadline="Monday at 09:00 UTC",
        topic_title="Topic",
        caption="First para.\n\nSecond para.",
        raw_token="tok123",
        has_image=False,
    )
    assert "<img " not in html_no_img
    assert "/approve/tok123?remove=0" in html_no_img
    assert "/approve/tok123?remove=1" in html_no_img
    assert "/approve/tok123?remove=1" in plain_no_img

    _, _, html_with_img = render_approval_email(
        display_name="User",
        weekday="Monday",
        time_str="09:00",
        local_deadline="Monday at 09:00 UTC",
        topic_title="Topic",
        caption="First para.\n\nSecond para.",
        raw_token="tok123",
        has_image=True,
    )
    assert "<img " in html_with_img


def test_patch_public_approval_paragraphs_endpoint():
    # Verify route is registered on public router
    patch_routes = [
        r for r in public_router.routes
        if getattr(r, "path", "") == "/public/approvals/{token}/paragraphs"
        and "PATCH" in getattr(r, "methods", set())
    ]
    assert len(patch_routes) == 1

    raw_token = "public-tok-abc"
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    post_id = uuid.uuid4()
    post = types.SimpleNamespace(
        id=post_id,
        user_id="user_pub",
        status="awaiting_approval",
        topic_title="Topic",
        topic_url="https://example.com",
        caption="Para A\n\nPara B",
        original_caption="Para A\n\nPara B",
        removed_paragraph_indices=[],
        hashtags=["ai"],
        image_spec={},
        media_format="text_only",
        post_format="observer take",
        format_decision_id=None,
        publish_at=datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2),
        updated_at=None,
    )
    approval = types.SimpleNamespace(
        post_id=post_id,
        user_id="user_pub",
        token_hash=token_hash,
        decision=None,
        expires_at=datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2),
    )
    profile = types.SimpleNamespace(display_name="Alice", timezone="UTC")

    fake_db = MagicMock()
    fake_db.query.return_value.filter.return_value.first.side_effect = [
        # 1) successful PATCH remove_index=1
        approval, post, profile,
        # 2) attempt removing last remaining paragraph -> 422
        approval, post,
        # 3) already decided approval -> 409
        types.SimpleNamespace(post_id=post_id, decision="approved", expires_at=approval.expires_at), post,
        # 4) expired approval -> 410
        types.SimpleNamespace(
            post_id=post_id,
            decision=None,
            expires_at=datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=5),
        ),
        post,
        # 5) post_public_approval_decision with removed_paragraph_indices=[1]
        approval, post,
    ]

    with patch("app.services.slack.refresh_slack_approval_message"):
        detail = patch_public_approval_paragraphs(
            token=raw_token,
            payload=PublicParagraphUpdateRequest(remove_index=1),
            db=fake_db,
        )
    assert detail.caption == "Para A"
    assert [p.model_dump() for p in detail.paragraphs] == [
        {"index": 0, "text": "Para A", "removed": False},
        {"index": 1, "text": "Para B", "removed": True},
    ]

    # Removing the last remaining paragraph raises 422
    with pytest.raises(HTTPException) as exc_422:
        patch_public_approval_paragraphs(
            token=raw_token,
            payload=PublicParagraphUpdateRequest(remove_index=0),
            db=fake_db,
        )
    assert exc_422.value.status_code == 422

    # Already decided raises 409
    with pytest.raises(HTTPException) as exc_409:
        patch_public_approval_paragraphs(
            token=raw_token,
            payload=PublicParagraphUpdateRequest(restore_index=1),
            db=fake_db,
        )
    assert exc_409.value.status_code == 409

    # Expired approval raises 410
    with pytest.raises(HTTPException) as exc_410:
        patch_public_approval_paragraphs(
            token=raw_token,
            payload=PublicParagraphUpdateRequest(restore_index=1),
            db=fake_db,
        )
    assert exc_410.value.status_code == 410

    # Approving with removed_paragraph_indices applies edits before calling decide_approval
    with patch("app.api.routes.public.decide_approval", return_value={"status": "ok", "decision": "approved"}) as mock_dec:
        res = post_public_approval_decision(
            token=raw_token,
            payload=DecisionRequest(decision="approved", removed_paragraph_indices=[0]),
            db=fake_db,
        )
    assert res == {"status": "ok", "decision": "approved"}
    assert post.caption == "Para B"
    assert post.removed_paragraph_indices == [0]
    mock_dec.assert_called_once()
