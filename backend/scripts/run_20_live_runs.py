"""Step 4: Run 20 real runs back-to-back mixing 4 topic patterns and report metrics + 3 sample posts."""

import sys
import time
from pathlib import Path
from typing import Any, Dict, List

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from dotenv import load_dotenv
load_dotenv(BACKEND_DIR / ".env", override=False)

from app.services.pipeline import execute_pipeline
from app.services.usage_logger import get_run_llm_telemetry

TOPICS = [
    "nvidia shares",
    "why small businesses lose leads after hours",
    None,
    "AI",
]

SAMPLE_PROFILE = {
    "display_name": "Ahmad Abdullah",
    "role_title": "Founder",
    "industry": "Business Automation",
    "niche_description": "Helping small service businesses reply faster to customer calls and leads",
    "audience": "Small business owners and shop managers",
    "brand_name": "not provided",
    "tone": "plain, direct",
    "topics_include": ["missed calls", "slow lead replies", "follow-ups"],
    "topics_avoid": ["crypto"],
    "sample_posts": (
        "A customer called your shop at 7 PM.\n\n"
        "Nobody picked up.\n\n"
        "By the next morning, they had booked somewhere else."
    ),
}


def main() -> None:
    report_path = BACKEND_DIR / "live_20_runs_report.txt"
    results: List[Dict[str, Any]] = []

    for i in range(20):
        topic = TOPICS[i % len(TOPICS)]
        print(f"[{i + 1}/20] Running topic={topic!r}...", flush=True)
        t0 = time.perf_counter()
        res = execute_pipeline(
            user_id="live_20_test_user",
            profile_dict=dict(SAMPLE_PROFILE),
            history=[],
            topic_hint=topic,
            is_manual=True,
            use_customization=False,
            entry_point="live_20_test",
        )
        elapsed = round(time.perf_counter() - t0, 2)
        it = res.get("internal_trace") or {}
        counters = res.get("counters") or {}
        post_text = ((res.get("draft") or {}).get("post_text") or "").strip()
        results.append(
            {
                "run_num": i + 1,
                "topic": topic,
                "status": res.get("status"),
                "elapsed_s": elapsed,
                "llm_calls": counters.get("llm_calls", 0),
                "used_backup_model": bool(it.get("used_backup_model", False)),
                "real_error": res.get("real_error"),
                "post_text": post_text,
            }
        )

    succeeded = [r for r in results if r["status"] == "succeeded"]
    used_fallback = [r for r in results if r["used_backup_model"]]
    errors = [r for r in results if r["status"] != "succeeded"]
    avg_time = round(sum(r["elapsed_s"] for r in results) / len(results), 2)
    avg_calls = round(sum(r["llm_calls"] for r in results) / len(results), 2)

    lines = [
        "=" * 70,
        "20 REAL BACK-TO-BACK RUNS SUMMARY",
        "=" * 70,
        f"Total runs: {len(results)}",
        f"Succeeded: {len(succeeded)} / {len(results)}",
        f"Used Groq fallback: {len(used_fallback)} / {len(results)}",
        f"Average time: {avg_time}s",
        f"Average LLM calls: {avg_calls}",
        f"Errors seen ({len(errors)}):",
    ]
    for e in errors:
        lines.append(f"  - Run #{e['run_num']} (topic={e['topic']!r}): {e['real_error']}")

    lines.append("")
    lines.append("=" * 70)
    lines.append("3 SAMPLE FINAL POSTS")
    lines.append("=" * 70)
    for sample in succeeded[:3]:
        lines.append(
            f"Run #{sample['run_num']} | topic={sample['topic']!r} | "
            f"time={sample['elapsed_s']}s | fallback={sample['used_backup_model']}"
        )
        lines.append("-" * 40)
        lines.append(sample["post_text"])
        lines.append("-" * 40)
        lines.append("")

    text = "\n".join(lines)
    report_path.write_text(text, encoding="utf-8")
    print(text)
    print(f"Saved report to {report_path}")


if __name__ == "__main__":
    main()
