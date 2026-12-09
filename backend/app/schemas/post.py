from typing import Any, Dict, List, Optional
import uuid
from pydantic import BaseModel, Field, field_validator


class BrandWarning(BaseModel):
    missing: List[str] = []
    message: str
    action_label: str
    action_path: str


class PostApprovalInfo(BaseModel):
    state: str
    expires_at: Optional[str] = None
    decided_at: Optional[str] = None
    channel: Optional[str] = None
    decision: Optional[str] = None


class PostListItem(BaseModel):
    id: uuid.UUID
    status: str
    run_date: str
    topic_title: str
    caption_preview: str
    created_at: str
    approval: Optional[PostApprovalInfo] = None
    angle: Optional[str] = None
    hook_type: Optional[str] = None
    hook_style: Optional[str] = None
    post_format: Optional[str] = None
    media_format: Optional[str] = "text_only"
    ai_score: Optional[int] = None
    needs_review: Optional[bool] = None
    topic: Optional[str] = None
    topic_label: Optional[str] = None
    key_facts: Optional[List[Dict[str, Any]]] = None
    has_image: bool = True
    image_url: Optional[str] = None
    thumb_url: Optional[str] = None
    image_status: str = "none"
    image_enabled: Optional[bool] = None
    image_alt_text: Optional[str] = None


class PaginatedPostsResponse(BaseModel):
    items: List[PostListItem]
    next_cursor: Optional[str] = None


class PostPublicationInfo(BaseModel):
    platform: str
    status: str
    external_url: Optional[str] = None
    error_code: Optional[str] = None
    published_at: Optional[str] = None


class ProfileCardExportInfo(BaseModel):
    preset: str = "linkedin_4x5"
    source_short_side_px: Optional[int] = None
    low_resolution: bool = False
    min_short_side_px: int = 800


class PostDetail(BaseModel):
    id: uuid.UUID
    status: str
    run_date: str
    publish_at: Optional[str] = None
    topic_title: str
    topic_url: str
    sources: List[Dict[str, Any]]
    caption: str
    hashtags: List[str]
    created_at: str
    approval: Optional[PostApprovalInfo] = None
    publications: List[PostPublicationInfo] = []
    angle: Optional[str] = None
    hook_type: Optional[str] = None
    hook_style: Optional[str] = None
    post_format: Optional[str] = None
    media_format: Optional[str] = "text_only"
    ai_score: Optional[int] = None
    needs_review: Optional[bool] = None
    topic: Optional[str] = None
    topic_label: Optional[str] = None
    key_facts: Optional[List[Dict[str, Any]]] = None
    has_image: bool = True
    image_url: Optional[str] = None
    thumb_url: Optional[str] = None
    image_status: str = "none"
    image_enabled: Optional[bool] = None
    image_alt_text: Optional[str] = None
    brand_warning: Optional[BrandWarning] = None
    image_kind: Optional[str] = None
    profile_card: Optional[ProfileCardExportInfo] = None


class ProfileCardExportRequest(BaseModel):
    preset: str = "linkedin_4x5"
    permission_confirmed: bool = False
    model_config = {"extra": "forbid"}


class PlaygroundRunCreateRequest(BaseModel):
    topic_hint: Optional[str] = None
    generate_image: Optional[bool] = None
    model_config = {"extra": "ignore"}


class PlaygroundRunCreateResponse(BaseModel):
    run_id: uuid.UUID
    status: str


class RunEventPublic(BaseModel):
    seq: int
    time: str
    elapsed_ms: Optional[int] = None
    type: str
    agent: Optional[str] = None
    status: Optional[str] = None
    message: str
    payload: Dict[str, Any] = Field(default_factory=dict)


class RunEventsResponse(BaseModel):
    run_id: uuid.UUID
    status: str
    events: List[RunEventPublic] = Field(default_factory=list)
    last_seq: int = 0


class PlaygroundCancelResponse(BaseModel):
    run_id: uuid.UUID
    status: str
    best_draft: Optional[Dict[str, Any]] = None


class PlaygroundRunDetail(BaseModel):
    id: uuid.UUID
    status: str
    current_step: Optional[str] = None
    current_node: Optional[str] = None
    round: int = 0
    max_rounds: int = 4
    current_topic_index: int = 0
    max_topics: int = 4
    current_round: int = 0
    max_rewrites: int = 4
    best_draft: Optional[Dict[str, Any]] = None
    failing_gates: List[str] = Field(default_factory=list)
    elapsed_seconds: Optional[float] = None
    last_progress_at: Optional[str] = None
    stalled: bool = False
    error_code: Optional[str] = None
    error_category: Optional[str] = None
    error_detail: Optional[str] = None
    error_reason: Optional[str] = None
    result: Optional[Dict[str, Any]] = None
    trace: Optional[Dict[str, Any]] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    created_at: str
    post_id: Optional[uuid.UUID] = None
    image_url: Optional[str] = None
    thumb_url: Optional[str] = None
    image_status: str = "none"
    image_enabled: Optional[bool] = None
    image_alt_text: Optional[str] = None
    brand_warning: Optional[BrandWarning] = None


class PostAgentTraceResponse(BaseModel):
    post_id: uuid.UUID
    trace: Optional[Dict[str, Any]] = None
    agent_trace: Optional[Dict[str, Any]] = None


class GenerationRunDetail(BaseModel):
    id: uuid.UUID
    status: str
    current_step: Optional[str] = None
    current_node: Optional[str] = None
    round: int = 0
    max_rounds: int = 4
    current_topic_index: int = 0
    max_topics: int = 4
    current_round: int = 0
    max_rewrites: int = 4
    best_draft: Optional[Dict[str, Any]] = None
    failing_gates: List[str] = Field(default_factory=list)
    elapsed_seconds: Optional[float] = None
    last_progress_at: Optional[str] = None
    stalled: bool = False
    error_code: Optional[str] = None
    error_category: Optional[str] = None
    error_detail: Optional[str] = None
    error_reason: Optional[str] = None
    trace: Optional[Dict[str, Any]] = None
    agent_trace: Optional[Dict[str, Any]] = None
    post_id: Optional[uuid.UUID] = None
    result: Optional[Dict[str, Any]] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None



class ScheduleResponse(BaseModel):
    next_draft_at: Optional[str] = None
    next_approval_at: Optional[str] = None
    next_post_at: Optional[str] = None
    approval_lead_minutes: int = 180
    timezone: Optional[str] = None
    timezone_offset: Optional[str] = None
    too_close: bool = False
    minutes_before_publish: Optional[int] = None


class ParagraphItem(BaseModel):
    index: int
    text: str
    removed: bool = False


class PublicApprovalDetail(BaseModel):
    state: str
    caption: str
    hashtags: List[str]
    topic_title: str
    topic_url: str
    display_name: str
    timezone: str
    publish_at: Optional[str] = None
    expires_at: str
    has_image: bool = True
    media_format: Optional[str] = "text_only"
    image_alt_text: Optional[str] = None
    paragraphs: List[ParagraphItem] = Field(default_factory=list)


class PublicParagraphUpdateRequest(BaseModel):
    remove_index: Optional[int] = None
    restore_index: Optional[int] = None
    removed_indices: Optional[List[int]] = None
    model_config = {"extra": "forbid"}


class DecisionRequest(BaseModel):
    decision: str
    removed_paragraph_indices: Optional[List[int]] = None
    model_config = {"extra": "forbid"}

    @field_validator("decision")
    @classmethod
    def validate_decision(cls, v: str) -> str:
        if v not in {"approved", "rejected"}:
            raise ValueError("decision must be either 'approved' or 'rejected'")
        return v


class PublicationRetryRequest(BaseModel):
    confirm_not_posted: bool = False
    model_config = {"extra": "forbid"}
