"""Unit tests for the new 6-step writing flow and deterministic code checks."""

import sys
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.writing_checks import (
    check_hook_candidate,
    count_words,
    find_jargon_hits,
    run_post_code_checks,
    trim_offending_sentences_in_code,
)
from app.services.writing_flow import (
    BriefOutput,
    ClaimCheckOutput,
    DraftOutput,
    HookPickOutput,
    HookScoreItem,
    OutlineBeat,
    OutlineOutput,
    ParagraphGateOutput,
    SimplifyOutput,
    prepare_user_inputs,
    run_writing_flow,
)


GOOD_POST = """A customer called your shop at 7 PM.

Nobody picked up.

By the next morning, they had booked somewhere else.

This happens more than most owners think. People do not wait around when they need quick help with a problem.

Picture a local repair shop with two busy phones. When everyone is out on a job, new calls go straight to voicemail.

Most callers will not leave a message. They just tap the next number on their phone and move on.

Think about how you shop when your sink leaks. You call the first plumber on the list, and if nobody picks up, you call the next one.

You do not need a huge team to fix this. A simple text back within two minutes keeps the caller from leaving.

One local HVAC team tried sending a fast auto-reply whenever their office line rang twice. They saved four bookings in the first week alone.

Start by checking how long callers wait after hours today. Even a short message saying you will call back by nine builds real trust.

One missed call can cost you a good customer for years."""


def test_good_post_passes_all_code_checks():
    # Ensure GOOD_POST is within 1000-1400 characters and 155-270 words
    assert 1000 <= len(GOOD_POST) <= 1400, f"Expected 1000-1400 chars, got {len(GOOD_POST)}"
    wc = count_words(GOOD_POST)
    assert 155 <= wc <= 270, f"Expected 155-270 words, got {wc}"
    res = run_post_code_checks(GOOD_POST)
    assert res["passed"], f"Expected pass, got failures: {res['failures']}"
    assert res["metrics"]["longest_paragraph_sentences"] <= 2
    assert res["metrics"]["reading_grade"] <= 8.0
    assert res["metrics"]["jargon_hits"] == []
    assert res["metrics"]["question_marks"] <= 1


def test_jargon_check_blocks_unless_in_typed_topic():
    text = GOOD_POST.replace("a good customer", "our API orchestration pipeline")
    hits_no_topic = find_jargon_hits(text, topic_hint=None)
    assert "api" in hits_no_topic
    assert "orchestration" in hits_no_topic
    assert "pipeline" in hits_no_topic

    # If typed topic contains "API", "api" is allowed, but "orchestration" & "pipeline" are still blocked
    hits_with_topic = find_jargon_hits(text, topic_hint="API reliability for small shops")
    assert "api" not in hits_with_topic
    assert "orchestration" in hits_with_topic
    assert "pipeline" in hits_with_topic


def test_code_checks_catch_3_sentence_paragraph_em_dash_not_x_y_and_questions():
    bad = (
        "A customer called your shop at 7 PM — and nobody answered?\n\n"
        "First sentence. Second sentence. Third sentence makes this fail?\n\n"
        "It is not about price, it is about speed.\n\n"
        + " ".join(["Simple word."] * 55)
        + "\n\nLet us discuss in the comments."
    )
    res = run_post_code_checks(bad)
    assert not res["passed"]
    joined = " | ".join(res["failures"]).lower()
    assert "3 sentences" in joined
    assert "em dash" in joined
    assert "question marks" in joined
    assert "not x, it is y" in joined
    assert "stock closer" in joined


def test_hook_candidate_checks():
    assert check_hook_candidate("A customer called your shop at 7 PM.") == []
    assert any("12 words" in r for r in check_hook_candidate("One two three four five six seven eight nine ten eleven twelve."))
    assert any("not X, it is Y" in r for r in check_hook_candidate("It is not about tools, it is about people."))
    assert any("forbidden phrase" in r for r in check_hook_candidate("The truth is most shops miss calls."))
    assert any("hype words" in r for r in check_hook_candidate("This game-changer saves your shop."))


def test_prepare_user_inputs_defaults_and_brand_sanitization():
    inputs = prepare_user_inputs(
        profile={"brand_name": "ai", "audience": "", "industry": ""},
        user_context={},
        history=[],
        topic_hint="  Nvidia stock  ",
    )
    assert inputs["brand_name"] == "not provided"
    assert inputs["audience"] == "not provided"
    assert inputs["reader_default"] == "non-technical business owners and managers who might need the user's service"
    assert inputs["typed_topic"] == "Nvidia stock"


def test_trim_offending_sentences_removes_unsupported_and_jargon():
    post = (
        "A customer called your shop at 7 PM.\n\n"
        "We helped 400 clients last year. " + GOOD_POST.split("\n\n", 1)[1]
    )
    trimmed = trim_offending_sentences_in_code(
        post_text=post,
        unsupported_sentences=["We helped 400 clients last year."],
    )
    assert "400 clients" not in trimmed
    res = run_post_code_checks(trimmed)
    assert res["passed"], f"Trimmed post should pass: {res['failures']}"


def test_full_writing_flow_happy_path_with_mocks():
    brief_out = BriefOutput(
        topic="missed calls",
        reader="non-technical business owners and managers who might need the user's service",
        one_idea="Missing one phone call can lose a customer for years.",
        proof="Picture a local repair shop with two busy phones.",
        proof_is_example=True,
        hook_candidates=[
            "A customer called your shop at 7 PM.",
            "Why do callers hang up so fast?",
            "Most shops lose callers before morning.",
            "One missed call can cost years.",
            "Your voicemail is costing you work.",
        ],
    )
    hook_out = HookPickOutput(
        scores=[
            HookScoreItem(
                index=0, curiosity=9, plainness=10, on_topic=10,
                under_12_words=True, no_news_hijack=True, no_invented_fact=True,
                style="relatable_situation",
            )
        ],
        best_index=0,
        reason="Concrete scene under 12 words.",
    )
    outline_out = OutlineOutput(
        beats=[
            OutlineBeat(beat_number=1, sentence="A customer called your shop at 7 PM.", supports="Hook"),
            OutlineBeat(beat_number=2, sentence="Nobody picked up.", supports="Problem"),
            OutlineBeat(beat_number=3, sentence="They booked somewhere else by morning.", supports="Consequence"),
            OutlineBeat(beat_number=4, sentence="Picture a local repair shop with two busy phones.", supports="Proof"),
            OutlineBeat(beat_number=5, sentence="A quick text back keeps them from leaving.", supports="Solution"),
            OutlineBeat(beat_number=6, sentence="One missed call can cost you a good customer for years.", supports="Closing"),
        ]
    )
    draft_out = DraftOutput(post_text=GOOD_POST, hashtags=["#SmallBusiness"])
    simp_out = SimplifyOutput(post_text=GOOD_POST)
    para_out = ParagraphGateOutput(failing_paragraphs=[], hook_paid_off=True, hook_payoff_reason="")
    claim_out = ClaimCheckOutput(unsupported_sentences=[])

    from app.services.writing_flow import TopicSearchQueriesOutput
    search_q_out = TopicSearchQueriesOutput(queries=["missed calls small business", "customer callback speed"])
    responses = [search_q_out, brief_out, hook_out, outline_out, draft_out, simp_out, para_out, claim_out]

    class FakeSearchTool:
        def search(self, query, lookback_days=7, max_results=5):
            return [
                {
                    "title": "Small Business Callback Study",
                    "url": "https://example.com/callback-study",
                    "published_at": "2026-12-01",
                    "text": "Fast callbacks save bookings.",
                }
            ]

    class FakeDet:
        final_score = 8
        passed = True
        threshold = 15
        findings = []

    class FakeModel:
        def invoke(self, *args, **kwargs):
            item = responses.pop(0)
            return item.model_dump_json()

    fake_model = FakeModel()
    with patch("app.services.writing_flow.evaluate_post", return_value=FakeDet()), \
         patch("app.services.llm_client.log_llm_call_detailed"):
        res = run_writing_flow(
            user_id="u1",
            profile={"brand_name": "ai"},
            user_context={},
            history=[],
            topic_hint="missed calls",
            fast_model=fake_model,
            main_model=fake_model,
            drafter_model=fake_model,
            detector_model=fake_model,
            search_tool=FakeSearchTool(),
        )

    assert res["status"] == "succeeded"
    assert res["topic_title"] == "missed calls"
    assert res["ai_score"] == 8
    assert res["round"] == 0
    assert res["counters"]["llm_calls"] == 9
    assert res["draft"]["post_text"] == GOOD_POST
    assert res["sources"][0]["url"] == "https://example.com/callback-study"
