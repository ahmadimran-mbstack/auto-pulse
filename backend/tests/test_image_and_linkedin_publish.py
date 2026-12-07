import base64
import io
import types
import uuid
from unittest.mock import MagicMock, patch

from PIL import Image

from app.core.config import settings
from app.core.crypto import encrypt_text
from app.services.image import build_post_image_spec, post_has_image, render_post_image
from app.services.image_generator import generate_and_store_ai_image
from app.services.linkedin_publisher import publish_post_to_linkedin
from app.services.storage import LocalStorageBackend, reset_storage_backend_for_tests


def _make_png_bytes(width: int = 1024, height: int = 1024) -> bytes:
    img = Image.new("RGB", (width, height), color=(15, 23, 42))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_generate_store_and_render_ai_image(tmp_path, monkeypatch):
    storage = LocalStorageBackend(str(tmp_path))
    reset_storage_backend_for_tests(storage)
    try:
        png_b64 = base64.b64encode(_make_png_bytes(1024, 1024)).decode("ascii")
        fake_client = MagicMock()
        fake_client.images.generate.return_value = types.SimpleNamespace(
            data=[types.SimpleNamespace(b64_json=png_b64, url=None)]
        )
        monkeypatch.setattr(settings, "OPENAI_IMAGE_MODEL", "gpt-image-1")

        with patch("app.services.image_generator.log_image_call") as mock_log:
            meta = generate_and_store_ai_image(
                user_id="user_ai",
                post_text="Technical insights on query planners.",
                topic_label="Postgres Query Planners",
                angle="Why bitmap scans beat sequential reads",
                profile={"brand_primary_hex": "#0F172A", "brand_accent_hex": "#38BDF8"},
                openai_client=fake_client,
            )

        mock_log.assert_called_once_with("gpt-image-1")
        assert meta["kind"] == "ai_image"
        assert meta["storage_key"].startswith("post_images/user_ai/")
        assert post_has_image(meta) is True

        spec = build_post_image_spec(
            draft={"first_comment": "Source inside"},
            chosen={"title": "Postgres"},
            profile=None,
            auto_image_enabled=False,
            media_format="ai_image",
            generated_image=meta,
        )
        assert spec["kind"] == "ai_image"
        assert spec["first_comment"] == "Source inside"

        resized_bytes = render_post_image(spec, width_target=480)
        with Image.open(io.BytesIO(resized_bytes)) as rendered:
            assert rendered.width == 480
            assert rendered.height == 480
    finally:
        reset_storage_backend_for_tests(None)


def test_publish_post_to_linkedin_with_ai_image_storage(tmp_path):
    storage = LocalStorageBackend(str(tmp_path))
    reset_storage_backend_for_tests(storage)
    try:
        storage_key = "post_images/user_1/test.png"
        storage.put(storage_key, _make_png_bytes(600, 600), content_type="image/png")

        conn = types.SimpleNamespace(
            user_id="user_1",
            provider="linkedin",
            provider_account_id="person_123",
            status="active",
            access_token_enc=encrypt_text("fake-token"),
            expires_at=None,
        )
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = conn

        long_alt = "A" * 350
        post = types.SimpleNamespace(
            id=uuid.uuid4(),
            user_id="user_1",
            topic_title="AI Image Post",
            caption="Hello LinkedIn with AI image",
            hashtags=["ai"],
            image_spec={
                "kind": "ai_image",
                "storage_key": storage_key,
                "content_type": "image/png",
                "alt_text": long_alt,
            },
        )

        init_res = MagicMock(
            status_code=200,
            json=lambda: {"value": {"uploadUrl": "https://upload.example/ai", "image": "urn:li:image:ai77"}},
        )
        put_res = MagicMock(status_code=201)
        post_res = MagicMock(status_code=201, headers={"x-restli-id": "urn:li:share:ai77"})
        client = MagicMock()
        client.post.side_effect = [init_res, post_res]
        client.put.return_value = put_res

        ok, urn, err_code, _ = publish_post_to_linkedin(db, post, client=client)
        assert ok is True
        assert urn == "urn:li:share:ai77"
        assert err_code is None
        assert client.put.call_count == 1
        assert client.put.call_args.kwargs["headers"]["Content-Type"] == "image/png"
        post_payload = client.post.call_args_list[1].kwargs["json"]
        assert post_payload["content"]["media"]["id"] == "urn:li:image:ai77"
        assert len(post_payload["content"]["media"]["altText"]) == 300
    finally:
        reset_storage_backend_for_tests(None)


def test_pipeline_falls_back_cleanly_when_ai_image_generation_fails(monkeypatch):
    from app.agents.detector import DetectorLLMOutput, LLMSubScores
    from app.agents.drafter import DrafterOutput
    from app.agents.gtm import GTMBriefOutput, GTMReviewOutput
    from app.services.pipeline import execute_pipeline
    from tests.test_pipeline_loop import (
        _CLEAN_CAPTION,
        MockSearchAdapter,
        MockStructuredChatModel,
        _make_candidate,
        _make_finder_resp,
    )

    cand = _make_candidate(1)
    models = {
        "fast": MockStructuredChatModel(default_response={"queries": ["q1", "q2", "q3"]}),
        "finder": MockStructuredChatModel(default_response=_make_finder_resp(cand)),
        "gtm_brief": MockStructuredChatModel(
            default_response=GTMBriefOutput(
                hook_options=["H1", "H2", "H3"],
                chosen_hook="PostgreSQL 16 dropped buffer locks by 42%.",
                structure_lines=["1. A", "2. B", "3. C", "4. D"],
                ending_strategy="Decisive close [END-01].",
                notes=["[HOOK-01] Valid opening."],
            )
        ),
        "gtm_review": MockStructuredChatModel(
            default_response=GTMReviewOutput(hook_strength=9, review_notes=["Strong [HOOK-01]"])
        ),
        "drafter": MockStructuredChatModel(
            default_response=DrafterOutput(
                post_text=_CLEAN_CAPTION,
                hashtags=["PostgreSQL", "DatabaseInternals"],
                image_headline="Headline",
            )
        ),
        "detector": MockStructuredChatModel(
            default_response=DetectorLLMOutput(
                sub_scores=LLMSubScores(vocabulary=5, structure=5, rhythm=5, specificity=5, tone=5),
                llm_score=5,
                findings=[],
            )
        ),
    }

    monkeypatch.setattr(settings, "AUTO_IMAGE_ENABLED", False)
    monkeypatch.setattr(settings, "AI_IMAGE_ENABLED", True)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test-fake")

    with patch(
        "app.services.image_generator.generate_and_store_ai_image",
        side_effect=RuntimeError("OpenAI timeout"),
    ):
        final_state = execute_pipeline(
            user_id="user_fallback",
            profile_dict={"role_title": "Database Engineer"},
            history=[
                {"post_format": "observer take", "media_format": "text_only"},
                {"post_format": "build log", "media_format": "text_only"},
            ],
            search_tool=MockSearchAdapter([cand]),
            models=models,
        )

    assert final_state.get("status") == "succeeded"
    assert final_state.get("media_format") == "text_only"
    assert "OpenAI timeout" in (final_state.get("image_fallback_reason") or "")


def test_persist_generated_post_sets_original_caption_and_decision_log():
    import datetime
    from app.services.post_persistence import persist_generated_post

    db = MagicMock()
    decision_uuid = uuid.uuid4()
    final_state = {
        "chosen": {"title": "Query Optimizer Notes", "url": "https://example.com/q"},
        "topic_label": "Query optimizer",
        "angle": "Why join order matters",
        "key_facts": [{"fact": "3x speedup"}],
        "hook_type": "specific observation",
        "hook_style": "specific observation",
        "post_format": "observer take",
        "media_format": "ai_image",
        "ai_score": 8,
        "needs_review": False,
        "candidates": [{"title": "Query Optimizer Notes", "url": "https://example.com/q"}],
        "generated_image": {
            "kind": "ai_image",
            "storage_key": "post_images/u1/img.png",
            "content_type": "image/png",
            "alt_text": "Query optimizer",
        },
        "format_decision": {
            "post_format": "observer take",
            "media_format": "ai_image",
            "chosen_media_format_final": "ai_image",
            "candidate_scores": {},
            "context_features": {},
            "exploration_flag": False,
            "algorithm_version": "v1",
        },
        "draft": {
            "post_text": "Paragraph one.\n\nParagraph two.",
            "hashtags": ["postgres"],
            "first_comment": "Details here",
        },
    }

    with patch("app.services.post_persistence.persist_format_decision_log", return_value=decision_uuid) as mock_log:
        post = persist_generated_post(
            db,
            user_id="u1",
            run_date=datetime.date(2026, 12, 2),
            final_state=final_state,
            run_id=str(uuid.uuid4()),
            commit=True,
        )

    assert post.caption == "Paragraph one.\n\nParagraph two."
    assert post.original_caption == "Paragraph one.\n\nParagraph two."
    assert post.removed_paragraph_indices == []
    assert post.media_format == "ai_image"
    assert post.image_spec["kind"] == "ai_image"
    assert post.image_spec["first_comment"] == "Details here"
    assert post.format_decision_id == decision_uuid
    mock_log.assert_called_once()
