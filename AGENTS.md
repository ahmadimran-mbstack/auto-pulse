<!-- BEGIN:nextjs-agent-rules -->

## This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->

## Git Branch & Push Rules

- **NEVER push code directly to `main`** (on any remote: `origin`, `my-origin`, `devmbstack`, etc.) from local CLI or agent tools.
- Always commit changes to a feature branch (e.g., `feature/...`) and push only to that feature branch.
- Code can only be merged into `main` when the user creates and merges a Pull Request through GitHub.

## Locked Post Generation & LLM Pipeline Rules

- **DO NOT modify, bypass, or replace** the locked 6-step post writing pipeline (`backend/app/services/writing_flow.py`, `backend/app/services/writing_checks.py`, `backend/app/services/pipeline.py`, `backend/app/services/llm_client.py`, `backend/app/agents/detector.py`) unless the user explicitly asks to change the pipeline itself.
- **Single Entrypoint:** Playground, Test Lab, and the daily scheduler must all go through `execute_pipeline` → `run_writing_flow`.
- **Single LLM Wrapper:** All pipeline and agent LLM calls must go through `call_llm` / `call_llm_prompt` in `backend/app/services/llm_client.py` (with per-call timeout, retries, circuit breaker, JSON repair, `GROQ_FALLBACK_MODEL` fallback, and `llm_call_log` logging). Never call provider SDKs directly in agents.
- **4-Round Hard Cap & Best-Post Safety Net:** `run_writing_flow` is capped at **4 rounds maximum** (Round 1 initial + up to 2 rewrites + at most 1 Round 4 regen; never Round 5). After every round, store the best generated post; if checks/timeout prevent full pass by Round 4, return the best stored post cleanly.
- **Honest Events:** Pre-draft steps (`brief`, `hook_pick`) emit `round=0`; never emit `"Passed all checks"` or `run_completed` when no draft/gate passed.
- **Image Generation Lock:** Keep `backend/app/services/image_gen/` isolated from the writing pipeline, with `IMAGE_LIVE` defaulting to `false`, pre-call `$4.50` / per-user monthly budget guards, and `image_generation_log` untouched.
