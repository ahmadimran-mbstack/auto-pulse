"""Part 3: Extract structured visual content (headline, highlight, bullets, illustration_subject) from post_text."""

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, ConfigDict, Field

from app.services.image_gen.composer import ALLOWED_ICONS, DEFAULT_ICON
from app.services.llm_client import call_llm_prompt
from app.services.writing_checks import CORE_JARGON_WORDS

logger = logging.getLogger(__name__)

FORBIDDEN_SUBJECT_WORDS = {
    "person", "people", "face", "faces", "man", "men", "woman", "women",
    "human", "humans", "team", "logo", "logos", "text", "letter", "letters",
    "word", "words", "number", "numbers", "watermark",
}


class ImageBulletItem(BaseModel):
    text: str = Field(description="Short point from the post, max 4 words, Title Case, plain everyday words.")
    icon: str = Field(description="One icon name from the allowed icon list.")


class ImageContentOutput(BaseModel):
    headline: str = Field(description="Punchy Title Case headline from the hook or main idea, max 10 words, no em dashes.")
    highlight: str = Field(description="1 to 3 exact consecutive words from the headline to highlight in brand color.")
    bullets: List[ImageBulletItem] = Field(min_length=3, max_length=4, description="3 or 4 real points from the post, max 4 words each.")
    illustration_subject: str = Field(description="One simple everyday object, max 6 words, no people/faces/logos/brand names/letters.")


class CharacterNeedOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    needs_character: bool
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(min_length=1, max_length=240)


class CharacterSceneOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scene_description: str = Field(min_length=1, max_length=320)


CONTENT_EXTRACT_PROMPT = ChatPromptTemplate.from_messages([
    (
        "system",
        "You turn a LinkedIn post into concise visual card copy.\n"
        "RULES:\n"
        "- headline: Max 10 words, Title Case, taken from the post's hook or main idea. No em dashes.\n"
        "- highlight: 1 to 3 exact words that appear in the headline.\n"
        "- bullets: 3 or 4 items, 2 to 5 words each, Title Case. Each bullet must be a complete short point from the post (never cut-off fragments).\n"
        "- icon: Must be one of these exact names: {allowed_icons}.\n"
        "- illustration_subject: ONE simple everyday object (max 6 words), e.g. 'glossy blue megaphone', 'desk clock and calendar', "
        "'magnifying glass over chart'. NO people, NO faces, NO logos, NO brand names, NO letters.\n"
        "- Plain everyday words only. No jargon, no numbers or claims not in the post, no em dashes.\n"
        "{repair_note}",
    ),
    (
        "human",
        "Brand name (for context only, never put in illustration_subject): {brand_name}\n\n"
        "Post text:\n<<<POST>>>\n{post_text}\n<<<END_POST>>>",
    ),
])

CHARACTER_NEED_PROMPT = ChatPromptTemplate.from_messages([
    (
        "system",
        "Classify whether this LinkedIn post needs a character illustration. "
        "Return only the required JSON fields. A person, mascot, persona, or human-driven scene "
        "leans true; data, lists, how-to, technical tips, quotes, and announcements lean false. "
        "If the user requests a named real person or a famous/existing fictional character, "
        "set needs_character=false and begin reason with 'blocked_named_identity'. "
        "Do not infer a named identity from ordinary roles such as 'a founder' or 'a customer'.",
    ),
    (
        "human",
        "User image direction:\n<<<DIRECTION>>>\n{user_prompt}\n<<<END_DIRECTION>>>\n\n"
        "Post category: {category}\n"
        "Post text:\n<<<POST>>>\n{post_text}\n<<<END_POST>>>",
    ),
])

CHARACTER_SCENE_PROMPT = ChatPromptTemplate.from_messages([
    (
        "system",
        "You write ONE short scene description for a flat-vector editorial illustration of a single "
        "original character acting out the main idea of a LinkedIn post.\n"
        "RULES:\n"
        "- 1 to 2 sentences, at most 40 words.\n"
        "- Show a concrete action, body posture, one or two simple everyday props, and a simple setting.\n"
        "- Keep it to ONE anonymous, generic character. Never describe their age, ethnicity, or gender in a way that implies a real person.\n"
        "- Do NOT name or reference a real person or an existing/famous fictional character or a brand.\n"
        "- No text, letters, numbers, logos, or watermarks in the scene.\n"
        "- Avoid vague filler like 'explaining an idea' or 'thinking about the topic'; describe what the character is physically doing.\n"
        "{repair_note}",
    ),
    (
        "human",
        "Post headline: {headline}\n"
        "Post category: {category}\n"
        "User image direction (may be empty):\n<<<DIRECTION>>>\n{user_direction}\n<<<END_DIRECTION>>>\n\n"
        "Post text:\n<<<POST>>>\n{post_text}\n<<<END_POST>>>",
    ),
])

_SCENE_MIN_WORDS = 5
_SCENE_MAX_WORDS = 45
_SCENE_FORBIDDEN_WORDS = {
    "logo", "logos", "watermark", "watermarks", "text", "caption", "font", "letters",
}


def _word_count(text: str) -> int:
    return len(re.findall(r"\b[\w'-]+\b", text or ""))


def _valid_character_scene(description: str) -> bool:
    """Reject scenes that are too short/long, mention text/logo markers, or name an identity."""
    desc = (description or "").strip()
    if not desc:
        return False
    words = _word_count(desc)
    if not (_SCENE_MIN_WORDS <= words <= _SCENE_MAX_WORDS):
        return False
    tokens = set(re.findall(r"\b[a-z]+\b", desc.lower()))
    if tokens & _SCENE_FORBIDDEN_WORDS:
        return False
    from app.services.format_selector import inspect_character_intent

    if inspect_character_intent(user_prompt=desc)["named_identity_reference"]:
        return False
    return True


def _character_scene_fallback(headline: str = "", user_direction: str = "") -> str:
    """Deterministic scene used when the LLM is unavailable or returns an invalid description."""
    direction = " ".join((user_direction or "").split())[:120]
    if direction:
        return f"a single original character at work illustrating {direction}"
    anchor = " ".join((headline or "").split())[:120]
    if anchor:
        return f"a single original character at work illustrating {anchor}"
    return "a single original character at work using simple everyday objects"


def validate_image_content(out: ImageContentOutput) -> Tuple[bool, List[str]]:
    """Validate Part 3 structured output in code."""
    errors: List[str] = []
    hl = (out.headline or "").strip()
    hi = (out.highlight or "").strip()
    subj = (out.illustration_subject or "").strip()

    if not hl or _word_count(hl) > 10:
        errors.append(f"headline must be 1-10 words (got {_word_count(hl)}).")
    if "—" in hl or "–" in hl or "--" in hl:
        errors.append("headline contains em dash.")

    hi_wc = _word_count(hi)
    if hi_wc < 1 or hi_wc > 3:
        errors.append(f"highlight must be 1-3 words (got {hi_wc}).")
    elif hi.lower() not in hl.lower():
        errors.append(f"highlight '{hi}' does not appear in headline '{hl}'.")

    if not (3 <= len(out.bullets) <= 4):
        errors.append(f"bullets must have 3-4 items (got {len(out.bullets)}).")

    allowed_set = set(ALLOWED_ICONS)
    for idx, b in enumerate(out.bullets):
        bt = (b.text or "").strip()
        bwc = _word_count(bt)
        if not bt or bwc < 2 or bwc > 5:
            errors.append(f"bullet[{idx}] '{bt}' must be 2-5 words (got {bwc}).")
        if "—" in bt or "–" in bt or "--" in bt:
            errors.append(f"bullet[{idx}] contains em dash.")
        if (b.icon or "").strip() not in allowed_set:
            errors.append(f"bullet[{idx}] icon '{b.icon}' is not in allowed list.")

    subj_wc = _word_count(subj)
    if not subj or subj_wc > 6:
        errors.append(f"illustration_subject must be 1-6 words (got {subj_wc}).")
    subj_tokens = set(re.findall(r"\b[a-z]+\b", subj.lower()))
    bad_subj = subj_tokens & FORBIDDEN_SUBJECT_WORDS
    if bad_subj:
        errors.append(f"illustration_subject contains forbidden words: {', '.join(sorted(bad_subj))}.")

    # Check banned jargon words across headline and bullets
    all_copy = " ".join([hl] + [b.text for b in out.bullets]).lower()
    copy_tokens = set(re.findall(r"\b[a-z0-9'-]+\b", all_copy))
    jargon_hits = sorted(copy_tokens & CORE_JARGON_WORDS)
    if jargon_hits:
        errors.append(f"Contains banned jargon words: {', '.join(jargon_hits)}.")

    return len(errors) == 0, errors


_FALLBACK_ICON_CYCLE: Tuple[str, ...] = (
    "check-circle",
    "trending-up",
    "shield-check",
    "zap",
)

_ICON_KEYWORD_MAP: Tuple[Tuple[Tuple[str, ...], str], ...] = (
    (("grow", "growth", "scale", "revenue", "fast", "faster"), "trending-up"),
    (("trust", "safe", "secure", "protect", "risk", "backup"), "shield-check"),
    (("time", "hour", "minute", "delay", "wait", "slow", "schedule"), "clock"),
    (("team", "customer", "client", "audience", "people", "staff"), "users"),
    (("goal", "focus", "plan", "step", "metric", "result"), "target"),
    (("idea", "learn", "know", "tip", "clear", "simple"), "lightbulb"),
    (("message", "reply", "call", "chat", "voice", "story"), "message-circle"),
)


def _pick_icon_for_phrase(phrase: str, idx: int) -> str:
    lower = phrase.lower()
    for keywords, icon_name in _ICON_KEYWORD_MAP:
        if any(kw in lower for kw in keywords) and icon_name in ALLOWED_ICONS:
            return icon_name
    return _FALLBACK_ICON_CYCLE[idx % len(_FALLBACK_ICON_CYCLE)]


def build_fallback_bullets(post_text: str, max_items: int = 3) -> List[Dict[str, str]]:
    """Build 3-4 short 2-5 word bullet points from post_text so bullets are never empty."""
    lines = [ln.strip() for ln in (post_text or "").splitlines() if ln.strip()]
    body_text = " ".join(lines[1:] if len(lines) > 1 else lines)
    raw_sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", body_text) if s.strip()]
    if len(raw_sents) < 3:
        raw_sents = [s.strip() for s in re.split(r"(?<=[.!?,;])\s+|\n+", post_text or "") if s.strip()]

    bullets: List[Dict[str, str]] = []
    seen: set[str] = set()
    for sent in raw_sents:
        cleaned = sent.replace("—", " ").replace("–", " ").replace("--", " ")
        cleaned = re.sub(r"[^\w\s'-]", "", cleaned)
        words = [w for w in cleaned.split() if w]
        if len(words) < 2:
            continue
        short_words = words[:4] if len(words) >= 4 else words[:3]
        phrase = " ".join(short_words).strip()
        key = phrase.lower()
        if not phrase or key in seen:
            continue
        seen.add(key)
        bullets.append({"text": phrase, "icon": _pick_icon_for_phrase(phrase, len(bullets))})
        if len(bullets) >= max(3, min(4, max_items)):
            break

    defaults = [
        ("Keep steps simple", "check-circle"),
        ("Save team time", "clock"),
        ("Build steady growth", "trending-up"),
    ]
    for text_val, icon_val in defaults:
        if len(bullets) >= 3:
            break
        if text_val.lower() not in seen:
            bullets.append({"text": text_val, "icon": icon_val})
            seen.add(text_val.lower())
    return bullets[:4]


def headline_only_fallback(post_text: str) -> Dict[str, Any]:
    """Deterministic card content fallback with headline and 3 short bullets from post_text."""
    first_line = ""
    for ln in (post_text or "").splitlines():
        s = ln.strip()
        if s:
            first_line = s
            break
    words = re.findall(r"\S+", first_line)[:10]
    hl = " ".join(words).strip() or "Clear Steps for Better Results"
    hl = hl.replace("—", "-").replace("–", "-").replace("--", "-")
    hl = re.sub(r"\s+([?!.,:;])", r"\1", hl)
    hi_words = words[-2:] if len(words) >= 2 else words
    return {
        "headline": hl,
        "highlight": " ".join(hi_words),
        "bullets": build_fallback_bullets(post_text, max_items=3),
        "illustration_subject": "",
        "used_headline_only_fallback": True,
    }


def extract_image_content(
    post_text: str,
    brand_name: str = "",
    text_model: Optional[Any] = None,
    run_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Extract and validate visual card content from post_text via call_llm_prompt (1 repair retry)."""
    allowed_str = ", ".join(ALLOWED_ICONS)
    repair_note = ""
    for attempt in range(2):
        try:
            parsed: ImageContentOutput = call_llm_prompt(
                role="fast",
                prompt=CONTENT_EXTRACT_PROMPT,
                params={
                    "allowed_icons": allowed_str,
                    "brand_name": brand_name or "not provided",
                    "post_text": (post_text or "")[:2000],
                    "repair_note": repair_note,
                },
                schema=ImageContentOutput,
                node=f"image_content_r{attempt}",
                run_id=run_id,
                primary_client=text_model,
            )
            ok, errs = validate_image_content(parsed)
            if ok:
                return {
                    "headline": parsed.headline.strip(),
                    "highlight": parsed.highlight.strip(),
                    "bullets": [
                        {
                            "text": b.text.strip(),
                            "icon": b.icon.strip() if b.icon.strip() in ALLOWED_ICONS else DEFAULT_ICON,
                        }
                        for b in parsed.bullets[:4]
                    ],
                    "illustration_subject": parsed.illustration_subject.strip(),
                    "used_headline_only_fallback": False,
                }
            repair_note = "REPAIR PREVIOUS ERRORS:\n" + "\n".join(f"- {e}" for e in errs)
            logger.warning(f"Image content validation failed (attempt {attempt + 1}): {errs}")
        except Exception as exc:
            repair_note = f"REPAIR PREVIOUS ERROR: Return valid JSON matching the schema ({type(exc).__name__})."
            logger.warning(f"Image content LLM call failed (attempt {attempt + 1}): {exc}")

    return headline_only_fallback(post_text)


def classify_character_need(
    *,
    user_prompt: str,
    post_text: str,
    category: str = "",
    run_id: Optional[str] = None,
    text_model: Optional[Any] = None,
) -> Dict[str, Any]:
    """Classify ambiguous image intent using the fast model and strict response schema."""
    parsed: CharacterNeedOutput = call_llm_prompt(
        role="fast",
        prompt=CHARACTER_NEED_PROMPT,
        params={
            "user_prompt": (user_prompt or "")[:500],
            "post_text": (post_text or "")[:2000],
            "category": (category or "")[:100],
        },
        schema=CharacterNeedOutput,
        node="character_need_classifier",
        run_id=run_id,
        primary_client=text_model,
    )
    return parsed.model_dump()


def describe_character_scene(
    *,
    post_text: str,
    headline: str = "",
    category: str = "",
    user_direction: str = "",
    run_id: Optional[str] = None,
    text_model: Optional[Any] = None,
) -> str:
    """Write a validated, post-grounded character scene description.

    Falls back to a deterministic description when the model is unavailable or the
    output fails validation, so callers always get a usable description string.
    """
    repair_note = ""
    for attempt in range(2):
        try:
            parsed: CharacterSceneOutput = call_llm_prompt(
                role="fast",
                prompt=CHARACTER_SCENE_PROMPT,
                params={
                    "post_text": (post_text or "")[:2000],
                    "headline": (headline or "")[:200],
                    "category": (category or "")[:100],
                    "user_direction": (user_direction or "")[:300],
                    "repair_note": repair_note,
                },
                schema=CharacterSceneOutput,
                node="character_scene_writer",
                run_id=run_id,
                primary_client=text_model,
            )
            desc = " ".join((parsed.scene_description or "").split())
            if _valid_character_scene(desc):
                return desc
            repair_note = (
                "REPAIR PREVIOUS ERROR: describe one concrete action with simple props, "
                "at most 40 words, no names, no text/logos."
            )
            logger.warning(f"Character scene failed validation (attempt {attempt + 1}): {desc[:80]!r}")
        except Exception as exc:
            repair_note = (
                "REPAIR PREVIOUS ERROR: return only valid JSON matching the schema."
            )
            logger.warning(f"Character scene LLM call failed (attempt {attempt + 1}): {type(exc).__name__}")

    return _character_scene_fallback(headline=headline, user_direction=user_direction)


_ICON_KEYWORD_RULES: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:e-?commerce|shop\w*|store|retail|cart|revenue|price|sales|money|cost)\b", re.I), "dollar-sign"),
    (re.compile(r"\b(?:market\w*|growth|metric\w*|analytic\w*|chart|traffic|seo|ads?|funnel)\b", re.I), "bar-chart"),
    (re.compile(r"\b(?:design\w*|graphic\w*|visual\w*|brand\w*|creative|ui|ux|style)\b", re.I), "sparkles"),
    (re.compile(r"\b(?:industry|industries|business\w*|company|enterprise|global|market)\b", re.I), "briefcase"),
    (re.compile(r"\b(?:ai|agent\w*|automat\w*|model\w*|code|coding|tech\w*|system\w*|software)\b", re.I), "cpu"),
    (re.compile(r"\b(?:fast\w*|speed|time|hour\w*|minute\w*|quick\w*|schedule)\b", re.I), "clock"),
    (re.compile(r"\b(?:team\w*|user\w*|client\w*|customer\w*|people|community|hire)\b", re.I), "users"),
    (re.compile(r"\b(?:secur\w*|safe\w*|trust\w*|guard\w*|privacy|protect\w*)\b", re.I), "shield-check"),
    (re.compile(r"\b(?:launch\w*|scale|boost|win\w*|ahead|future)\b", re.I), "rocket"),
    (re.compile(r"\b(?:idea\w*|learn\w*|skill\w*|tip\w*|guide|workshop|batch|course)\b", re.I), "lightbulb"),
)
_FALLBACK_CARD_ICONS: Tuple[str, ...] = ("zap", "bar-chart", "sparkles", "briefcase")
_LEADING_KICKER_RE = re.compile(
    r"^\s*(stop|wait|listen|warning|truth|fact|attention|look|watch)\s*([!?:.])\s+(.+)$",
    re.IGNORECASE,
)


def pick_icon_for_feature_row(text: str, index: int = 0, used: Optional[set[str]] = None) -> str:
    """ deterministically map a feature card label to a distinct bundled icon."""
    used_icons = used if used is not None else set()
    label = (text or "").strip()
    for pattern, icon in _ICON_KEYWORD_RULES:
        if pattern.search(label) and icon in ALLOWED_ICONS and icon not in used_icons:
            used_icons.add(icon)
            return icon
    for candidate in _FALLBACK_CARD_ICONS[index:] + _FALLBACK_CARD_ICONS[:index]:
        if candidate in ALLOWED_ICONS and candidate not in used_icons:
            used_icons.add(candidate)
            return candidate
    return DEFAULT_ICON


def build_profile_poster_copy(
    *,
    headline: str,
    feature_rows: Optional[List[str]] = None,
    closing_line: str = "",
    subline: str = "",
    brand_name: str = "",
    domain: str = "",
) -> Dict[str, Any]:
    """Structure headline, feature rows, and closing CTA into the 5-zone editorial poster spec."""
    raw = re.sub(r"\s+", " ", (headline or "").strip())
    kicker = ""
    remainder = raw
    m = _LEADING_KICKER_RE.match(raw)
    if m:
        kicker = f"{m.group(1).capitalize()}{m.group(2)}"
        remainder = m.group(3).strip()

    words = remainder.split()
    if not words:
        lead_line = "Why you need to master"
        accent_line = brand_name or "Modern Workflows"
    elif len(words) <= 3:
        lead_line = "Why it matters now"
        accent_line = " ".join(words)
    else:
        # Keep the last 2-3 subject words as the serif/accent line (e.g. "Why you need to learn" / "Xen AI Batch?")
        accent_count = 3 if len(words) >= 6 else 2
        lead_line = " ".join(words[:-accent_count]).strip()
        accent_line = " ".join(words[-accent_count:]).strip()
        if not kicker and re.match(r"^(?:why|how|what|when|don'?t|never|stop)\b", lead_line, re.I):
            kicker = "Stop!"

    used_icons: set[str] = set()
    cards: List[Dict[str, str]] = []
    for idx, row in enumerate((feature_rows or [])[:4]):
        clean_row = re.sub(r"\s+", " ", str(row or "").strip()).strip(" -•*")
        if not clean_row:
            continue
        if len(clean_row) > 34:
            clean_row = clean_row[:31].rstrip() + "..."
        cards.append({
            "label": clean_row,
            "icon": pick_icon_for_feature_row(clean_row, idx, used_icons),
        })

    clean_close = re.sub(r"\s+", " ", (closing_line or "").strip())
    if not clean_close:
        subject = re.sub(r"[?!.:,]+$", "", accent_line).strip() or (brand_name or "this shift")
        clean_close = f"Builders never lose the game of {subject}."

    # Pick 1 punchy contrast word (action verbs prioritized over adverbs) to highlight in the closing punchline
    highlight_word = ""
    contrast_priority = ("lose", "replace", "replaced", "fail", "miss", "behind", "win", "stop", "never", "fast")
    bare_tokens = [w.strip(".,!?;:'\"").lower() for w in clean_close.split()]
    for cand in contrast_priority:
        if cand in bare_tokens:
            highlight_word = cand
            break
    if not highlight_word:
        close_words = [w.strip(".,!?;:'\"") for w in clean_close.split() if len(w.strip(".,!?;:'\"")) >= 3]
        if len(close_words) >= 2:
            highlight_word = close_words[len(close_words) // 2].lower()

    raw_sub_lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in (subline or "").splitlines() if ln.strip()]
    clean_sub = "\n".join(raw_sub_lines[:2])
    brand_cta = brand_name or domain
    if not clean_sub:
        if brand_cta:
            clean_sub = f"Stay ahead of every shift with practical execution from\n{brand_cta}."
        elif domain:
            clean_sub = f"Practical frameworks you can apply right away.\n{domain}"
        else:
            clean_sub = "Practical execution always beats passive watching."

    return {
        "kicker": kicker,
        "lead_line": lead_line,
        "accent_line": accent_line,
        "connector_label": "Because",
        "cards": cards,
        "closing_line": clean_close[:68],
        "highlight_word": highlight_word,
        "subline": clean_sub,
        "brand_cta": brand_cta,
    }

