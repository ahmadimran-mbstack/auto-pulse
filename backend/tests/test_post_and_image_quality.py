"""Tests for post content search/length upgrades and 3D/brand image quality improvements."""

import io
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image

from app.services.customization.policy import (
    DEFAULT_POST_LENGTH_MAX,
    DEFAULT_POST_LENGTH_MIN,
    EffectivePolicy,
)
from app.services.image_gen.composer import (
    CORNER_STYLES,
    _LAST_CORNER_STYLE_BY_USER,
    _clean_punctuation_spaces,
    compose_post_image,
    select_corner_style,
)
from app.services.image_gen.config import is_test_mock_mode
from app.services.image_gen.content_extractor import (
    build_fallback_bullets,
    headline_only_fallback,
)
from app.services.image_gen.generator import generate_post_image
from app.services.image_gen.prompt_builder import (
    build_character_illustration_prompt,
    build_illustration_prompt,
    compute_illustration_cache_key,
)
from app.services.writing_checks import run_post_code_checks
from app.services.writing_flow import _FlowTracker, _fetch_niche_search_results


def _make_valid_post(target_chars: int = 1150) -> str:
    hook = "Why do fast teams still lose hours?"
    paras = [
        hook,
        "Most teams copy numbers from one sheet to another every morning. That small habit eats time fast.",
        "A recent survey showed small firms spend six hours each week on manual updates. Nobody notices the leak at first.",
        "When one folder changes, three people ask for the latest file in chat. Work slows down while everyone waits.",
        "A simple shared checklist fixes this problem in one afternoon. Each person updates one clear place after finishing.",
        "In a local clinic, front desk staff cut check-in delays just by using one shared sheet. Patients noticed right away.",
        "Start by picking one messy handoff this week. Write down who owns it and where the final file lives.",
        "Small fixes compound when everyone follows the same simple habit every single day.",
    ]
    text = "\n\n".join(paras)
    while len(text) < target_chars:
        text += "\n\nClear steps beat fancy tools every time. Keep the process simple so the whole team uses it daily."
    return text


def test_shared_length_policy_and_checks():
    assert DEFAULT_POST_LENGTH_MIN == 1000
    assert DEFAULT_POST_LENGTH_MAX == 1400
    policy = EffectivePolicy()
    assert policy.length_min == 1000
    assert policy.length_max == 1400

    short_res = run_post_code_checks("Too short.\n\nJust a quick note.")
    assert not short_res["passed"]
    assert any("below minimum 1000 characters" in f for f in short_res["failures"])

    valid_post = _make_valid_post(1120)
    assert 1000 <= len(valid_post) <= 1400
    ok_res = run_post_code_checks(valid_post)
    assert ok_res["passed"], f"Unexpected failures: {ok_res['failures']}"
    assert ok_res["metrics"]["char_count"] == len(valid_post)


def test_fetch_niche_search_results_uses_typed_topic_and_returns_sources():
    fake_queries = SimpleNamespace(queries=["ai agents logistics", "warehouse automation 2026", "freight dispatch bots"])
    fake_hits = [
        SimpleNamespace(
            title="Freight Dispatch Report 2026",
            url="https://example.com/freight-2026",
            published_at="2026-12-01",
            text="Dispatch teams cut wait times by 18 percent.",
        )
    ]

    class FakeSearchTool:
        def __init__(self):
            self.queries = []

        def search(self, query, lookback_days=7, max_results=5):
            self.queries.append(query)
            return fake_hits

    tool = FakeSearchTool()
    inputs = {
        "typed_topic": "AI agents in freight dispatch",
        "role_title": "Founder",
        "industry": "Logistics",
        "niche_description": "Freight automation",
        "audience": "Fleet owners",
        "topics_include": "dispatch",
        "topics_avoid": "",
        "custom_instructions": "",
        "business_facts": "",
        "recent_titles": "",
    }
    tracker = _FlowTracker(max_llm_calls=10)

    with patch("app.services.writing_flow._invoke_structured", return_value=fake_queries) as mock_invoke:
        formatted, calls, sources = _fetch_niche_search_results(
            inputs=inputs,
            fast_model=object(),
            tracker=tracker,
            run_id=None,
            groq_client=None,
            search_tool=tool,
        )

    assert calls == 3
    assert len(tool.queries) == 3
    assert mock_invoke.call_args[0][4]["typed_topic"] == "AI agents in freight dispatch"
    assert "Freight Dispatch Report 2026" in formatted
    assert sources == [
        {
            "title": "Freight Dispatch Report 2026",
            "url": "https://example.com/freight-2026",
            "published_at": "2026-12-01",
        }
    ]


def test_illustration_prompt_3d_studio_and_cache_key():
    prompt = build_illustration_prompt("delivery rocket", "#10B981", secondary_hex="#F59E0B")
    assert "glossy 3D studio render" in prompt
    assert "#10B981" in prompt
    assert "#F59E0B" in prompt
    assert "transparent background" in prompt
    assert "no text" in prompt.lower()

    char_prompt = build_character_illustration_prompt("founder pointing at chart", "#16A34A", secondary_hex="#4ADE80")
    assert "#16A34A" in char_prompt
    assert "#4ADE80" in char_prompt

    k1 = compute_illustration_cache_key(
        "rocket", "emerald green", "gpt-image-2.5-flare", "medium", "1024x1024", "amber",
        primary_hex="#10B981", secondary_hex="#F59E0B",
    )
    k2 = compute_illustration_cache_key(
        "rocket", "emerald green", "gpt-image-2.5-flare", "medium", "1024x1024", "amber",
        primary_hex="#059669", secondary_hex="#F59E0B",
    )
    assert k1 != k2


def test_corner_style_rotation_and_composer_brand_fidelity(tmp_path):
    assert len(CORNER_STYLES) == 7
    _LAST_CORNER_STYLE_BY_USER.clear()
    first = select_corner_style("post-1", user_id="u-corner")
    second = select_corner_style("post-1", user_id="u-corner")
    assert first != second

    ill_path = tmp_path / "ill.png"
    ill_img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    ill_img.paste((16, 185, 129, 255), (48, 48, 208, 208))
    ill_img.save(ill_path, format="PNG")

    content = {
        "headline": "Why Clear Systems Beat Chaos",
        "highlight": "Clear Systems",
        "bullets": [
            {"icon": "shield-check", "text": "Fewer manual errors"},
            {"icon": "clock", "text": "Faster team handoffs"},
            {"icon": "trending-up", "text": "Steady daily growth"},
        ],
    }

    with pytest.raises(ValueError, match="illustration_required"):
        compose_post_image(
            content=content,
            brand_kit={"user_id": "u-test", "post_id": "p-no-ill", "primary": "#10B981"},
            illustration_path=None,
        )

    for style in CORNER_STYLES:
        png = compose_post_image(
            content=content,
            brand_kit={
                "user_id": "u-test",
                "post_id": f"p-{style}",
                "corner_style": style,
                "brand_name": "",
                "domain": "",
                "logo_path": None,
                "primary": "#10B981",
                "secondary": "#34D399",
            },
            illustration_path=str(ill_path),
        )
        with Image.open(io.BytesIO(png)) as img:
            assert img.size == (1080, 1080)


def test_test_mock_guard_fails_safe_in_prod_and_unset_env(monkeypatch):
    monkeypatch.setenv("IMAGE_TEST_MODE", "true")
    monkeypatch.setenv("APP_ENV", "production")
    assert is_test_mock_mode() is False

    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    assert is_test_mock_mode() is False

    monkeypatch.setenv("APP_ENV", "test")
    assert is_test_mock_mode() is True


def test_brand_layout_runs_live_even_when_image_live_false(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_LIVE", "false")
    monkeypatch.delenv("IMAGE_TEST_MODE", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-never-logged")
    monkeypatch.setattr("app.services.image_gen.generator.GENERATED_IMAGES_DIR", tmp_path)
    monkeypatch.setattr("app.services.image_gen.prompt_builder.PROMPT_CACHE_DIR", tmp_path / "cache")

    class FailingImages:
        def __init__(self):
            self.calls = 0

        def generate(self, **kwargs):
            self.calls += 1
            raise RuntimeError("boom")

    class FailingClient:
        def __init__(self):
            self.images = FailingImages()

    client = FailingClient()
    fake_extracted = {
        "headline": "Consistent Brand Voice?",
        "highlight": "Brand Voice?",
        "bullets": [
            {"icon": "shield-check", "text": "Fewer manual errors"},
            {"icon": "clock", "text": "Faster team handoffs"},
            {"icon": "trending-up", "text": "Steady daily growth"},
        ],
        "illustration_subject": "3D megaphone",
        "used_headline_only_fallback": False,
    }
    with patch("app.services.image_gen.generator.extract_image_content", return_value=fake_extracted), \
         patch("app.services.image_gen.generator.log_image_event"), \
         patch("app.services.image_gen.generator.get_total_live_spend", return_value=0.0), \
         patch("app.services.image_gen.generator.get_user_month_spend", return_value=0.0), \
         patch("app.services.image_gen.generator.get_post_live_generation_count", return_value=0):
        res = generate_post_image(
            post_text="Sample post text with enough details for extraction.",
            user_id="u-live-check",
            post_id="p-live-check",
            brand_details={"brand_name": "Acme", "domain": "acme.io", "primary": "#F97316", "secondary": "#FDBA74"},
            template="brand_layout",
            openai_client=client,
        )

    assert client.images.calls == 2
    assert res["status"] == "failed"
    assert res["image_path"] is None


def test_attach_image_to_post_emits_image_failed_never_completed():
    from app.services.post_images import attach_image_to_post

    events = []

    class FakeEmitter:
        def emit(self, event_type, message, agent=None, status=None, payload=None, flush_now=False):
            events.append((event_type, status, payload))

    class FakeDB:
        def commit(self):
            pass

    post = SimpleNamespace(
        id="post-fail-1",
        user_id="user-fail-1",
        caption="Sample post text.",
        topic_title="Sample",
        image_status="none",
        image_key=None,
        image_spec={},
        updated_at=None,
    )
    failed_res = {
        "status": "failed",
        "image_path": None,
        "cost_usd": 0.02,
        "attempts": 2,
        "failure_reason": "openai_error: RuntimeError",
    }
    with patch("app.services.post_images.object_session", return_value=FakeDB()), \
         patch("app.services.post_images._run_generate_in_thread", return_value=failed_res):
        out = attach_image_to_post(post, emitter=FakeEmitter())

    assert out["image_status"] == "failed"
    assert out["image_url"] is None
    assert out["details"]["reason"] == "openai_error: RuntimeError"
    event_types = [e[0] for e in events]
    assert "image_started" in event_types
    assert "image_failed" in event_types
    assert "image_completed" not in event_types


def test_fallback_bullets_punctuation_and_live_failure_retries(tmp_path, monkeypatch):
    assert _clean_punctuation_spaces("Consistent Voice ?") == "Consistent Voice?"

    sample = (
        "Why do teams lose hours every day?\n\n"
        "Manual handoffs slow down client updates. Clear checklists fix the leak fast.\n\n"
        "Shared templates protect quality across the team. Weekly reviews drive steady growth."
    )
    fb = headline_only_fallback(sample)
    assert len(fb["bullets"]) == 3
    assert all(b["text"] and b["icon"] for b in fb["bullets"])
    assert len(build_fallback_bullets(sample, max_items=4)) >= 3

    monkeypatch.setenv("IMAGE_LIVE", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-never-logged")
    monkeypatch.setattr("app.services.image_gen.generator.GENERATED_IMAGES_DIR", tmp_path)
    monkeypatch.setattr("app.services.image_gen.prompt_builder.PROMPT_CACHE_DIR", tmp_path / "cache")

    class FailingImages:
        def __init__(self):
            self.calls = 0

        def generate(self, **kwargs):
            self.calls += 1
            raise RuntimeError("boom")

    class FailingClient:
        def __init__(self):
            self.images = FailingImages()

    client = FailingClient()
    fake_extracted = {
        "headline": "Consistent Brand Voice?",
        "highlight": "Brand Voice?",
        "bullets": fb["bullets"],
        "illustration_subject": "3D megaphone",
        "used_headline_only_fallback": False,
    }
    with patch("app.services.image_gen.generator.extract_image_content", return_value=fake_extracted), \
         patch("app.services.image_gen.generator.log_image_event"), \
         patch("app.services.image_gen.generator.get_total_live_spend", return_value=0.0), \
         patch("app.services.image_gen.generator.get_user_month_spend", return_value=0.0), \
         patch("app.services.image_gen.generator.get_post_live_generation_count", return_value=0):
        res = generate_post_image(
            post_text=sample,
            user_id="u-img-fail",
            post_id="p-img-fail",
            brand_details={"brand_name": "Acme", "domain": "acme.io", "primary": "#F97316", "secondary": "#FDBA74"},
            template="brand_layout",
            openai_client=client,
        )

    assert client.images.calls == 2
    assert res["status"] == "failed"
    assert res["image_path"] is None


def test_attach_image_to_post_emits_image_failed_never_completed():
    from app.services.post_images import attach_image_to_post

    events = []

    class FakeEmitter:
        def emit(self, event_type, message, agent=None, status=None, payload=None, flush_now=False):
            events.append((event_type, status, payload))

    class FakeDB:
        def commit(self):
            pass

    post = SimpleNamespace(
        id="post-fail-1",
        user_id="user-fail-1",
        caption="Sample post text.",
        topic_title="Sample",
        image_status="none",
        image_key=None,
        image_spec={},
        updated_at=None,
    )
    failed_res = {
        "status": "failed",
        "image_path": None,
        "cost_usd": 0.02,
        "attempts": 2,
        "failure_reason": "openai_error: RuntimeError",
    }
    with patch("app.services.post_images.object_session", return_value=FakeDB()), \
         patch("app.services.post_images._run_generate_in_thread", return_value=failed_res):
        out = attach_image_to_post(post, emitter=FakeEmitter())

    assert out["image_status"] == "failed"
    assert out["image_url"] is None
    assert out["details"]["reason"] == "openai_error: RuntimeError"
    event_types = [e[0] for e in events]
    assert "image_started" in event_types
    assert "image_failed" in event_types
    assert "image_completed" not in event_types
