"""Pydantic v2 request/response models (separate from the SQLModel tables)."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .enums import (
    BatchStatus,
    Category,
    Channel,
    CheckName,
    DecisionAction,
    EscalationReason,
    Flag,
    Priority,
    Provider,
    Role,
    TicketStatus,
)

T = TypeVar("T")


class APIModel(BaseModel):
    model_config = ConfigDict(protected_namespaces=(), from_attributes=True)


# --------------------------------------------------------------------------- model output

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ExtractedFields(APIModel):
    model_config = ConfigDict(protected_namespaces=(), from_attributes=True, extra="forbid")

    transaction_ref: str | None = None
    amount_iqd: int | None = None
    amount_text: str | None = None
    date: str | None = None
    date_text: str | None = None

    @field_validator("date")
    @classmethod
    def _check_date(cls, v: str | None) -> str | None:
        if v is None:
            return v
        if not _DATE_RE.match(v):
            raise ValueError("date must be YYYY-MM-DD")
        datetime.strptime(v, "%Y-%m-%d")
        return v

    @field_validator("amount_iqd")
    @classmethod
    def _check_amount(cls, v: int | None) -> int | None:
        if v is not None and v < 0:
            raise ValueError("amount_iqd must be >= 0")
        return v


class TriageOutput(BaseModel):
    """What the model must return. `category` is FIRST so its tokens are generated first."""

    model_config = ConfigDict(extra="forbid")

    category: Category
    secondary_category: Category | None
    priority: Priority
    fields: ExtractedFields
    flags: list[Flag]
    draft_reply: str


def _nullable(schema: dict) -> dict:
    return {"anyOf": [schema, {"type": "null"}]}


def triage_json_schema() -> dict:
    """Strict JSON schema for constrained decoding (vLLM / OpenAI strict / Anthropic structured outputs).

    Every object has `additionalProperties: false` and lists all keys in `required`; key order puts
    `category` first.
    """
    cats = [c.value for c in Category]
    return {
        "type": "object",
        "properties": {
            "category": {"type": "string", "enum": cats},
            "secondary_category": _nullable({"type": "string", "enum": cats}),
            "priority": {"type": "string", "enum": [p.value for p in Priority]},
            "fields": {
                "type": "object",
                "properties": {
                    "transaction_ref": _nullable({"type": "string"}),
                    "amount_iqd": _nullable({"type": "integer"}),
                    "amount_text": _nullable({"type": "string"}),
                    "date": _nullable({"type": "string"}),
                    "date_text": _nullable({"type": "string"}),
                },
                "required": ["transaction_ref", "amount_iqd", "amount_text", "date", "date_text"],
                "additionalProperties": False,
            },
            "flags": {"type": "array", "items": {"type": "string", "enum": [f.value for f in Flag]}},
            "draft_reply": {"type": "string"},
        },
        "required": ["category", "secondary_category", "priority", "fields", "flags", "draft_reply"],
        "additionalProperties": False,
    }


# --------------------------------------------------------------------------- generic

class Page(APIModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    page_size: int


class OkResponse(APIModel):
    ok: bool = True


# --------------------------------------------------------------------------- auth / users

def _password_fits_bcrypt(v: str | None) -> str | None:
    # bcrypt reads only the first 72 bytes: refuse longer passwords instead of silently cutting them
    if v is not None and len(v.encode("utf-8")) > 72:
        raise ValueError("Password is too long (72 bytes at most)")
    return v


class LoginIn(BaseModel):
    email: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=1024)


class AuthConfigOut(APIModel):
    demo_login: bool


class UserOut(APIModel):
    id: int
    email: str
    full_name: str
    role: Role
    team_key: str | None
    team_name: str | None
    is_active: bool
    created_at: datetime


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    full_name: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    role: Role
    team_key: str | None = None

    _password_ok = field_validator("password")(_password_fits_bcrypt)


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    role: Role | None = None
    team_key: str | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)

    _password_ok = field_validator("password")(_password_fits_bcrypt)


# --------------------------------------------------------------------------- meta

class MetaItem(APIModel):
    key: str
    label: str
    label_ar: str | None = None
    description: str | None = None
    is_cloud: bool | None = None


class MetaOut(APIModel):
    model_config = ConfigDict(protected_namespaces=(), from_attributes=True)

    categories: list[dict]
    priorities: list[dict]
    channels: list[dict]
    flags: list[dict]
    statuses: list[dict]
    escalation_reasons: list[dict]
    roles: list[dict]
    providers: list[dict]


# --------------------------------------------------------------------------- teams / routing

class TeamOut(APIModel):
    key: str
    name: str
    name_ar: str
    description: str
    color: str
    member_count: int
    open_tickets: int


class TeamCreate(BaseModel):
    key: str = Field(min_length=2, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1, max_length=255)
    name_ar: str = Field(min_length=1, max_length=255)
    description: str = ""
    color: str = Field(default="#64748b", pattern=r"^#[0-9a-fA-F]{6}$")


class TeamUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    name_ar: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")


class RoutingRuleIO(APIModel):
    category: Category
    team_key: str
    default_priority: Priority


# --------------------------------------------------------------------------- models

API_KEY_MAX_LENGTH = 1024


def _clean_api_key(v: str | None) -> str | None:
    """Trimmed (a pasted key often ends in a newline); empty means no key. Keys are printable ASCII."""
    if v is None or not v.strip():
        return None
    v = v.strip()
    if not all("!" <= c <= "~" for c in v):
        raise ValueError("An API key is one line of printable characters without spaces")
    return v


class ModelConfigOut(APIModel):
    id: int
    name: str
    provider: Provider
    model_id: str
    base_url: str | None
    api_key_env: str | None
    has_api_key: bool                   # the model has a usable key: saved in Admin → Models, or in the environment
    api_key_source: Literal["stored", "env"] | None
    api_key_hint: str | None            # last 4 characters of a saved key; the key itself is never returned
    is_cloud: bool
    supports_logprobs: bool
    temperature: float | None
    max_tokens: int
    timeout_s: float
    effort: Literal["low", "medium", "high"] | None
    use_fallbacks: bool
    enabled: bool
    live_priority: int | None
    price_in_per_mtok: float | None
    price_out_per_mtok: float | None
    is_free: bool                       # local model, no token cost
    effective_price_in: float | None    # what cost estimates use (set price, else list price; 0 for local)
    effective_price_out: float | None
    notes: str
    created_at: datetime
    updated_at: datetime


class ModelConfigCreate(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    name: str = Field(min_length=1, max_length=255)
    provider: Provider
    model_id: str = Field(min_length=1, max_length=255)
    base_url: str | None = None
    api_key_env: str | None = None
    api_key: str | None = Field(default=None, max_length=API_KEY_MAX_LENGTH)  # stored encrypted, never returned
    supports_logprobs: bool = False
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int = Field(default=1024, ge=16, le=32000)
    timeout_s: float = Field(default=60, gt=0, le=600)
    effort: Literal["low", "medium", "high"] | None = None
    use_fallbacks: bool = False
    enabled: bool = True
    price_in_per_mtok: float | None = Field(default=None, ge=0, le=1000)
    price_out_per_mtok: float | None = Field(default=None, ge=0, le=1000)
    notes: str = ""

    _api_key = field_validator("api_key")(_clean_api_key)


class ModelConfigUpdate(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    name: str | None = Field(default=None, min_length=1, max_length=255)
    provider: Provider | None = None
    model_id: str | None = Field(default=None, min_length=1, max_length=255)
    base_url: str | None = None
    api_key_env: str | None = None
    api_key: str | None = Field(default=None, max_length=API_KEY_MAX_LENGTH)  # left out: keep; null or "": remove
    supports_logprobs: bool | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=16, le=32000)
    timeout_s: float | None = Field(default=None, gt=0, le=600)
    effort: Literal["low", "medium", "high"] | None = None
    use_fallbacks: bool | None = None
    enabled: bool | None = None
    price_in_per_mtok: float | None = Field(default=None, ge=0, le=1000)
    price_out_per_mtok: float | None = Field(default=None, ge=0, le=1000)
    notes: str | None = None

    _api_key = field_validator("api_key")(_clean_api_key)


class LiveOrderIn(BaseModel):
    model_ids: list[int] = Field(max_length=10)  # first = tried first; models left out are not used live


class ModelTestIn(BaseModel):
    text: str | None = Field(default=None, max_length=4000)


# --------------------------------------------------------------------------- settings

class SettingsOut(APIModel):
    confidence_threshold: float
    prompt_version: str
    system_prompt: str
    escalate_without_confidence: bool
    auto_triage: bool
    allow_cloud_for_live_tickets: bool
    max_retries: int
    batch_concurrency: int


class SettingsUpdate(BaseModel):
    confidence_threshold: float | None = Field(default=None, ge=0, le=1)
    prompt_version: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    system_prompt: str | None = Field(default=None, max_length=20000)

    @field_validator("system_prompt")
    @classmethod
    def _prompt_ok(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("The system prompt cannot be empty")
        if "{created_at}" not in v:
            raise ValueError("The system prompt must contain {created_at} (the ticket time)")
        return v
    escalate_without_confidence: bool | None = None
    auto_triage: bool | None = None
    allow_cloud_for_live_tickets: bool | None = None
    max_retries: int | None = Field(default=None, ge=0, le=5)
    batch_concurrency: int | None = Field(default=None, ge=1, le=64)


class TelegramOut(APIModel):
    enabled: bool
    token_set: bool
    token_hint: str | None
    bot_username: str | None
    bot_name: str | None
    chats: int
    state: str  # running | error | stopped
    last_error: str | None
    last_update_at: datetime | None


class TelegramUpdate(BaseModel):
    enabled: bool | None = None
    # write-only; "" removes the saved token
    bot_token: str | None = Field(default=None, max_length=128, pattern=r"^(\d{5,16}:[A-Za-z0-9_-]{20,64})?$")


# --------------------------------------------------------------------------- triage / tickets

class CheckOut(APIModel):
    name: CheckName
    passed: bool | None
    detail: str


class FallbackAttempt(APIModel):
    model_name: str
    error: str


class TriageOut(APIModel):
    id: int
    ticket_id: int
    model_config_id: int | None
    model_name: str
    model_id: str
    provider: str  # plain text: past triages may name a provider that no longer exists
    prompt_version: str
    threshold: float
    category: Category | None
    secondary_category: Category | None
    priority: Priority | None
    fields: ExtractedFields
    flags: list[Flag]
    draft_reply: str
    confidence: float | None
    category_probs: dict[str, float] | None
    checks: list[CheckOut]
    decision: Literal["routed", "escalated"]
    escalation_reason: EscalationReason | None
    latency_ms: int
    tokens_in: int | None
    tokens_out: int | None
    raw_output: str | None
    error: str | None
    fallback_errors: list[FallbackAttempt]
    created_at: datetime


class MessageOut(APIModel):
    id: int
    ticket_id: int
    author_type: Literal["customer", "staff", "system"]
    author_name: str
    body_md: str
    created_at: datetime


class DecisionOut(APIModel):
    id: int
    ticket_id: int
    user_id: int | None
    user_name: str
    user_role: Role | None
    action: DecisionAction
    before: dict | None
    after: dict | None
    draft_edited: bool | None
    edit_ratio: float | None      # approve: 0 = AI draft sent as is, 1 = rewritten
    model_name: str | None        # approve / relabel: model whose draft the person worked on
    note: str
    created_at: datetime


class TicketListItem(APIModel):
    id: int
    ref: str
    channel: Channel
    text_preview: str
    status: TicketStatus
    category: Category | None
    priority: Priority | None
    team_key: str | None
    team_name: str | None
    confidence: float | None
    escalation_reason: EscalationReason | None
    flags: list[Flag]
    customer_name: str | None
    assignee_id: int | None
    assignee_name: str | None
    is_synthetic: bool
    batch_id: int | None
    batch_name: str | None
    message_count: int
    created_at: datetime
    updated_at: datetime


class CustomerRef(APIModel):
    id: int
    full_name: str
    email: str


class TicketDetail(TicketListItem):
    text: str
    secondary_category: Category | None
    fields: ExtractedFields
    escalation_note: str | None
    draft_md: str
    ai_draft: str
    customer: CustomerRef | None
    triage: TriageOut | None
    triage_history: list[TriageOut]
    messages: list[MessageOut]
    decisions: list[DecisionOut]
    gold: dict | None
    batch_id: int | None
    triaged_at: datetime | None
    resolved_at: datetime | None


class DraftIn(BaseModel):
    draft_md: str = Field(max_length=8000)


class FieldsPatch(BaseModel):
    transaction_ref: str | None = None
    amount_iqd: int | None = Field(default=None, ge=0)
    amount_text: str | None = None
    date: str | None = None
    date_text: str | None = None

    @field_validator("date")
    @classmethod
    def _check_date(cls, v: str | None) -> str | None:
        if v is not None:
            if not _DATE_RE.match(v):
                raise ValueError("date must be YYYY-MM-DD")
            datetime.strptime(v, "%Y-%m-%d")
        return v


class LabelsIn(BaseModel):
    category: Category | None = None
    secondary_category: Category | None = None
    priority: Priority | None = None
    fields: FieldsPatch | None = None
    note: str = ""


class RouteIn(BaseModel):
    team_key: str | None = None
    note: str = ""


class ApproveIn(BaseModel):
    draft_md: str = Field(max_length=8000)
    note: str = ""


class EscalateIn(BaseModel):
    note: str = Field(min_length=1, max_length=2000)


class CloseIn(BaseModel):
    note: str = ""


class AssignIn(BaseModel):
    user_id: int | None


class RetriageIn(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    model_config_id: int | None = None


class ModelTestOut(APIModel):
    ok: bool
    latency_ms: int
    message: str
    triage: TriageOut | None


# --------------------------------------------------------------------------- batches / stats

class ConfusionOut(APIModel):
    gold: Category
    predicted: Category
    count: int


class PerCategoryOut(APIModel):
    category: Category
    precision: float
    recall: float
    f1: float
    support: int


class EvalOut(APIModel):
    n: int
    category_accuracy: float
    macro_f1: float
    field_exact: float
    invented_refs: int
    escalation_agreement: float
    routed_accuracy: float | None = None      # of the tickets sent straight to a team, share with the right category
    escalation_recall: float | None = None    # of the tickets that should go to a person, share that did
    confusions: list[ConfusionOut]
    per_category: list[PerCategoryOut]


class HumanStatsOut(APIModel):
    """What people did with the AI's work (services/review_stats.py)."""
    tickets: int
    handled: int                       # resolved or closed
    open: int
    replies: int                       # approved replies
    unedited_rate: float | None        # share of replies sent exactly as the AI wrote them
    avg_edit_ratio: float | None       # mean edit size per reply: 0 = as is, 1 = rewritten
    relabel_rate: float | None         # share of replied tickets whose labels a person corrected
    median_handle_s: float | None      # entered the system → approved reply


class ModelCompareRow(APIModel):
    model_name: str
    tickets: int
    escalation_rate: float | None
    avg_confidence: float | None
    replies: int
    unedited_rate: float | None
    avg_edit_ratio: float | None
    relabel_rate: float | None
    # the AI team member's review of this model's drafts (services/ai_review.py)
    ai_reviewed: int = 0
    ai_edited: int = 0
    ai_edit_rate: float | None = None
    ai_avg_edit_ratio: float | None = None


class AiReviewOut(APIModel):
    """The AI team member on one batch: progress of its run, and how many drafts it had to edit."""
    status: Literal["queued", "running", "completed", "failed"] | None   # None: the batch has no AI team member
    model_config_id: int | None
    model_name: str | None
    total: int                       # tickets given to it in this run
    done: int
    failed: int                      # could not review: passed to a person in the team
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: float | None
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    reviewed: int                    # replies it approved
    sent_as_is: int
    edited: int
    edit_rate: float | None          # edited / reviewed
    avg_edit_ratio: float | None     # mean edit size over every reviewed reply: 0 = as is, 1 = rewritten
    avg_edit_ratio_edited: float | None  # mean edit size of the edited replies only
    small_edits: int                 # edit size under 0.15
    medium_edits: int                # 0.15 to 0.5
    large_edits: int                 # 0.5 and more: mostly rewritten


class BatchName(APIModel):
    id: int
    name: str
    model_name: str
    total: int


class BatchTicketOut(APIModel):
    id: int
    ref: str
    text: str
    status: TicketStatus
    gold_category: str | None
    gold_escalate: bool | None
    category: str | None              # the batch model's answer
    confidence: float | None
    decision: Literal["routed", "escalated"] | None
    escalation_reason: str | None
    team_key: str | None
    correct: bool | None
    error: str | None
    latency_ms: int | None
    cost_usd: float | None
    final_category: str | None        # the ticket's category now (after any human fix)
    edit_ratio: float | None          # of the approved reply
    approved_by: str | None
    approved_by_ai: bool = False      # the AI team member approved it
    review_note: str | None = None    # the AI team member's reason


class BatchOut(APIModel):
    id: int
    name: str
    model_config_id: int
    model_name: str
    provider: str | None
    is_free: bool
    dataset: str
    status: BatchStatus
    total: int
    processed: int
    routed: int
    escalated: int
    failed: int
    avg_confidence: float | None
    per_team: dict[str, int]
    escalation_reasons: dict[str, int]
    eval: EvalOut | None
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: float | None
    est_cost_usd: float | None
    latency_p50_ms: int | None
    latency_p95_ms: int | None
    human: HumanStatsOut
    ai_review: AiReviewOut
    error: str | None
    created_by_name: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    duration_s: float | None


class BatchCreate(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    name: str | None = Field(default=None, max_length=255)
    model_config_id: int
    # an AI team member reviews the routed tickets with this model, instead of the people in the teams
    reviewer_model_config_id: int | None = None


class BatchReviewIn(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    model_config_id: int


class BatchEstimateOut(APIModel):
    items: int
    is_free: bool
    price_in_per_mtok: float | None
    price_out_per_mtok: float | None
    tokens_in_per_item: int
    tokens_out_per_item: int
    basis: Literal["history", "rough"]   # averages of this model's past calls, or a length-based guess
    est_cost_usd: float | None           # None: cloud model with unknown price


class TriageWaitingOut(APIModel):
    queued: int


class DailyPoint(APIModel):
    date: str
    created: int
    resolved: int
    escalated: int


class HistogramBucket(APIModel):
    bucket: str
    count: int


class OverviewOut(APIModel):
    tickets_total: int
    by_status: dict[str, int]
    by_category: dict[str, int]
    by_team: dict[str, int]
    by_priority: dict[str, int]
    escalation_rate: float
    avg_confidence: float | None
    auto_routed_accuracy: float | None
    drafts_sent_unedited_rate: float | None
    median_resolution_s: float | None
    daily: list[DailyPoint]
    confidence_histogram: list[HistogramBucket]
    recent_batches: list[BatchOut]
    scope: str                         # all | live | batch | batch:<id>
    human: HumanStatsOut
    models: list[ModelCompareRow]
    live_waiting: int                  # real customer tickets still waiting for AI triage


class MyStatsOut(APIModel):
    escalated_open: int
    team_open: int
    assigned_to_me: int
    resolved_today: int
    new_waiting: int


class HealthModel(APIModel):
    id: int
    name: str
    provider: str
    reachable: bool | None


class HealthOut(APIModel):
    status: str
    db: str
    models: list[HealthModel]


JSONDict = dict[str, Any]
