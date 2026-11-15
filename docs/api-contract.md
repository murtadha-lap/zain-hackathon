# API contract (backend ⇄ frontend)

This file is the single source of truth for the HTTP API. Backend (`backend/`, FastAPI) implements it; frontend (`frontend/`, Next.js) consumes it. If you change a shape, change it here first.

* Base path: every route is under `/api`. The frontend calls relative `/api/...`; Next.js rewrites `/api/:path*` to `${BACKEND_URL}/api/:path*` (default `http://localhost:8000`), so the browser sees one origin.
* JSON everywhere, `snake_case` keys, ISO-8601 datetimes with timezone (UTC, `Z`), dates `YYYY-MM-DD`.
* Auth: `POST /api/auth/login` sets an **httpOnly cookie `zsp_token`** (JWT, `SameSite=Lax`, `Path=/`, `Secure` in production). Every other call sends it automatically. The backend also accepts `Authorization: Bearer <jwt>` (for scripts/tests). The session lasts 12 hours without activity (the cookie is renewed while the user works) and 7 days at most; signing out, a password change or deactivation ends it on the server at once.
* Errors: FastAPI default `{"detail": "message"}` (string) with 400/401/403/404/409/429; 422 validation errors are a list of `{"type", "loc", "msg"}` (the rejected value is never echoed). 401 = not logged in or the session ended, 403 = wrong role, or a request that changes data sent from another site (`Origin` check), 429 = too many sign-in attempts (`Retry-After` header, seconds).
* `GET /api/auth/config` (public) → `{"demo_login": bool}`: whether the login page may offer the one-click demo accounts (development only).
* Pagination: `?page=1&page_size=25` (max 100) → `{"items": [...], "total": int, "page": int, "page_size": int}`.

## Enums

| name | values |
|---|---|
| `Role` | `customer` (Telegram contact, created by the bot, cannot sign in), `agent` (human reviewer of escalated / not-sure tickets), `team_member` (works a team's queue), `admin` |
| `Category` | `failed_transfer`, `wrong_recipient`, `login_problem`, `agent_dispute`, `card_issue`, `topup_balance`, `bill_payment`, `suspected_fraud`, `general_question` |
| `Priority` | `high`, `medium`, `low` |
| `Channel` | `app`, `whatsapp`, `telegram` |
| `Flag` | `missing_reference`, `amount_unit_inferred`, `mixed_issue`, `instruction_in_text`, `ambiguous_category`, `money_already_gone` |
| `TicketStatus` | `new` (waiting for triage), `processing` (model running), `routed` (passed all checks → team queue), `escalated` (needs a human agent), `resolved` (reply sent), `closed` (closed without reply) |
| `EscalationReason` | `low_confidence`, `no_confidence`, `mixed_issue`, `instruction_in_text`, `ambiguous_category`, `grounding_failed`, `model_error`, `manual` |
| `Provider` | `vllm` (local, OpenAI-compatible server), `openai_compatible` (cloud, any OpenAI-compatible API), `anthropic` (Claude API), `google` / `groq` / `openrouter` (cloud, OpenAI-compatible endpoint with a preset base URL) |
| `CheckName` | `schema`, `grounding`, `confidence`, `single_issue` |
| `DecisionAction` | `relabel`, `route`, `approve`, `escalate`, `close`, `retriage`, `assign`, `reopen`, `draft_saved` |
| `BatchStatus` | `queued`, `running`, `completed`, `failed` |

`GET /api/meta` (any logged-in user) returns all enums with labels so the UI never hard-codes them:

```json
{
  "categories": [{"key": "failed_transfer", "label": "Failed / stuck transfer", "label_ar": "حوالة فاشلة أو عالقة"}],
  "priorities": [{"key": "high", "label": "High"}],
  "channels": [{"key": "app", "label": "App"}],
  "flags": [{"key": "missing_reference", "label": "Missing reference", "description": "..."}],
  "statuses": [{"key": "new", "label": "New"}],
  "escalation_reasons": [{"key": "low_confidence", "label": "Low confidence", "description": "..."}],
  "roles": [{"key": "agent", "label": "Human agent"}],
  "providers": [{"key": "vllm", "label": "vLLM (local)", "is_cloud": false}]
}
```

## Objects

```ts
User = { id: number, email: string, full_name: string, role: Role, team_key: string | null,
         team_name: string | null, is_active: boolean, created_at: string }

Team = { key: string, name: string, name_ar: string, description: string, color: string /* hex */,
         member_count: number, open_tickets: number }

RoutingRule = { category: Category, team_key: string, default_priority: Priority }

ModelConfig = {
  id: number, name: string, provider: Provider, model_id: string,   // e.g. "zain-triage-lora" or "claude-opus-5-5"
  base_url: string | null,          // vllm / openai_compatible, e.g. "http://localhost:8001/v1"
  api_key_env: string | null,       // NAME of the env var read when no key is saved on the model
  has_api_key: boolean,             // a usable key: saved on the model, or that env var is set
  api_key_source: "stored" | "env" | null,
  api_key_hint: string | null,      // last 4 characters of the saved key; the key itself is never returned
  is_cloud: boolean,                // derived from provider
  supports_logprobs: boolean,       // true for vllm; confidence is null without it
  temperature: number | null, max_tokens: number, timeout_s: number,
  effort: "low" | "medium" | "high" | null,   // anthropic only
  use_fallbacks: boolean,           // anthropic only: server-side refusal fallback
  enabled: boolean, notes: string,
  live_priority: number | null,     // position in the live fallback order (1 = first); null = not used live
  price_in_per_mtok: number | null, price_out_per_mtok: number | null,  // USD per 1M tokens; null = list price
  is_free: boolean,                 // local (vllm): no token cost
  effective_price_in: number | null, effective_price_out: number | null, // used for cost; null = unknown
  created_at: string, updated_at: string
}

Settings = {
  confidence_threshold: number,       // 0..1, chosen on the validation split
  prompt_version: string,             // e.g. "triage_v4"
  escalate_without_confidence: boolean, // model without logprobs → escalate (default true)
  auto_triage: boolean,               // triage new Telegram tickets immediately with the live order
  allow_cloud_for_live_tickets: boolean, // default false: cloud models in the live order are skipped for live tickets
  max_retries: number,                // retries on invalid model output, default 1
  batch_concurrency: number           // parallel model calls per batch, default 8
}

ExtractedFields = { transaction_ref: string | null, amount_iqd: number | null, amount_text: string | null,
                    date: string | null, date_text: string | null }

Check = { name: CheckName, passed: boolean | null /* null = not applicable */, detail: string }

Triage = {
  id: number, ticket_id: number, model_config_id: number | null, model_name: string, model_id: string,
  provider: Provider, prompt_version: string, threshold: number,
  category: Category | null, secondary_category: Category | null, priority: Priority | null,
  fields: ExtractedFields, flags: Flag[], draft_reply: string,
  confidence: number | null,                       // P(category tokens) from logprobs
  category_probs: Record<Category, number> | null, // top alternatives when available
  checks: Check[], decision: "routed" | "escalated", escalation_reason: EscalationReason | null,
  latency_ms: number, tokens_in: number | null, tokens_out: number | null,
  raw_output: string | null,   // only for agent/admin
  error: string | null, created_at: string
}

Message = { id: number, ticket_id: number, author_type: "customer" | "staff" | "system",
            author_name: string, body_md: string, created_at: string }

Decision = { id: number, ticket_id: number, user_id: number | null, user_name: string, user_role: Role | null,
             action: DecisionAction, before: object | null, after: object | null,
             draft_edited: boolean | null,
             edit_ratio: number | null,   // approve: 0 = AI draft sent as is, 1 = rewritten (difflib, whitespace-normalised)
             model_name: string | null,   // approve / relabel: model whose triage (draft) the person worked on
             note: string, created_at: string }

TicketListItem = {
  id: number, ref: string,            // "ZS-000042"
  channel: Channel, text_preview: string, status: TicketStatus,
  category: Category | null, priority: Priority | null, team_key: string | null, team_name: string | null,
  confidence: number | null, escalation_reason: EscalationReason | null,
  flags: Flag[], customer_name: string | null, assignee_id: number | null, assignee_name: string | null,
  is_synthetic: boolean,
  batch_id: number | null, batch_name: string | null,   // tickets created by a batch
  message_count: number,
  created_at: string, updated_at: string
}

TicketDetail = TicketListItem & {
  text: string,                       // full customer message (Arabic, Arabizi, mixed)
  secondary_category: Category | null,
  fields: ExtractedFields,            // current (human-corrected if relabelled)
  escalation_note: string | null,
  draft_md: string,                   // current working draft (starts as the AI draft)
  ai_draft: string,                   // untouched AI draft of the latest triage
  customer: { id: number, full_name: string, email: string } | null,
  triage: Triage | null,              // latest
  triage_history: Triage[],           // newest first
  messages: Message[],                // oldest first (customer message is NOT duplicated here)
  decisions: Decision[],              // newest first
  gold: object | null,                // labels from an uploaded dataset row, admin/agent only
  batch_id: number | null, triaged_at: string | null, resolved_at: string | null
}
```

Only staff call the API. Customers write to the Telegram bot; each message becomes its own ticket. (`author_type = "customer"` messages exist only on tickets from before this change, when messages sent while a ticket was open were added to it.)

```ts
Batch = {
  id: number, name: string, model_config_id: number, model_name: string, status: BatchStatus,
  provider: Provider | null, is_free: boolean,
  dataset: "test" | string,   // "test" = the test split; older rows: "live" / "upload"
  total: number, processed: number, routed: number, escalated: number, failed: number,  // failed = no usable model answer
  avg_confidence: number | null, per_team: Record<string, number>, escalation_reasons: Record<string, number>,
  eval: null | {              // against the test split's gold labels
    n: number, category_accuracy: number, macro_f1: number, field_exact: number,
    invented_refs: number, escalation_agreement: number,
    routed_accuracy: number | null,    // of items that passed every check, share with the gold category
    escalation_recall: number | null,  // of items with gold escalate, share the pipeline escalated
    confusions: { gold: Category, predicted: Category, count: number }[],   // top 10
    per_category: { category: Category, precision: number, recall: number, f1: number, support: number }[]
  },
  tokens_in: number | null, tokens_out: number | null,
  cost_usd: number | null,     // API token usage × price; 0 for local; null = price unknown
  est_cost_usd: number | null, // estimate made before the run
  latency_p50_ms: number | null, latency_p95_ms: number | null,
  human: HumanStats,           // what people did with the batch's tickets
  error: string | null, created_by_name: string, created_at: string,
  started_at: string | null, finished_at: string | null, duration_s: number | null
}

HumanStats = {                 // services/review_stats.py
  tickets: number, handled: number, open: number,   // handled = resolved or closed
  replies: number,                                  // approved replies
  unedited_rate: number | null,                     // replies sent exactly as the AI wrote them
  avg_edit_ratio: number | null,                    // mean edit size per reply (0..1)
  relabel_rate: number | null,                      // replied tickets whose labels a person corrected
  median_handle_s: number | null                    // entered the system → approved reply
}

ModelCompareRow = { model_name: string, tickets: number, escalation_rate: number | null, avg_confidence: number | null,
                    replies: number, unedited_rate: number | null, avg_edit_ratio: number | null, relabel_rate: number | null }

BatchTicket = {                // a batch's ticket: gold, the batch model's answer, what people did
  id: number, ref: string, text: string, status: TicketStatus,
  gold_category: Category | null, gold_escalate: boolean | null,
  category: Category | null, confidence: number | null,      // the batch model's answer
  decision: "routed" | "escalated" | null, escalation_reason: EscalationReason | null, team_key: string | null,
  correct: boolean | null, error: string | null, latency_ms: number | null, cost_usd: number | null,
  final_category: Category | null,                           // the ticket's category now (after any human fix)
  edit_ratio: number | null, approved_by: string | null
}

BatchEstimate = { items: number, is_free: boolean, price_in_per_mtok: number | null, price_out_per_mtok: number | null,
                  tokens_in_per_item: number, tokens_out_per_item: number, basis: "history" | "rough",
                  est_cost_usd: number | null }
```

`Triage` also carries `fallback_errors: {model_name, error}[]`: models of the live order that failed before the one that answered.

## Endpoints

Role column: who may call. `staff` = agent, team_member, admin.

### Auth

| method | path | role | body → response |
|---|---|---|---|
| POST | `/api/auth/login` | public | `{email, password}` → `User` (sets cookie) · 401 on bad credentials · 403 for a Telegram contact (`customer`) |
| POST | `/api/auth/logout` | any | → `{"ok": true}` (clears cookie) |
| GET | `/api/auth/me` | any | → `User` |

### Meta, settings, stats

| method | path | role | body → response |
|---|---|---|---|
| GET | `/api/meta` | any | → see Enums |
| GET | `/api/settings` | staff | → `Settings` |
| PUT | `/api/settings` | admin | partial `Settings` → `Settings` |
| GET | `/api/stats/overview` | admin | query `source` (`all` default, `live` = real customers, `batch` = all batches) or `batch_id` → `Overview` (below), every number for that scope |
| GET | `/api/stats/me` | staff | → `{escalated_open, team_open, assigned_to_me, resolved_today, new_waiting}` (numbers) |
| GET | `/api/events` | staff | → `text/event-stream` (below): which data changed, so the UI reloads it without a refresh button |

Live updates (`backend/app/services/live.py`, `frontend/src/lib/live.ts`). The stream sends three events:

```ts
event: ready   data: {}        // first event after connecting
event: ping    data: {}        // every 15 s while nothing changes
event: change  data: Change    // after a database commit; a burst is merged into one event per 2 s

Change = {
  topics: ("tickets" | "batches" | "users" | "teams" | "routing" | "models" | "settings" | "telegram")[],
  tickets?: number[] | null    // with the "tickets" topic: ids of the changed tickets, null = too many to list
}
```

It carries no ticket content: the client loads the changed data through the normal endpoints, which apply
the role rules. The server ends a stream after 10 minutes; the browser reconnects and its session is
checked again. The stream lives in the memory of the one backend process.

```ts
Overview = {
  tickets_total: number, by_status: Record<TicketStatus, number>, by_category: Record<Category, number>,
  by_team: Record<string, number>, by_priority: Record<Priority, number>,
  escalation_rate: number, avg_confidence: number | null,
  auto_routed_accuracy: number | null,   // routed tickets later approved without relabel / all routed+resolved
  drafts_sent_unedited_rate: number | null,
  median_resolution_s: number | null,
  daily: { date: string, created: number, resolved: number, escalated: number }[],  // last 14 days
  confidence_histogram: { bucket: string, count: number }[],  // "0.0-0.1" ... "0.9-1.0"
  recent_batches: Batch[],  // last 5
  scope: string,            // "all" | "live" | "batch" | "batch:<id>"
  human: HumanStats,
  models: ModelCompareRow[], // least editing first
  live_waiting: number      // real customer tickets with status new
}
```

### Users (admin)

| method | path | body → response |
|---|---|---|
| GET | `/api/users?role=&q=&team_key=` | → `User[]` |
| POST | `/api/users` | `{email, full_name, password, role, team_key?}` → `User` · `team_key` required when role is `team_member` · role must be a staff role (400 for `customer`) |
| PATCH | `/api/users/{id}` | `{full_name?, role?, team_key?, is_active?, password?}` → `User` |
| DELETE | `/api/users/{id}` | → `{"ok": true}` (soft: sets `is_active=false`; an admin cannot deactivate themselves) |

### Teams and routing

| method | path | role | body → response |
|---|---|---|---|
| GET | `/api/teams` | staff | → `Team[]` |
| POST | `/api/teams` | admin | `{key, name, name_ar, description?, color?}` → `Team` |
| PATCH | `/api/teams/{key}` | admin | `{name?, name_ar?, description?, color?}` → `Team` |
| DELETE | `/api/teams/{key}` | admin | → `{"ok": true}` · 409 if a routing rule or user still uses it |
| GET | `/api/routing` | staff | → `RoutingRule[]` (always 9, one per category) |
| PUT | `/api/routing` | admin | `RoutingRule[]` (all 9) → `RoutingRule[]` |

Seed teams (key → routing): `transfers` (failed_transfer high, wrong_recipient high), `accounts` (login_problem medium), `agent_network` (agent_dispute medium), `cards` (card_issue medium), `payments` (topup_balance medium, bill_payment medium), `security` (suspected_fraud high), `general_support` (general_question low).

### Models (admin)

| method | path | body → response |
|---|---|---|
| GET | `/api/models` | → `ModelConfig[]` (staff may call; used by the re-triage menu) |
| POST | `/api/models` | `ModelConfig` without id/timestamps/derived fields, plus `api_key?: string` (write-only, stored encrypted) → `ModelConfig` |
| PATCH | `/api/models/{id}` | partial → `ModelConfig`. `api_key` left out keeps the saved key, a string replaces it, `null` removes it |
| DELETE | `/api/models/{id}` | → `{"ok": true}` (leaves the live order) |
| PUT | `/api/models/live-order` | `{model_ids: number[]}` (first = tried first; others leave the order) → `ModelConfig[]` · 400 for a disabled model or a duplicate |
| POST | `/api/models/{id}/test` | `{text?}` (default: a built-in sample ticket) → `{ok: boolean, latency_ms: number, message: string, triage: Triage | null}` (not saved) |

### Tickets

| method | path | role | body → response |
|---|---|---|---|
| GET | `/api/tickets` | any | query: `status` (comma list), `category`, `priority`, `team_key`, `escalation_reason`, `assignee` (`me`, `none` for unassigned, or a user id), `q` (text / ref search), `is_synthetic`, `source` (`live` = real customers, `batch` = any batch), `batch_id`, `sort` (`-created_at` default, `created_at`, `-priority`, `confidence`), `page`, `page_size` → `Page<TicketListItem>`. Scope: team_member → tickets of own team; agent/admin → all |
| GET | `/api/tickets/{id}` | any (scoped) | → `TicketDetail` · 423 for an agent or team member when the ticket is open and someone else holds it (admins can always look) |
| POST | `/api/tickets/{id}/open` | staff | → `TicketDetail`. The ticket page calls it on open: an open ticket nobody holds becomes the caller's (`assign` decision, note "Opened the ticket"); admins and finished tickets are left as they are · 423 when someone else holds it |
| PUT | `/api/tickets/{id}/draft` | staff | `{draft_md}` → `TicketDetail` (autosave; logs at most one `draft_saved` decision per user per minute) |
| PATCH | `/api/tickets/{id}/labels` | agent, admin, team_member (own team; cannot change category) | `{category?, secondary_category?, priority?, fields?, note?}` → `TicketDetail` (`relabel` decision; team follows routing table if category changed and status is routed) |
| POST | `/api/tickets/{id}/route` | agent, admin | `{team_key?, note?}` (default: team from routing table) → `TicketDetail` (status `routed`) |
| POST | `/api/tickets/{id}/approve` | agent, admin, team_member (own team) | `{draft_md, note?}` → `TicketDetail` (adds staff `Message`, status `resolved`, `approve` decision with `draft_edited`) · 400 if ticket is `new`/`processing` or draft empty |
| POST | `/api/tickets/{id}/escalate` | team_member, admin | `{note}` → `TicketDetail` (status `escalated`, reason `manual`) |
| POST | `/api/tickets/{id}/close` | staff | `{note?}` → `TicketDetail` |
| POST | `/api/tickets/{id}/assign` | staff | `{user_id: number | null}`: yourself = take an unassigned ticket; `null` = release it (holder, or an admin for a holder who is away). A released routed ticket goes to another member of the team. Admins are never assignees · 403 for another user id, 423 to take a ticket someone else holds |
| POST | `/api/tickets/{id}/retriage` | agent, admin | `{model_config_id?}` (none = the live order with fallback) → `TicketDetail` (runs synchronously, new `Triage` row) |
| POST | `/api/tickets/triage-waiting` | admin | → `{queued: number}`: triages every `new` real customer ticket (not batch tickets) with the live order, in the background |

Nothing is ever sent to a customer without a human calling `approve` (the AI team member only answers batch test tickets, which have no chat).

**Who holds a ticket** (`services/assignment.py`). A routed ticket is given at once to the active member of its team with
the fewest open tickets (ties: lower user id), so nobody has to pick it up; when the agent routes a ticket, or relabels it
to another team, the new team's member gets it. An escalated ticket has no assignee: the first agent who opens it takes
it (`POST /open`). While a ticket is open, only its holder can open or change it; every action of an agent or team member
returns 423 otherwise, and an action on an unassigned open ticket takes it. Admins are never assignees and are not locked
out. A member who is deactivated, moves team or changes role passes their open routed tickets to the rest of the team;
a new member gets the team's routed tickets nobody holds. At startup, routed tickets nobody holds are handed out.

### Batches (admin)

| method | path | body → response |
|---|---|---|
| GET | `/api/batches` | → `Batch[]` (newest first) |
| GET | `/api/batches/{id}` | → `Batch` (poll every 2 s while `queued`/`running`) |
| GET | `/api/batches/estimate?model_config_id=` | → `BatchEstimate` · 503 if the test split can't be loaded or downloaded |
| POST | `/api/batches/{id}/review` | `{model_config_id}` → `Batch`: the AI team member takes the batch's open routed tickets (also from team members) and reviews them with that model in the background; progress and results in `Batch.ai_review` · 409 while the batch runs or a review runs, 400 if there is nothing to review or the model can't run |
| POST | `/api/batches` | `{model_config_id, name?, reviewer_model_config_id?}` (a reviewer: the routed tickets go to the AI team member instead of the team members, and it reviews them when the batch is done) → `Batch`: one ticket per test-split row (`is_synthetic`, `batch_id`), triaged by that model in the background and routed / escalated into the real queues · 400 if the model can't run (vLLM unreachable, API key missing) |
| DELETE | `/api/batches/{id}` | → `{ok}`: removes the batch and its test tickets (with their triages, messages, decisions); real tickets an older batch re-triaged only lose the tag · 409 while `queued`/`running` or while the AI team member reviews it |
| GET | `/api/batches/{id}/tickets` | query `filter` (`all`, `open`, `edited`, `wrong`, `escalated`, `failed`), `page`, `page_size` → `Page<BatchTicket>` |
| GET | `/api/batches/names` | staff · → `{id, name, model_name, total}[]` for the source filter |

### Export (admin)

| method | path | response |
|---|---|---|
| GET | `/api/export/corrections.jsonl` | JSONL of resolved tickets in `schemas/ticket.schema.json` format, labels = human-confirmed final labels, `draft_reply` = text actually sent, `meta.source = "human"`, `meta.split = "train"` |
| GET | `/api/export/tickets.csv` | all tickets with final labels, status, team, confidence, escalation reason |

## Pipeline (what happens to one ticket)

1. Build messages: system prompt from the `system_prompt` setting with `{created_at}` filled, user message = ticket text (data only, never instructions).
2. Call the model with JSON-schema constrained output (`model_output_schema`: `category` first, then `secondary_category, priority, fields, flags, draft_reply`). vLLM / OpenAI-compatible: `response_format={"type": "json_schema", ...}`, `logprobs=True, top_logprobs=5`. Anthropic: `output_config.format` json_schema, `effort` from config, no temperature.
3. Parse + validate (Pydantic). Invalid → retry `max_retries` times → else escalate `model_error`.
4. Confidence: `exp(sum of logprobs of the tokens forming the category value)`; `category_probs` from top_logprobs at the first value token. `null` when the provider gives no logprobs.
5. Checks (code, not model):
   * `schema` — output parsed and valid.
   * `grounding` — `transaction_ref`, `amount_text`, `date_text` must be substrings of the ticket text; an ungrounded value is set to null and the check fails.
   * `confidence` — `confidence >= threshold`; `passed = null` when there is no confidence (then fails only if `escalate_without_confidence`).
   * `single_issue` — fails on `mixed_issue`, `instruction_in_text` or `ambiguous_category` flags, or a non-null `secondary_category`.
6. All checks pass → `routed` to the team from the routing table, priority = max(model priority, rule default), `draft_md = draft_reply`. Any check fails → `escalated` with the first failing reason (order: model_error, instruction_in_text, mixed_issue, ambiguous_category, grounding_failed, no_confidence, low_confidence); draft kept if the model wrote one.
7. Everything is stored: model, prompt version, threshold, checks, raw output, latency. Phone numbers are masked in server logs.
