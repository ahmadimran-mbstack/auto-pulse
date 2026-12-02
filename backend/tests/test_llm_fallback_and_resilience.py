"""Step 4 simulated tests for call_llm, Groq fallback, circuit breaker, and honest events."""

import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services import llm_client
from app.services.llm_client import call_llm, get_circuit_breaker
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
    run_writing_flow,
)
from app.services.usage_logger import usage_logging_context

GOOD_POST = """A customer called your shop at 7 PM.

Nobody picked up.

By the next morning, they had booked somewhere else.

This happens more than most owners think. People do not wait around when they need quick help with a problem.

Picture a local repair shop with two busy phones. When everyone is out on a job, new calls go straight to voicemail.

Most callers will not leave a message. They just tap the next number on their phone and move on.

Think about how you shop when your sink leaks. You call the first plumber on the list, and if nobody picks up, you call the next one.

You do not need a huge team to fix this. A simple text back within two minutes keeps the caller from leaving.

One missed call can cost you a good customer for years."""


def _make_groq_mock(json_responses):
    calls = {"count": 0}

    class FakeCompletions:
        def create(self, **kwargs):
            calls["count"] += 1
            txt = json_responses.pop(0)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=txt))],
                usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50),
            )

    return SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()), calls=calls)


def _sample_json_sequence():
    return [
        BriefOutput(
            topic="nvidia shares",
            reader="non-technical business owners",
            one_idea="Chasing hot stock headlines distracts from steady business fundamentals.",
            proof="Picture a shop owner watching stock tickers instead of serving waiting customers.",
            proof_is_example=True,
            hook_candidates=[
                "A customer called your shop at 7 PM.",
                "Why do owners watch nvidia shares all day?",
                "Chasing nvidia shares costs real focus.",
                "Most shops lose focus watching stock tickers.",
                "Your customers matter more than nvidia shares.",
            ],
        ).model_dump_json(),
        HookPickOutput(
            scores=[
                HookScoreItem(
                    index=0, curiosity=9, plainness=10, on_topic=10,
                    under_12_words=True, no_news_hijack=True, no_invented_fact=True,
                    style="relatable_situation",
                )
            ],
            best_index=0,
            reason="Short and concrete.",
        ).model_dump_json(),
        OutlineOutput(
            beats=[
                OutlineBeat(beat_number=1, sentence="A customer called your shop at 7 PM.", supports="Hook"),
                OutlineBeat(beat_number=2, sentence="Nobody picked up.", supports="Problem"),
                OutlineBeat(beat_number=3, sentence="They booked somewhere else.", supports="Consequence"),
                OutlineBeat(beat_number=4, sentence="Picture a shop owner watching nvidia shares.", supports="Proof"),
                OutlineBeat(beat_number=5, sentence="Focus on callers first.", supports="Solution"),
                OutlineBeat(beat_number=6, sentence="One missed call costs years.", supports="Closing"),
            ]
        ).model_dump_json(),
        DraftOutput(post_text=GOOD_POST + "\n\nKeep focus on callers, not nvidia shares.", hashtags=[]).model_dump_json(),
        SimplifyOutput(post_text=GOOD_POST + "\n\nKeep focus on callers, not nvidia shares.").model_dump_json(),
        ParagraphGateOutput(failing_paragraphs=[], hook_paid_off=True, hook_payoff_reason="").model_dump_json(),
        ClaimCheckOutput(unsupported_sentences=[]).model_dump_json(),
    ]


def test_1_primary_429_falls_back_to_groq_and_completes(monkeypatch):
    get_circuit_breaker().reset()
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_key_never_logged")
    monkeypatch.setattr("time.sleep", lambda *_: None)

    class Primary429:
        def invoke(self, *args, **kwargs):
            raise RuntimeError("429 RESOURCE_EXHAUSTED: rate limit")

    groq_mock = _make_groq_mock(_sample_json_sequence())

    class FakeDet:
        final_score = 5
        passed = True
        threshold = 15
        findings = []

    with usage_logging_context(run_id="11111111-1111-1111-1111-111111111111", user_id="u1", kind="playground"), \
         patch("app.services.usage_logger._write_log_row"), \
         patch("app.services.writing_flow.evaluate_post", return_value=FakeDet()):
        res = run_writing_flow(
            user_id="u1",
            profile={},
            user_context={},
            history=[],
            topic_hint="nvidia shares",
            fast_model=Primary429(),
            main_model=Primary429(),
            drafter_model=Primary429(),
            detector_model=Primary429(),
            groq_client=groq_mock,
            run_id="11111111-1111-1111-1111-111111111111",
        )

    assert res["status"] == "succeeded"
    assert res["internal_trace"]["used_backup_model"] is True
    assert groq_mock.calls["count"] == 7


def test_2_primary_timeout_retries_then_falls_back_to_groq(monkeypatch):
    get_circuit_breaker().reset()
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_key_never_logged")
    monkeypatch.setattr("time.sleep", lambda *_: None)

    primary_calls = {"count": 0}

    class PrimaryTimeout:
        def invoke(self, *args, **kwargs):
            primary_calls["count"] += 1
            raise TimeoutError("timed out after 30s")

    groq_mock = _make_groq_mock(['{"ok": true}'])
    with patch("app.services.llm_client.log_llm_call_detailed"):
        out = call_llm(
            "fast",
            "ping",
            primary_client=PrimaryTimeout(),
            groq_client=groq_mock,
            node="test_timeout",
        )

    assert primary_calls["count"] == 3  # 1 initial + 2 retries
    assert groq_mock.calls["count"] == 1
    assert '"ok": true' in out


def test_3_invalid_json_does_repair_retry_then_groq(monkeypatch):
    get_circuit_breaker().reset()
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_key_never_logged")
    monkeypatch.setattr("time.sleep", lambda *_: None)

    primary_calls = {"count": 0}

    class PrimaryBadJson:
        def invoke(self, *args, **kwargs):
            primary_calls["count"] += 1
            return "not valid json at all {"

    valid_claims = ClaimCheckOutput(unsupported_sentences=[]).model_dump_json()
    groq_mock = _make_groq_mock([valid_claims])

    with patch("app.services.llm_client.log_llm_call_detailed"):
        out = call_llm(
            "fast",
            "check claims",
            schema=ClaimCheckOutput,
            primary_client=PrimaryBadJson(),
            groq_client=groq_mock,
            node="test_json_repair",
        )

    assert primary_calls["count"] == 2  # 1 initial + 1 repair retry on primary
    assert groq_mock.calls["count"] == 1
    assert isinstance(out, ClaimCheckOutput)


def test_4_both_providers_failing_clean_failure_no_fake_pass(monkeypatch):
    get_circuit_breaker().reset()
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_key_never_logged")
    monkeypatch.setattr("time.sleep", lambda *_: None)

    class AlwaysFailPrimary:
        def invoke(self, *args, **kwargs):
            raise RuntimeError("503 UNAVAILABLE")

    class AlwaysFailGroq:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    raise RuntimeError("502 Bad Gateway from Groq")

    emitted = []

    class FakeEmitter:
        def emit_run_started(self):
            emitted.append(("run_started", 0))
        def emit_agent_started(self, agent, msg, round_num):
            emitted.append(("agent_started", round_num))
        def emit_check_result(self, round_num, score):
            emitted.append(("check_result", round_num))
        def emit_run_completed(self, *a):
            emitted.append(("run_completed", 0))
        def emit_run_failed(self, msg):
            emitted.append(("run_failed", 0))

    with patch("app.services.llm_client.log_llm_call_detailed"):
        with pytest.raises(RuntimeError):
            run_writing_flow(
                user_id="u1",
                profile={},
                user_context={},
                history=[],
                topic_hint="nvidia shares",
                fast_model=AlwaysFailPrimary(),
                groq_client=AlwaysFailGroq(),
                event_emitter=FakeEmitter(),
                run_id="616c34cb-test",
            )

    # Brief failed at round=0 -> NEVER emitted round=1, check_result, or run_completed
    assert ("check_result", 1) not in emitted
    assert ("run_completed", 0) not in emitted
    assert all(r == 0 for ev, r in emitted if ev == "agent_started")


def test_5_missing_groq_key_warns_once_and_works_when_primary_healthy(monkeypatch, caplog):
    get_circuit_breaker().reset()
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(llm_client.settings, "GROQ_API_KEY", None)
    monkeypatch.setattr(llm_client, "_GROQ_MISSING_WARNED", False)

    class HealthyPrimary:
        def invoke(self, *args, **kwargs):
            return '{"unsupported_sentences": []}'

    with caplog.at_level(logging.WARNING), patch("app.services.llm_client.log_llm_call_detailed"):
        assert llm_client._get_groq_api_key() is None
        assert llm_client._get_groq_api_key() is None
        res = call_llm("fast", "hi", schema=ClaimCheckOutput, primary_client=HealthyPrimary(), node="test")

    warnings = [r for r in caplog.records if "GROQ_API_KEY is not set" in r.message]
    assert len(warnings) == 1
    assert isinstance(res, ClaimCheckOutput)


def test_6_bad_request_400_does_not_fallback(monkeypatch):
    get_circuit_breaker().reset()
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_key_never_logged")

    class Bad400Primary:
        def invoke(self, *args, **kwargs):
            raise RuntimeError("400 INVALID_ARGUMENT: bad schema")

    groq_mock = _make_groq_mock(['{"ok": true}'])
    with patch("app.services.llm_client.log_llm_call_detailed"):
        with pytest.raises(RuntimeError, match="400 INVALID_ARGUMENT"):
            call_llm("fast", "hi", primary_client=Bad400Primary(), groq_client=groq_mock, node="test_400")

    assert groq_mock.calls["count"] == 0
