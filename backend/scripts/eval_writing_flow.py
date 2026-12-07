"""10-case Evaluation Harness for the AutoPulse 6-step writing flow.

Runs the full flow on 10 representative cases using the configured LLM and
saves every final post, metrics, failures along the way, and the 3 worst posts
to `backend/eval_writing_flow_report.txt`.
"""

import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from dotenv import load_dotenv
load_dotenv(BACKEND_DIR / ".env", override=False)

from app.services.writing_checks import count_words, find_jargon_hits, get_longest_paragraph_sentences
from app.services.writing_flow import run_writing_flow
from app.agents.scanner import compute_reading_grade


TECH_PROFILE = {
    "display_name": "Alex Rivera",
    "role_title": "Principal ML Infrastructure Engineer",
    "industry": "Developer Tools & AI Infrastructure",
    "niche_description": "Low-latency LLM inference, GPU cluster orchestration, and vector retrieval pipelines",
    "audience": "VP of Engineering and Staff Systems Engineers",
    "brand_name": "ScaleGrid",
    "tone": "direct, analytical",
    "topics_include": ["inference latency", "GPU utilization", "model caching"],
    "topics_avoid": ["crypto", "hype"],
    "sample_posts": (
        "Most teams blame the model when their app feels slow.\n\n"
        "Half the time, the database is what makes everyone wait.\n\n"
        "Fix the slow lookup first before buying bigger hardware."
    ),
}

TECH_CONTEXT = {
    "custom_instructions": "Keep it practical. No emojis.",
    "playbook_rules_text": "Open with a concrete bottleneck. Avoid buzzwords.",
    "business_facts_text": "ScaleGrid cuts cold-start wait times on shared servers by keeping warm copies ready.",
    "previous_posts_voice_text": "Short sentences. Direct tone.",
    "exemplars_text": "",
}

NON_TECH_PROFILE = {
    "display_name": "Maria Gomez",
    "role_title": "Owner",
    "industry": "Local HVAC & Plumbing",
    "niche_description": "Helping homeowners get fast, honest AC and furnace repairs",
    "audience": "Homeowners and small property managers",
    "brand_name": "ComfortFirst",
    "tone": "warm, plain, helpful",
    "topics_include": ["seasonal AC checkups", "missed repair calls", "honest pricing"],
    "topics_avoid": ["politics"],
    "sample_posts": (
        "Your AC never breaks on a mild Tuesday.\n\n"
        "It breaks on the hottest Saturday in July.\n\n"
        "That is why a 20-minute spring check saves a weekend."
    ),
}

NON_TECH_CONTEXT = {
    "custom_instructions": "Write like talking to a neighbor. No emojis.",
    "playbook_rules_text": "Use everyday home examples.",
    "business_facts_text": "ComfortFirst answers every call in under two minutes and gives upfront flat pricing before work starts.",
    "previous_posts_voice_text": "",
    "exemplars_text": "",
}

EMPTY_PROFILE = {
    "display_name": "",
    "role_title": "",
    "industry": "",
    "niche_description": "",
    "audience": "",
    "brand_name": "ai",
    "tone": "",
    "topics_include": [],
    "topics_avoid": [],
    "sample_posts": "",
}

EMPTY_CONTEXT = {
    "custom_instructions": "",
    "playbook_rules_text": "",
    "business_facts_text": "",
    "previous_posts_voice_text": "",
    "exemplars_text": "",
}


CASES: List[Dict[str, Any]] = [
    {
        "id": 1,
        "name": "Typed topic, very technical user details",
        "topic_hint": "Why slow replies lose paying customers",
        "profile": TECH_PROFILE,
        "user_context": TECH_CONTEXT,
        "history": [],
    },
    {
        "id": 2,
        "name": "Typed topic, non-technical user details",
        "topic_hint": "Why seasonal checkups save money",
        "profile": NON_TECH_PROFILE,
        "user_context": NON_TECH_CONTEXT,
        "history": [],
    },
    {
        "id": 3,
        "name": "Typed topic, user with empty profile fields",
        "topic_hint": "Following up with old quotes",
        "profile": EMPTY_PROFILE,
        "user_context": EMPTY_CONTEXT,
        "history": [],
    },
    {
        "id": 4,
        "name": "Empty topic, full details",
        "topic_hint": None,
        "profile": NON_TECH_PROFILE,
        "user_context": NON_TECH_CONTEXT,
        "history": [{"topic_title": "seasonal AC checkups"}],
    },
    {
        "id": 5,
        "name": "Empty topic, empty details",
        "topic_hint": None,
        "profile": EMPTY_PROFILE,
        "user_context": EMPTY_CONTEXT,
        "history": [],
    },
    {
        "id": 6,
        "name": "Empty topic and search finds 0 articles",
        "topic_hint": None,
        "profile": TECH_PROFILE,
        "user_context": TECH_CONTEXT,
        "history": [],
    },
    {
        "id": 7,
        "name": "Vague topic 'AI'",
        "topic_hint": "AI",
        "profile": NON_TECH_PROFILE,
        "user_context": NON_TECH_CONTEXT,
        "history": [],
    },
    {
        "id": 8,
        "name": "Typed topic 'Nvidia stock'",
        "topic_hint": "Nvidia stock",
        "profile": TECH_PROFILE,
        "user_context": TECH_CONTEXT,
        "history": [],
    },
    {
        "id": 9,
        "name": "Typed topic about a service this user does not offer",
        "topic_hint": "Commercial roof waterproofing",
        "profile": NON_TECH_PROFILE,
        "user_context": NON_TECH_CONTEXT,
        "history": [],
    },
    {
        "id": 10,
        "name": "Account with docs_token_limit 0 (playbooks stripped)",
        "topic_hint": None,
        "profile": TECH_PROFILE,
        "user_context": {
            "custom_instructions": TECH_CONTEXT["custom_instructions"],
            "playbook_rules_text": "",
            "business_facts_text": "",
            "previous_posts_voice_text": "",
            "exemplars_text": "",
        },
        "history": [],
    },
]


def _score_badness(entry: Dict[str, Any]) -> float:
    """Higher score = worse post."""
    if entry["status"] != "succeeded":
        return 1000.0 + len(entry["failures_along_the_way"])
    bad = 0.0
    wc = entry["word_count"]
    if wc < 120:
        bad += (120 - wc) * 2
    elif wc > 200:
        bad += (wc - 200) * 2
    if entry["longest_para_sentences"] > 2:
        bad += (entry["longest_para_sentences"] - 2) * 30
    if entry["reading_level"] > 8.0:
        bad += (entry["reading_level"] - 8.0) * 15
    bad += entry["jargon_count"] * 25
    bad += len(entry["failures_along_the_way"]) * 3
    bad += (entry["ai_score"] or 0) * 0.5
    bad += (100 - (entry["hook_score"] or 50)) * 0.2
    return round(bad, 2)


def main() -> None:
    report_path = BACKEND_DIR / "eval_writing_flow_report.txt"
    results: List[Dict[str, Any]] = []

    for idx, case in enumerate(CASES):
        if idx > 0:
            # Respect Gemini free tier 15 RPM limit between cases
            time.sleep(38)
        print(f"Running Case {case['id']}: {case['name']}...", flush=True)
        t0 = time.perf_counter()
        res = None
        for attempt in range(2):
            try:
                res = run_writing_flow(
                    user_id=f"eval_user_{case['id']}",
                    profile=case["profile"],
                    user_context=case["user_context"],
                    history=case["history"],
                    topic_hint=case["topic_hint"],
                )
                break
            except Exception as exc:
                err_str = str(exc)
                if attempt == 0 and ("429" in err_str or "RESOURCE_EXHAUSTED" in err_str):
                    print(f"  Hit 429 rate limit on Case {case['id']}; sleeping 45s before retry...", flush=True)
                    time.sleep(45)
                    continue
                res = {
                    "status": "failed_error",
                    "real_error": f"{type(exc).__name__}: {exc}",
                    "draft": None,
                    "round": 0,
                    "counters": {"llm_calls": 0},
                    "all_failures_seen": [str(exc)],
                }
                break
        elapsed = round(time.perf_counter() - t0, 2)

        post_text = ((res.get("draft") or {}).get("post_text") or "").strip()
        wc = count_words(post_text)
        longest_para = get_longest_paragraph_sentences(post_text)
        grade = round(compute_reading_grade(post_text), 2) if post_text else 0.0
        jargon_hits = find_jargon_hits(post_text, topic_hint=case["topic_hint"]) if post_text else []
        hook_score = res.get("hook_score")
        rounds_used = res.get("round", 0)
        llm_calls = (res.get("counters") or {}).get("llm_calls", 0)
        failures_seen = res.get("all_failures_seen") or []
        ai_score = res.get("ai_score")

        entry = {
            "id": case["id"],
            "name": case["name"],
            "topic_hint": case["topic_hint"],
            "status": res.get("status"),
            "real_error": res.get("real_error"),
            "post_text": post_text,
            "word_count": wc,
            "longest_para_sentences": longest_para,
            "reading_level": grade,
            "jargon_count": len(jargon_hits),
            "jargon_hits": jargon_hits,
            "hook_score": hook_score,
            "ai_score": ai_score,
            "rounds_used": rounds_used,
            "llm_calls": llm_calls,
            "failures_along_the_way": failures_seen,
            "elapsed_s": elapsed,
        }
        entry["badness"] = _score_badness(entry)
        results.append(entry)

    lines: List[str] = []
    lines.append("=" * 80)
    lines.append("AUTOPULSE NEW WRITING FLOW - 10-CASE EVALUATION HARNESS REPORT")
    lines.append("=" * 80)
    lines.append("")

    for r in results:
        lines.append(f"CASE {r['id']}: {r['name']}")
        lines.append(f"Topic Hint: {r['topic_hint']!r} | Status: {r['status']} | Time: {r['elapsed_s']}s")
        if r["real_error"]:
            lines.append(f"Error: {r['real_error']}")
        lines.append(
            f"Word Count: {r['word_count']} | Longest Para (sentences): {r['longest_para_sentences']} | "
            f"Reading Level: {r['reading_level']} | Jargon Count: {r['jargon_count']} ({r['jargon_hits']})"
        )
        lines.append(
            f"Hook Score: {r['hook_score']} | AI Score: {r['ai_score']} | "
            f"Rounds Used: {r['rounds_used']} | LLM Calls: {r['llm_calls']}"
        )
        lines.append("Checks Failed on the Way:")
        if r["failures_along_the_way"]:
            for f in r["failures_along_the_way"]:
                lines.append(f"  - {f}")
        else:
            lines.append("  - None (passed first try)")
        lines.append("Final Post:")
        lines.append("-" * 40)
        lines.append(r["post_text"] or "[NO POST PRODUCED]")
        lines.append("-" * 40)
        lines.append("")

    worst = sorted(results, key=lambda x: x["badness"], reverse=True)[:3]
    lines.append("=" * 80)
    lines.append("3 WORST POSTS AND WHY")
    lines.append("=" * 80)
    for rank, w in enumerate(worst, start=1):
        reasons = []
        if w["status"] != "succeeded":
            reasons.append(f"failed with status={w['status']} ({w['real_error']})")
        if w["word_count"] < 120 or w["word_count"] > 200:
            reasons.append(f"word count {w['word_count']} outside 120-200")
        if w["longest_para_sentences"] > 2:
            reasons.append(f"paragraph has {w['longest_para_sentences']} sentences")
        if w["reading_level"] > 8.0:
            reasons.append(f"reading level {w['reading_level']} > 8.0")
        if w["jargon_count"] > 0:
            reasons.append(f"jargon hits: {w['jargon_hits']}")
        if w["failures_along_the_way"]:
            reasons.append(f"{len(w['failures_along_the_way'])} gate failures along the way")
        if w["ai_score"] is not None:
            reasons.append(f"ai_score={w['ai_score']}")
        lines.append(f"{rank}. Case {w['id']} ({w['name']}) [badness={w['badness']}]: {'; '.join(reasons) or 'weakest overall scores'}")
    lines.append("")

    report_text = "\n".join(lines)
    report_path.write_text(report_text, encoding="utf-8")
    print(f"Saved report to {report_path}")


if __name__ == "__main__":
    main()
