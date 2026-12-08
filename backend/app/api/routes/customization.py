"""FastAPI routes for the AutoPulse customization module."""

import datetime
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.routes.account import is_user_deletion_pending
from app.core.auth import User, current_user
from app.core.config import settings
from app.core.limiter import enforce_rate_limit
from app.db.session import get_db, get_readonly_db
from app.models.customization import (
    CustomizationDocument,
    CustomizationFact,
    CustomizationJob,
    CustomizationPostSample,
    CustomizationVersion,
)
from app.repositories import customization as custom_repo
from app.schemas.customization import (
    CustomizationOverview,
    CustomizationSettingsUpdate,
    CustomizationSettingsView,
    DocumentDetail,
    DocumentKind,
    DocumentPatchRequest,
    DocumentSummary,
    DownloadUrlResponse,
    FactPatchRequest,
    FactView,
    OverridesPatchRequest,
    PasteDocumentRequest,
    PostSampleView,
    SamplePatchRequest,
    UrlAddRequest,
    VersionSummary,
)
from app.services.customization.policy import EffectivePolicy, clamp_policy
from app.services.customization.validation import (
    ValidationError,
    detect_and_validate_file,
    max_upload_bytes,
    normalize_and_validate_url,
    sanitize_filename,
)
from app.services.storage import get_storage_backend

router = APIRouter(prefix="/customization", tags=["customization"])


def require_customization_enabled(user: User = Depends(current_user)) -> User:
    if not settings.is_customization_enabled_for(user.id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Customization module is not enabled."},
        )
    if is_user_deletion_pending(user.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "account_deleting", "message": "Account deletion is in progress."},
        )
    return user


def _parse_uuid(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Resource not found."},
        ) from exc


def _enforce_docs_plan_gate(db: Session, user_id: str, incoming_tokens: int = 0) -> None:
    """Enforce docs_token_limit on uploaded/pasted documents and URLs (internal always allowed)."""
    from app.services.entitlements import get_entitlements
    from app.services.quota import get_docs_tokens_used, raise_blocked_403

    ent = get_entitlements(db, user_id)
    if ent["plan_id"] == "internal":
        return
    if ent["status"] == "expired":
        raise_blocked_403(
            "trial_expired" if ent["plan_id"] == "trial" else "subscription_expired",
            "Your plan has expired. Upgrade to upload business documents.",
            upgrade_to="starter" if ent["plan_id"] == "trial" else ent["plan_id"],
        )
    limit = ent["features"].get("docs_token_limit")
    if limit == 0:
        raise_blocked_403(
            "feature_locked",
            "Business document uploads are available on Pro and Business plans.",
            upgrade_to="pro",
        )
    if limit is not None:
        used = get_docs_tokens_used(db, user_id)
        if used + incoming_tokens > limit:
            upgrade = "business" if ent["plan_id"] == "pro" else "pro"
            raise_blocked_403(
                "feature_locked",
                f"Document limit reached ({used:,} / {limit:,} tokens). Upgrade for more capacity.",
                upgrade_to=upgrade,
            )


@router.get("/demo-videos/{demo_id}", response_model=DownloadUrlResponse)
def get_demo_video_url(
    demo_id: str,
    user: User = Depends(current_user),
) -> DownloadUrlResponse:
    storage_key = {
        "playground": "demo-videos/playground.webm",
        "customize": "demo-videos/customize.webm",
    }.get(demo_id)
    if storage_key is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Demo video not found."},
        )

    expires_in = 3600
    url = get_storage_backend().presigned_get(
        storage_key, expires_in=expires_in, filename=f"{demo_id}.webm", inline=True
    )
    if url is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "demo_video_unavailable", "message": "Demo video playback is unavailable."},
        )
    return DownloadUrlResponse(
        url=url,
        expires_at=datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=expires_in),
    )


@router.get("", response_model=CustomizationOverview)
def get_customization_overview(
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_readonly_db),
) -> CustomizationOverview:
    return custom_repo.get_overview(db, user.id)


@router.get("/documents", response_model=List[DocumentSummary])
def list_customization_documents(
    kind: Optional[DocumentKind] = Query(default=None),
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_readonly_db),
) -> List[DocumentSummary]:
    from sqlalchemy import func

    docs = custom_repo.list_documents(db, user.id, kind=kind)
    doc_ids = [d.id for d in docs]
    latest_jobs: Dict[uuid.UUID, CustomizationJob] = {}
    fact_counts: Dict[uuid.UUID, int] = {}
    sample_counts: Dict[uuid.UUID, int] = {}
    if doc_ids:
        jobs = (
            db.query(CustomizationJob)
            .filter(
                CustomizationJob.user_id == user.id,
                CustomizationJob.document_id.in_(doc_ids),
            )
            .order_by(CustomizationJob.created_at.desc())
            .all()
        )
        for j in jobs:
            if j.document_id and j.document_id not in latest_jobs:
                latest_jobs[j.document_id] = j
        for doc_id_val, cnt in (
            db.query(CustomizationFact.document_id, func.count(CustomizationFact.id))
            .filter(
                CustomizationFact.user_id == user.id,
                CustomizationFact.document_id.in_(doc_ids),
                CustomizationFact.removed.is_(False),
            )
            .group_by(CustomizationFact.document_id)
            .all()
        ):
            fact_counts[doc_id_val] = int(cnt)
        for doc_id_val, cnt in (
            db.query(CustomizationPostSample.document_id, func.count(CustomizationPostSample.id))
            .filter(
                CustomizationPostSample.user_id == user.id,
                CustomizationPostSample.document_id.in_(doc_ids),
                CustomizationPostSample.excluded.is_(False),
            )
            .group_by(CustomizationPostSample.document_id)
            .all()
        ):
            sample_counts[doc_id_val] = int(cnt)
    return [
        custom_repo.to_document_summary(
            d,
            latest_job=latest_jobs.get(d.id),
            item_count=sample_counts.get(d.id, 0) if d.kind == "previous_posts" else fact_counts.get(d.id, 0),
        )
        for d in docs
    ]


@router.post("/documents", response_model=DocumentSummary, status_code=status.HTTP_202_ACCEPTED)
async def upload_customization_document(
    response: Response,
    file: UploadFile = File(...),
    kind: DocumentKind = Form(...),
    title: Optional[str] = Form(default=None),
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> DocumentSummary:
    enforce_rate_limit(
        f"custom_upload:{user.id}",
        max_requests=30,
        window_seconds=3600,
        error_message="Upload limit reached (30/hour). Please try again later.",
    )

    _enforce_docs_plan_gate(db, user.id, incoming_tokens=0)

    # Check count quota before reading upload stream
    try:
        custom_repo.enforce_quota(db, user.id, kind=kind, source_type="upload", incoming_bytes=0)
    except ValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})

    limit = max_upload_bytes()
    chunks: List[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 256)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail={
                    "code": "file_too_large",
                    "message": f"File exceeds the {settings.CUSTOMIZATION_MAX_FILE_MB} MB limit.",
                },
            )
        chunks.append(chunk)
    raw_bytes = b"".join(chunks)

    try:
        custom_repo.enforce_quota(db, user.id, kind=kind, source_type="upload", incoming_bytes=len(raw_bytes))
        detected_mime, decoded_text = detect_and_validate_file(raw_bytes, filename=file.filename)
    except ValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})

    incoming_tokens = max(1, len(decoded_text) // 4) if decoded_text else 0
    _enforce_docs_plan_gate(db, user.id, incoming_tokens=incoming_tokens)

    sha = custom_repo.compute_sha256(raw_bytes)
    existing = custom_repo.find_duplicate_by_sha256(db, user.id, kind=kind, sha256=sha)
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return custom_repo.to_document_summary(existing, duplicate=True)

    doc_id = uuid.uuid4()
    clean_name = sanitize_filename(file.filename, fallback="document")
    clean_title = (title or clean_name).strip()[:120] or clean_name
    storage_key = f"customization/{user.id}/{doc_id}/original"

    storage = get_storage_backend()
    storage.put(storage_key, raw_bytes, content_type=detected_mime)

    doc = CustomizationDocument(
        id=doc_id,
        user_id=user.id,
        kind=kind,
        source_type="upload",
        title=clean_title,
        original_filename=clean_name,
        mime_type=detected_mime,
        size_bytes=len(raw_bytes),
        sha256=sha,
        storage_key=storage_key,
        status="uploaded",
        extracted_text=decoded_text[:200000] if decoded_text else None,
        char_count=len(decoded_text) if decoded_text else None,
        token_estimate=max(1, len(decoded_text) // 4) if decoded_text else None,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    custom_repo.enqueue_job(db, user_id=user.id, job_type="extract_distill", document_id=doc.id)
    return custom_repo.to_document_summary(doc)


@router.post("/documents/paste", response_model=DocumentSummary, status_code=status.HTTP_202_ACCEPTED)
def paste_customization_document(
    payload: PasteDocumentRequest,
    response: Response,
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> DocumentSummary:
    enforce_rate_limit(f"custom_upload:{user.id}", max_requests=30, window_seconds=3600)
    text_clean_len = len(payload.text.strip())
    incoming_tokens = max(1, text_clean_len // 4) if text_clean_len else 0
    _enforce_docs_plan_gate(db, user.id, incoming_tokens=incoming_tokens)
    raw_bytes = payload.text.strip().encode("utf-8")
    try:
        custom_repo.enforce_quota(
            db, user.id, kind=payload.kind, source_type="paste", incoming_bytes=len(raw_bytes)
        )
    except ValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})

    sha = custom_repo.compute_sha256(raw_bytes)
    existing = custom_repo.find_duplicate_by_sha256(db, user.id, kind=payload.kind, sha256=sha)
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return custom_repo.to_document_summary(existing, duplicate=True)

    text_clean = payload.text.strip()
    doc = CustomizationDocument(
        user_id=user.id,
        kind=payload.kind,
        source_type="paste",
        title=payload.title.strip()[:120],
        mime_type="text/plain",
        size_bytes=len(raw_bytes),
        sha256=sha,
        status="uploaded",
        extracted_text=text_clean,
        char_count=len(text_clean),
        token_estimate=max(1, len(text_clean) // 4),
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    custom_repo.enqueue_job(db, user_id=user.id, job_type="extract_distill", document_id=doc.id)
    return custom_repo.to_document_summary(doc)


@router.post("/urls", response_model=DocumentSummary, status_code=status.HTTP_202_ACCEPTED)
def add_business_url(
    payload: UrlAddRequest,
    response: Response,
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> DocumentSummary:
    enforce_rate_limit(
        f"custom_url:{user.id}",
        max_requests=10,
        window_seconds=3600,
        error_message="URL add limit reached (10/hour). Please try again later.",
    )
    _enforce_docs_plan_gate(db, user.id, incoming_tokens=0)
    try:
        custom_repo.enforce_quota(db, user.id, kind="business", source_type="url", incoming_bytes=0)
        normalized_url = normalize_and_validate_url(payload.url)
    except ValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})

    existing = custom_repo.find_duplicate_by_url(db, user.id, kind="business", source_url=normalized_url)
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return custom_repo.to_document_summary(existing, duplicate=True)

    from urllib.parse import urlparse

    host = urlparse(normalized_url).netloc
    doc = CustomizationDocument(
        user_id=user.id,
        kind="business",
        source_type="url",
        title=(payload.title or host).strip()[:120],
        source_url=normalized_url,
        status="uploaded",
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    custom_repo.enqueue_job(db, user_id=user.id, job_type="extract_distill", document_id=doc.id)
    return custom_repo.to_document_summary(doc)


@router.get("/documents/{doc_id}", response_model=DocumentDetail)
def get_customization_document(
    doc_id: str,
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_readonly_db),
) -> DocumentDetail:
    detail = custom_repo.get_document_detail(db, user.id, _parse_uuid(doc_id))
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Document not found."},
        )
    return detail


@router.patch("/documents/{doc_id}", response_model=DocumentSummary)
def patch_customization_document(
    doc_id: str,
    payload: DocumentPatchRequest,
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> DocumentSummary:
    doc = custom_repo.get_document(db, user.id, _parse_uuid(doc_id))
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Document not found."},
        )
    if payload.title is not None:
        doc.title = payload.title.strip()[:120]
    if payload.enabled is not None:
        doc.enabled = payload.enabled
        if not payload.enabled and doc.status == "ready":
            doc.status = "disabled"
        elif payload.enabled and doc.status == "disabled":
            doc.status = "ready"
    doc.updated_at = datetime.datetime.now(datetime.timezone.utc)
    db.commit()
    db.refresh(doc)

    custom_repo.enqueue_job(db, user_id=user.id, job_type="compile", delay_seconds=2)
    return custom_repo.to_document_summary(doc)


@router.post("/documents/{doc_id}/reprocess", response_model=DocumentSummary, status_code=status.HTTP_202_ACCEPTED)
def reprocess_customization_document(
    doc_id: str,
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> DocumentSummary:
    doc = custom_repo.get_document(db, user.id, _parse_uuid(doc_id))
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Document not found."},
        )
    if doc.status not in {"failed", "ready", "disabled"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "invalid_state", "message": "Document is currently processing."},
        )
    doc.status = "uploaded"
    doc.error_code = None
    doc.error_detail = None
    doc.attempts = 0
    doc.updated_at = datetime.datetime.now(datetime.timezone.utc)
    db.commit()
    db.refresh(doc)

    custom_repo.enqueue_job(db, user_id=user.id, job_type="extract_distill", document_id=doc.id)
    return custom_repo.to_document_summary(doc)


@router.delete("/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_customization_document(
    doc_id: str,
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> Response:
    doc = custom_repo.get_document(db, user.id, _parse_uuid(doc_id))
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Document not found."},
        )
    now = datetime.datetime.now(datetime.timezone.utc)
    doc.deleted_at = now
    doc.status = "deleted"
    doc.enabled = False
    doc.updated_at = now
    db.commit()

    custom_repo.enqueue_job(db, user_id=user.id, job_type="purge", document_id=doc.id)
    custom_repo.enqueue_job(db, user_id=user.id, job_type="compile", delay_seconds=2)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/documents/{doc_id}/download", response_model=DownloadUrlResponse)
def download_customization_document(
    doc_id: str,
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_readonly_db),
) -> DownloadUrlResponse:
    doc = custom_repo.get_document(db, user.id, _parse_uuid(doc_id))
    if doc is None or not doc.storage_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Original file not found."},
        )
    storage = get_storage_backend()
    url = storage.presigned_get(
        doc.storage_key, expires_in=300, filename=doc.original_filename or doc.title
    )
    if url is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "download_unavailable", "message": "Presigned downloads require S3 storage."},
        )
    return DownloadUrlResponse(
        url=url,
        expires_at=datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=300),
    )


@router.patch("/samples/{sample_id}", response_model=PostSampleView)
def patch_post_sample(
    sample_id: str,
    payload: SamplePatchRequest,
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> PostSampleView:
    sample = (
        db.query(CustomizationPostSample)
        .filter(
            CustomizationPostSample.id == _parse_uuid(sample_id),
            CustomizationPostSample.user_id == user.id,
        )
        .first()
    )
    if sample is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Sample not found."},
        )
    if payload.pinned is not None:
        sample.pinned = payload.pinned
    if payload.excluded is not None:
        sample.excluded = payload.excluded
    db.commit()
    db.refresh(sample)

    custom_repo.enqueue_job(db, user_id=user.id, job_type="compile", delay_seconds=2)
    return PostSampleView(
        id=str(sample.id),
        document_id=str(sample.document_id),
        ordinal=sample.ordinal,
        text=sample.text,
        char_count=sample.char_count,
        features=sample.features or {},
        quality_flag=sample.quality_flag,
        pinned=sample.pinned,
        excluded=sample.excluded,
    )


@router.patch("/facts/{fact_id}", response_model=FactView)
def patch_customization_fact(
    fact_id: str,
    payload: FactPatchRequest,
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> FactView:
    fact = (
        db.query(CustomizationFact)
        .filter(
            CustomizationFact.id == _parse_uuid(fact_id),
            CustomizationFact.user_id == user.id,
        )
        .first()
    )
    if fact is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Fact not found."},
        )
    if payload.is_core is not None:
        fact.is_core = payload.is_core
    if payload.removed is not None:
        fact.removed = payload.removed
        settings_row = custom_repo.get_or_create_settings(db, user.id)
        overrides = dict(settings_row.overrides or {})
        removed_ids = [str(x) for x in (overrides.get("removed_fact_ids") or [])]
        fid_str = str(fact.id)
        if payload.removed and fid_str not in removed_ids:
            removed_ids.append(fid_str)
        elif not payload.removed and fid_str in removed_ids:
            removed_ids = [x for x in removed_ids if x != fid_str]
        overrides["removed_fact_ids"] = removed_ids
        settings_row.overrides = overrides
        settings_row.updated_at = datetime.datetime.now(datetime.timezone.utc)

    db.commit()
    db.refresh(fact)

    custom_repo.enqueue_job(db, user_id=user.id, job_type="compile", delay_seconds=1)
    applies_to = None
    if fact.kind == "playbook_rule":
        from app.services.customization.distillers import classify_rule_applies_to

        applies_to = classify_rule_applies_to(fact.text, fact.evidence_quote, fact.category)
    return FactView(
        id=str(fact.id),
        document_id=str(fact.document_id),
        kind=fact.kind,
        category=fact.category,
        text=fact.text,
        numbers=list(fact.numbers or []),
        evidence_quote=fact.evidence_quote,
        source_label=fact.source_label,
        applies_to=applies_to,
        is_core=fact.is_core,
        removed=fact.removed,
    )


@router.get("/settings", response_model=CustomizationSettingsView)
def get_customization_settings(
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_readonly_db),
) -> CustomizationSettingsView:
    row = custom_repo.get_or_create_settings(db, user.id)
    return CustomizationSettingsView(
        custom_instructions=row.custom_instructions,
        default_playbook_mode=row.default_playbook_mode,  # type: ignore[arg-type]
        use_previous_posts_for_voice=row.use_previous_posts_for_voice,
        business_mention=row.business_mention,  # type: ignore[arg-type]
        active_version_id=str(row.active_version_id) if row.active_version_id else None,
        compile_pending=custom_repo.has_pending_compile(db, user.id),
        detected_constraints=(row.overrides or {}).get("instruction_constraints") or [],
        instruction_warnings=(row.overrides or {}).get("instruction_warnings") or [],
    )


@router.put("/settings", response_model=CustomizationSettingsView)
def update_customization_settings(
    payload: CustomizationSettingsUpdate,
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> CustomizationSettingsView:
    row = custom_repo.get_or_create_settings(db, user.id)
    if payload.custom_instructions is not None:
        row.custom_instructions = payload.custom_instructions.strip() or None
        # Synchronous instruction constraint extraction (P3 service; safe fallback if not ready)
        try:
            from app.services.customization.distillers import distill_instructions

            detected = distill_instructions(row.custom_instructions or "")
            overrides = dict(row.overrides or {})
            overrides["instruction_constraints"] = [c.model_dump() for c in detected.constraints]
            overrides["instruction_warnings"] = detected.warnings
            overrides["instruction_topics_include"] = detected.topics_include
            overrides["instruction_topics_avoid"] = detected.topics_avoid
            row.overrides = overrides
        except Exception:
            pass
    if payload.default_playbook_mode is not None:
        row.default_playbook_mode = payload.default_playbook_mode
    if payload.use_previous_posts_for_voice is not None:
        row.use_previous_posts_for_voice = payload.use_previous_posts_for_voice
    if payload.business_mention is not None:
        row.business_mention = payload.business_mention

    row.updated_at = datetime.datetime.now(datetime.timezone.utc)
    db.commit()
    db.refresh(row)

    custom_repo.enqueue_job(db, user_id=user.id, job_type="compile", delay_seconds=1)
    return CustomizationSettingsView(
        custom_instructions=row.custom_instructions,
        default_playbook_mode=row.default_playbook_mode,  # type: ignore[arg-type]
        use_previous_posts_for_voice=row.use_previous_posts_for_voice,
        business_mention=row.business_mention,  # type: ignore[arg-type]
        active_version_id=str(row.active_version_id) if row.active_version_id else None,
        compile_pending=custom_repo.has_pending_compile(db, user.id),
        detected_constraints=(row.overrides or {}).get("instruction_constraints") or [],
        instruction_warnings=(row.overrides or {}).get("instruction_warnings") or [],
    )


def _build_policy_items(
    db: Session,
    user_id: str,
    compiled: Dict[str, Any],
    post_type: str = "all",
) -> List[Dict[str, Any]]:
    policy = compiled.get("policy") or EffectivePolicy().model_dump()
    provenance = policy.get("provenance") or {}
    sources_map = {s.get("id"): s.get("title") for s in (compiled.get("sources") or []) if s.get("id")}
    docs = custom_repo.list_documents(db, user_id, kind="playbook")
    doc_by_prefix = {str(d.id).replace("-", "")[:3].upper(): d.title for d in docs}
    playbook_facts = (
        db.query(CustomizationFact)
        .join(CustomizationDocument, CustomizationFact.document_id == CustomizationDocument.id)
        .filter(
            CustomizationFact.user_id == user_id,
            CustomizationFact.kind == "playbook_rule",
            CustomizationFact.removed.is_(False),
            CustomizationDocument.enabled.is_(True),
            CustomizationDocument.status == "ready",
            CustomizationDocument.deleted_at.is_(None),
        )
        .all()
    )

    def _source_meta(prov_key: str, keyword_hints: List[str]) -> Dict[str, Any]:
        raw = str(provenance.get(prov_key) or "default")
        if raw in ("custom_instructions", "instructions", "override"):
            return {"source_type": "custom_instructions", "document_name": "Your instructions", "evidence_quote": None}
        if raw.startswith("playbook:"):
            parts = raw.split(":", 1)[1].split("-")
            prefix = parts[0][1:] if parts and parts[0].startswith("U") else ""
            doc_name = doc_by_prefix.get(prefix) or next(iter(sources_map.values()), "Playbook")
            quote = None
            for f in playbook_facts:
                txt = (f.text or "").lower()
                if any(k in txt for k in keyword_hints):
                    quote = f.evidence_quote
                    doc_name = f.source_label or doc_name
                    break
            return {"source_type": "playbook", "document_name": doc_name, "evidence_quote": quote}
        return {"source_type": "default", "document_name": "Default", "evidence_quote": None}

    # Resolve length for selected post_type
    from app.services.customization.policy import DEFAULT_POST_LENGTH_MAX, DEFAULT_POST_LENGTH_MIN
    lmin = policy.get("length_min", DEFAULT_POST_LENGTH_MIN)
    lmax = policy.get("length_max", DEFAULT_POST_LENGTH_MAX)
    length_prov = "length_max"
    if post_type == "hot_take" and isinstance(policy.get("length_by_post_type"), dict) and "hot_take" in policy["length_by_post_type"]:
        ht = policy["length_by_post_type"]["hot_take"]
        lmin = ht.get("min", lmin)
        lmax = ht.get("max", lmax)
        length_prov = "length_by_post_type"

    # Hashtags
    if not policy.get("hashtags_in_body", True):
        fc_max = policy.get("first_comment_hashtags_max", 3)
        hashtag_val = f"First comment only, max {fc_max}" if fc_max > 0 else "None"
    elif policy.get("hashtags_max", 3) == 0:
        hashtag_val = "None"
    else:
        hashtag_val = f"{policy.get('hashtags_min', 1)} to {policy.get('hashtags_max', 3)} in body"

    # Emojis
    emoji_max = policy.get("emoji_max_count")
    emoji_map = {
        "none": "Not allowed",
        "sparse": f"At most {emoji_max}" if emoji_max else "Sparse (up to 3)",
        "allowed": "Allowed",
        "many": "Frequent",
    }
    emoji_val = emoji_map.get(str(policy.get("emoji_policy", "none")), "Not allowed")

    # Question ending
    q_end = policy.get("question_ending", "allowed")
    if post_type == "technical_explainer" and provenance.get("question_ending") != "custom_instructions":
        q_end = "required"
    q_end_map = {"required": "Required", "forbidden": "Not allowed", "allowed": "Optional"}

    # Hook style
    if policy.get("require_number_hook"):
        hook_val = "Must start with a number"
    elif policy.get("no_question_hooks"):
        hook_val = "No question hooks"
    else:
        hook_val = "Varied (no repeats)"

    items = [
        {"key": "length", "label": "Post length", "value": f"{lmin}–{lmax} characters", **_source_meta(length_prov, ["length", "character", "200 words"])},
        {"key": "hashtags", "label": "Hashtags", "value": hashtag_val, **_source_meta("hashtags_in_body", ["hashtag"])},
        {"key": "emojis", "label": "Emojis", "value": emoji_val, **_source_meta("emoji_policy", ["emoji"])},
        {"key": "hook_style", "label": "Opening hook", "value": hook_val, **_source_meta("no_question_hooks" if policy.get("no_question_hooks") else "require_number_hook", ["hook", "first line", "question"])},
        {"key": "question_ending", "label": "Ending question", "value": q_end_map.get(q_end, "Optional"), **_source_meta("question_ending", ["question"])},
        {"key": "first_line_max", "label": "First line max", "value": f"{policy.get('first_line_max', 140)} characters", **_source_meta("first_line_max", ["first line"])},
        {"key": "paragraphs", "label": "Paragraphs", "value": f"{policy.get('paragraphs_min', 3)} to {policy.get('paragraphs_max', 6)} paragraphs", **_source_meta("paragraphs_max", ["paragraph"])},
    ]
    return items


def _build_context_view(db: Session, user_id: str) -> Dict[str, Any]:
    settings_row = custom_repo.get_or_create_settings(db, user_id)
    compile_pending = custom_repo.has_pending_compile(db, user_id)
    if settings_row.active_version_id:
        ver = (
            db.query(CustomizationVersion)
            .filter(
                CustomizationVersion.id == settings_row.active_version_id,
                CustomizationVersion.user_id == user_id,
            )
            .first()
        )
        if ver:
            compiled = ver.compiled or {}
            policy_by_type = {
                pt: _build_policy_items(db, user_id, compiled, post_type=pt)
                for pt in ("all", "build_in_public", "technical_explainer", "hot_take")
            }
            return {
                "version_id": str(ver.id),
                "version": ver.version,
                "compile_pending": compile_pending,
                "updated_at": ver.created_at.isoformat() if ver.created_at else None,
                "warnings": list(ver.warnings or []),
                "token_counts": ver.token_counts or {},
                "compiled": compiled,
                "policy_items": policy_by_type["all"],
                "policy_items_by_post_type": policy_by_type,
            }
    empty_compiled = {
        "version_id": "",
        "version": 0,
        "is_empty": True,
        "policy": EffectivePolicy().model_dump(),
        "guidance": {},
        "sources": [],
        "warnings": [],
    }
    empty_items = _build_policy_items(db, user_id, empty_compiled, post_type="all")
    return {
        "version_id": None,
        "version": 0,
        "compile_pending": compile_pending,
        "updated_at": None,
        "warnings": [],
        "token_counts": {},
        "compiled": empty_compiled,
        "policy_items": empty_items,
        "policy_items_by_post_type": {"all": empty_items},
    }


@router.get("/context")
def get_compiled_context_view(
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_readonly_db),
) -> JSONResponse:
    return JSONResponse(content=_build_context_view(db, user.id))


@router.patch("/context/overrides")
def patch_context_overrides(
    payload: OverridesPatchRequest,
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> JSONResponse:
    row = custom_repo.get_or_create_settings(db, user.id)
    overrides = dict(row.overrides or {})

    if payload.disabled_rule_ids is not None:
        overrides["disabled_rule_ids"] = [str(x).strip() for x in payload.disabled_rule_ids if x][:200]
    if payload.voice_summary_override is not None:
        overrides["voice_summary_override"] = payload.voice_summary_override.strip() or None
    if payload.removed_fact_ids is not None:
        removed_ids = [str(x).strip() for x in payload.removed_fact_ids if x][:200]
        overrides["removed_fact_ids"] = removed_ids
        # Also mark fact rows removed=True
        for fid in removed_ids:
            try:
                uid_val = uuid.UUID(fid)
                fact = (
                    db.query(CustomizationFact)
                    .filter(CustomizationFact.id == uid_val, CustomizationFact.user_id == user.id)
                    .first()
                )
                if fact:
                    fact.removed = True
            except ValueError:
                pass
    if payload.policy_overrides is not None:
        # Validate against EffectivePolicy + clamp_policy
        candidate = EffectivePolicy.model_validate(
            {**EffectivePolicy().model_dump(), **payload.policy_overrides}
        )
        clamped, _ = clamp_policy(candidate)
        allowed_keys = set(payload.policy_overrides.keys()) & set(clamped.model_dump().keys())
        overrides["policy_overrides"] = {
            k: getattr(clamped, k) for k in allowed_keys if k != "provenance"
        }

    row.overrides = overrides
    row.updated_at = datetime.datetime.now(datetime.timezone.utc)
    db.commit()

    custom_repo.enqueue_job(db, user_id=user.id, job_type="compile", delay_seconds=0)
    return JSONResponse(content=_build_context_view(db, user.id))


@router.post("/compile", status_code=status.HTTP_202_ACCEPTED)
def trigger_compile(
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    enforce_rate_limit(
        f"custom_compile:{user.id}",
        max_requests=20,
        window_seconds=3600,
        error_message="Compile rate limit reached (20/hour).",
    )
    job = custom_repo.enqueue_job(db, user_id=user.id, job_type="compile", delay_seconds=0)
    return {"status": "queued", "job_id": str(job.id) if job else None}


@router.get("/versions", response_model=List[VersionSummary])
def list_customization_versions(
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_readonly_db),
) -> List[VersionSummary]:
    return custom_repo.list_versions(db, user.id)


@router.post("/versions/{version_id}/activate")
def activate_customization_version(
    version_id: str,
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> JSONResponse:
    ver = (
        db.query(CustomizationVersion)
        .filter(
            CustomizationVersion.id == _parse_uuid(version_id),
            CustomizationVersion.user_id == user.id,
        )
        .first()
    )
    if ver is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "not_found", "message": "Version not found."},
        )
    row = custom_repo.get_or_create_settings(db, user.id)
    row.active_version_id = ver.id
    row.updated_at = datetime.datetime.now(datetime.timezone.utc)
    db.commit()
    try:
        from app.services.customization.context import invalidate_customization_context_cache

        invalidate_customization_context_cache(user.id)
    except Exception:
        pass
    return JSONResponse(content=_build_context_view(db, user.id))


def _brand_kit_response(user_id: str, db: Session) -> Dict[str, Any]:
    from app.services.image_gen.brand_kit import (
        PROFILE_PHOTO_MIN_SHORT_SIDE_PX,
        get_brand_kit,
    )

    kit = get_brand_kit(user_id, db=db)
    has_logo = bool(kit.get("logo_thumb_key") or kit.get("logo_key"))
    has_profile_photo = bool(kit.get("profile_photo_thumb_key") or kit.get("profile_photo_key"))
    short_side = kit.get("profile_photo_short_side_px")
    consent_at = kit.get("profile_photo_consent_at")
    return {
        "brand_name": kit["brand_name"],
        "website_url": kit["website_url"],
        "domain": kit["domain"],
        "primary_color": kit["primary"] if kit["has_custom_colors"] else "",
        "secondary_color": kit["secondary"] if kit["has_custom_colors"] else "",
        "effective_primary": kit["primary"],
        "effective_secondary": kit["secondary"],
        "has_logo": has_logo,
        "logo_url": "/customization/brand/logo" if has_logo else None,
        "has_profile_photo": has_profile_photo,
        "profile_photo_url": "/customization/brand/profile-photo" if has_profile_photo else None,
        "profile_photo_short_side_px": short_side,
        "profile_photo_low_resolution": bool(
            has_profile_photo and short_side and short_side < PROFILE_PHOTO_MIN_SHORT_SIDE_PX
        ),
        "profile_photo_min_short_side_px": PROFILE_PHOTO_MIN_SHORT_SIDE_PX,
        "profile_photo_consent_at": consent_at.isoformat() if consent_at else None,
        "profile_photo_consent_version": kit.get("profile_photo_consent_version"),
        "use_profile_photo_in_posts": bool(kit.get("use_profile_photo_in_posts")),
        "profile_photo_mode": kit.get("profile_photo_mode") or "real_cutout",
        "profile_photo_character_consent_at": kit.get("profile_photo_character_consent_at").isoformat() if kit.get("profile_photo_character_consent_at") else None,
        "has_profile_character": bool(kit.get("profile_photo_character_key")),
        "profile_photo_character_style": kit.get("profile_photo_character_style"),
        "profile_photo_character_version": kit.get("profile_photo_character_version") or 0,
        "profile_photo_character_url": "/customization/brand/profile-photo/character" if kit.get("profile_photo_character_key") else None,
        "profile_photo_scene_consent_at": kit.get("profile_photo_scene_consent_at").isoformat() if kit.get("profile_photo_scene_consent_at") else None,
        "has_profile_scene": bool(kit.get("profile_photo_scene_key")),
        "profile_photo_scene_style": kit.get("profile_photo_scene_style"),
        "profile_photo_scene_version": kit.get("profile_photo_scene_version") or 0,
        "profile_photo_scene_url": "/customization/brand/profile-photo/scene" if kit.get("profile_photo_scene_key") else None,
        "missing": kit["missing"],
        "brand_warning": kit["brand_warning"],
    }


@router.get("/brand")
def get_brand_details(
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_readonly_db),
) -> Dict[str, Any]:
    return _brand_kit_response(user.id, db)


@router.put("/brand")
def update_brand_details(
    payload: Dict[str, Any],
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    from app.models.profile import Profile
    from app.services.image_gen.brand_kit import (
        BrandValidationError,
        validate_hex_or_raise,
        validate_website_url_or_raise,
    )

    try:
        primary_hex = validate_hex_or_raise(payload.get("primary_color"), "primary_color")
        secondary_hex = validate_hex_or_raise(payload.get("secondary_color"), "secondary_color")
        website_url = validate_website_url_or_raise(payload.get("website_url"))
    except BrandValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "invalid_brand_details", "message": str(exc)},
        ) from exc

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    if profile is None:
        profile = Profile(user_id=user.id)
        db.add(profile)

    if "brand_name" in payload:
        bn = str(payload.get("brand_name") or "").strip()
        profile.brand_name = bn or None
    if "primary_color" in payload:
        profile.brand_primary_hex = primary_hex
    if "secondary_color" in payload:
        profile.brand_accent_hex = secondary_hex
    profile.updated_at = datetime.datetime.now(datetime.timezone.utc)

    if "website_url" in payload:
        row = custom_repo.get_or_create_settings(db, user.id)
        overrides = dict(row.overrides or {})
        if website_url:
            overrides["brand_website_url"] = website_url
        else:
            overrides.pop("brand_website_url", None)
        row.overrides = overrides
        row.updated_at = datetime.datetime.now(datetime.timezone.utc)

    db.commit()
    try:
        from app.services.content_profile import invalidate_content_profile_cache

        invalidate_content_profile_cache(user.id)
    except Exception:
        pass
    return _brand_kit_response(user.id, db)


@router.post("/brand/logo")
async def upload_brand_logo(
    file: UploadFile = File(...),
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    from app.models.profile import Profile
    from app.services.image_gen.brand_kit import BrandValidationError, validate_and_process_logo

    data = await file.read()
    try:
        orig_bytes, mime_type, ext, thumb_bytes = validate_and_process_logo(
            data, filename=file.filename or ""
        )
    except BrandValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "invalid_logo", "message": str(exc)},
        ) from exc

    storage = get_storage_backend()
    orig_key = f"brand_logos/{user.id}/original.{ext}"
    thumb_key = f"brand_logos/{user.id}/thumb.png"
    storage.put(orig_key, orig_bytes, content_type=mime_type)
    storage.put(thumb_key, thumb_bytes, content_type="image/png")

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    if profile is None:
        profile = Profile(user_id=user.id)
        db.add(profile)
    profile.brand_logo_key = orig_key
    profile.brand_logo_thumb_key = thumb_key
    profile.updated_at = datetime.datetime.now(datetime.timezone.utc)
    db.commit()
    return _brand_kit_response(user.id, db)


@router.get("/brand/logo")
def get_brand_logo(
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_readonly_db),
) -> Response:
    from app.models.profile import Profile

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    key = (profile.brand_logo_thumb_key or profile.brand_logo_key) if profile else None
    if not key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Logo not found.")
    storage = get_storage_backend()
    try:
        data = storage.get(key)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Logo not found.") from exc
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.delete("/brand/logo")
def delete_brand_logo(
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    from app.models.profile import Profile

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    if profile:
        storage = get_storage_backend()
        for k in (profile.brand_logo_key, profile.brand_logo_thumb_key):
            if k:
                try:
                    storage.delete(k)
                except Exception:
                    pass
        profile.brand_logo_key = None
        profile.brand_logo_thumb_key = None
        profile.updated_at = datetime.datetime.now(datetime.timezone.utc)
        db.commit()
    return _brand_kit_response(user.id, db)


@router.post("/brand/profile-photo")
async def upload_profile_photo(
    file: UploadFile = File(...),
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    from app.models.profile import Profile
    from app.services.image_gen.brand_kit import (
        BrandValidationError,
        validate_and_process_profile_photo,
    )

    data = await file.read()
    try:
        orig_bytes, mime_type, ext, thumb_bytes, source_short_side_px = validate_and_process_profile_photo(
            data, filename=file.filename or ""
        )
    except BrandValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "invalid_profile_photo", "message": str(exc)},
        ) from exc

    storage = get_storage_backend()
    orig_key = f"profile_photos/{user.id}/original.{ext}"
    thumb_key = f"profile_photos/{user.id}/thumb.png"
    storage.put(orig_key, orig_bytes, content_type=mime_type)
    storage.put(thumb_key, thumb_bytes, content_type="image/png")

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    if profile is None:
        profile = Profile(user_id=user.id)
        db.add(profile)
    profile.profile_photo_key = orig_key
    profile.profile_photo_thumb_key = thumb_key
    profile.profile_photo_short_side_px = source_short_side_px
    # Reset derived AI scene/character keys so a newly uploaded photo never reuses an old likeness
    profile.profile_photo_scene_key = None
    profile.profile_photo_character_key = None
    profile.updated_at = datetime.datetime.now(datetime.timezone.utc)
    db.commit()
    return _brand_kit_response(user.id, db)


@router.put("/brand/profile-photo/settings")
def update_profile_photo_settings(
    payload: Dict[str, Any],
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Record consent and control whether the author photo is used in personal posts."""
    from app.models.profile import Profile
    from app.services.image_gen.brand_kit import PROFILE_PHOTO_CONSENT_VERSION

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "profile_photo_missing",
                "message": "Upload a profile picture before enabling photo use.",
            },
        )

    if payload.get("consent_confirmed") is True:
        profile.profile_photo_consent_at = datetime.datetime.now(datetime.timezone.utc)
        profile.profile_photo_consent_version = PROFILE_PHOTO_CONSENT_VERSION

    if payload.get("character_consent_confirmed") is True:
        if not (profile.profile_photo_key or profile.profile_photo_thumb_key):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "profile_photo_missing", "message": "Upload a profile picture before enabling character generation."},
            )
        profile.profile_photo_character_consent_at = datetime.datetime.now(datetime.timezone.utc)

    if payload.get("scene_consent_confirmed") is True:
        if not (profile.profile_photo_key or profile.profile_photo_thumb_key):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "profile_photo_missing", "message": "Upload a profile picture before enabling AI scene generation."},
            )
        profile.profile_photo_scene_consent_at = datetime.datetime.now(datetime.timezone.utc)

    if "photo_mode" in payload:
        mode = str(payload.get("photo_mode") or "real_cutout")
        if mode not in ("real_cutout", "character_avatar", "ai_scene"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_photo_mode", "message": "photo_mode must be ai_scene, real_cutout, or character_avatar."},
            )
        profile.profile_photo_mode = mode

    if "character_style" in payload:
        style = str(payload.get("character_style") or "").strip().lower()
        if style and style not in ("3d_avatar", "flat_vector", "comic"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_character_style", "message": "Style must be 3d_avatar, flat_vector, or comic."},
            )
        profile.profile_photo_character_style = style or None

    if "use_in_posts" in payload:
        use_in_posts = bool(payload.get("use_in_posts"))
        if use_in_posts:
            if not (profile.profile_photo_key or profile.profile_photo_thumb_key):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "code": "profile_photo_missing",
                        "message": "Upload a profile picture before enabling photo use.",
                    },
                )
            active_mode = profile.profile_photo_mode or "real_cutout"
            if active_mode == "character_avatar":
                if not profile.profile_photo_character_consent_at:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail={"code": "character_consent_required", "message": "Confirm that you allow your photo to be sent to the image provider to generate a stylized character."},
                    )
            elif active_mode == "ai_scene":
                if not profile.profile_photo_scene_consent_at:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail={"code": "scene_consent_required", "message": "Confirm that you allow your photo to be sent to the image provider to generate an AI scene."},
                    )
            elif not profile.profile_photo_consent_at:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "code": "photo_consent_required",
                        "message": "Confirm that you own this photo or have permission to use it.",
                    },
                )
        profile.use_profile_photo_in_posts = use_in_posts

    profile.updated_at = datetime.datetime.now(datetime.timezone.utc)
    db.commit()

    # Best-effort auto-prepare scene/character when user enables photo use and no derived asset exists yet
    if profile.use_profile_photo_in_posts:
        from app.services.image_gen.config import is_image_live

        active_mode = profile.profile_photo_mode or "real_cutout"
        if is_image_live():
            try:
                if active_mode == "ai_scene" and not profile.profile_photo_scene_key and profile.profile_photo_scene_consent_at:
                    return generate_profile_scene_route({"style": profile.profile_photo_scene_style or "laptop_desk"}, user=user, db=db)
                if active_mode == "character_avatar" and not profile.profile_photo_character_key and profile.profile_photo_character_consent_at:
                    return generate_profile_character({"style": profile.profile_photo_character_style or "3d_avatar"}, user=user, db=db)
            except Exception as auto_exc:
                logger.warning(f"Best-effort auto-prepare skipped for user {user.id}: {auto_exc}")

    return _brand_kit_response(user.id, db)


@router.post("/brand/profile-photo/character/generate")
def generate_profile_character(
    payload: Dict[str, Any],
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Generate a stylized character avatar from the authenticated user's own profile photo."""
    from app.models.profile import Profile
    from app.services.image_gen.brand_kit import get_brand_kit
    from app.services.image_gen.character_avatar import generate_character_avatar
    from app.services.storage import get_storage_backend

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    if profile is None or not (profile.profile_photo_key or profile.profile_photo_thumb_key):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "profile_photo_missing", "message": "Upload a profile picture before generating a character."},
        )
    if not profile.profile_photo_character_consent_at:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "character_consent_required", "message": "Confirm that you allow your photo to be sent to the image provider to generate a stylized character."},
        )

    style = str(payload.get("style") or profile.profile_photo_character_style or "3d_avatar").strip().lower()
    kit = get_brand_kit(user.id, db=db)
    photo_path = kit.get("profile_photo_path")
    if not photo_path:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "profile_photo_missing", "message": "Profile photo could not be loaded."},
        )

    try:
        result = generate_character_avatar(
            user_id=user.id,
            profile_photo_path=photo_path,
            style=style,
            db=db,
        )
    except Exception as exc:
        logger.warning(f"Character avatar generation failed for user {user.id}: {exc}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": "character_generation_failed", "message": "Could not generate the character right now. Your real photo can still be used."},
        ) from exc

    storage = get_storage_backend()
    version = int(profile.profile_photo_character_version or 0) + 1
    key = f"profile_photos/{user.id}/character_v{version}.png"
    storage.put(key, result["png_bytes"], content_type="image/png")

    old_key = profile.profile_photo_character_key
    profile.profile_photo_character_key = key
    profile.profile_photo_character_style = result["style"]
    profile.profile_photo_character_version = version
    profile.profile_photo_mode = "character_avatar"
    profile.updated_at = datetime.datetime.now(datetime.timezone.utc)
    db.commit()
    if old_key and old_key != key:
        try:
            storage.delete(old_key)
        except Exception:
            pass

    return _brand_kit_response(user.id, db)


@router.post("/brand/profile-photo/scene/generate")
def generate_profile_scene_route(
    payload: Dict[str, Any],
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    from app.models.profile import Profile
    from app.services.image_gen.brand_kit import get_brand_kit
    from app.services.image_gen.scene_avatar import generate_profile_scene
    from app.services.storage import get_storage_backend

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    if profile is None or not (profile.profile_photo_key or profile.profile_photo_thumb_key):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code":"profile_photo_missing","message":"Upload a profile picture before generating an AI scene."})
    if not profile.profile_photo_scene_consent_at:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code":"scene_consent_required","message":"Confirm that you allow your photo to be sent to the image provider to generate a stylized scene."})
    style = str(payload.get("style") or profile.profile_photo_scene_style or "laptop_desk").strip().lower()
    kit = get_brand_kit(user.id, db=db)
    photo_path = kit.get("profile_photo_path")
    if not photo_path:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code":"profile_photo_missing","message":"Profile photo could not be loaded."})
    try:
        result = generate_profile_scene(user_id=user.id, profile_photo_path=photo_path, style=style, brand_primary=kit.get("primary") or "#1F4D3A", db=db)
    except Exception as exc:
        logger.warning(f"Scene generation failed for user {user.id}: {exc}")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail={"code":"scene_generation_failed","message":"Could not generate the AI scene right now. Real photo/circle fallback will be used."}) from exc
    storage = get_storage_backend()
    version = int(profile.profile_photo_scene_version or 0) + 1
    key = f"profile_photos/{user.id}/scene_{result['style']}_v{version}.png"
    storage.put(key, result["png_bytes"], content_type="image/png")
    old_key = profile.profile_photo_scene_key
    profile.profile_photo_scene_key = key
    profile.profile_photo_scene_style = result["style"]
    profile.profile_photo_scene_version = version
    profile.profile_photo_scene_face_box = result.get("face_box")
    profile.profile_photo_mode = "ai_scene"
    profile.updated_at = datetime.datetime.now(datetime.timezone.utc)
    db.commit()
    if old_key and old_key != key:
        try: storage.delete(old_key)
        except Exception: pass
    return _brand_kit_response(user.id, db)


@router.get("/brand/profile-photo/scene")
def get_profile_scene(
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_readonly_db),
) -> Response:
    from app.models.profile import Profile
    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    key = profile.profile_photo_scene_key if profile else None
    if not key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="AI scene not found.")
    storage = get_storage_backend()
    try:
        data = storage.get(key)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="AI scene not found.") from exc
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "no-store", "X-AI-Generated":"true"})


@router.get("/brand/profile-photo/character")
def get_profile_character(
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_readonly_db),
) -> Response:
    from app.models.profile import Profile

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    key = profile.profile_photo_character_key if profile else None
    if not key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Character avatar not found.")
    storage = get_storage_backend()
    try:
        data = storage.get(key)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Character avatar not found.") from exc
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.get("/brand/profile-photo")
def get_profile_photo(
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_readonly_db),
) -> Response:
    from app.models.profile import Profile

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    key = (profile.profile_photo_thumb_key or profile.profile_photo_key) if profile else None
    if not key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Profile picture not found."
        )
    storage = get_storage_backend()
    try:
        data = storage.get(key)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Profile picture not found."
        ) from exc
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.get("/brand/profile-photo/card-preview")
def get_profile_card_preview(
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_readonly_db),
) -> Response:
    """Render a local $0 sample 4:5 editorial character poster using the user's Customize assets."""
    from app.services.image_gen.brand_kit import get_brand_kit
    from app.services.image_gen.profile_card import render_profile_card

    kit = get_brand_kit(user.id, db=db)
    photo_source: Any = kit.get("profile_photo_path")
    if not photo_source:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile picture not found.")

    requested_mode = str(kit.get("profile_photo_mode") or "real_cutout")
    mode_used = "real_cutout"
    storage = get_storage_backend()
    if requested_mode == "ai_scene" and kit.get("profile_photo_scene_key"):
        try:
            scene_bytes = storage.get(str(kit["profile_photo_scene_key"]))
            if scene_bytes:
                photo_source = scene_bytes
                mode_used = "ai_scene"
        except Exception:
            pass
    elif requested_mode == "character_avatar" and kit.get("profile_photo_character_key"):
        try:
            char_bytes = storage.get(str(kit["profile_photo_character_key"]))
            if char_bytes:
                photo_source = char_bytes
                mode_used = "character_avatar"
        except Exception:
            pass

    brand_subject = kit.get("brand_name") or "AI Workflows"
    png_bytes = render_profile_card(
        headline=f"Stop! Why you need to master {brand_subject}?",
        brand_kit=kit,
        photo_path=photo_source,
        preset="linkedin_4x5",
        photo_mode=mode_used,
        feature_rows=[
            "AI in E-commerce",
            "AI in Digital Marketing",
            "AI in Creative Design",
            "AI Across Operations",
        ],
    )
    return Response(content=png_bytes, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.delete("/brand/profile-photo")
def delete_profile_photo(
    user: User = Depends(require_customization_enabled),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    from app.models.profile import Profile

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    if profile:
        storage = get_storage_backend()
        for k in (profile.profile_photo_key, profile.profile_photo_thumb_key):
            if k:
                try:
                    storage.delete(k)
                except Exception:
                    pass
        profile.profile_photo_key = None
        profile.profile_photo_thumb_key = None
        profile.profile_photo_short_side_px = None
        profile.profile_photo_consent_at = None
        profile.profile_photo_consent_version = None
        profile.use_profile_photo_in_posts = False
        profile.updated_at = datetime.datetime.now(datetime.timezone.utc)
        db.commit()
    return _brand_kit_response(user.id, db)
