from app.services.format_selector import decide_post_and_media_format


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
