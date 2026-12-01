from pathlib import Path
from types import SimpleNamespace

from app.agents.finder import FinderOutput, FinderSource, KeyFact, validate_finder_output
from app.agents.scanner import check_plain_code_gates, scan
from app.services.candidate_evaluator import run_code_checks
from app.services.content_profile import build_default_content_profile


def test_bad_nvidia_fixture_fails_deterministic_scanner():
    fixture_path = Path(__file__).parent / "fixtures" / "bad_nvidia_fixture.txt"
    text = fixture_path.read_text(encoding="utf-8")

    scan_res = scan(text)
    assert scan_res.deterministic_score > 15

    code_failures = check_plain_code_gates(text)
    assert any("BANNED_PHRASE_THE_REAL_DRIVER" in f for f in code_failures)
    assert any("BANNED_PHRASE_LET_US_DISCUSS" in f for f in code_failures)
    assert any("STRUCT_NOT_JUST_X_ITS_Y" in f for f in code_failures)
    assert any("PUNCT_EXCESS_QUESTIONS" in f for f in code_failures)
    assert any("STRUCT_LONG_PARAGRAPH" in f for f in code_failures)
    assert any("STYLE_READING_LEVEL" in f for f in code_failures)
    assert any("JARGON_TERM_" in f for f in code_failures)


def test_profile_defaults_do_not_invent_generic_tech_persona():
    profile = build_default_content_profile("user_123", profile=None)
    assert profile["role_title"] == "not provided"
    assert profile["industry"] == "not provided"
    assert profile["niche_description"] == "not provided"
    assert profile["audience"] == "not provided"
    assert profile["brand_name"] == "not provided"
    assert profile["topics_include"] == []


def test_validate_finder_output_rejects_topic_hint_drift():
    cand_url = "https://example.com/nvidia-stock"
    candidates = [
        {
            "title": "Nvidia shares hit record highs on chip demand",
            "url": cand_url,
            "text": "Nvidia shares rose 4% today. Chip demand remains high across data centers.",
        }
    ]
    out = FinderOutput(
        topic="Nvidia stock surge",
        topic_title="Nvidia shares hit record highs on chip demand",
        topic_label="Nvidia stock surge",
        angle="What chip demand means for investors",
        key_facts=[
            KeyFact(
                claim="Nvidia shares rose 4% today",
                fact="Nvidia shares rose 4% today",
                evidence_quote="Nvidia shares rose 4% today.",
                source_url=cand_url,
            ),
            KeyFact(
                claim="Chip demand remains high across data centers",
                fact="Chip demand remains high across data centers",
                evidence_quote="Chip demand remains high across data centers.",
                source_url=cand_url,
            ),
        ],
        hook_type="observation",
        post_format="observer take",
        why_now="Market update",
        sources=[FinderSource(title="Nvidia shares hit record highs on chip demand", url=cand_url)],
    )
    ok, violations = validate_finder_output(out, candidates, history=[], topic_hint="Bakery pricing")
    assert not ok
    assert any("Topic drift" in v for v in violations)


def test_run_code_checks_enforces_plain_language_gates():
    good_post = (
        "Most small shops undercharge for rush orders.\n\n"
        "Last Tuesday we had three same-day cake requests at once. "
        "We added a clear rush fee right on our order form.\n\n"
        "Customers still booked without arguing, and our team stopped working past 8 PM. "
        "Simple pricing protects your time without hurting sales.\n\n"
        "Clear rules beat long apologies every single time. "
        "When people know the cost up front, they decide fast and move on.\n\n"
        "How do you price last-minute work?"
    )
    codes, failures = run_code_checks({"post_text": good_post, "hashtags": []}, {"profile": {}})
    assert not failures, f"Unexpected failures: {failures}"
    assert not codes


def test_brand_name_ai_is_treated_as_not_provided():
    fake_prof = SimpleNamespace(
        display_name="Ahmad",
        role_title="AI Engineer",
        industry="Enterprise SaaS",
        niche_description="building ai agents",
        audience="",
        tone="direct",
        topics_include=[],
        topics_avoid=[],
        voice_notes="",
        sample_posts="",
        brand_name="ai",
        brand_primary_hex="#000000",
        brand_accent_hex="#ffffff",
        timezone="UTC",
    )
    prof = build_default_content_profile("user_ai", profile=fake_prof)
    assert prof["brand_name"] == "not provided"


def test_all_post_returning_paths_go_through_single_gate():
    import inspect
    from unittest.mock import MagicMock, patch
    from app.services import pipeline as pipeline_mod
    from app.agents.detector import DetectionResult, LLMSubScores
    from app.agents.drafter import DrafterOutput
    from app.agents.gtm import GTMBriefOutput
    from app.services.prompts import PlanOutput

    # 1. plain_fallback must be deleted
    assert not hasattr(pipeline_mod, "_run_plain_fallback_drafter")
    src = inspect.getsource(pipeline_mod)
    assert "enforce_final_post_gate" in src

    # 2. Forced search failure must still go through the single gate and return a gated post
    good_post = (
        "Most small shops undercharge for rush orders.\n\n"
        "Last Tuesday we had three same-day cake requests at once. "
        "We added a clear rush fee right on our order form.\n\n"
        "Customers still booked without arguing, and our team stopped working past 8 PM. "
        "Simple pricing protects your time without hurting sales.\n\n"
        "Clear rules beat long apologies every single time. "
        "When people know the cost up front, they decide fast and move on.\n\n"
        "How do you price last-minute work?"
    )

    class FailingSearch:
        def search(self, query, lookback_days=7, max_results=10):
            raise RuntimeError("Forced search outage")

    mock_model = MagicMock()
    with (
        patch.object(pipeline_mod, "create_chat_model", return_value=mock_model),
        patch.object(
            pipeline_mod,
            "run_gtm_brief",
            return_value=GTMBriefOutput(
                hook_style="observation",
                hook_id="obs_1",
                hook_text="Most small shops undercharge for rush orders.",
                chosen_hook="Most small shops undercharge for rush orders.",
                structure_lines=["Hook", "Story", "Lesson", "Question"],
                ending_strategy="One question",
                notes=["[HOOK-01]"],
            ),
        ),
        patch.object(
            pipeline_mod,
            "draft_initial_post",
            return_value=DrafterOutput(post_text=good_post, hashtags=[], image_headline=""),
        ),
        patch.object(
            pipeline_mod,
            "evaluate_post",
            return_value=DetectionResult(
                deterministic_score=0,
                llm_score=5,
                final_score=5,
                passed=True,
                threshold=15,
                sub_scores=LLMSubScores(vocabulary=5, structure=5, rhythm=5, specificity=5, tone=5),
                category_scores={},
                findings=[],
            ),
        ),
    ):
        mock_model.with_structured_output.return_value = mock_model
        mock_model.invoke.return_value = {"parsed": PlanOutput(queries=["q1", "q2", "q3"])}
        with patch("app.services.candidate_evaluator.run_claim_check_llm", return_value=[]):
            with patch("app.services.candidate_evaluator.run_on_topic_check_llm", return_value=(True, "ok")):
                with patch("app.services.candidate_evaluator._run_single_judge_call") as mock_judge:
                    mock_judge.return_value = SimpleNamespace(
                        hook_strength=20, relevance=20, fact_grounding=18, critique="Good."
                    )
                    res = pipeline_mod.execute_pipeline(
                        user_id="gate_test_user",
                        profile_dict={"user_id": "gate_test_user", "niche_description": "Rush orders for small bakeries", "brand_name": "ai"},
                        history=[],
                        search_tool=FailingSearch(),
                        is_manual=True,
                        use_customization=False,
                    )

    assert res["status"] == "succeeded"
    assert res.get("gate_checked") is True
    assert (res.get("internal_trace") or {}).get("gate_checked") is True
    assert res.get("agent_trace") is not None
    assert res.get("ai_score") == 5
