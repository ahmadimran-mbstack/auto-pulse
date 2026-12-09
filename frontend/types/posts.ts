// Type definitions for AutoPulse daily post drafts, schedules, and statuses

export type PostStatus =
  | "draft"
  | "awaiting_approval"
  | "approved"
  | "rejected"
  | "publishing"
  | "published"
  | "failed"
  | "outcome_unknown"
  | "expired";

export interface PostSource {
  title: string;
  url: string;
  published_at: string | null;
}

export interface BrandWarning {
  missing: string[];
  message: string;
  action_label: string;
  action_path: string;
}

export interface PostApprovalItem {
  state: "pending" | "approved" | "rejected" | "expired";
  expires_at?: string | null;
  decided_at?: string | null;
  channel?: "email" | "slack" | null;
  decision?: "approved" | "rejected" | null;
}

export interface PostListItem {
  id: string;
  status: PostStatus;
  run_date: string;
  topic_title: string;
  topic?: string;
  post_format?: string;
  media_format?: string;
  ai_score?: number | null;
  needs_review?: boolean;
  caption_preview: string;
  created_at: string;
  approval?: PostApprovalItem | null;
  has_image?: boolean;
  image_url?: string | null;
  thumb_url?: string | null;
  image_status?: "none" | "generating" | "ready" | "fallback_layout" | "failed";
  image_enabled?: boolean | null;
  image_alt_text?: string | null;
}

export interface PaginatedPosts {
  items: PostListItem[];
  next_cursor: string | null;
}

export interface GetPostsParams {
  limit?: number;
  cursor?: string | null;
  status?: string | null;
}

export interface PostPublicationItem {
  platform: string;
  status: "pending" | "publishing" | "published" | "failed";
  external_url: string | null;
  error_code: string | null;
  published_at: string | null;
}

export interface ProfileCardExportInfo {
  preset: string;
  source_short_side_px: number | null;
  low_resolution: boolean;
  min_short_side_px: number;
}

export interface PostDetail {
  id: string;
  status: PostStatus;
  run_date: string;
  topic_title: string;
  topic?: string;
  post_format?: string;
  media_format?: string;
  ai_score?: number | null;
  needs_review?: boolean;
  topic_url: string;
  sources: PostSource[];
  caption: string;
  hashtags: string[];
  created_at: string;
  publish_at?: string | null;
  approval?: PostApprovalItem | null;
  publications?: PostPublicationItem[];
  has_image?: boolean;
  image_url?: string | null;
  thumb_url?: string | null;
  image_status?: "none" | "generating" | "ready" | "fallback_layout" | "failed";
  image_enabled?: boolean | null;
  image_alt_text?: string | null;
  brand_warning?: BrandWarning | null;
  image_kind?: string | null;
  profile_card?: ProfileCardExportInfo | null;
}

// ---------------------------------------------------------------------------
// Writing Agents & Audit Trace Types
// ---------------------------------------------------------------------------

export interface FindingTrace {
  start: number;
  end: number;
  quote: string;
  pattern: string;
  why: string;
  fix_hint?: string | null;
}

export interface SubScoresTrace {
  vocabulary: number;
  structure: number;
  rhythm: number;
  specificity: number;
  tone: number;
}

export interface RoundTrace {
  round: number;
  text?: string;
  post_text?: string;
  score?: number;
  final_score?: number;
  subscores?: SubScoresTrace | null;
  sub_scores?: SubScoresTrace | null;
  findings: FindingTrace[];
  check_failures?: string[];
}

export interface FinderTrace {
  topic: string;
  angle: string;
  post_format: string;
  hook_type: string;
  why_now: string;
  sources: Array<{ title: string; url: string }>;
  avoided?: string[];
}

export interface GTMTrace {
  chosen_hook: string;
  hook_options: string[];
  structure?: string[];
  structure_lines?: string[];
  cta?: string | null;
  ending_strategy?: string | null;
  notes?: string[];
}

export interface GTMReviewTrace {
  hook_strength: number;
  notes?: string[];
  review_notes?: string[];
}

export interface FinalTrace {
  text?: string;
  post_text?: string;
  score?: number;
  final_score?: number;
  passed?: boolean;
  needs_review?: boolean;
  reason?: "passed" | "max_rounds" | "no_improvement" | string;
}

export interface AgentTrace {
  finder?: FinderTrace | null;
  gtm?: GTMTrace | null;
  gtm_brief?: GTMTrace | null;
  gtm_review?: GTMReviewTrace | null;
  rounds: RoundTrace[];
  final?: FinalTrace | null;
  final_score?: number;
  needs_review?: boolean;
  exit_reason?: string;
  best_round?: number;
  final_check_failures?: string[];
}

export type RunStatus =
  | "queued"
  | "started"
  | "running"
  | "done"
  | "succeeded"
  | "completed"
  | "failed"
  | "failed_quality"
  | "failed_error"
  | "timed_out"
  | "interrupted"
  | "needs_review"
  | "cancelled";
export type RunStep = "finder" | "gtm" | "drafter" | "detector" | "rewrite" | null;

export interface RunResponse {
  id?: string;
  status: RunStatus;
  current_step: RunStep | string;
  current_node?: string | null;
  round: number;
  max_rounds: number;
  best_draft?: Record<string, any> | null;
  elapsed_seconds?: number | null;
  last_progress_at?: string | null;
  stalled?: boolean;
  error_code?: string | null;
  error_category?: string | null;
  error_detail?: string | null;
  error_reason?: string | null;
  trace?: AgentTrace | null;
  agent_trace?: AgentTrace | null;
  post_id?: string | null;
  image_url?: string | null;
  thumb_url?: string | null;
  image_status?: "none" | "generating" | "ready" | "fallback_layout" | "failed";
  image_enabled?: boolean | null;
  image_alt_text?: string | null;
  brand_warning?: BrandWarning | { missing: string[]; message: string; action_label: string; action_path: string } | null;
  result?: {
    post_text?: string;
    caption?: string;
    text?: string;
    hashtags?: string[];
    image_headline?: string;
    score?: number;
    final_score?: number;
    needs_review?: boolean;
    exit_reason?: string;
    check_failures?: string[];
    error_detail?: string;
    error_code?: string;
  } | null;
}

export interface PostSchedule {
  next_draft_at: string | null;
  next_post_at: string | null;
}

export type PublicApprovalState = "pending" | "approved" | "rejected" | "expired";

export interface ApprovalParagraphItem {
  index: number;
  text: string;
  removed: boolean;
}

export interface PublicApprovalData {
  state: PublicApprovalState;
  caption: string;
  hashtags: string[];
  topic_title: string;
  topic_url: string;
  display_name: string;
  timezone: string;
  publish_at: string | null;
  expires_at: string | null;
  has_image?: boolean;
  media_format?: string;
  image_alt_text?: string | null;
  paragraphs?: ApprovalParagraphItem[];
}
