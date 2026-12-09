"""Unified image generation entrypoint (Phases A–F)."""

import base64
import logging
import re
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.services.image_gen.brand_kit import get_brand_kit, normalize_hex
from app.services.image_gen.composer import compose_post_image
from app.services.image_gen.config import (
    BUDGET_CAP_USD,
    GENERATED_IMAGES_DIR,
    IMAGE_MODEL,
    IMAGE_QUALITY,
    IMAGE_SIZE,
    MAX_ATTEMPTS,
    MAX_REGENERATES_PER_POST,
    PER_USER_MONTHLY_CAP_USD,
    get_openai_api_key,
    is_image_live,
    is_test_mock_mode,
)
from app.services.image_gen.content_extractor import extract_image_content, headline_only_fallback
from app.services.image_gen.fallback_card import draw_fallback_card
from app.services.image_gen.ledger import (
    calculate_cost_usd,
    get_post_live_generation_count,
    get_total_live_spend,
    get_user_month_spend,
    log_image_event,
)
from app.services.image_gen.overlay import (
    apply_footer_overlay,
    post_mentions_business,
    run_free_image_checks,
    run_illustration_checks,
)
from app.services.image_gen.prompt_builder import (
    build_character_illustration_prompt,
    build_illustration_prompt,
    build_image_prompt,
    compute_illustration_cache_key,
    compute_prompt_cache_key,
    get_cached_prompt_image,
    hex_to_color_name,
    is_post_too_vague,
    save_cached_prompt_image,
)

logger = logging.getLogger(__name__)


def generate_post_image(
    post_text: str,
    user_id: str,
    post_id: str,
    brand_details: Optional[Dict[str, Any]] = None,
    template: str = "default",
    headline: Optional[str] = None,
    db: Optional[Session] = None,
    budget_cap_usd: float = BUDGET_CAP_USD,
    per_user_monthly_cap_usd: float = PER_USER_MONTHLY_CAP_USD,
    max_attempts: int = MAX_ATTEMPTS,
    max_regenerates_per_post: int = MAX_REGENERATES_PER_POST,
    text_model: Optional[Any] = None,
    openai_client: Optional[Any] = None,
    regenerate: bool = False,
    character_description: Optional[str] = None,
) -> Dict[str, Any]:
    """Single public function for generating a post image.

    Returns:
        { status: "ok" | "fallback_card" | "failed",
          image_path, cost_usd, attempts, failure_reason, used_fallback_card }
    """
    model = IMAGE_MODEL
    quality = IMAGE_QUALITY
    size = IMAGE_SIZE
    brand = brand_details or {}
    safe_post = re.sub(r"[^a-zA-Z0-9_-]", "_", str(post_id or "img"))[:48]

    if template in ("brand_layout", "character", "text_card"):
        return _generate_brand_layout_image(
            post_text=post_text,
            user_id=user_id,
            post_id=post_id,
            brand_details=brand_details,
            headline=headline,
            db=db,
            budget_cap_usd=budget_cap_usd,
            per_user_monthly_cap_usd=per_user_monthly_cap_usd,
            max_attempts=max_attempts,
            max_regenerates_per_post=max_regenerates_per_post,
            text_model=text_model,
            openai_client=openai_client,
            regenerate=regenerate,
            character_mode=template == "character",
            text_card_only=template == "text_card",
            character_description=character_description,
        )

    def _return_fallback(
        reason: str,
        cost_usd: float = 0.0,
        attempts: int = 1,
        is_mock: bool = False,
        log_event: bool = True,
        log_cost_usd: Optional[float] = None,
    ) -> Dict[str, Any]:
        try:
            card_path = draw_fallback_card(
                post_text=post_text,
                user_id=user_id,
                post_id=post_id,
                brand_details=brand,
                headline=headline,
            )
            if log_event:
                log_image_event(
                    {
                        "user_id": user_id,
                        "post_id": post_id,
                        "model": model,
                        "quality": quality,
                        "size": size,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "cost_usd": cost_usd if log_cost_usd is None else log_cost_usd,
                        "attempt": attempts,
                        "status": "fallback_card",
                        "failure_reason": reason,
                        "is_mock": is_mock,
                        "used_fallback_card": True,
                    },
                    db=db,
                )
            return {
                "status": "fallback_card",
                "image_path": str(card_path),
                "cost_usd": round(cost_usd, 6),
                "attempts": attempts,
                "failure_reason": reason,
                "used_fallback_card": True,
            }
        except Exception as card_exc:
            logger.error(f"Fallback card rendering failed for post_id={post_id}: {card_exc}")
            return {
                "status": "failed",
                "image_path": None,
                "cost_usd": round(cost_usd, 6),
                "attempts": attempts,
                "failure_reason": f"{reason}; fallback_failed: {card_exc}",
                "used_fallback_card": False,
            }

    # 1. Mock mode (default)
    if not is_image_live():
        return _return_fallback(reason="mock_mode", cost_usd=0.0, attempts=1, is_mock=True)

    # 2. Budget guard BEFORE any live call
    total_spend = get_total_live_spend(db=db)
    if total_spend >= budget_cap_usd:
        return _return_fallback(reason="budget_blocked", cost_usd=0.0, attempts=1, is_mock=False)

    user_spend = get_user_month_spend(user_id=user_id, db=db)
    if user_spend >= per_user_monthly_cap_usd:
        return _return_fallback(reason="budget_blocked", cost_usd=0.0, attempts=1, is_mock=False)

    # 3. Empty / vague post check (spend $0)
    if is_post_too_vague(post_text, headline=headline):
        return _return_fallback(reason="post_too_vague", cost_usd=0.0, attempts=1, is_mock=False)

    # 4. Regenerate cap per post (1 initial + max_regenerates_per_post = 2 total)
    existing_gens = get_post_live_generation_count(post_id=post_id, db=db)
    last_out_path = GENERATED_IMAGES_DIR / f"live_{safe_post}.png"
    if existing_gens >= (1 + max_regenerates_per_post):
        if last_out_path.exists():
            return {
                "status": "ok",
                "image_path": str(last_out_path),
                "cost_usd": 0.0,
                "attempts": 0,
                "failure_reason": "max_regenerates_reached",
                "used_fallback_card": False,
            }
        return _return_fallback(reason="max_regenerates_reached", cost_usd=0.0, attempts=1, is_mock=False)

    # 5. Build prompt & check SHA-256 prompt cache (same prompt never pays twice)
    final_prompt = build_image_prompt(
        post_text=post_text,
        brand_details=brand,
        headline=headline,
        text_model=text_model,
    )
    cache_key = compute_prompt_cache_key(final_prompt, model, quality, size)
    include_biz = post_mentions_business(post_text, brand)
    expect_logo = bool(include_biz and (brand.get("logo_path") or "").strip() and Path(str(brand.get("logo_path"))).exists())
    expect_domain = bool(include_biz and (brand.get("website_domain") or brand.get("domain") or "").strip())

    cached_raw = get_cached_prompt_image(cache_key)
    if cached_raw and not regenerate:
        GENERATED_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        overlay_meta = apply_footer_overlay(
            raw_image_path=Path(cached_raw),
            output_path=last_out_path,
            post_text=post_text,
            brand_details=brand,
            headline=headline,
        )
        ok, check_err = run_free_image_checks(
            str(last_out_path),
            expect_logo=expect_logo,
            expect_domain=expect_domain,
            overlay_meta=overlay_meta,
        )
        if ok:
            log_image_event(
                {
                    "user_id": user_id,
                    "post_id": post_id,
                    "model": model,
                    "quality": quality,
                    "size": size,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cost_usd": 0.0,
                    "attempt": 1,
                    "status": "ok",
                    "failure_reason": "cache_hit",
                    "is_mock": False,
                    "used_fallback_card": False,
                },
                db=db,
            )
            return {
                "status": "ok",
                "image_path": str(last_out_path),
                "cost_usd": 0.0,
                "attempts": 1,
                "failure_reason": None,
                "used_fallback_card": False,
            }

    # 6. Live OpenAI call with free checks and up to max_attempts=2
    client = openai_client
    if client is None:
        api_key = get_openai_api_key()
        if not api_key:
            return _return_fallback(reason="missing_openai_api_key", cost_usd=0.0, attempts=1, is_mock=False)
        from openai import OpenAI
        client = OpenAI(api_key=api_key)

    total_cost_spent = 0.0
    logged_cost_spent = 0.0
    last_reason = "unknown_error"

    for attempt in range(1, max_attempts + 1):
        # Re-check budget guard before every live attempt
        if (get_total_live_spend(db=db) + total_cost_spent) >= budget_cap_usd or (
            get_user_month_spend(user_id=user_id, db=db) + total_cost_spent
        ) >= per_user_monthly_cap_usd:
            last_reason = "budget_blocked"
            return _return_fallback(
                reason="budget_blocked",
                cost_usd=total_cost_spent,
                attempts=attempt,
                is_mock=False,
                log_cost_usd=max(0.0, total_cost_spent - logged_cost_spent),
            )

        try:
            resp = client.images.generate(
                model=model,
                prompt=final_prompt,
                quality=quality,
                size=size,
            )
            in_tok, out_tok, call_cost, _ = calculate_cost_usd(getattr(resp, "usage", None), model)
            total_cost_spent += call_cost

            b64 = resp.data[0].b64_json if getattr(resp, "data", None) else None
            if not b64:
                last_reason = "empty_image_response"
                log_image_event(
                    {
                        "user_id": user_id,
                        "post_id": post_id,
                        "model": model,
                        "quality": quality,
                        "size": size,
                        "input_tokens": in_tok,
                        "output_tokens": out_tok,
                        "cost_usd": call_cost,
                        "attempt": attempt,
                        "status": "failed",
                        "failure_reason": last_reason,
                        "is_mock": False,
                        "used_fallback_card": False,
                    },
                    db=db,
                )
                logged_cost_spent += call_cost
                continue

            GENERATED_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
            raw_path = GENERATED_IMAGES_DIR / f"raw_{safe_post}_a{attempt}.png"
            raw_path.write_bytes(base64.b64decode(b64))

            overlay_meta = apply_footer_overlay(
                raw_image_path=raw_path,
                output_path=last_out_path,
                post_text=post_text,
                brand_details=brand,
                headline=headline,
            )
            ok, check_err = run_free_image_checks(
                str(last_out_path),
                expect_logo=expect_logo,
                expect_domain=expect_domain,
                overlay_meta=overlay_meta,
            )
            if ok:
                save_cached_prompt_image(cache_key, str(raw_path))
                log_image_event(
                    {
                        "user_id": user_id,
                        "post_id": post_id,
                        "model": model,
                        "quality": quality,
                        "size": size,
                        "input_tokens": in_tok,
                        "output_tokens": out_tok,
                        "cost_usd": call_cost,
                        "attempt": attempt,
                        "status": "ok",
                        "failure_reason": None,
                        "is_mock": False,
                        "used_fallback_card": False,
                    },
                    db=db,
                )
                return {
                    "status": "ok",
                    "image_path": str(last_out_path),
                    "cost_usd": round(total_cost_spent, 6),
                    "attempts": attempt,
                    "failure_reason": None,
                    "used_fallback_card": False,
                }

            last_reason = check_err or "free_check_failed"
            log_image_event(
                {
                    "user_id": user_id,
                    "post_id": post_id,
                    "model": model,
                    "quality": quality,
                    "size": size,
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "cost_usd": call_cost,
                    "attempt": attempt,
                    "status": "failed",
                    "failure_reason": last_reason,
                    "is_mock": False,
                    "used_fallback_card": False,
                },
                db=db,
            )
            logged_cost_spent += call_cost
        except Exception as exc:
            last_reason = f"openai_error: {type(exc).__name__}"
            logger.warning(f"OpenAI image attempt {attempt} failed for post_id={post_id}: {last_reason}")
            log_image_event(
                {
                    "user_id": user_id,
                    "post_id": post_id,
                    "model": model,
                    "quality": quality,
                    "size": size,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cost_usd": 0.0,
                    "attempt": attempt,
                    "status": "failed",
                    "failure_reason": last_reason,
                    "is_mock": False,
                    "used_fallback_card": False,
                },
                db=db,
            )

    return _return_fallback(
        reason=last_reason,
        cost_usd=round(total_cost_spent, 6),
        attempts=max_attempts,
        is_mock=False,
        log_event=False,
    )


def _generate_brand_layout_image(
    post_text: str,
    user_id: str,
    post_id: str,
    brand_details: Optional[Dict[str, Any]] = None,
    headline: Optional[str] = None,
    db: Optional[Session] = None,
    budget_cap_usd: float = BUDGET_CAP_USD,
    per_user_monthly_cap_usd: float = PER_USER_MONTHLY_CAP_USD,
    max_attempts: int = MAX_ATTEMPTS,
    max_regenerates_per_post: int = MAX_REGENERATES_PER_POST,
    text_model: Optional[Any] = None,
    openai_client: Optional[Any] = None,
    regenerate: bool = False,
    character_mode: bool = False,
    text_card_only: bool = False,
    character_description: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a branded text card or a flat-vector illustration in the brand layout."""
    model = IMAGE_MODEL
    quality = IMAGE_QUALITY
    size = IMAGE_SIZE
    safe_post = re.sub(r"[^a-zA-Z0-9_-]", "_", str(post_id or "img"))[:48]

    brand_kit = get_brand_kit(user_id, db=db) if brand_details is None else dict(brand_details)
    brand_kit.setdefault("user_id", user_id)
    brand_kit.setdefault("post_id", post_id)
    brand_warning = brand_kit.get("brand_warning")

    def _compose_and_return(
        content: Dict[str, Any],
        ill_path: Optional[str],
        status_val: str,
        reason: Optional[str],
        cost_usd: float,
        attempts: int,
        is_mock: bool,
        used_fallback_layout: bool,
        log_event: bool = True,
        log_cost_usd: Optional[float] = None,
    ) -> Dict[str, Any]:
        GENERATED_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        out_path = GENERATED_IMAGES_DIR / f"{'mock' if is_mock else 'live'}_{safe_post}.png"
        compose_post_image(
            content=content,
            brand_kit=brand_kit,
            illustration_path=ill_path,
            output_path=out_path,
            character_layout=character_mode,
        )
        log_reason = f"used_fallback_layout:{reason}" if (used_fallback_layout and reason) else ("used_fallback_layout" if used_fallback_layout else reason)
        if log_event:
            log_image_event(
                {
                    "user_id": user_id,
                    "post_id": post_id,
                    "model": model,
                    "quality": quality,
                    "size": size,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cost_usd": cost_usd if log_cost_usd is None else log_cost_usd,
                    "attempt": attempts,
                    "status": status_val,
                    "failure_reason": log_reason,
                    "is_mock": is_mock,
                    "used_fallback_card": False,
                },
                db=db,
            )
        return {
            "status": status_val,
            "image_path": str(out_path),
            "cost_usd": round(cost_usd, 6),
            "attempts": attempts,
            "failure_reason": reason,
            "used_fallback_card": False,
            "used_fallback_layout": used_fallback_layout,
            "brand_warning": brand_warning,
            "content": content,
            "alt_text": (
                f"Flat-vector illustration of {character_description.strip()[:180]}"
                if character_mode and character_description and not used_fallback_layout
                else f"Branded post card: {content.get('headline', 'LinkedIn post')}"
            ),
        }

    def _failed_result(
        content_val: Dict[str, Any],
        reason: str,
        cost_usd: float,
        attempts: int,
    ) -> Dict[str, Any]:
        logger.warning(f"[IMAGE_GEN] path=error post_id={post_id} reason={reason} attempts={attempts}")
        return {
            "status": "failed",
            "image_path": None,
            "cost_usd": round(cost_usd, 6),
            "attempts": attempts,
            "failure_reason": reason,
            "used_fallback_card": False,
            "used_fallback_layout": False,
            "brand_warning": brand_warning,
            "content": content_val,
        }

    content = headline_only_fallback(post_text)
    content["post_text"] = post_text

    if is_test_mock_mode() and openai_client is None:
        return _failed_result(content, "test_mock_mode", 0.0, 1)

    if text_card_only:
        return _failed_result(content, "illustration_required", 0.0, 0)

    if character_mode:
        from app.services.format_selector import inspect_character_intent

        if inspect_character_intent(user_prompt=character_description or "")["named_identity_reference"]:
            return _failed_result(content, "blocked_named_identity", 0.0, 1)

    if not character_mode:
        extracted_brand = str(brand_kit.get("brand_name") or "")
        content = extract_image_content(
            post_text=post_text,
            brand_name=extracted_brand,
            text_model=text_model,
        )
        # When a logo is used, ensure brand_name does not appear in headline, highlight, or bullets
        if brand_kit.get("logo_usable") and extracted_brand.strip():
            brand_pat = re.compile(rf"\b{re.escape(extracted_brand.strip())}\b", re.IGNORECASE)
            def _strip_brand(s: str) -> str:
                cleaned = re.sub(r"\s{2,}", " ", brand_pat.sub("", s or "")).strip(" -:,.")
                return cleaned
            content["headline"] = _strip_brand(str(content.get("headline") or ""))
            content["highlight"] = _strip_brand(str(content.get("highlight") or ""))
            for b in content.get("bullets") or []:
                if isinstance(b, dict) and b.get("text"):
                    b["text"] = _strip_brand(str(b["text"]))
            if not content["headline"]:
                content = extract_image_content(
                    post_text=post_text,
                    brand_name="",
                    text_model=text_model,
                )
        content["post_text"] = post_text
        if (
            content.get("used_headline_only_fallback")
            or len(content.get("bullets") or []) < 3
            or not str(content.get("illustration_subject") or "").strip()
        ):
            return _failed_result(content, "content_extraction_failed", 0.0, 1)

    # 3. Budget guard BEFORE any OpenAI image call
    if get_total_live_spend(db=db) >= budget_cap_usd or get_user_month_spend(user_id=user_id, db=db) >= per_user_monthly_cap_usd:
        return _failed_result(content, "budget_blocked", 0.0, 1)

    # 4. Regenerate cap per post
    existing_gens = get_post_live_generation_count(post_id=post_id, db=db)
    last_out_path = GENERATED_IMAGES_DIR / f"live_{safe_post}.png"
    if existing_gens >= (1 + max_regenerates_per_post) and last_out_path.exists():
        return {
            "status": "ok",
            "image_path": str(last_out_path),
            "cost_usd": 0.0,
            "attempts": 0,
            "failure_reason": "max_regenerates_reached",
            "used_fallback_card": False,
            "used_fallback_layout": False,
            "brand_warning": brand_warning,
            "content": content,
        }

    subject = (
        " ".join((character_description or "").split())[:220]
        if character_mode
        else str(content.get("illustration_subject") or "").strip()
    )
    if not subject or content.get("used_headline_only_fallback"):
        if not character_mode:
            return _failed_result(content, "missing_illustration_subject", 0.0, 1)

    # 5. Cache check by hash of (version, subject, brand colors/hex, model, quality, size)
    primary_hex = normalize_hex(brand_kit.get("primary")) or "#2F80FF"
    secondary_hex = normalize_hex(brand_kit.get("secondary")) or ""
    color_name = hex_to_color_name(primary_hex)
    secondary_color_name = hex_to_color_name(secondary_hex) if secondary_hex else ""
    cache_key = compute_illustration_cache_key(
        subject,
        color_name,
        model,
        quality,
        size,
        secondary_color_name=secondary_color_name,
        primary_hex=primary_hex,
        secondary_hex=secondary_hex,
    )
    cached_ill = get_cached_prompt_image(cache_key)
    if cached_ill and not regenerate:
        ok, _ = run_illustration_checks(cached_ill, expected_size=1024)
        if ok:
            return _compose_and_return(
                content=content,
                ill_path=cached_ill,
                status_val="ok",
                reason="cache_hit",
                cost_usd=0.0,
                attempts=1,
                is_mock=False,
                used_fallback_layout=False,
            )

    # 6. Live OpenAI illustration call (max 2 attempts)
    client = openai_client
    if client is None:
        api_key = get_openai_api_key()
        if not api_key:
            return _failed_result(content, "missing_openai_api_key", 0.0, 1)
        from openai import OpenAI
        client = OpenAI(api_key=api_key)

    ill_prompt = (
        build_character_illustration_prompt(subject, primary_hex, secondary_hex=secondary_hex or None)
        if character_mode
        else build_illustration_prompt(subject, primary_hex, secondary_hex=secondary_hex or None)
    )
    total_cost_spent = 0.0
    logged_cost_spent = 0.0
    last_reason = "unknown_error"

    for attempt in range(1, max_attempts + 1):
        if (get_total_live_spend(db=db) + total_cost_spent) >= budget_cap_usd or (
            get_user_month_spend(user_id=user_id, db=db) + total_cost_spent
        ) >= per_user_monthly_cap_usd:
            return _failed_result(content, "budget_blocked", total_cost_spent, attempt)

        try:
            resp = client.images.generate(
                model=model,
                prompt=ill_prompt,
                quality=quality,
                size=size,
                background="transparent",
            )
            in_tok, out_tok, call_cost, _ = calculate_cost_usd(getattr(resp, "usage", None), model)
            total_cost_spent += call_cost
            b64 = resp.data[0].b64_json if getattr(resp, "data", None) else None
            if not b64:
                last_reason = "empty_image_response"
                log_image_event(
                    {
                        "user_id": user_id, "post_id": post_id, "model": model, "quality": quality, "size": size,
                        "input_tokens": in_tok, "output_tokens": out_tok, "cost_usd": call_cost,
                        "attempt": attempt, "status": "failed", "failure_reason": last_reason,
                        "is_mock": False, "used_fallback_card": False,
                    },
                    db=db,
                )
                logged_cost_spent += call_cost
                continue

            GENERATED_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
            ill_raw_path = GENERATED_IMAGES_DIR / f"ill_{safe_post}_a{attempt}.png"
            ill_raw_path.write_bytes(base64.b64decode(b64))
            ok, check_err = run_illustration_checks(str(ill_raw_path), expected_size=1024)
            if ok:
                save_cached_prompt_image(cache_key, str(ill_raw_path))
                out_path = GENERATED_IMAGES_DIR / f"live_{safe_post}.png"
                compose_post_image(
                    content=content,
                    brand_kit=brand_kit,
                    illustration_path=str(ill_raw_path),
                    output_path=out_path,
                    character_layout=character_mode,
                )
                log_image_event(
                    {
                        "user_id": user_id, "post_id": post_id, "model": model, "quality": quality, "size": size,
                        "input_tokens": in_tok, "output_tokens": out_tok, "cost_usd": call_cost,
                        "attempt": attempt, "status": "ok", "failure_reason": None,
                        "is_mock": False, "used_fallback_card": False,
                    },
                    db=db,
                )
                logger.info(f"[IMAGE_GEN] path=live post_id={post_id} attempts={attempt} model={model}")
                return {
                    "status": "ok",
                    "image_path": str(out_path),
                    "cost_usd": round(total_cost_spent, 6),
                    "attempts": attempt,
                    "failure_reason": None,
                    "used_fallback_card": False,
                    "used_fallback_layout": False,
                    "brand_warning": brand_warning,
                    "content": content,
                    "alt_text": (
                        f"Flat-vector illustration of {subject[:180]}"
                        if character_mode
                        else f"Branded post illustration: {content.get('headline', 'LinkedIn post')}"
                    ),
                }

            last_reason = check_err or "illustration_check_failed"
            log_image_event(
                {
                    "user_id": user_id, "post_id": post_id, "model": model, "quality": quality, "size": size,
                    "input_tokens": in_tok, "output_tokens": out_tok, "cost_usd": call_cost,
                    "attempt": attempt, "status": "failed", "failure_reason": last_reason,
                    "is_mock": False, "used_fallback_card": False,
                },
                db=db,
            )
            logged_cost_spent += call_cost
        except Exception as exc:
            message = str(exc).lower()
            last_reason = (
                "moderation_refusal"
                if any(term in message for term in ("moderation", "content policy", "safety system", "policy violation", "refused"))
                else f"openai_error: {type(exc).__name__}"
            )
            logger.warning(f"OpenAI illustration attempt {attempt} failed: {last_reason}")
            log_image_event(
                {
                    "user_id": user_id, "post_id": post_id, "model": model, "quality": quality, "size": size,
                    "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0,
                    "attempt": attempt, "status": "failed", "failure_reason": last_reason,
                    "is_mock": False, "used_fallback_card": False,
                },
                db=db,
            )
            if last_reason == "moderation_refusal":
                return _failed_result(content, last_reason, total_cost_spent, attempt)

    return _failed_result(content, last_reason, total_cost_spent, max_attempts)
