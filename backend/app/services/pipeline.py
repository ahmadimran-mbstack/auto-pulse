import datetime
import logging
import time
from typing import Any, Callable, Dict, List, Optional, TypedDict
from langchain.chat_models import init_chat_model
from langchain_core.language_models.chat_models import BaseChatModel
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy

from app.agents.detector import DetectionResult, VerifiedFinding, evaluate_post
from app.agents.drafter import DrafterOutput, draft_initial_post, rewrite_post_spans
from app.agents.finder import FinderOutput, run_finder_agent
from app.agents.gtm import GTMBriefOutput, GTMReviewOutput, run_gtm_brief, run_gtm_review
from app.agents.knowledge.hook_library import get_available_hook_styles
from app.core.config import settings
from app.services.checks import (
    check_candidate_title,
    check_candidate_page_text,
    check_candidate_published_date,
    validate_fact_set,
    run_all_checks,
)
from app.services.candidate_evaluator import (
    can_attempt_repair,
    evaluate_candidate,
    repair_candidate_text,
)
from app.services.pipeline_config import (
    AI_SLOP_TARGET,
    MAX_ROUNDS,
    MIN_ACCEPTABLE,
    PER_MODEL_CALL_TIMEOUT_SECONDS,
    PLAIN_TECH_ERROR_MESSAGE,
    TARGET_SCORE,
    TIME_BUDGET_SECONDS,
)
from app.services.content_profile import get_content_profile
from app.services.prompts import PLAN_PROMPT, PlanOutput
from app.services.search import (
    Candidate,
    SearchError,
    extract_source_name,
    get_search_adapter,
)
from app.services.search_cache import get_cached_search, set_cached_search
from app.services.source_quality import is_blocked_domain, score_domain
from app.services.resilient_llm import run_call_with_timeout

logger = logging.getLogger(__name__)
_PIPELINE_SEMAPHORE = None


def _update_db_node_progress(
    run_id: Optional[str],
    node_name: str,
    is_start: bool = True,
    topic_index: int = 0,
    round_num: int = 0,
    best_draft: Optional[Dict[str, Any]] = None,
    current_step: Optional[str] = None,
) -> None:
    """Updates current_node, current_step, topic_index, round, best_draft and last_progress_at in Postgres."""
    if not run_id or str(run_id) == "none":
        return
    try:
        from app.db.session import SessionLocal
        from sqlalchemy import text
        import json
        best_draft_json = json.dumps(best_draft) if best_draft else None
        with SessionLocal() as db:
            params = {
                "id": run_id,
                "node": node_name,
                "step": current_step or node_name,
                "topic_idx": topic_index,
                "round": round_num,
                "best_draft": best_draft_json,
            }
            db.execute(
                text(
                    "UPDATE generation_runs "
                    "SET current_node = :node, current_step = :step, last_progress_at = now(), "
                    "    current_topic_index = :topic_idx, current_round = :round, "
                    "    best_draft = CASE WHEN :best_draft IS NOT NULL THEN :best_draft::jsonb ELSE best_draft END "
                    "WHERE id = :id"
                ),
                params,
            )
            db.execute(
                text(
                    "UPDATE playground_runs "
                    "SET current_node = :node, current_step = :step, last_progress_at = now(), "
                    "    current_topic_index = :topic_idx, current_round = :round, "
                    "    best_draft = CASE WHEN :best_draft IS NOT NULL THEN :best_draft::jsonb ELSE best_draft END "
                    "WHERE id = :id"
                ),
                params,
            )
            db.commit()
    except Exception as exc:
        logger.debug(f"Failed to update progress in db for run {run_id}: {exc}")


class PipelineState(TypedDict, total=False):
    # Creator context
    user_id: str
    profile: Dict[str, Any]
    history: List[Dict[str, Any]]
    recent_titles: List[str]
    recent_captions: List[str]
    topic_hint: Optional[str]
    is_manual: bool
    run_id: Optional[str]
    thread_id: Optional[str]
    run_deadline: Optional[float]

    # Search & curation nodes
    queries: List[str]
    candidates: List[Dict[str, Any]]
    finder_output: Optional[Dict[str, Any]]
    chosen: Optional[Dict[str, Any]]
    topic_title: Optional[str]
    topic_label: Optional[str]
    key_facts: Optional[List[Dict[str, Any]]]
    angle: Optional[str]
    hook_type: Optional[str]
    hook_style: Optional[str]
    hook_id: Optional[str]
    hook_text: Optional[str]
    post_format: Optional[str]
    why_now: Optional[str]

    # Multi-topic and Smart Loop
    topic_candidates: List[Dict[str, Any]]
    current_topic_index: int
    max_topics: int
    current_round: int
    max_rewrites: int
    best_failing_gates: List[str]
    consecutive_same_gate_failures: int
    last_failing_gate: Optional[str]
    switch_to_gtm: bool
    cached_pages: Dict[str, str]
    cached_facts: Dict[str, List[Any]]

    # Editorial strategy
    gtm_brief: Optional[Dict[str, Any]]

    # Rewrite Loop State
    round: int
    draft: Optional[Dict[str, Any]]
    best_draft: Optional[Dict[str, Any]]
    best_score: int
    best_round: int
    strike_count: int
    detection_result: Optional[Dict[str, Any]]
    findings: List[Any]
    check_failures: List[str]
    code_check_failed: bool
    code_issue_codes: List[str]
    hard_check_fallback: bool
    failed_hard_checks: List[str]
    rounds_history: List[Dict[str, Any]]
    is_loop_terminal: bool
    exit_reason: Optional[str]

    # Post-Loop Finalization
    gtm_review: Optional[Dict[str, Any]]
    final_score: int
    ai_score: int
    needs_review: bool
    agent_trace: Optional[Dict[str, Any]]
    internal_trace: Optional[Dict[str, Any]]

    # Phase 1-4 selection, scoring, repair, and budget state
    time_budget_deadline: Optional[float]
    best_clean_draft: Optional[Dict[str, Any]]
    best_clean_score: int
    best_clean_slop: int
    best_clean_round: int
    best_raw_draft: Optional[Dict[str, Any]]
    best_raw_eval: Optional[Dict[str, Any]]
    eval_result: Optional[Dict[str, Any]]
    last_issue_codes: List[str]
    last_critique: str
    repaired_once: bool
    topic_retry_count: int
    candidates_log: List[Dict[str, Any]]
    cancelled: bool

    # Execution telemetry
    status: Optional[str]
    current_step: Optional[str]
    counters: Dict[str, int]
    seconds_per_node: Dict[str, float]
    error_code: Optional[str]
    error_detail: Optional[str]

    # Customization context
    use_customization: bool
    post_type: str
    user_context: Optional[Dict[str, Any]]
    customization: Optional[Dict[str, Any]]
    policy: Optional[Dict[str, Any]]
    retrieved_context: Optional[Dict[str, Any]]


# Initialize a chat model from settings or model string with resilient fallback
def create_chat_model(model_name: str, temperature: Optional[float] = None) -> Any:
    from app.services.resilient_llm import ResilientChatModelWrapper

    kwargs: Dict[str, Any] = {}
    if settings.LLM_API_KEY:
        kwargs["api_key"] = settings.LLM_API_KEY
    if temperature is not None:
        kwargs["temperature"] = temperature

    # Per model call timeout from pipeline_config (30s)
    call_timeout = float(PER_MODEL_CALL_TIMEOUT_SECONDS)
    kwargs.setdefault("timeout", call_timeout)
    kwargs.setdefault("request_timeout", call_timeout)

    model_provider = settings.LLM_PROVIDER
    clean_model = model_name

    # Handle provider:model syntax
    if ":" in model_name:
        parts = model_name.split(":", 1)
        model_provider = parts[0]
        clean_model = parts[1]

    # Map aliases like gemini or google to the official LangChain provider name google_genai
    if model_provider in {"gemini", "google"}:
        model_provider = "google_genai"
    elif not model_provider and "gemini" in clean_model.lower():
        model_provider = "google_genai"

    if model_provider == "google_genai":
        kwargs.setdefault("max_retries", 1)

    real_model = None
    if model_provider != "mock":
        try:
            real_model = init_chat_model(clean_model, model_provider=model_provider, **kwargs)
        except Exception as exc:
            logger.warning(f"Could not initialize model {clean_model} via provider {model_provider}: {exc}")

    return ResilientChatModelWrapper(
        real_model=real_model,
        model_name=clean_model,
        timeout_seconds=call_timeout,
    )


# Check whether an article date is older than lookback cutoff
def is_older_than_lookback(date_str: Optional[str], lookback_days: int) -> bool:
    if not date_str:
        return False
    try:
        clean_str = date_str.replace("Z", "+00:00")
        dt = datetime.datetime.fromisoformat(clean_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=lookback_days)
        return dt < cutoff
    except Exception:
        return False


# Check if article title or body mentions any forbidden topics
def contains_avoid_terms(text_content: str, topics_avoid: List[str]) -> bool:
    lower_text = text_content.lower()
    for term in topics_avoid:
        clean_term = term.strip().lower()
        if clean_term and clean_term in lower_text:
            return True
    return False


# Build the cooperative multi-agent LangGraph workflow
def build_graph(
    fast_model: Optional[Any] = None,
    main_model: Optional[Any] = None,
    search_tool: Optional[Any] = None,
    partial: bool = False,
    models: Optional[Dict[str, Any]] = None,
    step_callback: Optional[Callable[[str, int, Dict[str, Any]], None]] = None,
):
    workflow = StateGraph(PipelineState)
    models_dict = models or {}

    # Resolve agent models with nonzero temperatures to guarantee creative variety
    _fast_model = models_dict.get("fast") or fast_model
    if _fast_model is None:
        _fast_model = create_chat_model(settings.LLM_MODEL_FAST, temperature=0.7)

    _finder_model = models_dict.get("finder") or main_model
    if _finder_model is None:
        _finder_model = create_chat_model(settings.LLM_MODEL_FINDER, temperature=0.7)

    _gtm_brief_model = models_dict.get("gtm_brief") or models_dict.get("gtm") or main_model
    if _gtm_brief_model is None:
        _gtm_brief_model = create_chat_model(settings.LLM_MODEL_GTM, temperature=0.6)

    _gtm_review_model = models_dict.get("gtm_review") or models_dict.get("gtm") or main_model
    if _gtm_review_model is None:
        _gtm_review_model = create_chat_model(settings.LLM_MODEL_GTM, temperature=0.5)

    _drafter_model = models_dict.get("drafter") or main_model
    if _drafter_model is None:
        _drafter_model = create_chat_model(settings.LLM_MODEL_DRAFTER, temperature=0.8)

    _detector_model = models_dict.get("detector") or main_model
    if _detector_model is None:
        _detector_model = create_chat_model(settings.LLM_MODEL_DETECTOR, temperature=0.0)

    def _notify_step(step_name: str, round_num: int, state: PipelineState):
        state["current_step"] = step_name
        if step_callback:
            try:
                step_callback(step_name, round_num, state)
            except Exception as exc:
                logger.debug(f"Step callback error for {step_name}: {exc}")

    # Node 1: PLAN (Generate 3 to 5 personalized queries with fast model)
    def plan_node(state: PipelineState) -> Dict[str, Any]:
        _notify_step("plan", state.get("round", 0), state)
        start_t = time.perf_counter()
        counters = dict(state.get("counters", {}))
        seconds = dict(state.get("seconds_per_node", {}))

        topic_hint = (state.get("topic_hint") or "").strip()
        if topic_hint:
            queries = [
                topic_hint,
                f"{topic_hint} insights case study",
                f"{topic_hint} practical lessons",
            ]
            seconds["plan"] = round(time.perf_counter() - start_t, 3)
            return {
                "queries": queries,
                "counters": counters,
                "seconds_per_node": seconds,
            }

        profile = state.get("profile", {})
        uctx = state.get("user_context") or {}
        structured_model = _fast_model.with_structured_output(PlanOutput, include_raw=True)
        chain = PLAN_PROMPT | structured_model

        prompt_input = {
            "custom_instructions": uctx.get("custom_instructions") or "None.",
            "playbook_rules": uctx.get("playbook_rules_text") or "None.",
            "business_facts": uctx.get("business_facts_text") or "None.",
            "post_type": state.get("post_type") or "technical_explainer",
            "recent_topics": ", ".join((uctx.get("recent_topics") or [])[:10]) or "None.",
            "role_title": profile.get("role_title") or "not provided",
            "industry": profile.get("industry") or "not provided",
            "niche_description": profile.get("niche_description") or "not provided",
            "audience": profile.get("audience") or "not provided",
            "goals": profile.get("goals") or "not provided",
            "tone": profile.get("tone") or "plain, direct",
            "topics_include": ", ".join(profile.get("topics_include") or []),
            "topics_avoid": ", ".join(profile.get("topics_avoid") or []),
        }

        attempts = 0
        parsed_output: Optional[PlanOutput] = None
        last_error = None

        while attempts < 2 and parsed_output is None:
            attempts += 1
            counters["llm_calls"] = counters.get("llm_calls", 0) + 1
            try:
                res = chain.invoke(prompt_input)
                parsed_output = res.get("parsed")
                if parsed_output is None and res.get("parsing_error"):
                    last_error = str(res.get("parsing_error"))
            except Exception as exc:
                last_error = str(exc)

        seconds["plan"] = round(time.perf_counter() - start_t, 3)

        queries = (
            parsed_output.queries
            if hasattr(parsed_output, "queries")
            else parsed_output.get("queries", [])
            if isinstance(parsed_output, dict)
            else []
        )

        if not parsed_output or len(queries) < 2:
            topics_inc = profile.get("topics_include") or []
            industry = profile.get("industry") or "Software Engineering"
            if topics_inc:
                queries = [f"{t} technical deep dive" for t in topics_inc[:3]]
            else:
                queries = [f"{industry} production engineering", f"{industry} architecture lessons"]

        return {
            "queries": queries[:5],
            "counters": counters,
            "seconds_per_node": seconds,
        }

    # Node 2: SEARCH (Execute queries, deduplicate, filter, keep top candidates)
    def search_node(state: PipelineState) -> Dict[str, Any]:
        _notify_step("search", state.get("round", 0), state)
        start_t = time.perf_counter()
        counters = dict(state.get("counters", {}))
        seconds = dict(state.get("seconds_per_node", {}))

        queries = list(state.get("queries", []))
        profile = state.get("profile", {})
        topics_avoid = profile.get("topics_avoid", [])
        lookback_days = settings.SEARCH_LOOKBACK_DAYS

        user_id = state.get("user_id") or "default_user"
        is_manual = state.get("is_manual", False)
        adapter = search_tool or get_search_adapter(settings.SEARCH_PROVIDER)

        # User-typed topic_hint is never rejected or rewritten by check_candidate_title
        topic_hint = (state.get("topic_hint") or "").strip()
        if topic_hint:
            lookback_days = max(lookback_days, 30)
            if topic_hint not in queries:
                queries.insert(0, topic_hint)

        all_candidates: List[Candidate] = []
        try:
            for q in queries[:5]:
                if is_manual:
                    # Manual runs completely bypass search caching to guarantee fresh candidates
                    logger.info(f"[CACHE BYPASS] Manual run bypassing search cache for user {user_id}, query='{q}'")
                    counters["search_calls"] = counters.get("search_calls", 0) + 1
                    results = adapter.search(q, lookback_days=lookback_days, max_results=10)
                    all_candidates.extend(results)
                else:
                    # Scheduled runs: check personalized search cache (short 10m TTL)
                    cached_res = get_cached_search(user_id=user_id, query=q)
                    if cached_res is not None:
                        all_candidates.extend(cached_res)
                        continue

                    counters["search_calls"] = counters.get("search_calls", 0) + 1
                    results = adapter.search(q, lookback_days=lookback_days, max_results=10)
                    set_cached_search(user_id=user_id, query=q, candidates=results)
                    all_candidates.extend(results)
        except SearchError as err:
            logger.warning(f"Search failed for user {user_id}; falling back to saved user details mode: {err}")
        except Exception as err:
            logger.warning(f"Search error for user {user_id}; falling back to saved user details mode: {err}")

        # Deduplicate by URL
        seen_urls = set()
        unique_candidates: List[Candidate] = []
        for cand in all_candidates:
            clean_url = cand.url.strip().lower()
            if clean_url and clean_url not in seen_urls:
                seen_urls.add(clean_url)
                unique_candidates.append(cand)

        # Filter out candidates based on domain blocklist, lookback, avoid terms, title check, and page text length
        candidate_evaluations: List[Dict[str, Any]] = []
        filtered_candidates: List[Dict[str, Any]] = []
        for cand in unique_candidates:
            cand_domain = cand.domain or extract_source_name(cand.url)
            eval_entry = {
                "title": cand.title,
                "url": cand.url,
                "domain": cand_domain,
                "text_length": len(cand.text),
                "passed": False,
                "rejection_reason": None,
            }

            if is_blocked_domain(cand.url or cand_domain):
                eval_entry["rejection_reason"] = f"Domain {cand_domain} is blocked as low-quality/aggregator"
                candidate_evaluations.append(eval_entry)
                continue

            if is_older_than_lookback(cand.published_at, lookback_days):
                eval_entry["rejection_reason"] = f"Article published date {cand.published_at} exceeds {lookback_days} days lookback"
                candidate_evaluations.append(eval_entry)
                continue

            if contains_avoid_terms(cand.title + " " + cand.text, topics_avoid):
                eval_entry["rejection_reason"] = "Content mentions topics creator specified to avoid"
                candidate_evaluations.append(eval_entry)
                continue

            title_err = check_candidate_title(cand.title)
            if title_err:
                eval_entry["rejection_reason"] = title_err
                candidate_evaluations.append(eval_entry)
                continue

            text_err = check_candidate_page_text(cand.text)
            if text_err:
                eval_entry["rejection_reason"] = text_err
                candidate_evaluations.append(eval_entry)
                continue

            eval_entry["passed"] = True
            domain_score = score_domain(cand.url or cand_domain)
            text_score = min(len(cand.text) / 5000.0, 3.0)
            eval_entry["score"] = domain_score + text_score
            candidate_evaluations.append(eval_entry)
            cand_dict = cand.model_dump()
            cand_dict["domain_score"] = eval_entry["score"]
            filtered_candidates.append(cand_dict)

        # Rank candidates by domain authority and text depth
        filtered_candidates.sort(key=lambda c: c.get("domain_score", 0), reverse=True)
        top_candidates = filtered_candidates[:12]
        seconds["search"] = round(time.perf_counter() - start_t, 3)

        return {
            "candidates": top_candidates,
            "candidate_evaluations": candidate_evaluations,
            "counters": counters,
            "seconds_per_node": seconds,
        }

    # Node 3: POST FINDER AGENT (Selects fresh topic, angle, format, and hook type)
    def finder_node(state: PipelineState) -> Dict[str, Any]:
        _notify_step("finder", state.get("round", 0), state)
        start_t = time.perf_counter()
        counters = dict(state.get("counters", {}))
        seconds = dict(state.get("seconds_per_node", {}))

        candidates = state.get("candidates", [])
        profile = state.get("profile", {})
        history = state.get("history", [])
        topic_hint = (state.get("topic_hint") or "").strip()
        uctx = state.get("user_context") or {}

        # Topic lock: when the user typed a topic, skip the topic finder and lock the topic
        if topic_hint:
            chosen_candidate = candidates[0] if candidates else {"title": topic_hint, "url": "", "text": ""}
            topic_0 = {
                "topic_title": topic_hint,
                "topic_label": topic_hint,
                "angle": f"Practical, plain-language perspective on {topic_hint}",
                "key_facts": [],
                "hook_type": "observation",
                "post_format": "observer take",
                "why_now": "Requested by creator",
                "chosen": chosen_candidate,
                "sources": [chosen_candidate] if candidates else [],
            }
            seconds["finder"] = round(time.perf_counter() - start_t, 3)
            return {
                "finder_output": {
                    "topic_title": topic_hint,
                    "topic_label": topic_hint,
                    "angle": topic_0["angle"],
                    "key_facts": [],
                    "hook_type": "observation",
                    "post_format": "observer take",
                    "why_now": "Requested by creator",
                    "sources": topic_0["sources"],
                },
                "chosen": chosen_candidate,
                "topic_title": topic_hint,
                "topic_label": topic_hint,
                "key_facts": [],
                "angle": topic_0["angle"],
                "hook_type": "observation",
                "post_format": "observer take",
                "why_now": "Requested by creator",
                "topic_candidates": [topic_0],
                "current_topic_index": 0,
                "max_topics": 1,
                "counters": counters,
                "seconds_per_node": seconds,
            }

        if not candidates:
            # NO SEARCH RESULTS MODE: build topic strictly from saved user details, never trending news
            recent_lower = {(p.get("topic_label") or p.get("topic_title") or "").strip().lower() for p in history[:10]}
            chosen_topic_str = ""
            for t in (profile.get("topics_include") or []):
                if t and t.strip() and t.strip().lower() not in recent_lower:
                    chosen_topic_str = t.strip()
                    break
            if not chosen_topic_str:
                biz_lines = [
                    ln.strip()
                    for ln in (uctx.get("business_facts_text") or "").splitlines()
                    if ln.strip() and not ln.strip().lower().startswith("spell exactly:")
                ]
                if biz_lines:
                    chosen_topic_str = biz_lines[0][:120]
            if not chosen_topic_str:
                niche = (profile.get("niche_description") or "").strip()
                if niche and niche.lower() != "not provided":
                    chosen_topic_str = niche[:120]
            if not chosen_topic_str:
                chosen_topic_str = "Practical lesson from daily work"

            from app.agents.finder import clean_topic_label
            topic_label_clean = clean_topic_label(chosen_topic_str) or chosen_topic_str[:60]
            topic_0 = {
                "topic_title": chosen_topic_str,
                "topic_label": topic_label_clean,
                "angle": f"Practical, plain-language lesson from {topic_label_clean}",
                "key_facts": [],
                "hook_type": "observation",
                "post_format": "observer take",
                "why_now": "Grounded in saved user details (no search results)",
                "chosen": {"title": chosen_topic_str, "url": "", "text": ""},
                "sources": [],
            }
            seconds["finder"] = round(time.perf_counter() - start_t, 3)
            return {
                "finder_output": {
                    "topic_title": chosen_topic_str,
                    "topic_label": topic_label_clean,
                    "angle": topic_0["angle"],
                    "key_facts": [],
                    "hook_type": "observation",
                    "post_format": "observer take",
                    "why_now": topic_0["why_now"],
                    "sources": [],
                },
                "chosen": topic_0["chosen"],
                "topic_title": chosen_topic_str,
                "topic_label": topic_label_clean,
                "key_facts": [],
                "angle": topic_0["angle"],
                "hook_type": "observation",
                "post_format": "observer take",
                "why_now": topic_0["why_now"],
                "topic_candidates": [topic_0],
                "current_topic_index": 0,
                "max_topics": 1,
                "counters": counters,
                "seconds_per_node": seconds,
            }

        counters["llm_calls"] = counters.get("llm_calls", 0) + 1
        finder_output, warnings = run_finder_agent(
            profile=profile,
            candidates=candidates,
            history=history,
            model=_finder_model,
            topic_hint=topic_hint,
            custom_instructions=uctx.get("custom_instructions") or "",
            playbook_rules=uctx.get("playbook_rules_text") or "",
            business_facts=uctx.get("business_facts_text") or "",
            post_type=state.get("post_type") or "technical_explainer",
        )

        seconds["finder"] = round(time.perf_counter() - start_t, 3)

        from app.agents.finder import clean_topic_label

        # If finder LLM returned nothing, build a safe fallback from the top search candidate
        if not finder_output:
            chosen_candidate = candidates[0]
            topic_title = chosen_candidate.get("title", "") or "Industry Update"
            topic_label = clean_topic_label(topic_title)
            fallback_facts = []
            import re
            for s in re.split(r"(?<=[.!?])\s+", chosen_candidate.get("text", "")):
                s_c = s.strip()
                if 8 <= len(s_c.split()) <= 50:
                    fallback_facts.append({
                        "claim": s_c,
                        "fact": s_c,
                        "evidence_quote": s_c,
                        "source_url": chosen_candidate.get("url", ""),
                    })
                    if len(fallback_facts) >= 4:
                        break
            return {
                "finder_output": {
                    "topic_title": topic_title,
                    "topic_label": topic_label,
                    "angle": f"Practical takeaways on {topic_label}",
                    "key_facts": fallback_facts,
                    "hook_type": "specific observation",
                    "post_format": "observer take",
                    "why_now": "Recent industry discussion",
                    "sources": [{"title": topic_title, "url": chosen_candidate.get("url", "")}],
                },
                "chosen": chosen_candidate,
                "topic_title": topic_title,
                "topic_label": topic_label,
                "key_facts": fallback_facts,
                "angle": f"Practical takeaways on {topic_label}",
                "hook_type": "specific observation",
                "post_format": "observer take",
                "why_now": "Recent industry discussion",
                "topic_candidates": [],
                "current_topic_index": 0,
                "max_topics": 1,
                "counters": counters,
                "seconds_per_node": seconds,
            }

        # Match chosen source with candidate data
        primary_source = finder_output.sources[0] if finder_output.sources else None
        chosen_candidate = candidates[0]
        if primary_source:
            for c in candidates:
                if c.get("url", "").strip().lower() == primary_source.url.strip().lower():
                    chosen_candidate = c
                    break

        # Verify facts against candidate text without aborting the run if fewer than 3 match
        verified_facts, _fact_err = validate_fact_set(finder_output.key_facts, chosen_candidate.get("text", ""))
        if len(verified_facts) < 3:
            for alt_cand in candidates[1:3]:
                alt_verified, alt_err = validate_fact_set(finder_output.key_facts, alt_cand.get("text", ""))
                if len(alt_verified) > len(verified_facts):
                    chosen_candidate = alt_cand
                    verified_facts = alt_verified
                    if not alt_err and len(verified_facts) >= 3:
                        break

        topic_title = getattr(finder_output, "topic_title", "") or chosen_candidate.get("title", "")
        topic_label = getattr(finder_output, "topic_label", "") or clean_topic_label(topic_title)
        # Hand over up to 6 grounded facts (empty list is valid: GTM will pick a non-number hook)
        key_facts_data = [
            vf.model_dump() if hasattr(vf, "model_dump") else vf
            for vf in verified_facts[:6]
        ]

        # Build list of up to MAX_TOPICS_PER_RUN candidate topics
        topic_0 = {
            "topic_title": topic_title,
            "topic_label": topic_label,
            "angle": finder_output.angle,
            "key_facts": key_facts_data,
            "hook_type": finder_output.hook_type,
            "post_format": finder_output.post_format,
            "why_now": finder_output.why_now,
            "chosen": chosen_candidate,
            "sources": [chosen_candidate],
        }
        topic_candidates = [topic_0]

        def _extract_cand_facts(c_item: Dict[str, Any]) -> List[Dict[str, Any]]:
            import re
            c_text = c_item.get("text", "")
            c_url = c_item.get("url", "")
            if not c_text:
                return []
            sentences = re.split(r"(?<=[.!?])\s+", c_text)
            f_list = []
            for s in sentences:
                s_c = s.strip()
                w_list = s_c.split()
                if 8 <= len(w_list) <= 50:
                    if re.search(r"\b\d+(?:\.\d+)?%?|\$[0-9]|[A-Z][a-z0-9]+\s+[0-9]", s_c):
                        f_list.append({
                            "claim": s_c,
                            "fact": s_c,
                            "evidence_quote": s_c,
                            "source_url": c_url,
                        })
                        if len(f_list) >= 4:
                            break
            return f_list

        max_allowed_topics = getattr(settings, "MAX_TOPICS_PER_RUN", 4)
        for alt_c in candidates:
            if len(topic_candidates) >= max_allowed_topics:
                break
            if alt_c.get("url", "").strip().lower() == chosen_candidate.get("url", "").strip().lower():
                continue
            alt_title = alt_c.get("title", "")
            alt_label = clean_topic_label(alt_title)
            alt_facts = _extract_cand_facts(alt_c)
            if len(alt_facts) >= 2:
                topic_candidates.append({
                    "topic_title": alt_title,
                    "topic_label": alt_label,
                    "angle": f"Practical engineering tradeoffs of {alt_label}",
                    "key_facts": alt_facts,
                    "hook_type": "specific observation",
                    "post_format": "observer take",
                    "why_now": "Recent industry adoption",
                    "chosen": alt_c,
                    "sources": [alt_c],
                })

        return {
            "finder_output": finder_output.model_dump(),
            "chosen": chosen_candidate,
            "topic_title": topic_title,
            "topic_label": topic_label,
            "key_facts": key_facts_data,
            "angle": finder_output.angle,
            "hook_type": finder_output.hook_type,
            "post_format": finder_output.post_format,
            "why_now": finder_output.why_now,
            "topic_candidates": topic_candidates,
            "current_topic_index": 0,
            "max_topics": len(topic_candidates),
            "counters": counters,
            "seconds_per_node": seconds,
        }

    # Node 4: GTM AGENT (Generates content brief before drafting)
    def retrieve_node(state: PipelineState) -> Dict[str, Any]:
        start_t = time.perf_counter()
        seconds = dict(state.get("seconds_per_node", {}))
        cust = state.get("customization") or {}
        if not cust or cust.get("is_empty", True):
            seconds["retrieve"] = round(time.perf_counter() - start_t, 3)
            return {"retrieved_context": None, "seconds_per_node": seconds}

        from app.services.customization.compiler import CustomizationContext
        from app.services.customization.retrieval import retrieve_for_topic

        finder_dict = state.get("finder_output") or {}
        chosen = state.get("chosen") or {}
        topic_label = state.get("topic_label") or finder_dict.get("topic_label") or chosen.get("title") or ""
        angle = state.get("angle") or finder_dict.get("angle") or ""
        why_now = state.get("why_now") or finder_dict.get("why_now") or ""
        ctx_obj = CustomizationContext.model_validate(cust)
        retrieved = retrieve_for_topic(
            user_id=state.get("user_id", ""),
            topic_label=topic_label,
            angle=angle,
            why_now=why_now,
            context=ctx_obj,
        )
        seconds["retrieve"] = round(time.perf_counter() - start_t, 3)
        return {"retrieved_context": retrieved, "seconds_per_node": seconds}

    def gtm_brief_node(state: PipelineState) -> Dict[str, Any]:
        _notify_step("gtm_brief", state.get("round", 0), state)
        start_t = time.perf_counter()
        counters = dict(state.get("counters", {}))
        seconds = dict(state.get("seconds_per_node", {}))

        finder_dict = state.get("finder_output", {})
        profile = state.get("profile", {})
        chosen = state.get("chosen", {})
        candidates = state.get("candidates", [])
        history = state.get("history", [])

        from app.agents.finder import clean_topic_label
        topic_title = state.get("topic_title") or finder_dict.get("topic_title") or chosen.get("title") or "Industry Development"
        topic_label = state.get("topic_label") or finder_dict.get("topic_label") or clean_topic_label(topic_title)
        key_facts = state.get("key_facts") or finder_dict.get("key_facts") or []
        angle = state.get("angle") or finder_dict.get("angle") or "Technical analysis"
        post_format = state.get("post_format") or finder_dict.get("post_format") or "observer take"
        hook_type = state.get("hook_type") or finder_dict.get("hook_type") or "specific observation"
        why_now = state.get("why_now") or finder_dict.get("why_now") or "Recent production updates"

        sources = finder_dict.get("sources") or candidates[:2]

        # Filter out hook styles used in user's last 5 posts
        last_5_styles = [
            p.get("hook_style") or p.get("hook_type")
            for p in history[:5]
            if p.get("hook_style") or p.get("hook_type")
        ]
        allowed_styles = get_available_hook_styles(last_5_styles)

        # Collect user's last 10 opening hooks so GTM avoids repeating style or opening words
        recent_hooks: List[str] = []
        for p in history[:10]:
            h_line = (p.get("hook_text") or "").strip()
            if not h_line and p.get("caption_preview"):
                h_line = str(p.get("caption_preview", "")).strip().splitlines()[0].strip()
            if h_line:
                recent_hooks.append(h_line)

        # Build feedback block from previous round issues and judge critique if retrying
        prev_issues = state.get("last_issue_codes") or []
        prev_critique = state.get("last_critique") or ""
        gtm_feedback = ""
        if prev_issues or prev_critique:
            facts_hint = "; ".join(
                (kf.get("fact", "") if isinstance(kf, dict) else str(kf))
                for kf in key_facts[:4]
            )
            gtm_feedback = (
                f"\nLast draft problems: {', '.join(prev_issues) or 'needs sharper hook'}. "
                f"{prev_critique}\n"
                f"Use one of these grounded facts if relevant: {facts_hint or 'none (pick a non-number hook)'}\n"
            )

        from app.agents.gtm import resolve_playbook_rules

        uctx = state.get("user_context") or {}
        playbook_rules_override = uctx.get("playbook_rules_text") or resolve_playbook_rules(state.get("customization"))

        counters["llm_calls"] = counters.get("llm_calls", 0) + 1
        try:
            brief = run_gtm_brief(
                topic=topic_label,
                topic_label=topic_label,
                key_facts=key_facts,
                angle=angle,
                post_format=post_format,
                hook_type=hook_type,
                why_now=why_now,
                sources=sources,
                profile=profile,
                model=_gtm_brief_model,
                allowed_hook_styles=allowed_styles,
                recent_hooks=recent_hooks,
                feedback_block=gtm_feedback,
                playbook_rules_override=playbook_rules_override,
                custom_instructions=uctx.get("custom_instructions") or "",
                business_facts=uctx.get("business_facts_text") or "",
                post_type=state.get("post_type") or "technical_explainer",
                policy=state.get("policy"),
                topic_hint=state.get("topic_hint"),
                voice_traits=uctx.get("voice_traits") or [],
                vocabulary_preferred=uctx.get("vocabulary_preferred") or [],
                vocabulary_avoid=uctx.get("vocabulary_avoid") or [],
            )
        except Exception as exc:
            seconds["gtm_brief"] = round(time.perf_counter() - start_t, 3)
            return {
                "error_code": "gtm_brief_failed",
                "error_detail": PLAIN_TECH_ERROR_MESSAGE,
                "counters": counters,
                "seconds_per_node": seconds,
            }

        chosen_hook_style = getattr(brief, "hook_style", None) or allowed_styles[0]
        hook_id = getattr(brief, "hook_id", None) or "observation_01"
        hook_text = getattr(brief, "hook_text", None) or getattr(brief, "chosen_hook", "")

        seconds["gtm_brief"] = round(time.perf_counter() - start_t, 3)

        return {
            "gtm_brief": brief.model_dump(),
            "hook_style": chosen_hook_style,
            "hook_type": chosen_hook_style,
            "hook_id": hook_id,
            "hook_text": hook_text,
            "last_issue_codes": list(getattr(brief, "issue_codes", []) or []),
            "counters": counters,
            "seconds_per_node": seconds,
        }

    # Node 5: POST DRAFTER AGENT (Mode 1: Initial Draft, Mode 2: Targeted Span Rewrite)
    def drafter_node(state: PipelineState) -> Dict[str, Any]:
        current_round = state.get("round", 0)
        _notify_step("drafter", current_round, state)
        start_t = time.perf_counter()
        counters = dict(state.get("counters", {}))
        seconds = dict(state.get("seconds_per_node", {}))

        gtm_brief = state.get("gtm_brief", {})
        profile = state.get("profile", {})
        candidates = state.get("candidates", [])

        topic_label = state.get("topic_label") or (state.get("finder_output") or {}).get("topic_label") or ""
        angle = state.get("angle") or (state.get("finder_output") or {}).get("angle") or ""
        key_facts = state.get("key_facts") or (state.get("finder_output") or {}).get("key_facts") or []
        hook_text = state.get("hook_text") or (state.get("gtm_brief") or {}).get("hook_text") or (state.get("gtm_brief") or {}).get("chosen_hook") or ""

        policy = state.get("policy")
        cust = state.get("customization") or {}
        uctx = state.get("user_context") or {}
        retrieved = state.get("retrieved_context") or {}
        post_type = state.get("post_type") or "technical_explainer"

        custom_instructions_str = uctx.get("custom_instructions") or ""
        playbook_rules_str = uctx.get("playbook_rules_text") or ""
        business_facts_str = uctx.get("business_facts_text") or ""
        previous_posts_voice_str = uctx.get("previous_posts_voice_text") or ""
        if not previous_posts_voice_str and cust and not cust.get("is_empty", True):
            g = cust.get("guidance") or {}
            exemplars_list = retrieved.get("exemplars") or g.get("exemplars") or []
            previous_posts_voice_str = "\n---\n".join(e.get("text", "") for e in exemplars_list if e.get("text"))

        customization_block = ""
        if cust and not cust.get("is_empty", True):
            g = cust.get("guidance") or {}
            if g.get("voice_summary") or g.get("voice_traits") or g.get("vocabulary_preferred") or g.get("vocabulary_avoid"):
                customization_block = (
                    f"Voice: {g.get('voice_summary') or 'Default.'}\n"
                    f"Traits: {', '.join(g.get('voice_traits') or [])}\n"
                    f"Prefer words: {', '.join(g.get('vocabulary_preferred') or [])}\n"
                    f"Never use: {', '.join(g.get('vocabulary_avoid') or [])}\n"
                    f"Business mention policy: {g.get('business_mention', 'natural')}\n"
                )

        counters["llm_calls"] = counters.get("llm_calls", 0) + 1

        try:
            if current_round == 0:
                # Mode 1: Initial Draft
                draft_output = draft_initial_post(
                    gtm_brief=gtm_brief,
                    sources=candidates[:3],
                    profile=profile,
                    model=_drafter_model,
                    topic_label=topic_label,
                    angle=angle,
                    key_facts=key_facts,
                    hook_text=hook_text,
                    policy=policy,
                    customization_block=customization_block,
                    custom_instructions=custom_instructions_str,
                    playbook_rules=playbook_rules_str,
                    business_facts=business_facts_str,
                    previous_posts_voice=previous_posts_voice_str,
                    post_type=post_type,
                    topic_hint=state.get("topic_hint"),
                )
            else:
                # Mode 2: Targeted Span Rewrite with previous issues and judge critique
                prev_draft = state.get("draft", {})
                findings = state.get("findings", [])
                check_failures = list(state.get("check_failures", []))
                last_issues = state.get("last_issue_codes") or []
                last_critique = state.get("last_critique") or ""
                if last_issues:
                    check_failures.append(f"Issues from previous round: {', '.join(last_issues)}")
                if last_critique:
                    check_failures.append(f"Judge critique: {last_critique}")
                draft_output = rewrite_post_spans(
                    previous_draft=prev_draft,
                    findings=findings,
                    check_failures=check_failures,
                    gtm_brief=gtm_brief,
                    sources=candidates[:3],
                    profile=profile,
                    model=_drafter_model,
                    topic_label=topic_label,
                    angle=angle,
                    key_facts=key_facts,
                    hook_text=hook_text,
                    policy=policy,
                    customization_block=customization_block,
                    custom_instructions=custom_instructions_str,
                    playbook_rules=playbook_rules_str,
                    business_facts=business_facts_str,
                    previous_posts_voice=previous_posts_voice_str,
                    post_type=post_type,
                    topic_hint=state.get("topic_hint"),
                )
        except Exception as exc:
            seconds[f"drafter_r{current_round}"] = round(time.perf_counter() - start_t, 3)
            # If we already have a clean draft, return it instead of failing
            if state.get("best_clean_draft"):
                return {
                    "is_loop_terminal": True,
                    "exit_reason": "drafter_error_recovered",
                    "counters": counters,
                    "seconds_per_node": seconds,
                }
            return {
                "error_code": "drafter_failed",
                "error_detail": PLAIN_TECH_ERROR_MESSAGE,
                "counters": counters,
                "seconds_per_node": seconds,
            }

        seconds[f"drafter_r{current_round}"] = round(time.perf_counter() - start_t, 3)
        draft_dict = draft_output.model_dump()

        # Keep best_so_far updated after every draft (Phase 1)
        out: Dict[str, Any] = {
            "draft": draft_dict,
            "counters": counters,
            "seconds_per_node": seconds,
        }
        if not state.get("best_draft"):
            out["best_draft"] = draft_dict
        return out

    # Node 6: CODE CHECKS FIRST (0 LLM) -> AI-SLOP DETECTOR AGENT
    def detector_node(state: PipelineState) -> Dict[str, Any]:
        current_round = state.get("round", 0)
        _notify_step("detector", current_round, state)
        start_t = time.perf_counter()
        counters = dict(state.get("counters", {}))
        seconds = dict(state.get("seconds_per_node", {}))

        draft = state.get("draft", {})
        post_text = draft.get("post_text", "")
        candidates = state.get("candidates", [])
        profile = state.get("profile", {})

        cust = state.get("customization") or {}
        uctx = state.get("user_context") or {}
        retrieved = state.get("retrieved_context") or {}
        policy = state.get("policy") or {}
        whitelist_words = (cust.get("guidance") or {}).get("vocabulary_preferred") if not cust.get("is_empty", True) else None
        extra_banned = policy.get("banned_phrases_extra") if policy else None
        allow_emojis = bool(policy and policy.get("emoji_policy", "none") != "none")

        extra_nums: List[str] = []
        sample_texts: List[str] = []
        if cust and not cust.get("is_empty", True):
            g = cust.get("guidance") or {}
            for f in (retrieved.get("facts") or g.get("business_facts") or []):
                extra_nums.extend(f.get("numbers") or [])
            sample_texts = [e.get("text", "") for e in (retrieved.get("exemplars") or g.get("exemplars") or []) if e.get("text")]

        # 1. Cheapest-first: zero-LLM code checks before calling detector LLM
        from app.services.candidate_evaluator import run_code_checks
        from app.agents.scanner import scan

        code_ctx = {
            "profile": profile,
            "key_facts": state.get("key_facts") or [],
            "sources": candidates[:3],
            "topic_title": state.get("topic_title") or "",
            "history": state.get("history", []),
            "recent_captions": state.get("recent_captions", []),
            "policy": policy,
            "extra_allowed_numbers": extra_nums or None,
            "sample_texts": sample_texts or None,
            "custom_instructions": uctx.get("custom_instructions") or "",
            "scoped_rules": uctx.get("scoped_rules") or [],
            "business_facts_text": uctx.get("business_facts_text") or "",
            "business_facts": (cust.get("guidance") or {}).get("business_facts") or [],
            "whitelist_words": whitelist_words,
        }
        code_issue_codes, code_hard_failures = run_code_checks(draft, code_ctx)
        if code_hard_failures:
            scan_res = scan(
                post_text,
                whitelist_words=whitelist_words,
                extra_banned_phrases=extra_banned,
                allow_emojis=allow_emojis,
            )
            seconds[f"detector_r{current_round}"] = round(time.perf_counter() - start_t, 3)
            det_findings = [
                {
                    "source": "deterministic",
                    "rule_id": sf.rule_id,
                    "category": sf.category,
                    "message": sf.message,
                    "quote": sf.quote,
                    "start": sf.start,
                    "end": sf.end,
                    "points": sf.points,
                }
                for sf in scan_res.findings
            ]
            return {
                "detection_result": {
                    "deterministic_score": scan_res.deterministic_score,
                    "llm_score": 0,
                    "final_score": max(scan_res.deterministic_score, settings.AI_SCORE_THRESHOLD),
                    "passed": False,
                    "threshold": settings.AI_SCORE_THRESHOLD,
                    "category_scores": scan_res.category_scores,
                    "findings": det_findings,
                },
                "findings": det_findings,
                "code_check_failed": True,
                "code_issue_codes": code_issue_codes,
                "check_failures": code_hard_failures,
                "counters": counters,
                "seconds_per_node": seconds,
            }

        counters["llm_calls"] = counters.get("llm_calls", 0) + 1
        try:
            detection_res = evaluate_post(
                post_text=post_text,
                sources=candidates[:3],
                model=_detector_model,
                threshold=settings.AI_SCORE_THRESHOLD,
                whitelist_words=whitelist_words,
                extra_banned_phrases=extra_banned,
                allow_emojis=allow_emojis,
                custom_instructions=uctx.get("custom_instructions") or "",
                playbook_rules=uctx.get("playbook_rules_text") or "",
                business_facts=uctx.get("business_facts_text") or "",
                post_type=state.get("post_type") or "technical_explainer",
                topic_hint=state.get("topic_hint"),
                audience=profile.get("audience") or "not provided",
                tone=profile.get("tone") or "plain, direct",
            )
        except Exception as exc:
            seconds[f"detector_r{current_round}"] = round(time.perf_counter() - start_t, 3)
            return {
                "error_code": "detector_failed",
                "error_detail": str(exc),
                "counters": counters,
                "seconds_per_node": seconds,
            }

        seconds[f"detector_r{current_round}"] = round(time.perf_counter() - start_t, 3)

        return {
            "detection_result": detection_res.model_dump(),
            "findings": detection_res.findings,
            "code_check_failed": False,
            "code_issue_codes": [],
            "counters": counters,
            "seconds_per_node": seconds,
        }

    # Node 7: HARD CHECKS + CLAIM/ON-TOPIC + JUDGE SCORING (cheapest-first)
    def check_node(state: PipelineState) -> Dict[str, Any]:
        current_round = state.get("round", 0)
        _notify_step("check", current_round, state)
        start_t = time.perf_counter()
        counters = dict(state.get("counters", {}))
        seconds = dict(state.get("seconds_per_node", {}))

        draft = state.get("draft", {})
        chosen = state.get("chosen", {})
        profile = state.get("profile", {})
        detection_dict = state.get("detection_result", {}) or {}
        slop_score = int(detection_dict.get("final_score", 0) or 0)

        # If zero-LLM code checks already failed in detector_node, skip all LLM checks
        if state.get("code_check_failed"):
            code_failures = list(state.get("check_failures") or [])
            code_issues = list(state.get("code_issue_codes") or [])
            eval_dict = {
                "passed_hard_checks": False,
                "issue_codes": code_issues,
                "hard_failures": code_failures,
                "score": max(0, 30 - slop_score),
                "sub_scores": {},
                "critique": "; ".join(code_failures[:3]),
                "ai_slop_score": slop_score,
            }
            seconds[f"check_r{current_round}"] = round(time.perf_counter() - start_t, 3)
            return {
                "eval_result": eval_dict,
                "check_failures": code_failures,
                "last_issue_codes": code_issues,
                "last_critique": eval_dict["critique"],
                "counters": counters,
                "seconds_per_node": seconds,
            }

        topic_title = state.get("topic_title") or (state.get("finder_output") or {}).get("topic_title") or chosen.get("title", "")
        topic_label = state.get("topic_label") or (state.get("finder_output") or {}).get("topic_label") or ""
        key_facts = state.get("key_facts") or (state.get("finder_output") or {}).get("key_facts") or []

        cust = state.get("customization") or {}
        retrieved = state.get("retrieved_context") or {}
        extra_nums: List[str] = []
        sample_texts: List[str] = []
        whitelist_words = None
        if cust and not cust.get("is_empty", True):
            g = cust.get("guidance") or {}
            whitelist_words = g.get("vocabulary_preferred")
            for f in (retrieved.get("facts") or g.get("business_facts") or []):
                extra_nums.extend(f.get("numbers") or [])
            sample_texts = [e.get("text", "") for e in (retrieved.get("exemplars") or g.get("exemplars") or []) if e.get("text")]

        uctx = state.get("user_context") or {}
        detector_passed = slop_score < settings.AI_SCORE_THRESHOLD
        llm_budget_left = counters.get("llm_calls", 0) < (settings.MAX_LLM_CALLS_PER_RUN - 2)
        run_extra_llm = detector_passed and llm_budget_left

        eval_context = {
            "profile": profile,
            "key_facts": key_facts,
            "sources": state.get("candidates", [])[:3],
            "topic_title": topic_title,
            "topic_label": topic_label,
            "topic_hint": state.get("topic_hint"),
            "hook_style": state.get("hook_style") or "",
            "history": state.get("history", []),
            "recent_captions": state.get("recent_captions", []),
            "ai_slop_score": slop_score,
            "policy": state.get("policy"),
            "extra_allowed_numbers": extra_nums or None,
            "sample_texts": sample_texts or None,
            "custom_instructions": uctx.get("custom_instructions") or "",
            "scoped_rules": uctx.get("scoped_rules") or [],
            "business_facts_text": uctx.get("business_facts_text") or "",
            "business_facts": (cust.get("guidance") or {}).get("business_facts") or [],
            "whitelist_words": whitelist_words,
            "run_extra_llm_checks": run_extra_llm,
        }

        if run_extra_llm:
            counters["llm_calls"] = counters.get("llm_calls", 0) + (3 if state.get("topic_hint") else 2)
        elif llm_budget_left:
            counters["llm_calls"] = counters.get("llm_calls", 0) + 1

        eval_res = evaluate_candidate(
            draft,
            eval_context,
            judge_model=_fast_model if llm_budget_left else None,
        )
        eval_dict = eval_res.model_dump()

        seconds[f"check_r{current_round}"] = round(time.perf_counter() - start_t, 3)

        return {
            "eval_result": eval_dict,
            "check_failures": list(eval_res.hard_failures),
            "last_issue_codes": list(eval_res.issue_codes),
            "last_critique": eval_res.critique,
            "counters": counters,
            "seconds_per_node": seconds,
        }

    # Node 8: ROUTER (Keeps highest-scoring clean draft, enforces budgets, runs 1-time repair or topic retry)
    def router_node(state: PipelineState) -> Dict[str, Any]:
        current_round = state.get("current_round", state.get("round", 0))
        topic_index = state.get("current_topic_index", 0)
        topic_candidates = state.get("topic_candidates", [])
        topic_retry_count = state.get("topic_retry_count", 0)
        repaired_once = state.get("repaired_once", False)

        draft = dict(state.get("draft") or {})
        detection_dict = state.get("detection_result", {}) or {}
        findings = state.get("findings", [])
        eval_dict = state.get("eval_result") or {}
        rounds_history = list(state.get("rounds_history", []))
        candidates_log = list(state.get("candidates_log", []))
        counters = dict(state.get("counters", {}))

        ai_slop_score = int(detection_dict.get("final_score", 0) or 0)
        passed_hard = bool(eval_dict.get("passed_hard_checks", False))
        eval_score = int(eval_dict.get("score", 0) or 0)
        issue_codes = list(eval_dict.get("issue_codes") or [])
        hard_failures = list(eval_dict.get("hard_failures") or [])
        critique = eval_dict.get("critique") or ""

        best_clean_draft = state.get("best_clean_draft")
        best_clean_score = state.get("best_clean_score", -1)
        best_clean_slop = state.get("best_clean_slop", 999)
        best_clean_round = state.get("best_clean_round", 0)
        best_raw_draft = state.get("best_raw_draft")
        best_raw_eval = state.get("best_raw_eval") or {}

        # Record private candidate entry for internal_trace
        candidates_log.append({
            "round": current_round,
            "topic_index": topic_index,
            "post_text": draft.get("post_text", ""),
            "passed_hard_checks": passed_hard,
            "hard_failures": hard_failures,
            "issue_codes": issue_codes,
            "combined_score": eval_score,
            "sub_scores": eval_dict.get("sub_scores", {}),
            "ai_slop_score": ai_slop_score,
            "critique": critique,
        })

        # Record public round snapshot (no combined_score or internal failures)
        serialized_findings = [
            f.model_dump() if hasattr(f, "model_dump") else f
            for f in findings
        ]
        rounds_history.append({
            "round": current_round,
            "topic_index": topic_index,
            "post_text": draft.get("post_text", ""),
            "hashtags": draft.get("hashtags", []),
            "image_headline": draft.get("image_headline", ""),
            "final_score": ai_slop_score,
            "findings_count": len(findings),
            "findings": serialized_findings,
        })

        # Update best clean candidate (passing rule check + hard checks; prefer lowest slop score)
        best_updated_flag = False
        if passed_hard and (
            best_clean_draft is None
            or ai_slop_score < best_clean_slop
            or (ai_slop_score == best_clean_slop and eval_score > best_clean_score)
        ):
            best_clean_draft = draft
            best_clean_score = eval_score
            best_clean_slop = ai_slop_score
            best_clean_round = current_round
            best_updated_flag = True

        # Track best raw candidate (prefer lowest slop score, then highest eval_score)
        best_raw_slop = int((best_raw_eval or {}).get("ai_slop_score", 999))
        if best_raw_draft is None or ai_slop_score < best_raw_slop or (
            ai_slop_score == best_raw_slop and eval_score > int(best_raw_eval.get("score", -1))
        ):
            best_raw_draft = draft
            best_raw_eval = eval_dict

        # 1. Early stop: rule check passes AND AI slop under 15
        if passed_hard and ai_slop_score < AI_SLOP_TARGET:
            return {
                "round": current_round,
                "current_round": current_round,
                "current_topic_index": topic_index,
                "best_draft": best_clean_draft,
                "best_clean_draft": best_clean_draft,
                "best_clean_score": best_clean_score,
                "best_clean_slop": best_clean_slop,
                "best_clean_round": best_clean_round,
                "best_score": best_clean_slop,
                "best_round": best_clean_round,
                "is_loop_terminal": True,
                "status": "succeeded",
                "exit_reason": "target_reached",
                "rounds_history": rounds_history,
                "candidates_log": candidates_log,
                "switch_to_gtm": False,
                "counters": counters,
            }

        # 2. Time budget / LLM cap / round cap check
        tb_deadline = state.get("time_budget_deadline")
        budget_hit = bool(tb_deadline and time.time() >= tb_deadline)
        llm_cap_hit = counters.get("llm_calls", 0) >= settings.MAX_LLM_CALLS_PER_RUN
        round_cap_hit = (current_round + 1) >= MAX_ROUNDS
        has_locked_topic = bool((state.get("topic_hint") or "").strip())

        if budget_hit or llm_cap_hit or round_cap_hit:
            # One-time REPAIR if no candidate passed hard checks and failures are repairable
            if best_clean_draft is None and best_raw_draft and not repaired_once:
                raw_codes = list(best_raw_eval.get("issue_codes") or issue_codes)
                if can_attempt_repair(raw_codes):
                    counters["llm_calls"] = counters.get("llm_calls", 0) + 1
                    repaired_text = repair_candidate_text(
                        post_text=best_raw_draft.get("post_text", ""),
                        issue_codes=raw_codes,
                        key_facts=state.get("key_facts") or [],
                        model=_fast_model,
                    )
                    if repaired_text:
                        repaired_once = True
                        repaired_draft = dict(best_raw_draft)
                        repaired_draft["post_text"] = repaired_text
                        eval_context = {
                            "profile": state.get("profile", {}),
                            "key_facts": state.get("key_facts") or [],
                            "sources": state.get("candidates", [])[:3],
                            "topic_title": state.get("topic_title") or "",
                            "topic_label": state.get("topic_label") or "",
                            "hook_style": state.get("hook_style") or "",
                            "history": state.get("history", []),
                            "recent_captions": state.get("recent_captions", []),
                            "ai_slop_score": ai_slop_score,
                        }
                        counters["llm_calls"] = counters.get("llm_calls", 0) + 1
                        rep_eval = evaluate_candidate(repaired_draft, eval_context, judge_model=_fast_model)
                        candidates_log.append({
                            "round": current_round,
                            "topic_index": topic_index,
                            "repaired": True,
                            "post_text": repaired_text,
                            "passed_hard_checks": rep_eval.passed_hard_checks,
                            "hard_failures": rep_eval.hard_failures,
                            "issue_codes": rep_eval.issue_codes,
                            "combined_score": rep_eval.score,
                            "sub_scores": rep_eval.sub_scores,
                            "ai_slop_score": ai_slop_score,
                            "critique": rep_eval.critique,
                        })
                        if rep_eval.passed_hard_checks:
                            best_clean_draft = repaired_draft
                            best_clean_score = rep_eval.score
                            best_clean_slop = ai_slop_score
                            best_clean_round = current_round

            # If we have a clean candidate, finish and return it
            if best_clean_draft is not None:
                return {
                    "round": current_round,
                    "current_round": current_round,
                    "current_topic_index": topic_index,
                    "best_draft": best_clean_draft,
                    "best_clean_draft": best_clean_draft,
                    "best_clean_score": best_clean_score,
                    "best_clean_slop": best_clean_slop,
                    "best_clean_round": best_clean_round,
                    "best_score": best_clean_slop,
                    "best_round": best_clean_round,
                    "repaired_once": repaired_once,
                    "is_loop_terminal": True,
                    "status": "succeeded",
                    "exit_reason": "time_budget" if budget_hit else "round_cap",
                    "rounds_history": rounds_history,
                    "candidates_log": candidates_log,
                    "switch_to_gtm": False,
                    "counters": counters,
                }

            # If NO candidate passed hard checks:
            # 1) Only retry another topic if topic_hint is NOT locked
            if not has_locked_topic and not budget_hit and not llm_cap_hit and topic_retry_count < 1 and (topic_index + 1 < len(topic_candidates)):
                next_topic_idx = topic_index + 1
                next_topic = topic_candidates[next_topic_idx]
                return {
                    "current_topic_index": next_topic_idx,
                    "topic_retry_count": topic_retry_count + 1,
                    "current_round": 0,
                    "round": 0,
                    "repaired_once": False,
                    "topic_title": next_topic.get("topic_title"),
                    "topic_label": next_topic.get("topic_label"),
                    "angle": next_topic.get("angle"),
                    "key_facts": next_topic.get("key_facts"),
                    "hook_type": next_topic.get("hook_type"),
                    "post_format": next_topic.get("post_format"),
                    "why_now": next_topic.get("why_now"),
                    "chosen": next_topic.get("chosen"),
                    "draft": None,
                    "best_raw_draft": None,
                    "best_raw_eval": None,
                    "last_issue_codes": issue_codes,
                    "last_critique": critique,
                    "switch_to_gtm": True,
                    "is_loop_terminal": False,
                    "rounds_history": rounds_history,
                    "candidates_log": candidates_log,
                    "counters": counters,
                }

            # 2) If topic_hint IS locked and we haven't retried GTM angle/hook once yet, retry SAME topic with new hook
            if has_locked_topic and not budget_hit and not llm_cap_hit and topic_retry_count < 1:
                return {
                    "current_topic_index": topic_index,
                    "topic_retry_count": topic_retry_count + 1,
                    "current_round": 0,
                    "round": 0,
                    "repaired_once": False,
                    "draft": None,
                    "last_issue_codes": issue_codes,
                    "last_critique": f"Previous hook/angle failed hard checks ({'; '.join(hard_failures[:3])}). Pick a completely different hook and angle for '{state.get('topic_hint')}'.",
                    "switch_to_gtm": True,
                    "is_loop_terminal": False,
                    "rounds_history": rounds_history,
                    "candidates_log": candidates_log,
                    "counters": counters,
                }

            # 3) Before falling back, run ONE last rewrite from scratch with all failed reasons listed
            fallback_draft = best_raw_draft or draft
            fallback_eval = best_raw_eval or eval_dict
            fallback_failures = list(fallback_eval.get("hard_failures") or hard_failures)
            if not budget_hit and counters.get("llm_calls", 0) < settings.MAX_LLM_CALLS_PER_RUN and fallback_failures:
                try:
                    uctx = state.get("user_context") or {}
                    cust = state.get("customization") or {}
                    all_reasons = "\n".join(f"- {r}" for r in list(dict.fromkeys(fallback_failures)))
                    scratch_block = (
                        f"FINAL REWRITE FROM SCRATCH — PREVIOUS DRAFTS FAILED THESE HARD CHECKS:\n{all_reasons}\n"
                        f"Fix EVERY single one: stay strictly on topic, no unsupported claims, no banned phrases, no em dashes, at most 1 question mark, paragraphs under 3 sentences, plain everyday words."
                    )
                    counters["llm_calls"] = counters.get("llm_calls", 0) + 1
                    scratch_out = draft_initial_post(
                        gtm_brief=state.get("gtm_brief") or {},
                        sources=state.get("candidates", [])[:3],
                        profile=state.get("profile", {}),
                        model=_drafter_model,
                        topic_label=state.get("topic_label") or "",
                        angle=state.get("angle") or "",
                        key_facts=state.get("key_facts") or [],
                        hook_text=state.get("hook_text") or "",
                        policy=state.get("policy"),
                        customization_block=scratch_block,
                        custom_instructions=uctx.get("custom_instructions") or "",
                        playbook_rules=uctx.get("playbook_rules_text") or "",
                        business_facts=uctx.get("business_facts_text") or "",
                        previous_posts_voice=uctx.get("previous_posts_voice_text") or "",
                        post_type=state.get("post_type") or "technical_explainer",
                        topic_hint=state.get("topic_hint"),
                    )
                    scratch_dict = scratch_out.model_dump()
                    from app.services.candidate_evaluator import run_code_checks
                    s_codes, s_failures = run_code_checks(
                        scratch_dict,
                        {
                            "profile": state.get("profile", {}),
                            "key_facts": state.get("key_facts") or [],
                            "sources": state.get("candidates", [])[:3],
                            "topic_title": state.get("topic_title") or "",
                            "history": state.get("history", []),
                            "recent_captions": state.get("recent_captions", []),
                            "policy": state.get("policy"),
                            "custom_instructions": uctx.get("custom_instructions") or "",
                            "scoped_rules": uctx.get("scoped_rules") or [],
                            "business_facts_text": uctx.get("business_facts_text") or "",
                            "business_facts": (cust.get("guidance") or {}).get("business_facts") or [],
                        },
                    )
                    if not s_failures:
                        fallback_draft = scratch_dict
                        fallback_failures = []
                    elif len(s_failures) < len(fallback_failures):
                        fallback_draft = scratch_dict
                        fallback_failures = s_failures
                except Exception as exc:
                    logger.warning(f"Final scratch rewrite failed (using best raw draft): {exc}")

            # Never return an error to the user; return best draft with hidden flag if hard checks still failed
            fallback_slop = int((fallback_eval or {}).get("ai_slop_score", ai_slop_score))
            return {
                "round": current_round,
                "current_round": current_round,
                "current_topic_index": topic_index,
                "best_draft": fallback_draft,
                "best_clean_draft": fallback_draft,
                "best_clean_score": int((fallback_eval or {}).get("score", eval_score)),
                "best_clean_slop": fallback_slop,
                "best_clean_round": current_round,
                "best_score": fallback_slop,
                "best_round": current_round,
                "repaired_once": repaired_once,
                "hard_check_fallback": bool(fallback_failures),
                "failed_hard_checks": fallback_failures,
                "is_loop_terminal": True,
                "status": "succeeded",
                "exit_reason": "best_raw_fallback",
                "rounds_history": rounds_history,
                "candidates_log": candidates_log,
                "switch_to_gtm": False,
                "counters": counters,
            }

        # Continue to next rewrite round on current topic
        return {
            "round": current_round + 1,
            "current_round": current_round + 1,
            "current_topic_index": topic_index,
            "best_draft": best_clean_draft or best_raw_draft,
            "best_clean_draft": best_clean_draft,
            "best_clean_score": best_clean_score,
            "best_clean_slop": best_clean_slop,
            "best_clean_round": best_clean_round,
            "best_raw_draft": best_raw_draft,
            "best_raw_eval": best_raw_eval,
            "best_score": best_clean_slop if best_clean_draft is not None else ai_slop_score,
            "best_round": best_clean_round if best_clean_draft is not None else current_round,
            "is_loop_terminal": False,
            "switch_to_gtm": False,
            "rounds_history": rounds_history,
            "candidates_log": candidates_log,
            "counters": counters,
        }

    # Node 9: POST-LOOP (Finalizes clean best draft, separates public trace from private internal_trace)
    def post_loop_node(state: PipelineState) -> Dict[str, Any]:
        _notify_step("post_loop", state.get("round", 0), state)
        start_t = time.perf_counter()
        counters = dict(state.get("counters", {}))
        seconds = dict(state.get("seconds_per_node", {}))

        best_clean_draft = state.get("best_clean_draft")
        best_clean_score = state.get("best_clean_score", -1)
        best_clean_slop = state.get("best_clean_slop", state.get("best_score", 0))
        best_clean_round = state.get("best_clean_round", state.get("best_round", 0))
        exit_reason = state.get("exit_reason", "unknown")
        gtm_brief = state.get("gtm_brief", {})
        chosen = state.get("chosen", {})
        candidates_log = state.get("candidates_log", [])

        topic_title = state.get("topic_title") or (state.get("finder_output") or {}).get("topic_title") or chosen.get("title", "")
        topic_label = state.get("topic_label") or (state.get("finder_output") or {}).get("topic_label") or ""
        key_facts = state.get("key_facts") or (state.get("finder_output") or {}).get("key_facts") or []

        # Build private internal trace (never exposed via any public API)
        cust = state.get("customization") or {}
        retrieved = state.get("retrieved_context") or {}
        internal_trace = {
            "candidates": candidates_log,
            "chosen_round": best_clean_round,
            "combined_score": best_clean_score,
            "stop_reason": exit_reason,
            "below_target": bool(best_clean_draft is not None and best_clean_score < MIN_ACCEPTABLE),
            "hard_check_fallback": bool(state.get("hard_check_fallback", False)),
            "failed_hard_checks": list(state.get("failed_hard_checks") or []),
            "llm_calls": counters.get("llm_calls", 0),
            "customization": {
                "version_id": cust.get("version_id") or None,
                "version": cust.get("version") or 0,
                "is_empty": bool(cust.get("is_empty", True)),
                "retrieval": {
                    "query": retrieved.get("query"),
                    "fact_ids": [f.get("id") for f in (retrieved.get("facts") or [])],
                    "exemplar_ids": [e.get("id") for e in (retrieved.get("exemplars") or [])],
                    "fallback": bool(retrieved.get("fallback", True)),
                    "latency_ms": retrieved.get("latency_ms", 0),
                },
            },
        }

        if not best_clean_draft:
            seconds["post_loop"] = round(time.perf_counter() - start_t, 3)
            return {
                "status": "failed_error",
                "error_code": "no_clean_candidate",
                "error_detail": PLAIN_TECH_ERROR_MESSAGE,
                "draft": None,
                "best_draft": None,
                "internal_trace": internal_trace,
                "counters": counters,
                "seconds_per_node": seconds,
            }

        final_draft = dict(best_clean_draft)

        # ONE GATE: run final code + claim + on-topic checks before returning any post
        from app.services.candidate_evaluator import enforce_final_post_gate
        uctx = state.get("user_context") or {}
        whitelist_words = (cust.get("guidance") or {}).get("vocabulary_preferred") if not cust.get("is_empty", True) else None
        gate_ctx = {
            "profile": state.get("profile") or {},
            "key_facts": key_facts,
            "sources": state.get("candidates", [])[:3],
            "topic_title": topic_title,
            "topic_label": topic_label,
            "topic_hint": state.get("topic_hint"),
            "history": state.get("history", []),
            "recent_captions": state.get("recent_captions", []),
            "policy": state.get("policy"),
            "custom_instructions": uctx.get("custom_instructions") or "",
            "scoped_rules": uctx.get("scoped_rules") or [],
            "business_facts_text": uctx.get("business_facts_text") or "",
            "business_facts": (cust.get("guidance") or {}).get("business_facts") or [],
            "whitelist_words": whitelist_words,
        }

        def _gate_rewrite(cur_draft: Dict[str, Any], failures: List[str]) -> Dict[str, Any]:
            rw = rewrite_post_spans(
                previous_draft=cur_draft,
                findings=[],
                check_failures=failures,
                gtm_brief=gtm_brief,
                sources=state.get("candidates", [])[:3],
                profile=state.get("profile", {}),
                model=_drafter_model,
                topic_label=topic_label,
                angle=state.get("angle") or "",
                key_facts=key_facts,
                hook_text=state.get("hook_text") or "",
                policy=state.get("policy"),
                custom_instructions=uctx.get("custom_instructions") or "",
                playbook_rules=uctx.get("playbook_rules_text") or "",
                business_facts=uctx.get("business_facts_text") or "",
                previous_posts_voice=uctx.get("previous_posts_voice_text") or "",
                post_type=state.get("post_type") or "technical_explainer",
                topic_hint=state.get("topic_hint"),
            )
            return rw.model_dump()

        gate_res = enforce_final_post_gate(
            draft=final_draft,
            context=gate_ctx,
            judge_model=_fast_model,
            rewrite_fn=_gate_rewrite,
            max_rounds=MAX_ROUNDS,
            llm_calls_used=counters.get("llm_calls", 0),
            max_llm_calls=settings.MAX_LLM_CALLS_PER_RUN,
        )
        final_draft = gate_res["draft"]
        counters["llm_calls"] = gate_res["llm_calls_used"]
        internal_trace["hard_check_fallback"] = bool(not gate_res["passed"] or state.get("hard_check_fallback", False))
        internal_trace["failed_hard_checks"] = list(gate_res["failures"] or state.get("failed_hard_checks") or [])
        internal_trace["gate_checked"] = True

        # Honest ai_score: None if no detector/check ran (never report sentinel 999)
        rounds_hist = state.get("rounds_history", [])
        raw_slop = best_clean_slop if (best_clean_slop is not None and int(best_clean_slop) < 999) else None
        real_ai_score = raw_slop if rounds_hist else None
        if real_ai_score is None:
            logger.warning(f"post_loop_node: no detector round recorded for run_id={run_id}; ai_score=None")

        if settings.AUTO_IMAGE_ENABLED:
            if not final_draft.get("image_headline"):
                from app.services.checks import generate_companion_image_headline
                final_draft["image_headline"] = generate_companion_image_headline(
                    post_text=final_draft.get("post_text", ""),
                    model=_fast_model,
                )
        else:
            final_draft.pop("image_headline", None)

        seconds["post_loop"] = round(time.perf_counter() - start_t, 3)

        # Public audit trace (strictly excludes combined_score, below_target, raw errors, and prompts)
        agent_trace = {
            "status": "succeeded",
            "final_score": real_ai_score,
            "best_round": best_clean_round,
            "rounds_count": len(rounds_hist),
            "finder": state.get("finder_output"),
            "topic_title": topic_title,
            "topic_label": topic_label,
            "key_facts": key_facts,
            "gtm_brief": gtm_brief,
            "rounds": rounds_hist,
            "timings": seconds,
            "counters": counters,
        }

        _notify_step("succeeded", state.get("round", 0), state)

        return {
            "status": "succeeded",
            "draft": final_draft,
            "best_draft": final_draft,
            "ai_score": real_ai_score,
            "final_score": real_ai_score,
            "gate_checked": True,
            "needs_review": False,
            "agent_trace": agent_trace,
            "internal_trace": internal_trace,
            "current_step": "succeeded",
            "current_topic_index": state.get("current_topic_index", 0),
            "max_topics": state.get("max_topics", 4),
            "current_round": state.get("current_round", 0),
            "max_rewrites": MAX_ROUNDS,
            "topic_title": topic_title,
            "topic_label": topic_label,
            "key_facts": key_facts,
            "failing_gates": [],
            "counters": counters,
            "seconds_per_node": seconds,
        }

    # Node execution wrapper enforcing per-node timeout, whole-run safety ceiling, and live progress persistence
    def _wrap_node(node_name: str, node_func: Callable[[PipelineState], Dict[str, Any]]) -> Callable[[PipelineState], Dict[str, Any]]:
        def _wrapped(state: PipelineState) -> Dict[str, Any]:
            run_id = str(state.get("run_id") or "none")
            user_id = str(state.get("user_id") or "none")
            round_num = state.get("current_round", state.get("round", 0))
            topic_idx = state.get("current_topic_index", 0)
            best_draft = state.get("best_draft")

            # Whole-run safety ceiling & 120s time budget check
            deadline = state.get("run_deadline")
            budget_deadline = state.get("time_budget_deadline")
            ceiling_limit = getattr(settings, "RUN_SAFETY_CEILING_SECONDS", 1200)
            best_any = (
                state.get("best_clean_draft")
                or best_draft
                or state.get("best_raw_draft")
            )
            if (budget_deadline and time.time() > budget_deadline and best_any) or (deadline and time.time() > deadline):
                logger.warning(f"[BUDGET/CEILING HIT] run_id={run_id} | user_id={user_id} | node={node_name}")
                best_score = state.get("best_score", 999)
                if best_any:
                    logger.info(f"[CEILING RECOVER] run_id={run_id} | returning best candidate (score={best_score})")
                    return {
                        "status": "succeeded",
                        "draft": best_any,
                        "best_draft": best_any,
                        "best_clean_draft": best_any,
                        "best_score": best_score,
                        "ai_score": best_score,
                        "is_loop_terminal": True,
                        "current_step": "post_loop",
                    }
                return {
                    "status": "timed_out",
                    "error_code": "timed_out",
                    "error_detail": f"Run exceeded whole-run deadline of {ceiling_limit}s at node '{node_name}'",
                    "current_step": node_name,
                }

            # Live DB progress update & structured log on node start
            _update_db_node_progress(
                run_id,
                node_name,
                is_start=True,
                topic_index=topic_idx,
                round_num=round_num,
                best_draft=best_draft,
                current_step=node_name,
            )
            _notify_step(node_name, round_num, state)
            logger.info(f"[NODE START] run_id={run_id} | user_id={user_id} | node={node_name} | topic={topic_idx} | round={round_num}")
            node_start_t = time.perf_counter()

            try:
                result = run_call_with_timeout(
                    node_func,
                    args=(state,),
                    timeout_seconds=float(settings.PER_NODE_TIMEOUT_SECONDS),
                )
            except TimeoutError as te:
                logger.error(f"[NODE TIMEOUT] run_id={run_id} | node={node_name} timed out after {settings.PER_NODE_TIMEOUT_SECONDS}s: {te}")
                best_score = state.get("best_score", 999)
                best_any = state.get("best_clean_draft") or best_draft or state.get("best_raw_draft")
                if best_any:
                    return {
                        "status": "succeeded",
                        "draft": best_any,
                        "best_draft": best_any,
                        "best_clean_draft": best_any,
                        "best_score": best_score,
                        "ai_score": best_score,
                        "is_loop_terminal": True,
                        "current_step": "post_loop",
                    }
                return {
                    "status": "timed_out",
                    "error_code": "timed_out",
                    "error_detail": f"Node '{node_name}' timed out after {settings.PER_NODE_TIMEOUT_SECONDS}s",
                    "current_step": node_name,
                }
            except Exception as exc:
                logger.error(f"[NODE ERROR] run_id={run_id} | node={node_name} failed: {exc}", exc_info=True)
                best_any = state.get("best_clean_draft") or best_draft or state.get("best_raw_draft")
                if best_any:
                    best_score = state.get("best_score", 999)
                    return {
                        "status": "succeeded",
                        "draft": best_any,
                        "best_draft": best_any,
                        "best_clean_draft": best_any,
                        "best_score": best_score,
                        "ai_score": best_score,
                        "is_loop_terminal": True,
                        "current_step": "post_loop",
                    }
                raise
            finally:
                dur = time.perf_counter() - node_start_t
                _update_db_node_progress(
                    run_id,
                    node_name,
                    is_start=False,
                    topic_index=topic_idx,
                    round_num=round_num,
                    best_draft=best_draft,
                    current_step=node_name,
                )
                logger.info(f"[NODE END] run_id={run_id} | user_id={user_id} | node={node_name} | duration={dur:.2f}s")

            return result
        return _wrapped

    # Register workflow nodes
    transient_retry = RetryPolicy(max_attempts=2)
    workflow.add_node("plan", _wrap_node("plan", plan_node), retry_policy=transient_retry)
    workflow.add_node("search", _wrap_node("search", search_node), retry_policy=transient_retry)
    workflow.add_node("finder", _wrap_node("finder", finder_node), retry_policy=transient_retry)

    # Error routing helper: terminates to END if error_code is set or run terminated early
    def route_after_node(next_node: str) -> Callable[[PipelineState], str]:
        def _route(state: PipelineState) -> str:
            if state.get("error_code") and not state.get("is_loop_terminal"):
                return END
            if state.get("status") in ("timed_out", "completed", "succeeded", "needs_review"):
                return END
            if state.get("is_loop_terminal"):
                return "post_loop" if (not partial and next_node != END) else END
            return next_node
        return _route

    if partial:
        workflow.add_edge(START, "plan")
        workflow.add_conditional_edges("plan", route_after_node("search"), ["search", END])
        workflow.add_conditional_edges("search", route_after_node("finder"), ["finder", END])
        workflow.add_conditional_edges("finder", route_after_node(END), [END])
        return workflow.compile()

    workflow.add_node("retrieve", _wrap_node("retrieve", retrieve_node), retry_policy=transient_retry)
    workflow.add_node("gtm_brief", _wrap_node("gtm_brief", gtm_brief_node), retry_policy=transient_retry)
    workflow.add_node("drafter", _wrap_node("drafter", drafter_node), retry_policy=transient_retry)
    workflow.add_node("check", _wrap_node("check", check_node))
    workflow.add_node("detector", _wrap_node("detector", detector_node), retry_policy=transient_retry)
    workflow.add_node("router", _wrap_node("router", router_node))
    workflow.add_node("post_loop", _wrap_node("post_loop", post_loop_node), retry_policy=transient_retry)

    # Check routing helper: if deterministic check failures exist, skip detector LLM call directly to router
    def route_after_check(state: PipelineState) -> str:
        if state.get("error_code") and not state.get("is_loop_terminal"):
            return END
        if state.get("check_failures"):
            return "router"
        return "detector"

    # Define router conditional edge: either retry drafter, failover to gtm_brief with new topic, or terminate to post_loop
    def route_after_router(state: PipelineState) -> str:
        if state.get("error_code") and not state.get("is_loop_terminal"):
            return END
        if state.get("is_loop_terminal"):
            return "post_loop"
        if state.get("switch_to_gtm"):
            return "gtm_brief"
        return "drafter"

    # Assemble graph edges (drafter -> detector -> check -> router)
    workflow.add_edge(START, "plan")
    workflow.add_conditional_edges("plan", route_after_node("search"), ["search", END])
    workflow.add_conditional_edges("search", route_after_node("finder"), ["finder", END])
    workflow.add_conditional_edges("finder", route_after_node("retrieve"), ["retrieve", END])
    workflow.add_conditional_edges("retrieve", route_after_node("gtm_brief"), ["gtm_brief", END])
    workflow.add_conditional_edges("gtm_brief", route_after_node("drafter"), ["drafter", END])
    workflow.add_conditional_edges("drafter", route_after_node("detector"), ["detector", END])
    workflow.add_conditional_edges("detector", route_after_node("check"), ["check", END])
    workflow.add_conditional_edges("check", route_after_node("router"), ["router", END])
    workflow.add_conditional_edges("router", route_after_router, ["drafter", "gtm_brief", "post_loop", END])
    workflow.add_edge("post_loop", END)

    return workflow.compile()


def _emit_events_for_node(
    node_name: str,
    update: Dict[str, Any],
    state: Dict[str, Any],
    emitter: Any,
    prev_best_score: int,
) -> int:
    """Translate a LangGraph node update into public timeline events via RunEventEmitter."""
    if emitter is None or not isinstance(update, dict):
        return prev_best_score

    round_num = int(state.get("current_round", state.get("round", 0)) or 0) + 1

    if node_name == "plan":
        emitter.emit_agent_completed("finder", "Prepared search queries.")
    elif node_name == "search":
        cands = update.get("candidates") or []
        emitter.emit_agent_completed("finder", f"Found {len(cands)} candidate articles.")
    elif node_name == "finder":
        topic_label = update.get("topic_label") or state.get("topic_label") or "Selected topic"
        key_facts = update.get("key_facts") or []
        emitter.emit_topic_chosen(topic_label, key_facts)
        emitter.emit_agent_started("gtm", "Choosing the opening style and structure.", round_num)
    elif node_name == "gtm_brief":
        hook_style = update.get("hook_style") or "observation"
        emitter.emit_hook_chosen(hook_style)
        emitter.emit_agent_started("drafter", f"Writing round {round_num} draft.", round_num)
    elif node_name == "drafter":
        draft_dict = update.get("draft") or {}
        if draft_dict.get("post_text"):
            emitter.emit_draft_ready(round_num, draft_dict["post_text"])
            emitter.emit_agent_started("detector", "Checking writing quality.", round_num)
    elif node_name == "detector":
        det = update.get("detection_result") or {}
        ai_score = int(det.get("final_score", 0) or 0)
        emitter.emit_check_result(round_num, ai_score)
    elif node_name == "router":
        new_best = int(update.get("best_clean_score", prev_best_score) or -1)
        if new_best > prev_best_score and update.get("best_clean_draft") is not None:
            prev_best_score = new_best
            emitter.emit_best_updated(round_num)

        if not update.get("is_loop_terminal"):
            issue_codes = state.get("last_issue_codes") or []
            if issue_codes:
                emitter.emit_revision_notes(round_num, issue_codes)
            next_round = int(update.get("current_round", round_num) or 0) + 1
            if update.get("switch_to_gtm"):
                emitter.emit_agent_started("gtm", "Trying a different topic angle.", next_round)
            else:
                emitter.emit_agent_started("drafter", f"Refining draft in round {next_round}.", next_round)
    elif node_name == "post_loop":
        if update.get("status") == "succeeded" and update.get("draft"):
            rounds_used = max(1, len(state.get("rounds_history", [])))
            ai_score = int(update.get("ai_score", 0) or 0)
            emitter.emit_run_completed(update["draft"], ai_score, rounds_used)
        elif update.get("error_code"):
            emitter.emit_run_failed(PLAIN_TECH_ERROR_MESSAGE)

    return prev_best_score


def extract_best_draft(state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Return the best available draft dict from a pipeline state."""
    return (
        state.get("best_clean_draft")
        or state.get("draft")
        or state.get("best_draft")
        or state.get("best_raw_draft")
    )


def _run_final_gate_on_recovered_state(
    merged_state: Dict[str, Any],
    models: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run the single mandatory gate on any recovered draft that bypassed post_loop_node."""
    from app.services.candidate_evaluator import enforce_final_post_gate

    best = merged_state.get("best_clean_draft") or merged_state.get("best_draft") or merged_state.get("draft")
    if not best:
        return merged_state

    models_dict = models or {}
    fast_model = models_dict.get("fast") or models_dict.get("main") or create_chat_model(settings.LLM_MODEL_FAST, temperature=0.0)
    drafter_model = models_dict.get("drafter") or models_dict.get("main") or create_chat_model(settings.LLM_MODEL, temperature=0.7)

    cust = merged_state.get("customization") or {}
    uctx = merged_state.get("user_context") or {}
    counters = dict(merged_state.get("counters") or {})
    whitelist_words = (cust.get("guidance") or {}).get("vocabulary_preferred") if not cust.get("is_empty", True) else None

    gate_ctx = {
        "profile": merged_state.get("profile") or {},
        "key_facts": merged_state.get("key_facts") or [],
        "sources": (merged_state.get("candidates") or [])[:3],
        "topic_title": merged_state.get("topic_title") or "",
        "topic_label": merged_state.get("topic_label") or "",
        "topic_hint": merged_state.get("topic_hint"),
        "history": merged_state.get("history") or [],
        "recent_captions": merged_state.get("recent_captions") or [],
        "policy": merged_state.get("policy"),
        "custom_instructions": uctx.get("custom_instructions") or "",
        "scoped_rules": uctx.get("scoped_rules") or [],
        "business_facts_text": uctx.get("business_facts_text") or "",
        "business_facts": (cust.get("guidance") or {}).get("business_facts") or [],
        "whitelist_words": whitelist_words,
    }

    def _gate_rewrite(cur_draft: Dict[str, Any], failures: List[str]) -> Dict[str, Any]:
        rw = rewrite_post_spans(
            previous_draft=cur_draft,
            findings=[],
            check_failures=failures,
            gtm_brief=merged_state.get("gtm_brief") or {},
            sources=(merged_state.get("candidates") or [])[:3],
            profile=merged_state.get("profile") or {},
            model=drafter_model,
            topic_label=merged_state.get("topic_label") or "",
            angle=merged_state.get("angle") or "",
            key_facts=merged_state.get("key_facts") or [],
            hook_text=merged_state.get("hook_text") or "",
            policy=merged_state.get("policy"),
            custom_instructions=uctx.get("custom_instructions") or "",
            playbook_rules=uctx.get("playbook_rules_text") or "",
            business_facts=uctx.get("business_facts_text") or "",
            previous_posts_voice=uctx.get("previous_posts_voice_text") or "",
            post_type=merged_state.get("post_type") or "technical_explainer",
            topic_hint=merged_state.get("topic_hint"),
        )
        return rw.model_dump()

    gate_res = enforce_final_post_gate(
        draft=best,
        context=gate_ctx,
        judge_model=fast_model,
        rewrite_fn=_gate_rewrite,
        max_rounds=MAX_ROUNDS,
        llm_calls_used=counters.get("llm_calls", 0),
        max_llm_calls=settings.MAX_LLM_CALLS_PER_RUN,
    )
    counters["llm_calls"] = gate_res["llm_calls_used"]
    merged_state["counters"] = counters
    merged_state["draft"] = gate_res["draft"]
    merged_state["best_draft"] = gate_res["draft"]
    merged_state["best_clean_draft"] = gate_res["draft"]
    merged_state["gate_checked"] = True
    it = dict(merged_state.get("internal_trace") or {})
    it["hard_check_fallback"] = bool(not gate_res["passed"] or it.get("hard_check_fallback", False))
    it["failed_hard_checks"] = list(gate_res["failures"] or it.get("failed_hard_checks") or [])
    it["gate_checked"] = True
    merged_state["internal_trace"] = it
    return merged_state


def execute_pipeline(
    user_id: str,
    profile_dict: Dict[str, Any],
    history: List[Dict[str, Any]],
    search_tool: Optional[Any] = None,
    models: Optional[Dict[str, Any]] = None,
    step_callback: Optional[Callable[[str, int, Dict[str, Any]], None]] = None,
    topic_hint: Optional[str] = None,
    is_manual: bool = False,
    run_id: Optional[str] = None,
    event_emitter: Optional[Any] = None,
    use_customization: bool = True,
    entry_point: Optional[str] = None,
) -> Dict[str, Any]:
    """Single unified entrypoint for both daily content generation runs and playground runs."""
    import uuid
    pipeline_start_t = time.perf_counter()
    thread_id = f"manual_{user_id}_{run_id or uuid.uuid4()}" if is_manual else f"scheduled_{user_id}_{uuid.uuid4()}"

    # Ensure profile_dict has full personalized content profile fields
    if not profile_dict or not profile_dict.get("goals"):
        try:
            cached_profile = get_content_profile(user_id=user_id)
            merged_profile = dict(cached_profile)
            merged_profile.update({k: v for k, v in (profile_dict or {}).items() if v is not None})
            profile_dict = merged_profile
        except Exception as exc:
            logger.warning(f"Could not load content profile for user {user_id}: {exc}")

    # Sanitize brand_name: treat blank, "ai", or "autopulse" as "not provided"
    profile_dict = dict(profile_dict or {})
    raw_brand = str(profile_dict.get("brand_name") or "").strip()
    if not raw_brand or raw_brand.lower() in {"ai", "autopulse"}:
        profile_dict["brand_name"] = "not provided"

    # Load unified user context (compiled CustomizationContext + profile + scoped rules + history)
    customization_dict: Dict[str, Any] = {"is_empty": True}
    policy_dict: Optional[Dict[str, Any]] = None
    user_context_dict: Dict[str, Any] = {}
    post_type: str = "technical_explainer"
    if use_customization:
        try:
            from app.services.customization.context import build_user_context

            user_context_dict = build_user_context(
                user_id=user_id,
                history=history,
                profile_override=profile_dict,
            )
            post_type = user_context_dict.get("post_type") or "technical_explainer"
            customization_dict = user_context_dict.get("customization") or {"is_empty": True}
            if not customization_dict.get("is_empty", True):
                policy_dict = user_context_dict.get("policy")
                guidance = customization_dict.get("guidance") or {}
                profile_dict = dict(profile_dict or {})
                inc = list(profile_dict.get("topics_include") or [])
                avd = list(profile_dict.get("topics_avoid") or [])
                for t in guidance.get("topics_include_extra") or []:
                    if t not in inc:
                        inc.append(t)
                for t in guidance.get("topics_avoid_extra") or []:
                    if t not in avd:
                        avd.append(t)
                profile_dict["topics_include"] = inc
                profile_dict["topics_avoid"] = avd
        except Exception as exc:
            logger.warning(f"Could not build user context for user {user_id}: {exc}")

    recent_titles = [p.get("topic_title") for p in history if p.get("topic_title")]
    recent_captions = [p.get("caption_preview", "") for p in history if p.get("caption_preview")]

    ceiling_seconds = getattr(settings, "RUN_SAFETY_CEILING_SECONDS", 1200)
    run_deadline = time.time() + float(ceiling_seconds)
    time_budget_deadline = time.time() + float(TIME_BUDGET_SECONDS)

    initial_state: PipelineState = {
        "user_id": user_id,
        "is_manual": is_manual,
        "run_id": run_id,
        "thread_id": thread_id,
        "run_deadline": run_deadline,
        "time_budget_deadline": time_budget_deadline,
        "profile": profile_dict,
        "history": history,
        "recent_titles": recent_titles,
        "recent_captions": recent_captions,
        "topic_hint": topic_hint,
        "counters": {"search_calls": 0, "llm_calls": 0, "tokens_in": 0, "tokens_out": 0},
        "seconds_per_node": {},
        "round": 0,
        "current_round": 0,
        "current_topic_index": 0,
        "max_topics": getattr(settings, "MAX_TOPICS_PER_RUN", 4),
        "max_rewrites": MAX_ROUNDS,
        "best_draft": None,
        "best_clean_draft": None,
        "best_clean_score": -1,
        "best_clean_slop": 999,
        "best_clean_round": 0,
        "best_raw_draft": None,
        "best_raw_eval": None,
        "best_failing_gates": [],
        "consecutive_same_gate_failures": 0,
        "last_failing_gate": None,
        "topic_candidates": [],
        "strike_count": 0,
        "rounds_history": [],
        "candidates_log": [],
        "last_issue_codes": [],
        "last_critique": "",
        "repaired_once": False,
        "topic_retry_count": 0,
        "cancelled": False,
        "use_customization": use_customization,
        "post_type": post_type,
        "user_context": user_context_dict,
        "customization": customization_dict,
        "policy": policy_dict,
        "retrieved_context": None,
        "best_score": 999,
    }

    if event_emitter is not None:
        event_emitter.emit_run_started()

    from app.services.quota import RunBudgetExceeded
    from app.services.usage_logger import aggregate_run_usage, usage_logging_context
    from app.services.writing_flow import run_writing_flow
    import threading

    global _PIPELINE_SEMAPHORE
    if _PIPELINE_SEMAPHORE is None:
        _PIPELINE_SEMAPHORE = threading.BoundedSemaphore(max(1, int(getattr(settings, "MAX_CONCURRENT_RUNS", 3))))

    # Enforce docs_token_limit == 0 gate: strip uploaded documents (keep custom_instructions)
    try:
        from app.db.session import SessionLocal
        from app.services.entitlements import get_entitlements
        with SessionLocal() as ent_db:
            ent = get_entitlements(ent_db, user_id)
            if ent["plan_id"] != "internal" and (ent["features"].get("docs_token_limit") or 0) == 0:
                if isinstance(user_context_dict, dict):
                    user_context_dict["playbook_rules_text"] = ""
                    user_context_dict["business_facts_text"] = ""
                    user_context_dict["previous_posts_voice_text"] = ""
                    user_context_dict["scoped_rules"] = []
                customization_dict = {"is_empty": True}
                policy_dict = None
                initial_state["user_context"] = user_context_dict
                initial_state["customization"] = customization_dict
                initial_state["policy"] = None
    except Exception as exc:
        logger.debug(f"Could not check docs_token_limit in execute_pipeline: {exc}")

    merged_state: Dict[str, Any] = dict(initial_state)
    last_node = "brief"
    run_kind = "playground" if is_manual else "scheduled"
    models_dict = models or {}

    try:
        with _PIPELINE_SEMAPHORE:
            with usage_logging_context(run_id=run_id, user_id=user_id, kind=run_kind):
                flow_result = run_writing_flow(
                    user_id=user_id,
                    profile=profile_dict,
                    user_context=user_context_dict,
                    history=history,
                    topic_hint=topic_hint,
                    policy=policy_dict,
                    fast_model=models_dict.get("fast") or models_dict.get("main"),
                    main_model=models_dict.get("main"),
                    drafter_model=models_dict.get("drafter") or models_dict.get("main"),
                    detector_model=models_dict.get("detector") or models_dict.get("main"),
                    step_callback=step_callback,
                    event_emitter=event_emitter,
                    run_id=run_id,
                    search_tool=search_tool,
                )
                merged_state.update(flow_result)
                last_node = str(flow_result.get("failed_stage") or flow_result.get("status") or "succeeded")
    except RunBudgetExceeded as budget_exc:
        logger.warning(f"Pipeline budget stop for run {run_id}: {budget_exc.reason}")
        merged_state["status"] = "failed_error"
        merged_state["error_code"] = budget_exc.reason
        merged_state["error_node"] = last_node
        merged_state["failed_stage"] = last_node
        merged_state["real_error"] = str(budget_exc)
        merged_state["error_detail"] = PLAIN_TECH_ERROR_MESSAGE
        merged_state["draft"] = None
        merged_state["best_draft"] = None
        if event_emitter is not None:
            event_emitter.emit_run_failed(PLAIN_TECH_ERROR_MESSAGE)
    except Exception as exc:
        logger.error(f"Pipeline execution error for run {run_id}: {exc}", exc_info=True)
        from app.services.run_errors import ERROR_CATEGORY_TEMPORARY_PROBLEM, MSG_TEMPORARY_PROBLEM
        merged_state["status"] = "failed_error"
        merged_state["error_code"] = "pipeline_error"
        merged_state["error_category"] = ERROR_CATEGORY_TEMPORARY_PROBLEM
        merged_state["error_node"] = last_node
        merged_state["failed_stage"] = last_node
        merged_state["real_error"] = f"{type(exc).__name__}: {str(exc)[:800]}"
        merged_state["error_detail"] = MSG_TEMPORARY_PROBLEM
        merged_state["draft"] = None
        merged_state["best_draft"] = None
        if event_emitter is not None:
            event_emitter.emit_run_failed(MSG_TEMPORARY_PROBLEM)

    # Populate counters from llm_call_log for this run_id when DB logging is active
    if run_id:
        try:
            from app.db.session import SessionLocal
            with SessionLocal() as usage_db:
                agg = aggregate_run_usage(usage_db, run_id)
                if agg["llm_calls"] > 0 or agg["search_calls"] > 0:
                    merged_state["counters"] = agg
        except Exception as exc:
            logger.warning(f"Failed to aggregate llm_call_log for run {run_id}: {exc}")

    merged_state["last_node"] = last_node

    # Post-gate image selection and generation; writing-flow rounds remain unchanged.
    if (
        merged_state.get("status") in (None, "succeeded", "completed")
        and isinstance(merged_state.get("draft"), dict)
        and (merged_state["draft"].get("post_text") or "").strip()
    ):
        import re as _re
        from pathlib import Path as _Path
        from app.services.format_selector import (
            FormatDecisionResult,
            decide_author_photo_mode,
            decide_character_media_format,
            decide_post_and_media_format,
            inspect_character_intent,
            load_user_feedback_stats,
        )
        from app.services.image_gen import generate_post_image
        from app.services.image_gen.brand_kit import get_brand_kit
        from app.services.image_gen.config import get_openai_api_key, is_image_live
        from app.services.image_gen.content_extractor import (
            classify_character_need,
            describe_character_scene,
        )
        from app.services.image import store_generated_image, store_profile_card_image
        from app.services.storage import get_storage_backend

        img_post_id = str(run_id or uuid.uuid4())
        safe_uid = _re.sub(r"[^a-zA-Z0-9_-]", "_", str(user_id))[:48]
        safe_pid = _re.sub(r"[^a-zA-Z0-9_-]", "_", img_post_id)[:48]
        image_url: Optional[str] = None
        image_status = "skipped"
        image_cost_usd = 0.0
        brand_warning: Optional[Dict[str, Any]] = None
        generated_image: Optional[Dict[str, Any]] = None
        image_fallback_reason: Optional[str] = None
        post_text = str(merged_state["draft"].get("post_text") or "")
        chosen = merged_state.get("chosen") or {}
        topic_label = str(
            merged_state.get("topic_label")
            or merged_state.get("topic_title")
            or chosen.get("title")
            or ""
        )
        category = str(merged_state.get("post_type") or post_type or "")
        prompt_signals = inspect_character_intent(topic_hint or "", post_text, category)
        classifier_result: Optional[Dict[str, Any]] = None
        classifier_failed = False

        character_classification_available = bool(
            getattr(settings, "ENABLE_IMAGES", True)
            and settings.AUTO_IMAGE_ENABLED
            and settings.AI_IMAGE_ENABLED
            and is_image_live()
            and get_openai_api_key()
        )
        if (
            character_classification_available
            and
            prompt_signals["hard_intent"] is None
            and prompt_signals["content_signal"] == "ambiguous"
            and not prompt_signals["named_identity_reference"]
        ):
            try:
                classifier_result = classify_character_need(
                    user_prompt=topic_hint or "",
                    post_text=post_text,
                    category=category,
                    run_id=run_id,
                    text_model=models_dict.get("fast") or models_dict.get("main"),
                )
            except Exception as classifier_exc:
                logger.warning(
                    f"Character image classifier failed for run {run_id}: {type(classifier_exc).__name__}"
                )
                classifier_failed = True

        feedback_stats: Optional[Dict[str, Any]] = None
        try:
            from app.db.session import SessionLocal

            with SessionLocal() as decision_db:
                feedback_stats = load_user_feedback_stats(decision_db, user_id)
        except Exception as feedback_exc:
            logger.warning(
                f"Format feedback lookup failed for run {run_id}: {type(feedback_exc).__name__}"
            )

        selector_decision = decide_post_and_media_format(
            user_id=user_id,
            topic_label=topic_label,
            angle=str(merged_state.get("angle") or ""),
            key_facts=merged_state.get("key_facts"),
            post_type=category or "technical_explainer",
            finder_suggested_format=merged_state.get("finder_suggested_format"),
            history=history,
            auto_image_enabled=bool(settings.AUTO_IMAGE_ENABLED),
            ai_image_enabled=bool(settings.AI_IMAGE_ENABLED),
            openai_api_key_present=bool(get_openai_api_key()),
            feedback_stats=feedback_stats,
            is_manual=is_manual,
        )
        image_decision = decide_character_media_format(
            user_prompt=topic_hint or "",
            post_text=post_text,
            category=category,
            classifier_result=classifier_result,
            classifier_failed=classifier_failed,
            images_enabled=bool(getattr(settings, "ENABLE_IMAGES", True)),
            auto_image_enabled=bool(settings.AUTO_IMAGE_ENABLED),
            ai_image_enabled=bool(settings.AI_IMAGE_ENABLED and get_openai_api_key()),
            image_live=is_image_live(),
            history=history,
        )
        media_format = image_decision["media_format"]
        format_decision = FormatDecisionResult(
            post_format=selector_decision.post_format,
            media_format=media_format,
            candidate_scores=selector_decision.candidate_scores,
            context_features={
                **selector_decision.context_features,
                "scored_media_format": selector_decision.media_format,
                "image_intent": {
                    **image_decision["signals"],
                    "reason": image_decision["reason"],
                    "confidence": image_decision["confidence"],
                },
            },
            exploration_flag=False,
            algorithm_version=selector_decision.algorithm_version,
        )
        merged_state["post_format"] = format_decision.post_format
        merged_state["media_format"] = media_format
        merged_state["format_decision"] = {
            "post_format": format_decision.post_format,
            "media_format": media_format,
            "chosen_media_format_final": media_format,
            "candidate_scores": format_decision.candidate_scores,
            "context_features": format_decision.context_features,
            "exploration_flag": format_decision.exploration_flag,
            "algorithm_version": format_decision.algorithm_version,
        }

        # Author-photo mode: when the post is about the signed-in user and they
        # enabled photo use with recorded consent, composite the real photo locally.
        try:
            profile_brand_kit = get_brand_kit(user_id)
        except Exception as kit_exc:
            logger.warning(
                f"Brand kit lookup failed for profile photo decision on run {run_id}: {type(kit_exc).__name__}"
            )
            profile_brand_kit = {}

        author_photo_decision = decide_author_photo_mode(
            user_prompt=topic_hint or "",
            post_text=post_text,
            has_photo=bool(profile_brand_kit.get("profile_photo_path")),
            use_photo_enabled=bool(profile_brand_kit.get("use_profile_photo_in_posts")),
            consent_confirmed=bool(profile_brand_kit.get("profile_photo_consent_at")),
        )
        format_decision.context_features["author_photo"] = {
            "mode": "none",
            "reason": author_photo_decision["reason"],
            "confidence": author_photo_decision["confidence"],
            "signals": author_photo_decision["signals"],
        }

        photo_images_enabled = bool(getattr(settings, "ENABLE_IMAGES", True)) and bool(settings.AUTO_IMAGE_ENABLED)
        if author_photo_decision.get("use_photo") and photo_images_enabled:
            try:
                from app.services.image_gen.profile_card import render_profile_card

                raw_hook = ""
                draft_for_headline = (merged_state.get("draft") or {}).get("post_text") or post_text or ""
                for line in str(draft_for_headline).splitlines():
                    line = line.strip().lstrip("#").strip()
                    if line:
                        raw_hook = line
                        break
                from app.services.image_gen.profile_card import sanitize_profile_headline
                profile_headline = sanitize_profile_headline(
                    str(chosen.get("title") or "").strip()
                    or topic_label
                    or raw_hook
                    or "My story"
                ) or sanitize_profile_headline(raw_hook) or "My story"

                photo_source = profile_brand_kit["profile_photo_path"]
                photo_source_bytes = _Path(str(photo_source)).read_bytes()
                photo_mode_used = "real_cutout"
                requested_mode = str(profile_brand_kit.get("profile_photo_mode") or "real_cutout")
                character_key = profile_brand_kit.get("profile_photo_character_key")
                scene_key = profile_brand_kit.get("profile_photo_scene_key")
                if requested_mode == "ai_scene" and scene_key and profile_brand_kit.get("profile_photo_scene_consent_at"):
                    try:
                        scene_bytes = get_storage_backend().get(str(scene_key))
                        if scene_bytes:
                            photo_source = scene_bytes
                            photo_source_bytes = scene_bytes
                            photo_mode_used = "ai_scene"
                    except Exception as scene_load_exc:
                        logger.warning(f"Profile scene load failed for run {run_id}: {type(scene_load_exc).__name__}")
                elif requested_mode == "character_avatar" and character_key:
                    try:
                        character_bytes = get_storage_backend().get(str(character_key))
                        if character_bytes:
                            photo_source = character_bytes
                            photo_source_bytes = character_bytes
                            photo_mode_used = "character_avatar"
                    except Exception as char_load_exc:
                        logger.warning(f"Character avatar load failed for run {run_id}: {type(char_load_exc).__name__}")

                feature_rows = []
                for kf in (merged_state.get("key_facts") or [])[:4]:
                    val = (kf.get("fact") if isinstance(kf, dict) else str(kf)) or ""
                    val = str(val).strip()
                    if val:
                        feature_rows.append(val[:28])

                profile_png = render_profile_card(
                    headline=profile_headline,
                    brand_kit=profile_brand_kit,
                    photo_path=photo_source,
                    preset="linkedin_4x5",
                    photo_mode=photo_mode_used,
                    feature_rows=feature_rows,
                )
                generated_image = store_profile_card_image(
                    png_bytes=profile_png,
                    photo_bytes=photo_source_bytes,
                    user_id=user_id,
                    generation_id=img_post_id,
                    brand_kit=profile_brand_kit,
                    headline=profile_headline,
                    preset="linkedin_4x5",
                    alt_text=f"Profile card: {profile_headline}",
                )
                generated_image["photo_mode"] = photo_mode_used
                if photo_mode_used == "character_avatar":
                    generated_image["character_key"] = character_key
                    generated_image["character_style"] = profile_brand_kit.get("profile_photo_character_style")
                    generated_image["character_version"] = profile_brand_kit.get("profile_photo_character_version")
                if photo_mode_used == "ai_scene":
                    generated_image["scene_key"] = scene_key
                    generated_image["scene_style"] = profile_brand_kit.get("profile_photo_scene_style")
                    generated_image["scene_version"] = profile_brand_kit.get("profile_photo_scene_version")
                    generated_image["face_box"] = profile_brand_kit.get("profile_photo_scene_face_box")
                media_format = "branded_card"
                image_status = "profile_card"
                image_cost_usd = 0.0
                brand_warning = profile_brand_kit.get("brand_warning")
                storage = get_storage_backend()
                image_url = storage.presigned_get(
                    generated_image["storage_key"], expires_in=86400
                ) or f"/posts/generated-image/{safe_uid}/{_Path(generated_image['storage_key']).name}"
                image_decision["media_format"] = media_format
                image_decision["reason"] = f"profile_photo:{author_photo_decision['reason']}"
                format_decision.context_features["author_photo"]["mode"] = "profile_card"
            except Exception as photo_exc:
                logger.warning(
                    f"[IMAGE GEN] Profile card failed for run {run_id}: {type(photo_exc).__name__}"
                )
                generated_image = None

        if generated_image is None and media_format in ("ai_image", "branded_card"):
            template = "character" if media_format == "ai_image" else "text_card"
            character_description: Optional[str] = None
            if template == "character":
                character_description = describe_character_scene(
                    post_text=post_text,
                    headline=topic_label,
                    category=category,
                    user_direction=topic_hint or "",
                    run_id=run_id,
                    text_model=models_dict.get("fast") or models_dict.get("main"),
                )
            try:
                img_res = run_call_with_timeout(
                    generate_post_image,
                    kwargs={
                        "post_text": post_text,
                        "user_id": user_id,
                        "post_id": img_post_id,
                        "template": template,
                        "headline": topic_label,
                        "character_description": character_description if template == "character" else None,
                    },
                    timeout_seconds=60.0,
                )
                image_status = str(img_res.get("status") or "failed")
                image_cost_usd = float(img_res.get("cost_usd") or 0.0)
                brand_warning = img_res.get("brand_warning")
                img_path_str = img_res.get("image_path")
                used_character_fallback = media_format == "ai_image" and (
                    image_status != "ok" or bool(img_res.get("used_fallback_layout"))
                )

                if used_character_fallback:
                    image_fallback_reason = str(
                        img_res.get("failure_reason") or "character_generation_failed"
                    )
                    media_format = "branded_card"
                    image_decision["media_format"] = media_format
                    image_decision["reason"] = f"character_generation_fallback:{image_fallback_reason}"

                if img_path_str and _Path(img_path_str).exists():
                    generated_image = store_generated_image(
                        image_path=img_path_str,
                        user_id=user_id,
                        generation_id=img_post_id,
                        media_format=media_format,
                        alt_text=str(img_res.get("alt_text") or f"Branded post card: {topic_label}"),
                        character_description=(
                            character_description if media_format == "ai_image" else None
                        ),
                    )
                    storage = get_storage_backend()
                    image_url = storage.presigned_get(
                        generated_image["storage_key"], expires_in=86400
                    ) or f"/posts/generated-image/{safe_uid}/{_Path(generated_image['storage_key']).name}"
                elif media_format == "ai_image":
                    raise RuntimeError("Character generation returned no image")
                else:
                    image_fallback_reason = "branded_card_generation_failed"
                    media_format = "text_only"
                    image_decision["media_format"] = media_format
                    image_decision["reason"] = image_fallback_reason
            except Exception as img_exc:
                logger.warning(
                    f"[IMAGE GEN] Post-gate image step failed for run {run_id}: {type(img_exc).__name__}"
                )
                image_fallback_reason = image_fallback_reason or "image_generation_failed"
                image_status = "failed"
                image_url = None
                if media_format == "ai_image":
                    media_format = "branded_card"
                    image_decision["media_format"] = media_format
                    image_decision["reason"] = "character_generation_fallback:image_generation_failed"
                    try:
                        card_res = run_call_with_timeout(
                            generate_post_image,
                            kwargs={
                                "post_text": post_text,
                                "user_id": user_id,
                                "post_id": img_post_id,
                                "template": "text_card",
                                "headline": topic_label,
                            },
                            timeout_seconds=30.0,
                        )
                        card_path = card_res.get("image_path")
                        if card_path and _Path(card_path).exists():
                            generated_image = store_generated_image(
                                image_path=card_path,
                                user_id=user_id,
                                generation_id=img_post_id,
                                media_format="branded_card",
                                alt_text=str(card_res.get("alt_text") or f"Branded post card: {topic_label}"),
                            )
                            image_status = str(card_res.get("status") or "fallback_layout")
                            storage = get_storage_backend()
                            image_url = storage.presigned_get(
                                generated_image["storage_key"], expires_in=86400
                            ) or f"/posts/generated-image/{safe_uid}/{_Path(generated_image['storage_key']).name}"
                    except Exception as card_exc:
                        logger.error(
                            f"[IMAGE GEN] Branded-card fallback failed for run {run_id}: {type(card_exc).__name__}"
                        )
                        media_format = "text_only"
                        image_decision["media_format"] = media_format
                        image_decision["reason"] = "branded_card_generation_failed"
                elif media_format == "branded_card":
                    media_format = "text_only"
                    image_decision["media_format"] = media_format
                    image_decision["reason"] = "branded_card_generation_failed"
                if not brand_warning:
                    try:
                        brand_warning = get_brand_kit(user_id).get("brand_warning")
                    except Exception as brand_exc:
                        logger.warning(
                            f"Brand warning lookup failed for run {run_id}: {type(brand_exc).__name__}"
                        )

        format_decision.media_format = media_format
        format_decision.context_features["image_intent"]["reason"] = image_decision["reason"]
        merged_state["media_format"] = media_format
        merged_state["format_decision"]["media_format"] = media_format
        merged_state["format_decision"]["chosen_media_format_final"] = media_format
        merged_state["format_decision"]["context_features"] = format_decision.context_features
        merged_state["image_fallback_reason"] = image_fallback_reason
        merged_state["generated_image"] = generated_image

        merged_state["image_url"] = image_url
        merged_state["image_status"] = image_status
        merged_state["cost_usd"] = image_cost_usd
        merged_state["brand_warning"] = brand_warning
        updated_draft = dict(merged_state["draft"])
        updated_draft["image_url"] = image_url
        updated_draft["image_status"] = image_status
        updated_draft["cost_usd"] = image_cost_usd
        updated_draft["brand_warning"] = brand_warning
        merged_state["draft"] = updated_draft
        if isinstance(merged_state.get("best_draft"), dict):
            merged_state["best_draft"] = dict(updated_draft)
        if isinstance(merged_state.get("best_clean_draft"), dict):
            merged_state["best_clean_draft"] = dict(updated_draft)

    # Record event write overhead into internal_trace if present
    if event_emitter is not None:
        event_emitter.flush()
        it = dict(merged_state.get("internal_trace") or {})
        it["event_write_ms"] = round(event_emitter.total_write_ms, 2)
        it["events_emitted"] = event_emitter.events_emitted
        it["event_flushes"] = event_emitter.flush_count
        merged_state["internal_trace"] = it

    final_state = merged_state
    chosen = final_state.get("chosen") or {}
    finder_out = final_state.get("finder_output") or {}
    chosen_topic = finder_out.get("topic_label") or finder_out.get("topic") or chosen.get("title") or "Unknown"
    chosen_hook_style = final_state.get("hook_style") or final_state.get("hook_type") or "Unknown"
    final_counters = final_state.get("counters", {})
    pipeline_duration = round(time.perf_counter() - pipeline_start_t, 2)

    run_type_label = "manual" if is_manual else "scheduled"
    cache_search_label = "BYPASS" if is_manual else "MISS"
    cache_layers_str = f"endpoint: MISS, search: {cache_search_label}, finder: MISS, gtm: MISS, drafter: MISS, detector: MISS"

    final_status = final_state.get("status") or ("failed_error" if final_state.get("error_code") else "completed")
    final_state["status"] = final_status
    final_reason = final_state.get("error_detail") or final_state.get("exit_reason") or "completed"

    # Last-resort deterministic emoji stripping when policy forbids emojis
    final_policy = final_state.get("policy") or {}
    if final_policy.get("emoji_policy", "none") == "none":
        from app.services.checks import strip_emojis

        for draft_key in ("best_clean_draft", "draft", "best_draft", "best_raw_draft"):
            d = final_state.get(draft_key)
            if isinstance(d, dict):
                updated_d = dict(d)
                for text_key in ("post_text", "first_comment", "image_headline"):
                    if isinstance(updated_d.get(text_key), str) and updated_d[text_key]:
                        updated_d[text_key] = strip_emojis(updated_d[text_key])
                final_state[draft_key] = updated_d

    logger.info(
        f"[PIPELINE RUN] run_id={run_id or 'none'} | user_id={user_id} | run_type={run_type_label} | "
        f"cache_layers={{{cache_layers_str}}} | "
        f"chosen_topic='{chosen_topic}' | chosen_hook_style='{chosen_hook_style}' | "
        f"rewrite_rounds={final_state.get('round', 0)} | duration={pipeline_duration:.2f}s | "
        f"llm_calls={final_counters.get('llm_calls', 0)} | search_calls={final_counters.get('search_calls', 0)} | "
        f"tokens_in={final_counters.get('tokens_in', 0)} | tokens_out={final_counters.get('tokens_out', 0)}"
    )
    import json as _json

    logger.info(
        _json.dumps(
            {
                "event": "generation_run",
                "run_id": run_id or "none",
                "user_id": user_id,
                "entry_point": entry_point or run_type_label,
                "status": final_status,
                "failed_stage": final_state.get("failed_stage"),
                "error_category": final_state.get("error_category"),
                "rounds": final_state.get("round", 0),
                "duration": pipeline_duration,
                "real_error": final_state.get("real_error"),
            }
        )
    )
    logger.info(
        f"[PIPELINE RUN END] run_id={run_id or 'none'} | user_id={user_id} | status={final_status} | "
        f"total_time={pipeline_duration:.2f}s | reason='{final_reason}'"
    )

    return final_state
