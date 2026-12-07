"""Format decision algorithm (editorial + media format) and feedback logging."""

from dataclasses import dataclass, field
import datetime
import logging
import math
import random
import re
from typing import Any, Dict, List, Optional, Tuple
import uuid

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.agents.finder import POST_FORMATS
from app.models.feedback import FormatDecisionLog, PostFeedbackEvent
from app.models.post import Post

logger = logging.getLogger(__name__)

ALGORITHM_VERSION = "v2"
MEDIA_FORMATS: Tuple[str, ...] = ("text_only", "branded_card", "ai_image")
EDITORIAL_FORMATS: Tuple[str, ...] = tuple(POST_FORMATS)

EVENT_REWARDS: Dict[str, float] = {
    "approved": 1.0,
    "approved_edited": 0.7,
    "rejected": -1.0,
    "expired": -0.3,
}

CHARACTER_CONFIDENCE_THRESHOLD = 0.75
_CHARACTER_REQUEST_RE = re.compile(
    r"\b(?:person|people|human|character|mascot|persona|someone|founder|customer)\b",
    re.IGNORECASE,
)
_TEXT_CARD_REQUEST_RE = re.compile(
    r"\b(?:plain[- ]text|text[- ]only|quote(?: card)?|stat(?:istic)? card|text card|"
    r"no character|without a character|no people)\b",
    re.IGNORECASE,
)
_CHARACTER_CONTENT_RE = re.compile(
    r"\b(?:story|storytelling|persona|analogy|imagine|scene|emotion|emotional|"
    r"frustrat\w*|celebrat\w*|customer|founder|manager|someone|people|human)\b",
    re.IGNORECASE,
)
_CARD_CONTENT_RE = re.compile(
    r"\b(?:data|stat(?:s|istic)?|list|steps?|how[- ]to|tutorial|technical|tip|"
    r"quote|announcement|launch|update|checklist|guide|percent(?:age)?)\b|%",
    re.IGNORECASE,
)
_NAMED_IDENTITY_RE = re.compile(
    r"\b(?:named|called|like|as|based on|in the style of|portray(?:ing)?)\s+"
    r"(?:the\s+)?[A-Z][A-Za-z'-]*(?:\s+[A-Z][A-Za-z'-]*){0,2}\b"
    r"|\b(?:draw|depict|show|illustrate|include|use|create|generate|feature)\s+"
    r"(?:(?:a|an|the)\s+)?[A-Z][A-Za-z'-]*(?:\s+[A-Z][A-Za-z'-]*){0,2}\b"
    r"|\b(?:image|illustration|portrait|depiction|photo|picture|drawing|painting|caricature)\s+of\s+"
    r"[A-Z][A-Za-z'-]*(?:\s+[A-Z][A-Za-z'-]*){0,2}\b"
    r"|\b[A-Z][A-Za-z'-]*(?:\s+[A-Z][A-Za-z'-]*){0,2}\s+"
    r"(?:as|as a|the)\s+(?:person|character|mascot|persona|human)\b"
    r"|\b[A-Z][a-z]+(?:[-'][A-Za-z]+)?\s+[A-Z][a-z]+(?:[-'][A-Za-z]+)?\b"
)

# Context affinity weights for editorial post formats by post_type
_EDITORIAL_AFFINITY_BY_POST_TYPE: Dict[str, Dict[str, float]] = {
    "technical_explainer": {
        "observer take": 0.65,
        "myth vs reality": 0.75,
        "mistake and fix": 0.80,
        "build log": 0.70,
        "comparison with a verdict": 0.85,
        "small how-to": 0.80,
        "news with a take": 0.60,
    },
    "thought_leadership": {
        "observer take": 0.85,
        "myth vs reality": 0.80,
        "mistake and fix": 0.70,
        "build log": 0.60,
        "comparison with a verdict": 0.75,
        "small how-to": 0.55,
        "news with a take": 0.80,
    },
    "product_update": {
        "observer take": 0.65,
        "myth vs reality": 0.60,
        "mistake and fix": 0.75,
        "build log": 0.85,
        "comparison with a verdict": 0.80,
        "small how-to": 0.85,
        "news with a take": 0.75,
    },
}

# Context affinity weights for media formats by editorial structure
_MEDIA_AFFINITY_BY_EDITORIAL: Dict[str, Dict[str, float]] = {
    "comparison with a verdict": {"text_only": 0.55, "branded_card": 0.85, "ai_image": 0.75},
    "small how-to": {"text_only": 0.60, "branded_card": 0.82, "ai_image": 0.72},
    "myth vs reality": {"text_only": 0.65, "branded_card": 0.80, "ai_image": 0.78},
    "mistake and fix": {"text_only": 0.70, "branded_card": 0.75, "ai_image": 0.74},
    "build log": {"text_only": 0.72, "branded_card": 0.62, "ai_image": 0.80},
    "news with a take": {"text_only": 0.75, "branded_card": 0.70, "ai_image": 0.78},
    "observer take": {"text_only": 0.82, "branded_card": 0.65, "ai_image": 0.74},
}


@dataclass
class FormatDecisionResult:
    post_format: str
    media_format: str
    candidate_scores: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    context_features: Dict[str, Any] = field(default_factory=dict)
    exploration_flag: bool = False
    algorithm_version: str = ALGORITHM_VERSION
    decision_log_id: Optional[uuid.UUID] = None


def _has_numeric_facts(key_facts: Optional[List[Dict[str, Any]]]) -> bool:
    for kf in key_facts or []:
        text_val = kf.get("fact", "") if isinstance(kf, dict) else str(kf)
        if any(ch.isdigit() for ch in text_val):
            return True
    return False


def inspect_character_intent(
    user_prompt: str = "",
    post_text: str = "",
    category: str = "",
) -> Dict[str, Any]:
    """Return deterministic explicit and content signals for image selection."""
    prompt = (user_prompt or "").strip()
    content = f"{post_text or ''}\n{category or ''}"
    explicit_character = bool(_CHARACTER_REQUEST_RE.search(prompt))
    explicit_card = bool(_TEXT_CARD_REQUEST_RE.search(prompt))
    character_content = bool(_CHARACTER_CONTENT_RE.search(content))
    card_content = bool(_CARD_CONTENT_RE.search(content))

    if explicit_character and explicit_card:
        content_signal = "conflicting"
        hard_intent = "branded_card"
    elif explicit_card:
        content_signal = "explicit_text_card"
        hard_intent = "branded_card"
    elif explicit_character:
        content_signal = "explicit_character"
        hard_intent = "ai_image"
    else:
        hard_intent = None
        if character_content != card_content:
            content_signal = "character" if character_content else "branded_card"
        else:
            content_signal = "ambiguous"

    return {
        "hard_intent": hard_intent,
        "content_signal": content_signal,
        "explicit_character_request": explicit_character,
        "explicit_text_card_request": explicit_card,
        "character_content_signal": character_content,
        "text_card_content_signal": card_content,
        "named_identity_reference": bool(_NAMED_IDENTITY_RE.search(prompt)),
    }


_AUTHOR_PHOTO_REQUEST_RE = re.compile(
    r"\b(?:use|include|add|show|feature|put)\s+(?:my|me|the author'?s?)\b"
    r"|\b(?:my|author'?s?)\s+(?:photo|picture|headshot|portrait|character|avatar|image|"
    r"profile\s+(?:photo|picture|pic|image|character))\b"
    r"|\b(?:photo|picture|headshot|portrait|pic|image|character|avatar)\s+of\s+me\b"
    r"|\bprofile\s+(?:photo|picture|pic|image|character)\b"
    r"|\babout\s+me\b|\bmy\s+story\b|\bmy\s+journey\b",
    re.IGNORECASE,
)
_PROMPT_USER_MENTION_RE = re.compile(
    r"\b(?:i|i'm|i've|i'd|i'll|me|my|mine|myself|user|users|person|people|human|"
    r"guy|guys|beginner|beginners|seller|sellers|student|students|learner|learners|"
    r"builder|builders|owner|owners|attendee|attendees|"
    r"character|avatar|mascot|persona|someone|founder|co-?founder|creator|author|"
    r"developer|engineer|marketer|designer|entrepreneur|mentor|coach|speaker|"
    r"customer|client)\b",
    re.IGNORECASE,
)
_AUTHOR_PHOTO_DENY_RE = re.compile(
    r"\b(?:no|without|don'?t\s+use|do\s+not\s+use|avoid|skip)\s+(?:my\s+|a\s+|any\s+)?"
    r"(?:photo|picture|headshot|portrait|character|avatar|person|people|face|"
    r"profile\s+(?:photo|picture|pic|image|character))\b"
    r"|\blogo[- ]only\b|\bno\s+(?:people|faces?|photos?|pictures?|characters?)\b"
    r"|\bsimple\s+(?:image|card|format)\b",
    re.IGNORECASE,
)
_AUTHOR_PHOTO_OTHER_PERSON_RE = re.compile(
    r"\b(?:photo|picture|portrait|image|headshot|character|avatar|illustration|drawing)\s+of\s+"
    r"(?!me\b|my\b|myself\b|a\b|an\b|the\b|our\b)[A-Z][A-Za-z'-]+"
    r"|\b(?:draw|depict|portray|feature)\s+"
    r"(?!me\b|my\b|myself\b|a\b|an\b|the\b|our\b|ai\b)[A-Z][a-z]+(?:[-'][A-Za-z]+)?\s+[A-Z][a-z]+",
)
_FIRST_PERSON_RE = re.compile(r"\b(?:i|i'm|i've|i'd|i'll|me|my|mine|myself)\b", re.IGNORECASE)
_PERSONAL_NARRATIVE_RE = re.compile(
    r"\b(?:when\s+i|i\s+(?:built|started|lost|learned|quit|failed|grew|hired|fired|sold|"
    r"launched|founded|left|joined|struggled|decided)|my\s+(?:story|journey|agency|business|"
    r"company|team|client|career|life|experience)|years?\s+ago|last\s+(?:year|month|week))\b",
    re.IGNORECASE,
)
_SENTENCE_SPLIT_RE = re.compile(r"[.!?]+")


def inspect_author_photo_intent(
    user_prompt: str = "",
    post_text: str = "",
) -> Dict[str, Any]:
    """Return deterministic signals checking whether user_prompt mentions a user/author/character."""
    prompt = (user_prompt or "").strip()
    explicit_photo = bool(_AUTHOR_PHOTO_REQUEST_RE.search(prompt))
    prompt_user_mention = bool(explicit_photo or _PROMPT_USER_MENTION_RE.search(prompt))
    explicit_no_photo = bool(
        _AUTHOR_PHOTO_DENY_RE.search(prompt) or _TEXT_CARD_REQUEST_RE.search(prompt)
    )
    explicit_character = bool(_CHARACTER_REQUEST_RE.search(prompt))
    other_person = bool(_AUTHOR_PHOTO_OTHER_PERSON_RE.search(prompt))
    first_person_count = len(_FIRST_PERSON_RE.findall(prompt))
    sentence_count = max(1, len([s for s in _SENTENCE_SPLIT_RE.split(prompt) if s.strip()])) if prompt else 1
    first_person_density = first_person_count / float(sentence_count)
    personal_narrative = bool(_PERSONAL_NARRATIVE_RE.search(prompt))
    return {
        "explicit_photo_request": explicit_photo,
        "prompt_user_mention": prompt_user_mention,
        "explicit_no_photo_request": explicit_no_photo,
        "explicit_character_request": explicit_character,
        "named_identity_reference": other_person,
        "first_person_count": first_person_count,
        "sentence_count": sentence_count,
        "first_person_density": round(first_person_density, 3),
        "personal_narrative": personal_narrative,
    }


def decide_author_photo_mode(
    *,
    user_prompt: str = "",
    post_text: str = "",
    has_photo: bool = False,
    use_photo_enabled: bool = False,
    consent_confirmed: bool = False,
) -> Dict[str, Any]:
    """Use the Customize profile character only when user_prompt mentions a user/author/character."""
    signals = inspect_author_photo_intent(user_prompt, post_text)

    use_photo = False
    confidence: Optional[float] = None

    if signals["named_identity_reference"]:
        reason = "blocked_named_identity"
    elif signals["explicit_no_photo_request"]:
        reason = "explicit_no_photo"
    elif not signals["prompt_user_mention"]:
        reason = "no_user_mention_in_prompt"
    elif not has_photo:
        reason = "profile_photo_missing"
    elif not consent_confirmed:
        reason = "profile_photo_consent_missing"
    elif not use_photo_enabled:
        reason = "profile_photo_use_disabled"
    elif signals["explicit_photo_request"]:
        use_photo = True
        reason = "explicit_author_photo_request"
        confidence = 1.0
    else:
        use_photo = True
        reason = "prompt_user_mention"
        confidence = 0.9

    return {
        "use_photo": use_photo,
        "reason": reason,
        "confidence": confidence,
        "signals": signals,
    }


def decide_character_media_format(
    *,
    user_prompt: str = "",
    post_text: str = "",
    category: str = "",
    classifier_result: Optional[Dict[str, Any]] = None,
    classifier_failed: bool = False,
    images_enabled: bool = True,
    auto_image_enabled: bool = False,
    ai_image_enabled: bool = False,
    image_live: bool = False,
    history: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Pure image-format policy; non-user prompts always use the simple branded card."""
    signals = inspect_character_intent(user_prompt, post_text, category)
    prompt_user_mention = bool(
        _AUTHOR_PHOTO_REQUEST_RE.search(user_prompt or "")
        or _PROMPT_USER_MENTION_RE.search(user_prompt or "")
    )
    signals["prompt_user_mention"] = prompt_user_mention
    history = history or []
    image_available = images_enabled and auto_image_enabled
    character_available = image_available and ai_image_enabled and image_live
    recent_character_count = sum(
        1 for post in history[:3] if (post.get("media_format") or "") == "ai_image"
    )

    reason = "content_signal_text_card"
    confidence: Optional[float] = None
    wants_character = False

    if signals["named_identity_reference"]:
        reason = "blocked_named_identity"
    elif signals["hard_intent"] == "branded_card":
        reason = "explicit_text_card_request" if signals["content_signal"] == "explicit_text_card" else "conflicting_explicit_requests"
    elif signals["hard_intent"] == "ai_image":
        wants_character = True
        reason = "explicit_character_request"
        confidence = 1.0
    elif signals["content_signal"] == "character" and prompt_user_mention:
        wants_character = True
        reason = "character_content_signal"
        confidence = 1.0
    elif signals["content_signal"] == "character":
        reason = "no_user_mention_in_prompt"
    elif signals["content_signal"] == "branded_card":
        reason = "text_card_content_signal"
    elif classifier_failed:
        reason = "classifier_failure"
    elif classifier_result is not None:
        candidate_confidence = classifier_result.get("confidence")
        candidate_reason = classifier_result.get("reason")
        needs_character = classifier_result.get("needs_character")
        if (
            isinstance(needs_character, bool)
            and isinstance(candidate_confidence, (int, float))
            and 0 <= candidate_confidence <= 1
            and isinstance(candidate_reason, str)
        ):
            confidence = float(candidate_confidence)
            if candidate_reason.strip().lower().startswith("blocked_named_identity"):
                reason = "blocked_named_identity"
            elif confidence >= CHARACTER_CONFIDENCE_THRESHOLD and needs_character and prompt_user_mention:
                wants_character = True
                reason = "classifier_character"
            elif confidence >= CHARACTER_CONFIDENCE_THRESHOLD and needs_character:
                reason = "no_user_mention_in_prompt"
            elif confidence >= CHARACTER_CONFIDENCE_THRESHOLD:
                reason = "classifier_text_card"
            else:
                reason = "classifier_low_confidence"
        else:
            reason = "classifier_invalid_output"
    else:
        reason = "classifier_unavailable"

    if wants_character:
        if not character_available:
            reason = "character_generation_disabled"
        elif recent_character_count:
            reason = "character_cooldown"
        else:
            return {
                "media_format": "ai_image",
                "reason": reason,
                "confidence": confidence,
                "signals": signals,
            }

    media_format = "branded_card" if image_available else "text_only"
    return {
        "media_format": media_format,
        "reason": reason,
        "confidence": confidence,
        "signals": signals,
    }


def _empty_feedback_stats() -> Dict[str, Dict[str, Dict[str, float]]]:
    return {"post_format": {}, "media_format": {}, "meta": {"total_trials": 0.0}}


def load_user_feedback_stats(
    db: Optional[Session],
    user_id: str,
    lookback_days: int = 60,
) -> Dict[str, Dict[str, Dict[str, float]]]:
    """Aggregate recency-decayed approval/rejection/edit rewards per format."""
    stats = _empty_feedback_stats()
    if db is None or not user_id:
        return stats

    try:
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        cutoff = now_utc - datetime.timedelta(days=lookback_days)

        events = list(
            db.scalars(
                select(PostFeedbackEvent)
                .where(
                    PostFeedbackEvent.user_id == user_id,
                    PostFeedbackEvent.created_at >= cutoff,
                    PostFeedbackEvent.event_type.in_(
                        ["approved", "rejected", "expired", "paragraph_removed"]
                    ),
                )
                .order_by(desc(PostFeedbackEvent.created_at))
                .limit(500)
            ).all()
        )
        if not events:
            return stats

        post_ids = {ev.post_id for ev in events if ev.post_id}
        post_formats_map: Dict[uuid.UUID, Tuple[Optional[str], str]] = {}
        if post_ids:
            rows = db.execute(
                select(Post.id, Post.post_format, Post.media_format).where(
                    Post.id.in_(list(post_ids))
                )
            ).all()
            for pid, pf, mf in rows:
                post_formats_map[pid] = (pf, mf or "text_only")

        edited_posts = {
            ev.post_id for ev in events if ev.event_type == "paragraph_removed" and ev.post_id
        }

        def _bump(bucket: str, key: Optional[str], weight: float, reward: float, edited: bool) -> None:
            if not key:
                return
            entry = stats[bucket].setdefault(
                key, {"wins": 0.0, "losses": 0.0, "trials": 0.0, "edits": 0.0}
            )
            entry["trials"] += weight
            if reward >= 0:
                entry["wins"] += weight * reward
            else:
                entry["losses"] += weight * abs(reward)
            if edited:
                entry["edits"] += weight

        total_trials = 0.0
        for ev in events:
            if ev.event_type == "paragraph_removed":
                continue

            created = ev.created_at
            if created and created.tzinfo is None:
                created = created.replace(tzinfo=datetime.timezone.utc)
            age_days = max(0.0, (now_utc - created).total_seconds() / 86400.0) if created else 0.0
            decay = math.exp(-age_days / 30.0)

            payload = ev.payload or {}
            pf = payload.get("post_format")
            mf = payload.get("media_format")
            if (not pf or not mf) and ev.post_id in post_formats_map:
                pf = pf or post_formats_map[ev.post_id][0]
                mf = mf or post_formats_map[ev.post_id][1]
            mf = mf or "text_only"

            was_edited = bool(payload.get("had_paragraph_edits")) or (ev.post_id in edited_posts)
            reward_key = "approved_edited" if (ev.event_type == "approved" and was_edited) else ev.event_type
            reward = EVENT_REWARDS.get(reward_key, 0.0)

            _bump("post_format", pf, decay, reward, was_edited)
            _bump("media_format", mf, decay, reward, was_edited)
            total_trials += 1.0

        stats["meta"]["total_trials"] = total_trials
        return stats
    except Exception as exc:
        logger.warning(f"Could not load format feedback stats for user {user_id}: {exc}")
        return _empty_feedback_stats()


def _smoothed_reward(entry: Optional[Dict[str, float]], prior_alpha: float = 2.0, prior_beta: float = 1.0) -> float:
    if not entry:
        return prior_alpha / (prior_alpha + prior_beta)
    wins = float(entry.get("wins", 0.0))
    losses = float(entry.get("losses", 0.0))
    return (prior_alpha + wins) / (prior_alpha + prior_beta + wins + losses)


def _ucb_bonus(entry: Optional[Dict[str, float]], total_trials: float) -> float:
    trials = float(entry.get("trials", 0.0)) if entry else 0.0
    if total_trials <= 0:
        return 0.5
    return min(1.0, math.sqrt(math.log(total_trials + 2.0) / (trials + 1.0)))


def decide_post_and_media_format(
    *,
    user_id: str,
    topic_label: str = "",
    angle: str = "",
    key_facts: Optional[List[Dict[str, Any]]] = None,
    post_type: str = "technical_explainer",
    finder_suggested_format: Optional[str] = None,
    history: Optional[List[Dict[str, Any]]] = None,
    auto_image_enabled: bool = False,
    ai_image_enabled: bool = False,
    openai_api_key_present: bool = False,
    feedback_stats: Optional[Dict[str, Dict[str, Dict[str, float]]]] = None,
    is_manual: bool = False,
    rng_seed: Optional[int] = None,
) -> FormatDecisionResult:
    """Choose editorial post_format and media_format via context affinity, diversity rules, and feedback rewards."""
    history = history or []
    stats = feedback_stats or _empty_feedback_stats()
    total_trials = float(stats.get("meta", {}).get("total_trials", 0.0))
    has_numbers = _has_numeric_facts(key_facts)
    fact_count = len(key_facts or [])

    recent_post_formats = [
        h.get("post_format") for h in history[:2] if h.get("post_format")
    ]
    recent_media_formats = [
        h.get("media_format") or "text_only" for h in history[:2] if h.get("media_format")
    ]

    # 1. Select editorial post_format (excluding last 2 used when alternatives exist)
    eligible_editorial = [pf for pf in EDITORIAL_FORMATS if pf not in recent_post_formats]
    if not eligible_editorial:
        eligible_editorial = list(EDITORIAL_FORMATS)

    affinity_table = _EDITORIAL_AFFINITY_BY_POST_TYPE.get(
        post_type, _EDITORIAL_AFFINITY_BY_POST_TYPE["technical_explainer"]
    )
    editorial_scores: Dict[str, Dict[str, Any]] = {}
    for pf in eligible_editorial:
        ctx_aff = affinity_table.get(pf, 0.65)
        if has_numbers and pf in ("comparison with a verdict", "mistake and fix"):
            ctx_aff = min(1.0, ctx_aff + 0.08)
        entry = stats.get("post_format", {}).get(pf)
        rew = _smoothed_reward(entry)
        ucb = _ucb_bonus(entry, total_trials)
        finder_bonus = 0.08 if finder_suggested_format == pf else 0.0
        total = round(0.40 * ctx_aff + 0.45 * rew + 0.15 * ucb + finder_bonus, 4)
        editorial_scores[pf] = {
            "score": total,
            "affinity": round(ctx_aff, 4),
            "reward": round(rew, 4),
            "ucb": round(ucb, 4),
            "finder_bonus": finder_bonus,
        }

    chosen_post_format = max(
        eligible_editorial, key=lambda pf: editorial_scores[pf]["score"]
    )

    # 2. Determine eligible media formats from runtime flags and API key availability
    eligible_media: List[str] = ["text_only"]
    if auto_image_enabled:
        eligible_media.append("branded_card")
    if ai_image_enabled and openai_api_key_present:
        eligible_media.append("ai_image")

    media_affinity_map = _MEDIA_AFFINITY_BY_EDITORIAL.get(
        chosen_post_format, {"text_only": 0.70, "branded_card": 0.70, "ai_image": 0.75}
    )

    media_scores: Dict[str, Dict[str, Any]] = {}
    for mf in eligible_media:
        ctx_aff = media_affinity_map.get(mf, 0.70)
        if has_numbers and mf == "branded_card":
            ctx_aff = min(1.0, ctx_aff + 0.08)
        entry = stats.get("media_format", {}).get(mf)
        rew = _smoothed_reward(entry)
        ucb = _ucb_bonus(entry, total_trials)

        cooldown_penalty = 0.0
        if len(recent_media_formats) >= 2 and all(m == mf for m in recent_media_formats[:2]) and len(eligible_media) > 1:
            cooldown_penalty = -0.5

        total = round(0.40 * ctx_aff + 0.45 * rew + 0.15 * ucb + cooldown_penalty, 4)
        media_scores[mf] = {
            "score": total,
            "affinity": round(ctx_aff, 4),
            "reward": round(rew, 4),
            "ucb": round(ucb, 4),
            "cooldown_penalty": cooldown_penalty,
        }

    # Epsilon-UCB exploration on media_format when >1 eligible option and >=3 logged trials
    rng = random.Random(rng_seed) if rng_seed is not None else random
    exploration_flag = False
    if len(eligible_media) > 1 and total_trials >= 3.0 and rng.random() < 0.15:
        chosen_media_format = max(eligible_media, key=lambda mf: media_scores[mf]["ucb"])
        exploration_flag = True
    else:
        chosen_media_format = max(eligible_media, key=lambda mf: media_scores[mf]["score"])

    context_features = {
        "post_type": post_type,
        "has_numbers": has_numbers,
        "fact_count": fact_count,
        "is_manual": bool(is_manual),
        "recent_post_formats": recent_post_formats,
        "recent_media_formats": recent_media_formats,
        "eligible_media_formats": eligible_media,
        "topic_label": topic_label[:120],
        "angle": angle[:200],
    }

    return FormatDecisionResult(
        post_format=chosen_post_format,
        media_format=chosen_media_format,
        candidate_scores={
            "post_format": editorial_scores,
            "media_format": media_scores,
        },
        context_features=context_features,
        exploration_flag=exploration_flag,
        algorithm_version=ALGORITHM_VERSION,
    )


def persist_format_decision_log(
    db: Optional[Session],
    *,
    user_id: str,
    run_id: Optional[str],
    decision: FormatDecisionResult,
    post_id: Optional[uuid.UUID] = None,
    fallback_reason: Optional[str] = None,
) -> Optional[uuid.UUID]:
    """Persist a FormatDecisionLog row (best-effort; returns None on DB error)."""
    if db is None:
        return None
    parsed_run_id: Optional[uuid.UUID] = None
    if run_id:
        try:
            parsed_run_id = uuid.UUID(str(run_id))
        except ValueError:
            parsed_run_id = None
    try:
        row = FormatDecisionLog(
            user_id=str(user_id),
            run_id=parsed_run_id,
            post_id=post_id,
            algorithm_version=decision.algorithm_version,
            chosen_post_format=decision.post_format,
            chosen_media_format=decision.media_format,
            candidate_scores=decision.candidate_scores,
            context_features=decision.context_features,
            exploration_flag=bool(decision.exploration_flag),
            fallback_reason=fallback_reason,
        )
        db.add(row)
        db.flush()
        return row.id
    except Exception as exc:
        logger.warning(f"Failed to persist FormatDecisionLog for user {user_id}: {exc}")
        return None


def record_feedback_event(
    db: Optional[Session],
    *,
    user_id: str,
    post_id: uuid.UUID,
    event_type: str,
    channel: str = "system",
    decision_log_id: Optional[uuid.UUID] = None,
    payload: Optional[Dict[str, Any]] = None,
) -> None:
    """Append a PostFeedbackEvent row (best-effort; never raises)."""
    if db is None:
        return
    try:
        safe_channel = channel if channel in ("slack", "email_link", "dashboard", "system") else "system"
        row = PostFeedbackEvent(
            user_id=str(user_id),
            post_id=post_id,
            decision_log_id=decision_log_id,
            event_type=event_type,
            channel=safe_channel,
            payload=payload or {},
        )
        db.add(row)
        db.commit()
    except Exception as exc:
        logger.warning(f"Failed to record PostFeedbackEvent {event_type} for post {post_id}: {exc}")
        try:
            db.rollback()
        except Exception:
            pass
