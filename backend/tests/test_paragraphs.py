import types
import uuid
from unittest.mock import MagicMock

import pytest

from app.models.feedback import PostFeedbackEvent
from app.services.paragraphs import (
    apply_paragraph_edits,
    build_paragraph_items,
    reconstruct_caption,
    split_paragraphs,
    validate_removed_indices,
)


def test_split_paragraphs_handles_newlines_and_whitespace():
    raw = "Para one line 1\nPara one line 2\r\n\r\n  Para two  \n\n\n   \nPara three"
    assert split_paragraphs(raw) == [
        "Para one line 1\nPara one line 2",
        "Para two",
        "Para three",
    ]
    assert split_paragraphs("Single block") == ["Single block"]
    assert split_paragraphs("   ") == []


def test_remove_and_restore_round_trip_preserves_order():
    original = "First paragraph.\n\nSecond paragraph.\n\nThird paragraph."
    assert reconstruct_caption(original, [1]) == "First paragraph.\n\nThird paragraph."
    assert reconstruct_caption(original, []) == original
    items = build_paragraph_items(original, [1])
    assert [i["removed"] for i in items] == [False, True, False]


def test_validate_removed_indices_guards_last_paragraph_and_bounds():
    assert validate_removed_indices(3, [2, 0, 2]) == [0, 2]
    with pytest.raises(ValueError, match="At least one paragraph"):
        validate_removed_indices(2, [0, 1])
    with pytest.raises(ValueError, match="out of range"):
        validate_removed_indices(2, [5])


def test_apply_paragraph_edits_snapshots_and_logs_feedback():
    post = types.SimpleNamespace(
        id=uuid.uuid4(),
        user_id="user_1",
        caption="Alpha.\n\nBeta.\n\nGamma.",
        original_caption=None,
        removed_paragraph_indices=[],
        media_format="text_only",
        post_format="observer take",
        format_decision_id=uuid.uuid4(),
        updated_at=None,
    )
    db = MagicMock()

    res1 = apply_paragraph_edits(db, post, remove_index=1, channel="slack")
    assert post.original_caption == "Alpha.\n\nBeta.\n\nGamma."
    assert post.removed_paragraph_indices == [1]
    assert res1["caption"] == "Alpha.\n\nGamma."
    assert db.add.call_count == 1
    ev1 = db.add.call_args.args[0]
    assert isinstance(ev1, PostFeedbackEvent)
    assert ev1.event_type == "paragraph_removed"
    assert ev1.channel == "slack"
    assert ev1.payload["paragraph_index"] == 1
    assert ev1.payload["paragraph_position"] == "middle"

    res2 = apply_paragraph_edits(db, post, restore_index=1, channel="email_link")
    assert post.removed_paragraph_indices == []
    assert res2["caption"] == "Alpha.\n\nBeta.\n\nGamma."
    ev2 = db.add.call_args.args[0]
    assert ev2.event_type == "paragraph_restored"
    assert ev2.channel == "email_link"

    # Attempting to remove remaining paragraphs down to 0 raises ValueError
    apply_paragraph_edits(db, post, remove_index=0, channel="slack")
    apply_paragraph_edits(db, post, remove_index=1, channel="slack")
    with pytest.raises(ValueError, match="At least one paragraph"):
        apply_paragraph_edits(db, post, remove_index=2, channel="slack")
