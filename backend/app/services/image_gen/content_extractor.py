"""Part 3: Extract structured visual content (headline, highlight, bullets, illustration_subject) from post_text."""

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field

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


CONTENT_EXTRACT_PROMPT = ChatPromptTemplate.from_messages([
    (
        "system",
        "You turn a LinkedIn post into concise visual card copy.\n"
        "RULES:\n"
        "- headline: Max 10 words, Title Case, taken from the post's hook or main idea. No em dashes.\n"
        "- highlight: 1 to 3 exact words that appear in the headline.\n"
        "- bullets: 3 or 4 items, max 4 words each, Title Case. Each bullet must come from a real point in the post.\n"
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


def _word_count(text: str) -> int:
    return len(re.findall(r"\b[\w'-]+\b", text or ""))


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
        if not bt or bwc > 4:
            errors.append(f"bullet[{idx}] '{bt}' must be 1-4 words (got {bwc}).")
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


def headline_only_fallback(post_text: str) -> Dict[str, Any]:
    """Layout (c) fallback: first line of the post trimmed to 10 words, no bullets, no illustration."""
    first_line = ""
    for ln in (post_text or "").splitlines():
        s = ln.strip()
        if s:
            first_line = s
            break
    words = re.findall(r"\S+", first_line)[:10]
    hl = " ".join(words).strip() or "Clear Steps for Better Results"
    hl = hl.replace("—", "-").replace("–", "-").replace("--", "-")
    hi_words = words[-2:] if len(words) >= 2 else words
    return {
        "headline": hl,
        "highlight": " ".join(hi_words),
        "bullets": [],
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
