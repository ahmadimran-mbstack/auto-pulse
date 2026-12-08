"""Deterministic code checks for the AutoPulse post writing flow.

Enforces the definition-of-done hard rules in code before any LLM gate calls:
- 1000 to 1400 characters (aligned with shared policy defaults, ~155 to 270 words)
- 1 to 2 short sentences per paragraph (never 3+)
- First line (hook) under 12 words
- Reading level Flesch-Kincaid grade <= 8.0
- Jargon count == 0 (allowing a term only if the user's typed topic contains it)
- No em dashes, no "not X, it is Y" shape, no stock closers, max 1 question mark
- No emojis when custom_instructions or policy forbids them
- Topic lock when a typed topic is provided
"""

import re
from typing import Any, Dict, List, Optional, Set, Tuple

from app.agents.scanner import (
    compute_reading_grade,
    get_banned_phrases,
    get_banned_words,
    get_jargon_terms,
)
from app.services.customization.policy import (
    DEFAULT_POST_LENGTH_MAX,
    DEFAULT_POST_LENGTH_MIN,
)

# Comprehensive jargon list per spec (plus any from ai_slop_patterns.yaml)
CORE_JARGON_WORDS: Set[str] = {
    "orchestration",
    "inference",
    "latency",
    "token",
    "tokens",
    "throughput",
    "pipeline",
    "pipelines",
    "architecture",
    "architectures",
    "scalable",
    "scalability",
    "framework",
    "frameworks",
    "deterministic",
    "llm",
    "llms",
    "gpu",
    "gpus",
    "api",
    "apis",
    "bandwidth",
    "quantization",
    "caching",
    "embeddings",
    "embedding",
    "stack",
    "infrastructure",
    "optimize",
    "optimizes",
    "optimized",
    "optimizing",
    "optimization",
    "microservices",
    "kubernetes",
    "containerization",
    "deployment",
    "observability",
    "telemetry",
    "vector",
    "rag",
    "fine-tuning",
    "hyperparameters",
    "backpropagation",
    "transformer",
    "endpoint",
    "endpoints",
    "webhook",
    "webhooks",
    "payload",
    "schema",
    "middleware",
    "asynchronous",
    "concurrency",
    "sharding",
    "idempotent",
    "serialization",
    "refactor",
    "refactoring",
    "deprecation",
    "devops",
    "mlops",
    "saas",
    "b2b",
    "kpi",
    "kpis",
    "roi",
    "synergy",
    "leverage",
    "leveraging",
    "paradigm",
    "ecosystem",
    "holistic",
    "robust",
    "seamless",
    "seamlessly",
    "streamline",
    "actionable",
    "granular",
}

STOCK_CLOSERS: Tuple[str, ...] = (
    "let us discuss in the comments",
    "let's discuss in the comments",
    "let us discuss",
    "let's discuss",
    "in the comments",
    "what do you think?",
    "agree?",
    "thoughts?",
    "drop a comment",
    "share your thoughts",
    "follow for more",
    "comment below",
    "let me know below",
    "sound off below",
)

FORBIDDEN_HOOK_OPENERS: Tuple[str, ...] = (
    "the truth is",
    "here is the thing",
    "here's the thing",
    "let that sink in",
    "stop scrolling",
    "unpopular opinion",
    "hot take:",
)

HYPE_WORDS: Set[str] = {
    "game-changer",
    "gamechanger",
    "revolutionary",
    "revolutionize",
    "unlock",
    "supercharge",
    "unleash",
    "groundbreaking",
    "mind-blowing",
    "mindblowing",
    "skyrocket",
    "insane",
    "epic",
    "magic",
    "secret",
    "shocking",
    "explosive",
}

NOT_X_IT_IS_Y_REGEXES: Tuple[re.Pattern, ...] = (
    re.compile(r"\bnot\s+(?:just\s+)?[^.!?\n]{1,65},\s*(?:it['’]?s|it\s+is)\b", re.IGNORECASE),
    re.compile(r"\b(?:it['’]?s|it\s+is)\s+not\s+[^.!?\n]{1,65},\s*(?:it['’]?s|it\s+is)\b", re.IGNORECASE),
    re.compile(r"\bisn['’]?t\s+[^.!?\n]{1,65},\s*(?:it['’]?s|it\s+is)\b", re.IGNORECASE),
    re.compile(r"\bnot\s+only\b[^.!?\n]{1,65}\bbut\s+also\b", re.IGNORECASE),
)

EMOJI_REGEX = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\u2600-\u26FF"
    "\u2700-\u27BF"
    "]",
    flags=re.UNICODE,
)

TOPIC_STOPWORDS: Set[str] = {
    "the", "and", "for", "with", "from", "this", "that", "about", "your",
    "into", "what", "when", "how", "why", "who", "are", "was", "were", "can",
}


def split_paragraphs(text: str) -> List[str]:
    """Split post text into non-empty paragraphs."""
    clean = (text or "").strip()
    if not clean:
        return []
    return [p.strip() for p in re.split(r"\n\s*\n", clean) if p.strip()]


def split_sentences(text: str) -> List[str]:
    """Split a paragraph or block into individual sentences."""
    clean = (text or "").strip()
    if not clean:
        return []
    # Split on sentence-ending punctuation followed by whitespace or end of string
    parts = re.split(r"(?<=[.!?])\s+", clean)
    return [p.strip() for p in parts if p.strip()]


def count_words(text: str) -> int:
    """Count words in text."""
    return len(re.findall(r"\b[\w']+\b", text or ""))


def get_longest_paragraph_sentences(text: str) -> int:
    """Return the maximum number of sentences in any paragraph."""
    paras = split_paragraphs(text)
    if not paras:
        return 0
    return max(len(split_sentences(p)) for p in paras)


def find_jargon_hits(text: str, topic_hint: Optional[str] = None) -> List[str]:
    """Return list of jargon terms found in text, excluding terms present in topic_hint."""
    lower_topic = (topic_hint or "").lower()
    topic_words = set(re.findall(r"\b[\w'-]+\b", lower_topic))

    all_jargon: Set[str] = set(CORE_JARGON_WORDS)
    try:
        for jt in get_jargon_terms():
            all_jargon.add(jt.lower())
    except Exception:
        pass

    hits: List[str] = []
    lower_text = (text or "").lower()
    for term in sorted(all_jargon):
        # Allow term if user's typed topic itself contains it
        if term in topic_words or (len(term) > 3 and term in lower_topic):
            continue
        pattern = re.compile(r"\b" + re.escape(term) + r"\b", re.IGNORECASE)
        if pattern.search(lower_text):
            hits.append(term)
    return hits


def custom_instructions_forbid_emojis(custom_instructions: str, policy: Optional[Dict[str, Any]] = None) -> bool:
    """Return True if custom_instructions or policy forbids emojis."""
    if policy and policy.get("emoji_policy") == "none":
        return True
    ci = (custom_instructions or "").lower()
    return any(
        phrase in ci
        for phrase in ("no emoji", "no emojis", "without emoji", "avoid emoji", "don't use emoji", "do not use emoji")
    )


def strip_emojis_from_text(text: str) -> str:
    """Deterministically remove emoji characters from text."""
    cleaned = EMOJI_REGEX.sub("", text or "")
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()


def check_hook_candidate(hook: str, topic_hint: Optional[str] = None) -> List[str]:
    """Run deterministic code checks on a single hook candidate."""
    reasons: List[str] = []
    clean = (hook or "").strip()
    if not clean:
        return ["Hook is empty."]

    wc = count_words(clean)
    if wc >= 12:
        reasons.append(f"Hook has {wc} words (must be under 12 words).")

    if "—" in clean or "–" in clean or "--" in clean:
        reasons.append("Hook contains an em dash or double hyphen.")

    for pat in NOT_X_IT_IS_Y_REGEXES:
        if pat.search(clean):
            reasons.append("Hook uses forbidden 'not X, it is Y' shape.")
            break

    lower = clean.lower()
    for opener in FORBIDDEN_HOOK_OPENERS:
        if opener in lower:
            reasons.append(f"Hook uses forbidden phrase '{opener}'.")

    words_lower = set(re.findall(r"\b[\w'-]+\b", lower))
    hype_found = words_lower & HYPE_WORDS
    if hype_found:
        reasons.append(f"Hook uses hype words: {', '.join(sorted(hype_found))}.")

    jargon = find_jargon_hits(clean, topic_hint=topic_hint)
    if jargon:
        reasons.append(f"Hook contains jargon: {', '.join(jargon)}.")

    return reasons


def run_post_code_checks(
    post_text: str,
    topic_hint: Optional[str] = None,
    custom_instructions: str = "",
    policy: Optional[Dict[str, Any]] = None,
    business_facts_text: str = "",
) -> Dict[str, Any]:
    """Run all deterministic code checks for Step 6a.

    Returns dict with:
    - passed: bool
    - failures: List[str]
    - failing_paragraph_indices: List[int]
    - metrics: Dict[str, Any] (word_count, longest_paragraph_sentences, reading_grade, jargon_hits, question_marks)
    """
    failures: List[str] = []
    failing_paras: Set[int] = set()
    clean = (post_text or "").strip()

    if not clean:
        return {
            "passed": False,
            "failures": ["Post text is empty."],
            "failing_paragraph_indices": [],
            "metrics": {
                "char_count": 0,
                "word_count": 0,
                "longest_paragraph_sentences": 0,
                "reading_grade": 0.0,
                "jargon_hits": [],
                "question_marks": 0,
            },
        }

    # 1. Length: shared policy character bounds (default 1000-1400 chars) + aligned word count (155-270)
    cc = len(clean)
    lmin = int((policy or {}).get("length_min") or DEFAULT_POST_LENGTH_MIN)
    lmax = int((policy or {}).get("length_max") or DEFAULT_POST_LENGTH_MAX)
    if cc < lmin:
        failures.append(f"Character count is {cc}, below minimum {lmin} characters.")
    elif cc > lmax:
        failures.append(f"Character count is {cc}, above maximum {lmax} characters.")

    wc = count_words(clean)
    if wc < 155:
        failures.append(f"Word count is {wc}, below minimum 155 words.")
    elif wc > 270:
        failures.append(f"Word count is {wc}, above maximum 270 words.")

    # 2. Max 2 sentences per paragraph
    paras = split_paragraphs(clean)
    longest_para = 0
    for idx, p in enumerate(paras):
        sents = split_sentences(p)
        if len(sents) > longest_para:
            longest_para = len(sents)
        if len(sents) > 2:
            failing_paras.add(idx)
            failures.append(f"Paragraph {idx + 1} has {len(sents)} sentences (max 2 allowed).")

    # 3. Hook (first line) under 12 words
    first_line = clean.splitlines()[0].strip()
    hook_wc = count_words(first_line)
    if hook_wc >= 12:
        failing_paras.add(0)
        failures.append(f"Hook (first line) has {hook_wc} words (must be under 12 words).")

    # 4. Reading level: grade 8 or lower
    grade = round(compute_reading_grade(clean), 2)
    if grade > 8.0:
        failures.append(f"Reading level is grade {grade} (must be grade 8.0 or lower). Use shorter sentences and simpler words.")

    # 5. Jargon list count must be 0 (unless in typed topic)
    jargon_hits = find_jargon_hits(clean, topic_hint=topic_hint)
    if jargon_hits:
        for idx, p in enumerate(paras):
            if find_jargon_hits(p, topic_hint=topic_hint):
                failing_paras.add(idx)
        failures.append(f"Contains technical/corporate jargon ({len(jargon_hits)}): {', '.join(jargon_hits)}. Replace with everyday words.")

    # 6. Em dashes
    if "—" in clean or "–" in clean or "--" in clean:
        for idx, p in enumerate(paras):
            if "—" in p or "–" in p or "--" in p:
                failing_paras.add(idx)
        failures.append("Contains em dash ('—', '–', or '--'). Remove all em dashes.")

    # 7. Max 1 question mark in the whole post
    q_count = clean.count("?")
    if q_count > 1:
        failures.append(f"Contains {q_count} question marks (max 1 allowed in the whole post).")

    # 8. "not X, it is Y" shape
    for pat in NOT_X_IT_IS_Y_REGEXES:
        m = pat.search(clean)
        if m:
            for idx, p in enumerate(paras):
                if pat.search(p):
                    failing_paras.add(idx)
            failures.append(f"Uses forbidden 'not X, it is Y' phrasing: '{m.group(0)}'.")
            break

    # 9. Stock closers and banned phrases
    lower_clean = clean.lower()
    for closer in STOCK_CLOSERS:
        if closer in lower_clean:
            failing_paras.add(max(0, len(paras) - 1))
            failures.append(f"Uses banned stock closer: '{closer}'.")

    for opener in FORBIDDEN_HOOK_OPENERS:
        if opener in lower_clean:
            failures.append(f"Uses banned phrase: '{opener}'.")

    try:
        banned_phrases = get_banned_phrases()
    except Exception:
        banned_phrases = []
    for bp in banned_phrases:
        bp_low = bp.lower().strip()
        if bp_low and bp_low in lower_clean:
            failures.append(f"Uses banned phrase: '{bp}'.")

    try:
        banned_words = get_banned_words()
    except Exception:
        banned_words = []
    for bw in banned_words:
        bw_low = bw.lower().strip()
        if bw_low and re.search(r"\b" + re.escape(bw_low) + r"\b", lower_clean):
            failures.append(f"Uses banned word: '{bw}'.")

    # 10. Emoji policy
    if custom_instructions_forbid_emojis(custom_instructions, policy):
        if EMOJI_REGEX.search(clean):
            failures.append("Contains emojis, which are forbidden by user instructions.")

    # 11. Topic lock when typed topic is provided
    clean_topic = (topic_hint or "").strip()
    if clean_topic:
        topic_tokens = [
            t.lower()
            for t in re.findall(r"\b[\w'-]+\b", clean_topic)
            if len(t) >= 2 and t.lower() not in TOPIC_STOPWORDS
        ]
        if topic_tokens:
            if not any(re.search(r"\b" + re.escape(tok) + r"\b", lower_clean) for tok in topic_tokens):
                failures.append(f"Post drifted off the typed topic '{clean_topic}'.")

    return {
        "passed": len(failures) == 0,
        "failures": failures,
        "failing_paragraph_indices": sorted(failing_paras),
        "metrics": {
            "char_count": cc,
            "word_count": wc,
            "longest_paragraph_sentences": longest_para,
            "reading_grade": grade,
            "jargon_hits": jargon_hits,
            "question_marks": q_count,
        },
    }


def trim_offending_sentences_in_code(
    post_text: str,
    unsupported_sentences: Optional[List[str]] = None,
    topic_hint: Optional[str] = None,
) -> str:
    """Last-resort deterministic cleanup:
    - Remove unsupported claim sentences
    - Replace em dashes with commas/periods
    - Cap each paragraph at 2 sentences
    - Remove extra question marks after the first
    - Remove sentences containing jargon if post still has >120 words after removal
    """
    text = (post_text or "").strip()
    if not text:
        return text

    # 1. Remove em dashes
    text = text.replace("—", ", ").replace("–", ", ").replace("--", ", ")
    text = re.sub(r"\s+,", ",", text)

    # 2. Remove unsupported claim sentences
    unsup_set = {s.strip().lower() for s in (unsupported_sentences or []) if s and s.strip()}

    paras = split_paragraphs(text)
    cleaned_paras: List[str] = []
    seen_q = False

    for p_idx, p in enumerate(paras):
        sents = split_sentences(p)
        kept_sents: List[str] = []
        for s in sents:
            if s.strip().lower() in unsup_set:
                continue
            # Remove sentences with jargon if possible
            if find_jargon_hits(s, topic_hint=topic_hint):
                continue
            # Cap question marks at 1 across the whole post
            if "?" in s:
                if seen_q:
                    s = s.replace("?", ".")
                else:
                    seen_q = True
            kept_sents.append(s)

        if not kept_sents:
            continue

        # On paragraph 0, ensure first line is a single sentence under 12 words
        if p_idx == 0:
            first_s = kept_sents[0]
            if count_words(first_s) >= 12:
                words = first_s.split()
                first_s = " ".join(words[:10]).rstrip(",;:") + "."
            cleaned_paras.append(first_s)
            rest = kept_sents[1:]
            for i in range(0, len(rest), 2):
                cleaned_paras.append(" ".join(rest[i : i + 2]))
        else:
            # Split paragraphs with >2 sentences into 2-sentence paragraphs instead of deleting content
            for i in range(0, len(kept_sents), 2):
                cleaned_paras.append(" ".join(kept_sents[i : i + 2]))

    return "\n\n".join(cleaned_paras).strip()
