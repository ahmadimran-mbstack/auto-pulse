from app.services.format_selector import (
    decide_author_photo_mode,
    decide_character_media_format,
    decide_post_and_media_format,
)


def test_default_flags_always_select_text_only():
    res = decide_post_and_media_format(
        user_id="u1",
        topic_label="Postgres indexing",
        angle="Why partial indexes shrink RAM usage",
        key_facts=[{"fact": "42% smaller index size"}],
        post_type="technical_explainer",
        finder_suggested_format="comparison with a verdict",
        history=[],
        auto_image_enabled=False,
        ai_image_enabled=False,
        openai_api_key_present=False,
    )
    assert res.media_format == "text_only"
    assert res.context_features["eligible_media_formats"] == ["text_only"]


def test_ai_image_excluded_without_openai_key():
    res = decide_post_and_media_format(
        user_id="u1",
        topic_label="Postgres indexing",
        auto_image_enabled=True,
        ai_image_enabled=True,
        openai_api_key_present=False,
    )
    assert res.media_format != "ai_image"
    assert "ai_image" not in res.context_features["eligible_media_formats"]
    assert set(res.context_features["eligible_media_formats"]) == {"text_only", "branded_card"}


def test_diversity_cooldown_avoids_last_two_editorial_and_media_formats():
    history = [
        {"post_format": "comparison with a verdict", "media_format": "ai_image"},
        {"post_format": "small how-to", "media_format": "ai_image"},
    ]
    res = decide_post_and_media_format(
        user_id="u1",
        topic_label="Vector search tradeoffs",
        history=history,
        auto_image_enabled=True,
        ai_image_enabled=True,
        openai_api_key_present=True,
        rng_seed=42,
    )
    assert res.post_format not in ("comparison with a verdict", "small how-to")
    assert res.candidate_scores["media_format"]["ai_image"]["cooldown_penalty"] == -0.5
    assert res.media_format != "ai_image"


def test_feedback_rewards_shift_media_format_choice():
    stats = {
        "post_format": {},
        "media_format": {
            "text_only": {"wins": 0.0, "losses": 10.0, "trials": 10.0, "edits": 0.0},
            "branded_card": {"wins": 1.0, "losses": 5.0, "trials": 6.0, "edits": 0.0},
            "ai_image": {"wins": 15.0, "losses": 0.0, "trials": 15.0, "edits": 0.0},
        },
        "meta": {"total_trials": 31.0},
    }
    # Use seed=7 where random() > 0.15 to ensure exploitation branch
    res_exploit = decide_post_and_media_format(
        user_id="u1",
        topic_label="Distributed queues",
        auto_image_enabled=True,
        ai_image_enabled=True,
        openai_api_key_present=True,
        feedback_stats=stats,
        rng_seed=7,
    )
    assert res_exploit.exploration_flag is False
    assert res_exploit.media_format == "ai_image"
    assert (
        res_exploit.candidate_scores["media_format"]["ai_image"]["score"]
        > res_exploit.candidate_scores["media_format"]["text_only"]["score"]
    )


def test_explicit_character_request_selects_character_image():
    decision = decide_character_media_format(
        user_prompt="Create an illustration of a person explaining this idea",
        post_text="A founder story about changing how teams work.",
        images_enabled=True,
        auto_image_enabled=True,
        ai_image_enabled=True,
        image_live=True,
    )
    assert decision["media_format"] == "ai_image"
    assert decision["reason"] == "explicit_character_request"


def test_explicit_text_card_and_named_identity_requests_fall_back_to_branded_card():
    card = decide_character_media_format(
        user_prompt="Create a quote card",
        post_text="A human story about building a team.",
        auto_image_enabled=True,
        ai_image_enabled=True,
        image_live=True,
    )
    named = decide_character_media_format(
        user_prompt="Draw Albert Einstein as a mascot",
        post_text="A founder story about changing how teams work.",
        auto_image_enabled=True,
        ai_image_enabled=True,
        image_live=True,
    )
    assert card["media_format"] == "branded_card"
    assert card["reason"] == "explicit_text_card_request"
    assert named["media_format"] == "branded_card"
    assert named["reason"] == "blocked_named_identity"


def test_named_identity_guard_catches_common_image_phrasing():
    from app.services.format_selector import inspect_character_intent

    assert inspect_character_intent(
        user_prompt="A photo of Barack Obama speaking at a conference"
    )["named_identity_reference"] is True
    assert inspect_character_intent(
        user_prompt="Feature Taylor Swift as the mascot"
    )["named_identity_reference"] is True
    assert inspect_character_intent(
        user_prompt="A friendly professional explaining a workflow"
    )["named_identity_reference"] is False


def test_content_signals_confidence_and_cooldown_default_safely():
    how_to = decide_character_media_format(
        post_text="A five-step how-to with a technical tip and database example.",
        auto_image_enabled=True,
        ai_image_enabled=True,
        image_live=True,
    )
    low_confidence = decide_character_media_format(
        post_text="A useful change for the team.",
        classifier_result={
            "needs_character": True,
            "confidence": 0.5,
            "reason": "The post could use a person",
        },
        auto_image_enabled=True,
        ai_image_enabled=True,
        image_live=True,
    )
    cooldown = decide_character_media_format(
        user_prompt="Create an illustration of a person explaining this idea",
        post_text="A founder story.",
        history=[
            {"media_format": "ai_image"},
            {"media_format": "branded_card"},
            {"media_format": "text_only"},
        ],
        auto_image_enabled=True,
        ai_image_enabled=True,
        image_live=True,
    )
    assert how_to["media_format"] == "branded_card"
    assert low_confidence["media_format"] == "branded_card"
    assert low_confidence["reason"] == "classifier_low_confidence"
    assert cooldown["media_format"] == "branded_card"
    assert cooldown["reason"] == "character_cooldown"


def test_classifier_failure_and_disabled_flags_do_not_select_character():
    failed = decide_character_media_format(
        post_text="A useful change for the team.",
        classifier_failed=True,
        auto_image_enabled=True,
        ai_image_enabled=True,
        image_live=True,
    )
    disabled = decide_character_media_format(
        user_prompt="Create an illustration of a person",
        auto_image_enabled=False,
        ai_image_enabled=True,
        image_live=True,
    )
    assert failed["media_format"] == "branded_card"
    assert failed["reason"] == "classifier_failure"
    assert disabled["media_format"] == "text_only"
    assert disabled["reason"] == "character_generation_disabled"


def test_empty_and_conflicting_requests_default_to_card():
    empty = decide_character_media_format(
        user_prompt="",
        post_text="",
        auto_image_enabled=True,
        ai_image_enabled=True,
        image_live=True,
    )
    conflicting = decide_character_media_format(
        user_prompt="Create an illustration of a person but make it plain text only",
        post_text="A founder story.",
        auto_image_enabled=True,
        ai_image_enabled=True,
        image_live=True,
    )
    assert empty["media_format"] == "branded_card"
    assert conflicting["media_format"] == "branded_card"
    assert conflicting["reason"] == "conflicting_explicit_requests"


def test_prompt_user_mention_triggers_profile_character_otherwise_simple_card():
    # No user in prompt -> do NOT use profile character even when post_text is first-person
    no_user = decide_author_photo_mode(
        user_prompt="4 ways AI transforms e-commerce and digital marketing",
        post_text="I built this workflow last year. My team learned fast and I saw results.",
        has_photo=True,
        use_photo_enabled=True,
        consent_confirmed=True,
    )
    assert no_user["use_photo"] is False
    assert no_user["reason"] == "no_user_mention_in_prompt"

    # Non-user prompt also forces simple branded_card instead of post_text character generation
    simple_media = decide_character_media_format(
        user_prompt="4 ways AI transforms e-commerce and digital marketing",
        post_text="A founder story about emotional customer conversations.",
        classifier_result={"needs_character": True, "confidence": 0.95, "reason": "human story"},
        images_enabled=True,
        auto_image_enabled=True,
        ai_image_enabled=True,
        image_live=True,
    )
    assert simple_media["media_format"] == "branded_card"
    assert simple_media["reason"] == "no_user_mention_in_prompt"

    # User / author / character mentioned in prompt -> uses Customize profile character
    for prompt in (
        "Write a post for users learning my Xen AI Batch",
        "Explain why a developer needs AI workflows with character",
        "Include my profile image on why AI helps digital marketing",
    ):
        with_user = decide_author_photo_mode(
            user_prompt=prompt,
            post_text="Stop! Why you need to learn Xen AI Batch?",
            has_photo=True,
            use_photo_enabled=True,
            consent_confirmed=True,
        )
        assert with_user["use_photo"] is True, prompt

    # Explicit opt-out or third-party celebrity stays blocked
    opted_out = decide_author_photo_mode(
        user_prompt="Write about my AI batch, simple card without character",
        has_photo=True,
        use_photo_enabled=True,
        consent_confirmed=True,
    )
    other_person = decide_author_photo_mode(
        user_prompt="Create a portrait of Sam Altman talking about AI",
        has_photo=True,
        use_photo_enabled=True,
        consent_confirmed=True,
    )
    assert opted_out["use_photo"] is False
    assert opted_out["reason"] == "explicit_no_photo"
    assert other_person["use_photo"] is False
    assert other_person["reason"] == "blocked_named_identity"

