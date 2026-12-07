"""Unified, resilient LLM call wrapper with retry, circuit breaker, JSON repair, and Groq fallback."""

from collections import deque
import concurrent.futures
import contextvars
import json
import logging
import os
import random
import re
import threading
import time
from typing import Any, Deque, Dict, List, Optional, Tuple, Type, Union
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel

from app.core.config import settings
from app.services.usage_logger import log_llm_call_detailed

logger = logging.getLogger(__name__)

_GROQ_MISSING_WARNED = False
_PRIMARY_CACHE: Dict[Tuple[str, float], Any] = {}
_PRIMARY_CACHE_LOCK = threading.Lock()


class PrimaryCircuitBreaker:
    """Skip primary model for cooldown_seconds after threshold failures within window_seconds."""

    def __init__(self, threshold: int = 3, window_seconds: float = 60.0, cooldown_seconds: float = 300.0):
        self.threshold = threshold
        self.window_seconds = window_seconds
        self.cooldown_seconds = cooldown_seconds
        self._failures: Deque[float] = deque()
        self._open_until: float = 0.0
        self._lock = threading.Lock()

    def is_open(self, now: Optional[float] = None) -> bool:
        t = now if now is not None else time.monotonic()
        with self._lock:
            return t < self._open_until

    def record_failure(self, now: Optional[float] = None) -> bool:
        t = now if now is not None else time.monotonic()
        with self._lock:
            self._failures.append(t)
            cutoff = t - self.window_seconds
            while self._failures and self._failures[0] < cutoff:
                self._failures.popleft()
            if len(self._failures) >= self.threshold:
                self._open_until = t + self.cooldown_seconds
                self._failures.clear()
                logger.warning(
                    f"[CIRCUIT BREAKER] Primary model tripped ({self.threshold} failures in {self.window_seconds:.0f}s); "
                    f"skipping primary for {self.cooldown_seconds:.0f}s."
                )
                return True
            return False

    def record_success(self) -> None:
        with self._lock:
            self._failures.clear()
            self._open_until = 0.0

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
            self._open_until = 0.0


_CIRCUIT_BREAKER = PrimaryCircuitBreaker()


def get_circuit_breaker() -> PrimaryCircuitBreaker:
    return _CIRCUIT_BREAKER


def _get_groq_api_key() -> Optional[str]:
    global _GROQ_MISSING_WARNED
    key = (os.environ.get("GROQ_API_KEY") or getattr(settings, "GROQ_API_KEY", None) or "").strip()
    if not key:
        if not _GROQ_MISSING_WARNED:
            _GROQ_MISSING_WARNED = True
            logger.warning("GROQ_API_KEY is not set; Groq fallback is disabled.")
        return None
    return key


def _role_to_model(role: str) -> Tuple[str, float]:
    r = (role or "main").lower()
    mapping = {
        "fast": (settings.LLM_MODEL_FAST, 0.3),
        "finder": (settings.LLM_MODEL_FINDER, 0.5),
        "gtm": (settings.LLM_MODEL_GTM, 0.5),
        "drafter": (settings.LLM_MODEL_DRAFTER, 0.7),
        "detector": (settings.LLM_MODEL_DETECTOR, 0.0),
        "distiller": (settings.LLM_MODEL_FAST, 0.2),
        "main": (settings.LLM_MODEL, 0.5),
    }
    return mapping.get(r, (settings.LLM_MODEL, 0.5))


def _resolve_provider_and_model(model_name: str) -> Tuple[str, str]:
    provider = settings.LLM_PROVIDER or ""
    clean = model_name
    if ":" in model_name:
        provider, clean = model_name.split(":", 1)
    elif model_name.startswith(("openai/gpt-oss-", "qwen/", "meta-llama/", "llama-")) or model_name == settings.GROQ_FALLBACK_MODEL:
        provider = "groq"
    if provider in {"gemini", "google"} or (not provider and "gemini" in clean.lower()):
        provider = "google_genai"
    return provider or "google_genai", clean


def _get_primary_chat_model(model_name: str, temperature: float) -> Any:
    provider, clean = _resolve_provider_and_model(model_name)
    key = (f"{provider}:{clean}", temperature)
    with _PRIMARY_CACHE_LOCK:
        if key in _PRIMARY_CACHE:
            return _PRIMARY_CACHE[key]
        from langchain.chat_models import init_chat_model
        kwargs: Dict[str, Any] = {"temperature": temperature, "max_retries": 0}
        if settings.LLM_API_KEY:
            kwargs["api_key"] = settings.LLM_API_KEY
        model = init_chat_model(clean, model_provider=provider, **kwargs)
        _PRIMARY_CACHE[key] = model
        return model


def _run_with_timeout(fn, timeout_seconds: float) -> Any:
    ctx = contextvars.copy_context()
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = executor.submit(ctx.run, fn)
    try:
        return future.result(timeout=timeout_seconds)
    except concurrent.futures.TimeoutError as exc:
        executor.shutdown(wait=False, cancel_futures=True)
        raise TimeoutError(f"LLM call timed out after {timeout_seconds}s") from exc
    finally:
        executor.shutdown(wait=False)


def _extract_http_status(exc: Exception) -> Optional[int]:
    for attr in ("status_code", "code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int):
            return val
    resp = getattr(exc, "response", None)
    if resp is not None and isinstance(getattr(resp, "status_code", None), int):
        return resp.status_code
    msg = str(exc)
    m = re.search(r"\b(400|401|403|404|429|500|502|503|504)\b", msg)
    return int(m.group(1)) if m else None


def _extract_retry_after(exc: Exception) -> Optional[float]:
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None) if resp is not None else None
    if headers and hasattr(headers, "get"):
        ra = headers.get("retry-after") or headers.get("Retry-After")
        if ra:
            try:
                return min(15.0, max(0.2, float(ra)))
            except ValueError:
                pass
    m = re.search(r"retry\s+in\s+(\d+(?:\.\d+)?)s", str(exc), re.IGNORECASE)
    if m:
        return min(15.0, max(0.2, float(m.group(1))))
    return None


def _is_bad_request_400(exc: Exception) -> bool:
    code = _extract_http_status(exc)
    if code == 400:
        return True
    msg = str(exc).lower()
    return "invalid_argument" in msg or "bad request" in msg


def _is_retryable_or_fallback_error(exc: Exception) -> bool:
    if _is_bad_request_400(exc):
        return False
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return True
    code = _extract_http_status(exc)
    if code in (404, 429, 500, 502, 503, 504):
        return True
    msg = str(exc).lower()
    markers = (
        "resource_exhausted", "rate limit", "quota", "unavailable", "high demand",
        "timed out", "timeout", "connection", "not found", "model_not_found", "overloaded",
    )
    return any(m in msg for m in markers)


def strip_json_text(raw_text: str) -> str:
    """Strip <think> blocks, markdown code fences, and extra chatter around JSON."""
    text = (raw_text or "").strip()
    text = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.IGNORECASE).strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()
    if not (text.startswith("{") or text.startswith("[")):
        obj_start = text.find("{")
        obj_end = text.rfind("}")
        if obj_start != -1 and obj_end > obj_start:
            text = text[obj_start : obj_end + 1]
    return text.strip()


def _normalize_messages(messages: Union[List[BaseMessage], List[Dict[str, str]], str]) -> List[Dict[str, str]]:
    if isinstance(messages, str):
        return [{"role": "user", "content": messages}]
    out: List[Dict[str, str]] = []
    for m in messages:
        if isinstance(m, dict):
            out.append({"role": m.get("role", "user"), "content": str(m.get("content", ""))})
        elif isinstance(m, SystemMessage):
            out.append({"role": "system", "content": str(m.content)})
        elif isinstance(m, AIMessage):
            out.append({"role": "assistant", "content": str(m.content)})
        else:
            out.append({"role": "user", "content": str(getattr(m, "content", m))})
    return out


def _to_langchain_messages(norm_msgs: List[Dict[str, str]]) -> List[BaseMessage]:
    out: List[BaseMessage] = []
    for m in norm_msgs:
        r = m["role"]
        if r == "system":
            out.append(SystemMessage(content=m["content"]))
        elif r == "assistant":
            out.append(AIMessage(content=m["content"]))
        else:
            out.append(HumanMessage(content=m["content"]))
    return out


def _extract_tokens_from_lc(raw_msg: Any) -> Tuple[int, int]:
    um = getattr(raw_msg, "usage_metadata", None)
    if isinstance(um, dict):
        return int(um.get("input_tokens") or 0), int(um.get("output_tokens") or 0)
    return 0, 0


def _extract_text_from_lc_content(content: Any) -> str:
    """Extract plain text from LangChain AIMessage.content (str or list of content blocks)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                if block.get("type") == "text" or "text" in block:
                    txt = block.get("text")
                    if txt:
                        parts.append(str(txt))
        return "\n".join(parts)
    return str(content or "")


def _invoke_primary_once(
    model_name: str,
    temperature: float,
    norm_msgs: List[Dict[str, str]],
    schema: Optional[Type[BaseModel]],
    max_tokens: Optional[int],
    timeout_s: float,
    primary_client: Optional[Any] = None,
) -> Tuple[Any, int, int]:
    model = primary_client or _get_primary_chat_model(model_name, temperature)
    lc_msgs = _to_langchain_messages(norm_msgs)

    def _call():
        if schema is not None:
            # Append JSON schema instruction so raw JSON fallback parsing also works
            schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False)
            guided = list(lc_msgs)
            guided.append(
                HumanMessage(
                    content=(
                        "Return ONLY valid JSON matching this JSON Schema (no markdown, no extra text):\n"
                        f"{schema_json}"
                    )
                )
            )
            raw = model.invoke(guided)
            content = getattr(raw, "content", raw)
            in_tok, out_tok = _extract_tokens_from_lc(raw)
            return _extract_text_from_lc_content(content), in_tok, out_tok
        raw = model.invoke(lc_msgs)
        content = getattr(raw, "content", raw)
        in_tok, out_tok = _extract_tokens_from_lc(raw)
        return _extract_text_from_lc_content(content), in_tok, out_tok

    return _run_with_timeout(_call, timeout_s)


def _invoke_groq_once(
    norm_msgs: List[Dict[str, str]],
    schema: Optional[Type[BaseModel]],
    max_tokens: Optional[int],
    timeout_s: float,
    groq_client: Optional[Any] = None,
) -> Tuple[str, int, int]:
    groq_key = _get_groq_api_key()
    if groq_client is None and not groq_key:
        raise RuntimeError("GROQ_API_KEY missing; Groq fallback disabled.")

    client = groq_client
    if client is None:
        from openai import OpenAI
        client = OpenAI(api_key=groq_key, base_url="https://api.groq.com/openai/v1")

    msgs = list(norm_msgs)
    kwargs: Dict[str, Any] = {
        "model": settings.GROQ_FALLBACK_MODEL,
        "max_tokens": max_tokens or 4096,
        "temperature": 0.3,
    }
    if settings.GROQ_FALLBACK_MODEL.startswith("openai/gpt-oss-"):
        kwargs["reasoning_effort"] = "low"
    if schema is not None:
        schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False)
        msgs.append(
            {
                "role": "user",
                "content": (
                    "Respond ONLY with a single valid JSON object matching this exact schema "
                    f"(no markdown, no prose):\n{schema_json}"
                ),
            }
        )
        kwargs["response_format"] = {"type": "json_object"}
    kwargs["messages"] = msgs

    def _call():
        try:
            resp = client.chat.completions.create(**kwargs)
        except Exception as exc:
            # Groq reasoning models can return 400 json_validate_failed when thinking hits limit or format;
            # retry once without response_format and parse JSON via strip_json_text.
            if "json_validate_failed" in str(exc) and "response_format" in kwargs:
                logger.warning("Groq json_validate_failed with response_format=json_object; retrying without response_format.")
                retry_kwargs = dict(kwargs)
                retry_kwargs.pop("response_format", None)
                resp = client.chat.completions.create(**retry_kwargs)
            else:
                raise
        content = resp.choices[0].message.content if resp.choices else ""
        usage = getattr(resp, "usage", None)
        in_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
        out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
        return str(content or ""), in_tok, out_tok

    return _run_with_timeout(_call, timeout_s)


def _parse_with_repair(
    raw_text: str,
    schema: Type[BaseModel],
    repair_fn: Any,
) -> BaseModel:
    cleaned = strip_json_text(raw_text)
    if not cleaned:
        raise ValueError("Empty response when JSON was expected")
    try:
        return schema.model_validate_json(cleaned)
    except Exception as first_err:
        # One repair retry on the same model
        repaired_text = repair_fn(str(first_err), raw_text)
        repaired_clean = strip_json_text(repaired_text)
        if not repaired_clean:
            raise ValueError(f"Empty repair response after JSON error: {first_err}") from first_err
        return schema.model_validate_json(repaired_clean)


def call_llm(
    role: str,
    messages: Union[List[BaseMessage], List[Dict[str, str]], str],
    schema: Optional[Type[BaseModel]] = None,
    max_tokens: Optional[int] = None,
    *,
    node: str = "unknown",
    run_id: Optional[str] = None,
    primary_client: Optional[Any] = None,
    groq_client: Optional[Any] = None,
) -> Any:
    """Single safe LLM call wrapper with retries, circuit breaker, JSON repair, and Groq fallback."""
    from app.services.quota import check_run_budgets_before_call
    check_run_budgets_before_call(is_llm=True)

    primary_model, temperature = _role_to_model(role)
    primary_provider, primary_clean = _resolve_provider_and_model(primary_model)
    timeout_s = float(getattr(settings, "LLM_CALL_TIMEOUT_SECONDS", 30.0))
    norm_msgs = _normalize_messages(messages)

    last_err: Optional[Exception] = None
    skip_primary = _CIRCUIT_BREAKER.is_open()

    if not skip_primary:
        # If primary role is configured to a Groq model, invoke Groq directly for primary
        if primary_provider == "groq" and primary_client is None:
            t0 = time.perf_counter()
            try:
                raw_text, in_tok, out_tok = _invoke_groq_once(
                    norm_msgs=norm_msgs,
                    schema=schema,
                    max_tokens=max_tokens,
                    timeout_s=timeout_s,
                    groq_client=groq_client,
                )
                if schema is not None:
                    parsed = _parse_with_repair(
                        raw_text,
                        schema,
                        lambda err_msg, bad_out: _invoke_groq_once(
                            norm_msgs=norm_msgs + [
                                {"role": "assistant", "content": bad_out[:1000]},
                                {"role": "user", "content": f"Your JSON failed validation: {err_msg}. Return ONLY fixed valid JSON."},
                            ],
                            schema=schema,
                            max_tokens=max_tokens,
                            timeout_s=timeout_s,
                            groq_client=groq_client,
                        )[0],
                    )
                    latency_ms = int((time.perf_counter() - t0) * 1000)
                    log_llm_call_detailed(
                        run_id=run_id, node=node, provider="groq", model=primary_clean,
                        latency_ms=latency_ms, input_tokens=in_tok, output_tokens=out_tok,
                        status="ok", error_class=None, fallback_used=False,
                    )
                    return parsed
                latency_ms = int((time.perf_counter() - t0) * 1000)
                log_llm_call_detailed(
                    run_id=run_id, node=node, provider="groq", model=primary_clean,
                    latency_ms=latency_ms, input_tokens=in_tok, output_tokens=out_tok,
                    status="ok", error_class=None, fallback_used=False,
                )
                return raw_text
            except Exception as exc:
                last_err = exc
                logger.warning(f"Primary Groq model {primary_clean} failed at node={node}: {exc}")
                skip_primary = True

    if not skip_primary:
        for attempt in range(3):  # initial + up to 2 retries
            t0 = time.perf_counter()
            try:
                raw_text, in_tok, out_tok = _invoke_primary_once(
                    model_name=primary_model,
                    temperature=temperature,
                    norm_msgs=norm_msgs,
                    schema=schema,
                    max_tokens=max_tokens,
                    timeout_s=timeout_s,
                    primary_client=primary_client,
                )
                if not raw_text.strip():
                    raise ValueError("Primary model returned empty response")

                if schema is not None:
                    def _repair_primary(err_msg: str, bad_out: str) -> str:
                        repair_msgs = norm_msgs + [
                            {"role": "assistant", "content": bad_out[:1000]},
                            {"role": "user", "content": f"Your JSON failed validation: {err_msg}. Return ONLY fixed valid JSON."},
                        ]
                        r_txt, r_in, r_out = _invoke_primary_once(
                            model_name=primary_model,
                            temperature=0.0,
                            norm_msgs=repair_msgs,
                            schema=schema,
                            max_tokens=max_tokens,
                            timeout_s=timeout_s,
                            primary_client=primary_client,
                        )
                        nonlocal in_tok, out_tok
                        in_tok += r_in
                        out_tok += r_out
                        return r_txt

                    parsed = _parse_with_repair(raw_text, schema, _repair_primary)
                    latency_ms = int((time.perf_counter() - t0) * 1000)
                    _CIRCUIT_BREAKER.record_success()
                    log_llm_call_detailed(
                        run_id=run_id, node=node, provider=primary_provider, model=primary_clean,
                        latency_ms=latency_ms, input_tokens=in_tok, output_tokens=out_tok,
                        status="ok", error_class=None, fallback_used=False,
                    )
                    return parsed

                latency_ms = int((time.perf_counter() - t0) * 1000)
                _CIRCUIT_BREAKER.record_success()
                log_llm_call_detailed(
                    run_id=run_id, node=node, provider=primary_provider, model=primary_clean,
                    latency_ms=latency_ms, input_tokens=in_tok, output_tokens=out_tok,
                    status="ok", error_class=None, fallback_used=False,
                )
                return raw_text

            except Exception as exc:
                latency_ms = int((time.perf_counter() - t0) * 1000)
                last_err = exc
                log_llm_call_detailed(
                    run_id=run_id, node=node, provider=primary_provider, model=primary_clean,
                    latency_ms=latency_ms, input_tokens=0, output_tokens=0,
                    status="error", error_class=type(exc).__name__, fallback_used=False,
                )

                # Never fall back on 400 bad request from our own code
                if _is_bad_request_400(exc):
                    logger.error(f"[LLM 400 BAD REQUEST] node={node} model={primary_clean}: {exc}")
                    raise

                # JSON/schema validation failure after repair -> fall back immediately
                if isinstance(exc, ValueError) or "ValidationError" in type(exc).__name__:
                    _CIRCUIT_BREAKER.record_failure()
                    break

                if _is_retryable_or_fallback_error(exc):
                    _CIRCUIT_BREAKER.record_failure()
                    if attempt < 2:
                        delay = _extract_retry_after(exc)
                        if delay is None:
                            delay = min(8.0, (0.5 * (2 ** attempt)) + random.uniform(0.05, 0.35))
                        logger.warning(
                            f"[LLM RETRY] node={node} model={primary_clean} attempt={attempt + 1}/2 "
                            f"error={type(exc).__name__} sleeping={delay:.2f}s"
                        )
                        time.sleep(delay)
                        continue
                    break
                raise

    # Fallback to Groq
    if groq_client is None and not _get_groq_api_key():
        raise RuntimeError(
            f"Primary LLM ({primary_clean}) failed and Groq fallback is disabled (GROQ_API_KEY missing): {last_err}"
        ) from last_err

    t1 = time.perf_counter()
    try:
        raw_text, in_tok, out_tok = _invoke_groq_once(
            norm_msgs=norm_msgs,
            schema=schema,
            max_tokens=max_tokens,
            timeout_s=timeout_s,
            groq_client=groq_client,
        )
        if not raw_text.strip():
            raise ValueError("Groq fallback returned empty response")

        if schema is not None:
            def _repair_groq(err_msg: str, bad_out: str) -> str:
                repair_msgs = norm_msgs + [
                    {"role": "assistant", "content": bad_out[:1000]},
                    {"role": "user", "content": f"Your JSON failed validation: {err_msg}. Return ONLY fixed valid JSON."},
                ]
                r_txt, r_in, r_out = _invoke_groq_once(
                    norm_msgs=repair_msgs,
                    schema=schema,
                    max_tokens=max_tokens,
                    timeout_s=timeout_s,
                    groq_client=groq_client,
                )
                nonlocal in_tok, out_tok
                in_tok += r_in
                out_tok += r_out
                return r_txt

            parsed = _parse_with_repair(raw_text, schema, _repair_groq)
            latency_ms = int((time.perf_counter() - t1) * 1000)
            log_llm_call_detailed(
                run_id=run_id, node=node, provider="groq", model=settings.GROQ_FALLBACK_MODEL,
                latency_ms=latency_ms, input_tokens=in_tok, output_tokens=out_tok,
                status="ok", error_class=None, fallback_used=True,
            )
            return parsed

        latency_ms = int((time.perf_counter() - t1) * 1000)
        log_llm_call_detailed(
            run_id=run_id, node=node, provider="groq", model=settings.GROQ_FALLBACK_MODEL,
            latency_ms=latency_ms, input_tokens=in_tok, output_tokens=out_tok,
            status="ok", error_class=None, fallback_used=True,
        )
        return raw_text

    except Exception as groq_exc:
        latency_ms = int((time.perf_counter() - t1) * 1000)
        log_llm_call_detailed(
            run_id=run_id, node=node, provider="groq", model=settings.GROQ_FALLBACK_MODEL,
            latency_ms=latency_ms, input_tokens=0, output_tokens=0,
            status="error", error_class=type(groq_exc).__name__, fallback_used=True,
        )
        raise RuntimeError(
            f"Both primary ({primary_clean}) and Groq fallback ({settings.GROQ_FALLBACK_MODEL}) failed. "
            f"Primary: {last_err}; Groq: {groq_exc}"
        ) from groq_exc


def call_llm_prompt(
    role: str,
    prompt: ChatPromptTemplate,
    params: Dict[str, Any],
    schema: Optional[Type[BaseModel]] = None,
    max_tokens: Optional[int] = None,
    *,
    node: str = "unknown",
    run_id: Optional[str] = None,
    primary_client: Optional[Any] = None,
    groq_client: Optional[Any] = None,
) -> Any:
    """Format a ChatPromptTemplate and execute via call_llm."""
    prompt_val = prompt.invoke(params)
    return call_llm(
        role=role,
        messages=prompt_val.to_messages(),
        schema=schema,
        max_tokens=max_tokens,
        node=node,
        run_id=run_id,
        primary_client=primary_client,
        groq_client=groq_client,
    )
