"""Phase B: Live OpenAI image price probe (hard cap: $0.30).

Tests:
- 2 images each on gpt-image-2.5-flare and gpt-image-2.6-flare at quality='low', size='1024x1024'
- 2 images on gpt-image-2.5-flare at quality='low', size='1536x1024' (square vs wider)
Stops immediately if probe live spend exceeds $0.30.
"""

import base64
import sys
from pathlib import Path
from typing import Any, Dict, List

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from dotenv import load_dotenv
load_dotenv(BACKEND_DIR / ".env", override=False)

from openai import OpenAI

from app.services.image_gen.config import (
    BUDGET_CAP_USD,
    GENERATED_IMAGES_DIR,
    get_openai_api_key,
)
from app.services.image_gen.ledger import (
    calculate_cost_usd,
    get_total_live_spend,
    log_image_event,
)

PROBE_HARD_LIMIT_USD = 0.30
TEST_PROMPT = (
    "Simple flat editorial illustration of a small shop phone ringing on a clean desk. "
    "No words, no letters, no numbers, no logos, no watermarks."
)

PROBE_MATRIX = [
    ("gpt-image-2.5-flare", "low", "1024x1024", 1),
    ("gpt-image-2.5-flare", "low", "1024x1024", 2),
    ("gpt-image-2.6-flare", "low", "1024x1024", 1),
    ("gpt-image-2.6-flare", "low", "1024x1024", 2),
    ("gpt-image-2.5-flare", "low", "1536x1024", 1),
    ("gpt-image-2.5-flare", "low", "1536x1024", 2),
]


def main() -> None:
    api_key = get_openai_api_key()
    if not api_key:
        print("ERROR: OPENAI_API_KEY is not set in environment.")
        sys.exit(1)

    client = OpenAI(api_key=api_key)
    GENERATED_IMAGES_DIR.mkdir(parents=True, exist_ok=True)

    probe_spend = 0.0
    results: List[Dict[str, Any]] = []

    for model, quality, size, idx in PROBE_MATRIX:
        total_live = get_total_live_spend()
        if probe_spend >= PROBE_HARD_LIMIT_USD or total_live >= BUDGET_CAP_USD:
            print(f"STOPPED: probe_spend=${probe_spend:.4f} (limit ${PROBE_HARD_LIMIT_USD:.2f}), total_live=${total_live:.4f}")
            break

        try:
            resp = client.images.generate(
                model=model,
                prompt=TEST_PROMPT,
                quality=quality,
                size=size,
            )
            in_tok, out_tok, cost_usd, used_worst = calculate_cost_usd(getattr(resp, "usage", None), model)
            probe_spend += cost_usd

            b64 = resp.data[0].b64_json if resp.data else None
            out_path = GENERATED_IMAGES_DIR / f"probe_{model}_{size}_{idx}.png"
            if b64:
                out_path.write_bytes(base64.b64decode(b64))
            else:
                out_path = None

            log_image_event(
                {
                    "user_id": "probe_user",
                    "post_id": f"probe_{model}_{size}_{idx}",
                    "model": model,
                    "quality": quality,
                    "size": size,
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "cost_usd": cost_usd,
                    "attempt": 1,
                    "status": "ok" if b64 else "failed",
                    "failure_reason": None if b64 else "empty_image_response",
                    "is_mock": False,
                    "used_fallback_card": False,
                }
            )

            row = {
                "model": model,
                "size": size,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "cost_usd": cost_usd,
                "worst_case": used_worst,
                "image_path": str(out_path) if out_path else None,
            }
            results.append(row)
            print(
                f"[{idx}] model={model} | size={size} | input_tokens={in_tok} | "
                f"output_tokens={out_tok} | cost_usd=${cost_usd:.6f} | path={out_path}"
            )
        except Exception as exc:
            print(f"[{idx}] model={model} | size={size} | ERROR: {type(exc).__name__}: {exc}")
            log_image_event(
                {
                    "user_id": "probe_user",
                    "post_id": f"probe_{model}_{size}_{idx}",
                    "model": model,
                    "quality": quality,
                    "size": size,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cost_usd": 0.0,
                    "attempt": 1,
                    "status": "failed",
                    "failure_reason": f"{type(exc).__name__}: {str(exc)[:180]}",
                    "is_mock": False,
                    "used_fallback_card": False,
                }
            )

    print("-" * 70)
    print(f"Probe live spend: ${probe_spend:.6f}")
    print(f"Total live spend in DB (get_total_live_spend): ${get_total_live_spend():.6f}")


if __name__ == "__main__":
    main()
