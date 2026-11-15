// Mirrors docs/api-contract.md. Change the contract first, then this file.

// ai_agent: the AI team member that reviews batch tickets; it never signs in.
export type Role = "customer" | "agent" | "team_member" | "admin" | "ai_agent"
export type Category =
  | "failed_transfer"
  | "wrong_recipient"
  | "login_problem"
  | "agent_dispute"
  | "card_issue"
  | "topup_balance"
  | "bill_payment"
  | "suspected_fraud"
  | "general_question"
export type Priority = "high" | "medium" | "low"
export type Channel = "app" | "whatsapp" | "telegram"
export type Flag =
  | "missing_reference"
  | "amount_unit_inferred"
  | "mixed_issue"
  | "instruction_in_text"
  | "ambiguous_category"
  | "money_already_gone"
export type TicketStatus = "new" | "processing" | "routed" | "escalated" | "resolved" | "closed"
export type EscalationReason =
  | "low_confidence"
  | "no_confidence"
  | "mixed_issue"
  | "instruction_in_text"
  | "ambiguous_category"
  | "grounding_failed"
  | "model_error"
  | "manual"
export type Provider = "vllm" | "openai_compatible" | "anthropic" | "google" | "groq" | "openrouter"
export type CheckName = "schema" | "grounding" | "confidence" | "single_issue"
export type DecisionAction =
  | "relabel"
  | "route"
  | "approve"
  | "escalate"
  | "close"
  | "retriage"
  | "assign"
  | "reopen"
  | "draft_saved"
  | "telegram_sent"
  | "telegram_failed"
export type BatchStatus = "queued" | "running" | "completed" | "failed"

export interface Option<K extends string = string> {
  key: K
  label: string
  label_ar?: string
  description?: string
  is_cloud?: boolean
}

export interface Meta {
  categories: Option<Category>[]
  priorities: Option<Priority>[]
  channels: Option<Channel>[]
  flags: Option<Flag>[]
  statuses: Option<TicketStatus>[]
  escalation_reasons: Option<EscalationReason>[]
  roles: Option<Role>[]
  providers: Option<Provider>[]
}

export interface User {
  id: number
  email: string
  full_name: string
  role: Role
  team_key: string | null
  team_name: string | null
  is_active: boolean
  created_at: string
}

export interface Team {
  key: string
  name: string
  name_ar: string
  description: string
  color: string
  member_count: number
  open_tickets: number
}

export interface RoutingRule {
  category: Category
  team_key: string
  default_priority: Priority
}

export interface ModelConfig {
  id: number
  name: string
  provider: Provider
  model_id: string
  base_url: string | null
  /** Environment variable read when no key is saved on the model. */
  api_key_env: string | null
  /** The model has a usable key: saved in Admin → Models, or in that environment variable. */
  has_api_key: boolean
  api_key_source: "stored" | "env" | null
  /** Last 4 characters of the saved key. The key itself is never sent back. */
  api_key_hint: string | null
  is_cloud: boolean
  supports_logprobs: boolean
  temperature: number | null
  max_tokens: number
  timeout_s: number
  effort: "low" | "medium" | "high" | null
  use_fallbacks: boolean
  enabled: boolean
  /** Position in the live fallback order (1 = tried first); null = not used for live tickets. */
  live_priority: number | null
  /** USD per 1M tokens; null on a cloud model = the known list price. */
  price_in_per_mtok: number | null
  price_out_per_mtok: number | null
  /** Local model: no token cost. */
  is_free: boolean
  effective_price_in: number | null
  effective_price_out: number | null
  notes: string
  created_at: string
  updated_at: string
}

export type ModelConfigInput = Omit<
  ModelConfig,
  | "id"
  | "created_at"
  | "updated_at"
  | "api_key_env"
  | "has_api_key"
  | "api_key_source"
  | "api_key_hint"
  | "is_cloud"
  | "live_priority"
  | "is_free"
  | "effective_price_in"
  | "effective_price_out"
> & {
  /** Write-only. Left out: the saved key stays; null: remove it. */
  api_key?: string | null
}

export interface Settings {
  confidence_threshold: number
  prompt_version: string
  system_prompt: string
  escalate_without_confidence: boolean
  auto_triage: boolean
  allow_cloud_for_live_tickets: boolean
  max_retries: number
  batch_concurrency: number
}

export interface TelegramStatus {
  enabled: boolean
  token_set: boolean
  token_hint: string | null
  bot_username: string | null
  bot_name: string | null
  chats: number
  state: "running" | "error" | "stopped"
  last_error: string | null
  last_update_at: string | null
}

export interface ExtractedFields {
  transaction_ref: string | null
  amount_iqd: number | null
  amount_text: string | null
  date: string | null
  date_text: string | null
}

export interface Check {
  name: CheckName
  passed: boolean | null
  detail: string
}

export interface Triage {
  id: number
  ticket_id: number
  model_config_id: number | null
  model_name: string
  model_id: string
  provider: Provider
  prompt_version: string
  threshold: number
  category: Category | null
  secondary_category: Category | null
  priority: Priority | null
  fields: ExtractedFields
  flags: Flag[]
  draft_reply: string
  confidence: number | null
  category_probs: Partial<Record<Category, number>> | null
  checks: Check[]
  decision: "routed" | "escalated"
  escalation_reason: EscalationReason | null
  latency_ms: number
  tokens_in: number | null
  tokens_out: number | null
  raw_output: string | null
  error: string | null
  /** Live fallback: models tried before this one that failed. */
  fallback_errors: { model_name: string; error: string }[]
  created_at: string
}

export interface Message {
  id: number
  ticket_id: number
  author_type: "customer" | "staff" | "system"
  author_name: string
  body_md: string
  created_at: string
}

export interface Decision {
  id: number
  ticket_id: number
  user_id: number | null
  user_name: string
  user_role: Role | null
  action: DecisionAction
  before: Record<string, unknown> | null
  after: Record<string, unknown> | null
  draft_edited: boolean | null
  /** approve: 0 = AI draft sent as is, 1 = rewritten */
  edit_ratio: number | null
  /** approve / relabel: the model whose draft the person worked on */
  model_name: string | null
  note: string
  created_at: string
}

export interface TicketListItem {
  id: number
  ref: string
  channel: Channel
  text_preview: string
  status: TicketStatus
  category: Category | null
  priority: Priority | null
  team_key: string | null
  team_name: string | null
  confidence: number | null
  escalation_reason: EscalationReason | null
  flags: Flag[]
  customer_name: string | null
  assignee_id: number | null
  assignee_name: string | null
  is_synthetic: boolean
  batch_id: number | null
  batch_name: string | null
  message_count: number
  created_at: string
  updated_at: string
}

export interface TicketDetail extends TicketListItem {
  text: string
  secondary_category: Category | null
  fields: ExtractedFields
  escalation_note: string | null
  draft_md: string
  ai_draft: string
  customer: { id: number; full_name: string; email: string } | null
  triage: Triage | null
  triage_history: Triage[]
  messages: Message[]
  decisions: Decision[]
  gold: Record<string, unknown> | null
  batch_id: number | null
  triaged_at: string | null
  resolved_at: string | null
}

export interface Page<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export interface BatchEval {
  n: number
  category_accuracy: number
  macro_f1: number
  field_exact: number
  invented_refs: number
  escalation_agreement: number
  /** Of the tickets sent straight to a team, share with the right category. */
  routed_accuracy?: number | null
  /** Of the tickets that should reach a person, share that did. */
  escalation_recall?: number | null
  confusions: { gold: Category; predicted: Category; count: number }[]
  per_category: { category: Category; precision: number; recall: number; f1: number; support: number }[]
}

export interface Batch {
  id: number
  name: string
  model_config_id: number
  model_name: string
  provider: Provider | null
  is_free: boolean
  dataset: string
  status: BatchStatus
  total: number
  processed: number
  routed: number
  escalated: number
  failed: number
  avg_confidence: number | null
  per_team: Record<string, number>
  escalation_reasons: Record<string, number>
  eval: BatchEval | null
  tokens_in: number | null
  tokens_out: number | null
  cost_usd: number | null
  est_cost_usd: number | null
  latency_p50_ms: number | null
  latency_p95_ms: number | null
  /** What people did with the batch's tickets in the queues (the AI team member's replies left out). */
  human: HumanStats
  /** The AI team member on this batch: its run, and how many drafts it had to edit. */
  ai_review: AiReview
  error: string | null
  created_by_name: string
  created_at: string
  started_at: string | null
  finished_at: string | null
  duration_s: number | null
}

export interface BatchEstimate {
  items: number
  is_free: boolean
  price_in_per_mtok: number | null
  price_out_per_mtok: number | null
  tokens_in_per_item: number
  tokens_out_per_item: number
  basis: "history" | "rough"
  est_cost_usd: number | null
}

export interface HumanStats {
  tickets: number
  handled: number
  open: number
  /** Approved replies. */
  replies: number
  /** Share of replies sent exactly as the AI wrote them. */
  unedited_rate: number | null
  /** Mean edit size per reply: 0 = sent as is, 1 = rewritten. */
  avg_edit_ratio: number | null
  /** Share of replied tickets whose labels a person corrected. */
  relabel_rate: number | null
  /** AI triage to approved reply. */
  median_handle_s: number | null
}

export interface ModelCompareRow {
  model_name: string
  tickets: number
  escalation_rate: number | null
  avg_confidence: number | null
  replies: number
  unedited_rate: number | null
  avg_edit_ratio: number | null
  relabel_rate: number | null
  /** The AI team member's review of this model's drafts. */
  ai_reviewed: number
  ai_edited: number
  ai_edit_rate: number | null
  ai_avg_edit_ratio: number | null
}
export type AiReviewStatus = "queued" | "running" | "completed" | "failed"
export interface AiReview {
  /** null: the batch has no AI team member. */
  status: AiReviewStatus | null
  model_config_id: number | null
  model_name: string | null
  /** Tickets given to it in the last run. */
  total: number
  done: number
  /** Could not review: passed to a person in the team. */
  failed: number
  tokens_in: number | null
  tokens_out: number | null
  cost_usd: number | null
  error: string | null
  started_at: string | null
  finished_at: string | null
  /** Replies it approved. */
  reviewed: number
  sent_as_is: number
  edited: number
  /** edited / reviewed */
  edit_rate: number | null
  /** Mean edit size over every reviewed reply: 0 = as is, 1 = rewritten. */
  avg_edit_ratio: number | null
  /** Mean edit size of the edited replies only. */
  avg_edit_ratio_edited: number | null
  /** Edit size under 0.15 / 0.15–0.5 / 0.5 and more. */
  small_edits: number
  medium_edits: number
  large_edits: number
}

export interface BatchName {
  id: number
  name: string
  model_name: string
  total: number
}

/** A batch ticket: gold label, the batch model's answer, and what people did with it. */
export interface BatchTicket {
  id: number
  ref: string
  text: string
  status: TicketStatus
  gold_category: Category | null
  gold_escalate: boolean | null
  category: Category | null
  confidence: number | null
  decision: "routed" | "escalated" | null
  escalation_reason: EscalationReason | null
  team_key: string | null
  correct: boolean | null
  error: string | null
  latency_ms: number | null
  cost_usd: number | null
  final_category: Category | null
  edit_ratio: number | null
  approved_by: string | null
  approved_by_ai: boolean
  /** The AI team member's reason for its verdict. */
  review_note: string | null
}

export type BatchTicketFilter = "all" | "wrong" | "escalated" | "failed" | "edited" | "open"

export interface Overview {
  tickets_total: number
  by_status: Partial<Record<TicketStatus, number>>
  by_category: Partial<Record<Category, number>>
  by_team: Record<string, number>
  by_priority: Partial<Record<Priority, number>>
  escalation_rate: number
  avg_confidence: number | null
  auto_routed_accuracy: number | null
  drafts_sent_unedited_rate: number | null
  median_resolution_s: number | null
  daily: { date: string; created: number; resolved: number; escalated: number }[]
  confidence_histogram: { bucket: string; count: number }[]
  recent_batches: Batch[]
  /** all | live | batch | batch:<id> */
  scope: string
  human: HumanStats
  models: ModelCompareRow[]
  /** Real customer tickets still waiting for AI triage. */
  live_waiting: number
}

export interface MyStats {
  escalated_open: number
  team_open: number
  assigned_to_me: number
  resolved_today: number
  new_waiting: number
}

export interface ModelTestResult {
  ok: boolean
  latency_ms: number
  message: string
  triage: Triage | null
}

export interface TicketQuery {
  status?: string
  category?: string
  priority?: string
  team_key?: string
  escalation_reason?: string
  assignee?: string
  q?: string
  is_synthetic?: boolean
  sort?: string
  page?: number
  page_size?: number
}
