# zain-support-pipeline

Ticket triage for an Iraqi mobile-wallet support team. Customers write to a **Telegram bot** in Iraqi dialect (also Arabizi and English mix). A small local model reads each ticket and proposes the category, priority, transaction details and a short draft reply. **Code** checks the proposal and either routes the ticket to a team queue or escalates it to a human agent. **People approve every reply**: nothing is sent automatically, no transaction is ever touched.

Agentic AI Challenge Iraq · Topic 06 — Support Pipeline Automation.

**Dataset:** [murtadha-lap/iraqi-wallet-support-tickets](https://huggingface.co/datasets/murtadha-lap/iraqi-wallet-support-tickets) on Hugging Face: 1,200 synthetic Iraqi-dialect tickets used to train and evaluate the triage model. See [Dataset](#dataset).

> **Status: MVP.** The full system runs end to end (Telegram → triage → checks → queues → approval → reply). Triage runs on local Qwen3.5-4B models served by vLLM, tried in the **live order** you set in Admin → Models (model 2 runs only if model 1 fails); see [Models](#models).

## Contents

- [Architecture](#architecture-three-layers)
- [What each role sees](#what-each-role-sees)
- [How one ticket flows](#how-one-ticket-flows)
- [Quick start](#quick-start-no-docker)
- [Models](#models)
- [Telegram bot](#telegram-bot)
- [Configuration](#configuration)
- [Run with Docker](#run-with-docker)
- [Tests](#tests)
- [Project structure](#project-structure)
- [Dataset](#dataset)
- [Failure modes](#failure-modes-and-how-they-are-handled)
- [Troubleshooting](#troubleshooting)
- [Roadmap](#roadmap)
- [Disclosure](#disclosure-models-tools-data-ai-assistants)

## Architecture: three layers

```text
 Browser ──► Next.js frontend (shadcn/ui)  ──/api rewrite──►  FastAPI backend  ──►  PostgreSQL
             agent / team workspace                           │  SQLModel + Pydantic
             admin console                                    │  pipeline: model → checks → route/escalate
 Telegram bot ──► long polling inside the backend ───────────►│  (customers write here)
                                                              ▼
                                                   model providers (one per row in Admin → Models)
                                                   • vLLM (local, OpenAI-compatible): several model ids / LoRA adapters
                                                   • Claude API (cloud, comparison only by default)
                                                   • any OpenAI-compatible cloud API
```

| layer | stack | folder |
| --- | --- | --- |
| Frontend | Next.js 15 (App Router), React 19, TypeScript, Tailwind v4, shadcn/ui, TanStack Query/Table, react-hook-form + zod, Recharts, MDXEditor (markdown draft editor) | [`frontend/`](frontend/) |
| Backend | FastAPI, SQLModel, Pydantic v2, official `openai` SDK (vLLM / OpenAI-compatible) and `anthropic` SDK | [`backend/`](backend/) |
| Database | PostgreSQL 16 (Docker) or SQLite (local dev) | — |
| Local model | Qwen3.5-4B + LoRA served by vLLM | [`docs/vllm.md`](docs/vllm.md) |

No LangChain: the plain SDKs give direct access to token logprobs (the confidence score) and structured outputs. The HTTP API is specified in [`docs/api-contract.md`](docs/api-contract.md); interactive docs run at `http://localhost:8000/docs`.

## What each role sees

Customers do not sign in. They write to the Telegram bot and get the approved reply in the same chat ([Telegram bot](#telegram-bot)). Everyone below is staff.

| role | home | what they do |
| --- | --- | --- |
| Agent | `/app/inbox` | **Review queue** of tickets the model was not sure about, filterable by reason (low confidence, two problems, instruction in text, ungrounded field, …). Correct labels, route to a team, or answer. |
| Team member | `/app/team` | Their team's queue (Transfers, Accounts, Cards, Payments, Agent network, Security, General support). Edit the draft and approve, or send the ticket back to agents. |
| Admin | `/app/admin` | Dashboard (KPIs, daily volume, categories, confidence histogram), batches (one model over the test split: accuracy, safety, latency and cost), models, users, teams and routing, threshold and settings, exports. |

The **ticket workspace** (`/app/tickets/{id}`) is the main screen for agents and teams:

- the customer message with the extracted reference, amount and date highlighted where they appear in the text;
- the model panel: model and prompt version, confidence against the threshold with the top alternative categories, extracted fields, flags, and each check with pass / fail;
- a markdown draft editor (MDXEditor, right-to-left for Arabic) with autosave, word count and "restore AI draft";
- actions: **Approve & send** (preview of the exact reply, confirmation required), route to team, send back, close, re-run triage with another model, edit labels (side panel), triage history (side panel), activity timeline.

Ctrl+K opens a command menu (jump to a page or a ticket number); light and dark themes are supported.

## How one ticket flows

```text
 1 · Request            2 · AI triage                 3 · People decide                  4 · Done
 ───────────            ─────────────                 ─────────────────                  ────────
 Customer writes  ──►   Model reads it, code    ──┬─► AI sure   → team queue:     ──┬─►  Answered: reply sent
 to the Telegram        checks the proposal       │   team edits & approves         │    to the Telegram chat
 bot                    (new / processing)        │                                 │
                                                  └─► AI unsure → agent review: ────┤
                                                      agent fixes labels, picks     │
                                                      the team or answers           └─►  Closed: no reply needed
```

1. A customer writes to the Telegram bot. The backend calls model 1 of the live order with JSON-schema constrained output (`category` first). If that model fails (server down, timeout, invalid answer), model 2 runs, then model 3.
2. **Confidence** = probability of the category tokens from the model's logprobs, not a number the model reports about itself. The threshold is calibrated on the validation split.
3. **Checks (code, not model):** schema valid · reference / amount / date are substrings of the ticket text (otherwise blanked) · confidence ≥ threshold · one problem only.
4. All pass → the AI is sure: routed to the team from the routing table, with the draft. Any fail → the AI is not sure: escalated to the agents' review queue with the reason, and an agent decides the team or answers.
5. A person edits and approves; the reply goes back to the customer's Telegram chat. Every decision is stored; corrections export as training data (`/api/export/corrections.jsonl`) for the next LoRA round.

## Quick start (no Docker)

Prerequisites: Python 3.12, Node 22+, pnpm. Use **two terminals**, both starting in the repo folder.

> Call Python tools through `python -m …` (`python -m pip`, `python -m uvicorn`, `python -m pytest`). On Windows machines with an Application Control policy, the `.exe` launchers inside `.venv\Scripts` are blocked, while `python.exe` is allowed.

**Terminal 1 — backend** (<http://localhost:8000>)

```powershell
cd backend
python -m venv .venv
.venv\Scripts\activate                 # Linux/macOS: source .venv/bin/activate
python -m pip install -r requirements.txt
python -m app.seed --reset --demo      # teams, routing, models, users + 60 demo Telegram tickets waiting for triage
python -m uvicorn app.main:app --port 8000
```

**Terminal 2 — frontend** (<http://localhost:3000>)

```powershell
cd frontend
pnpm install
pnpm dev                               # or: pnpm build; pnpm start
```

Open <http://localhost:3000>. The login page has three demo cards (Admin, Agent, Team): one click signs you in. The seeded staff accounts:

| account | password | role |
| --- | --- | --- |
| admin@zain.local | Admin123! | admin |
| agent@zain.local, agent2@zain.local | Agent123! | agent |
| transfers@zain.local (also accounts@, cards@, payments@, agent_network@, security@, general_support@) | Team123! | team member |

The demo tickets belong to six seeded Telegram contacts (no chat linked, so approving them sends nothing). `python -m app.seed --reset --demo` wipes the local database and recreates this demo state; run it again whenever you want a clean start.

## Models

The seed creates three model rows:

| model | provider | address | after seeding |
| --- | --- | --- | --- |
| Qwen3.5-4B + LoRA (vLLM) | `vllm` | `http://localhost:8001/v1`, model id `zain-triage-lora` | on, **live #1** |
| Qwen3.5-4B base (vLLM) | `vllm` | `http://localhost:8001/v1`, model id `Qwen/Qwen3.5-4B` | on, **live #2** |
| Claude Opus 5.5 (cloud) | `anthropic` | Claude API, model id `claude-opus-5-5`, $4 / $20 per 1M tokens | off |

There is no offline model: until vLLM runs (or a cloud model is set up), triage fails and tickets go to the agents with reason *model error*. The demo seed leaves its tickets as *New*; press **Triage N waiting** on the admin dashboard once a model is up.

### Live order (real tickets) and fallback

**Admin → Models → Live order** lists the models real Telegram tickets use, in priority order. Model 1 runs first. Only when it **fails** (server down, timeout, invalid answer after retries, refusal) does model 2 run, then model 3. A low-confidence answer is not a failure: the ticket goes to an agent as usual. The ticket's triage panel says when a fallback model answered and why the earlier one failed. Cloud models in the order are skipped for live tickets unless **Allow cloud for live tickets** is on. Disabling a model removes it from the order.

### Use the real model

1. Serve the model with vLLM on port 8001: [`docs/vllm.md`](docs/vllm.md). Each LoRA adapter name is its own model id, and several vLLM servers on different ports are several rows.
2. In **Admin → Models**, press **Test** on the vLLM row (it runs a sample Arabic ticket and shows the result).
3. Put it in the **Live order** where you want it. New Telegram tickets now go to it.

### Batches: compare models on the test split

A batch runs **one** model you pick over the dataset's locked test split (`data/test.jsonl`, 200 tickets, downloaded from Hugging Face if missing). It never creates tickets or touches the queues, and the live order plays no part. Before it starts, the dialog shows the expected cost: free for a local model, or tokens × the model's price for a cloud model (estimated from the model's past calls, or from text length the first time). The batch page then shows:

- outcome: how many tickets would be routed, escalated, or failed, and the escalation reasons;
- accuracy against gold labels: category accuracy, macro F1, per-category F1, field exact match, invented references, escalation agreement, the most confused category pairs;
- safety: **auto-routed accuracy** (of the tickets sent straight to a team, how many had the right category) and **escalation recall** (of the tickets that should reach a person, how many did);
- speed and cost: latency p50 / p95, tokens, real cost from the API's token usage, and cost per 1,000 tickets;
- every ticket with gold vs model answer, filterable to wrong categories, escalations or failures.

### Cloud models

Set the key in the backend environment before starting it (`ANTHROPIC_API_KEY`, or the variable named in the model's `api_key_env`; the database stores only the variable name, never the key). Enable the row in **Admin → Models**. Batches on the test split can always use it. Live tickets use it only when it is in the live order **and** **Admin → Settings → Allow cloud for live tickets** is on, because customer text must not leave the operator's server. Prices per 1M tokens can be set on the model (empty = the list price for known Claude models) and drive the batch cost. Claude requests use server-side refusal fallback by default (a switch on the model form).

## Telegram bot

The Telegram bot is how customers reach support: there is no customer website or customer login.

1. In Telegram, open **@BotFather**, send `/newbot` and copy the token.
2. In **Admin → Settings → Telegram bot**, paste the token and press **Save & connect**. The backend checks it with Telegram, stores it in the database and never returns it (only the last 4 characters).
3. Each private text message to the bot becomes a `telegram` ticket owned by a Telegram contact created for that chat (role `customer`, shown as *Telegram contact*; it cannot sign in). It is auto-triaged, checked and routed or escalated like any ticket, and the customer gets the ticket number. Messages sent while that customer has an open Telegram ticket are added to it as follow-ups; after it is resolved, the next message opens a new ticket.
4. **Approve & send** on a Telegram ticket delivers the reply to the chat. The ticket timeline shows whether delivery worked.

The backend uses long polling, so no public URL or webhook is needed. Telegram allows one polling process per bot, so run a single backend process for a given token. **Receive messages** off stops new tickets; replies to existing Telegram tickets are still delivered while a token is saved.

## Configuration

Environment variables (backend, see [`backend/.env.example`](backend/.env.example)):

| variable | default | notes |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///./zsp.db` | or `postgresql+psycopg://user:pw@host/db` |
| `JWT_SECRET` | dev value | **change in production** |
| `COOKIE_SECURE` | false | true behind HTTPS |
| `FRONTEND_ORIGIN` | <http://localhost:3000> | CORS origins, comma separated |
| `DATA_DIR` | `<repo>/data` | used by `--demo` |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `VLLM_API_KEY` | — | only the ones your models need |

The frontend reads `BACKEND_URL` (default <http://localhost:8000>) and proxies `/api/*` there, so the auth cookie stays first-party.

Runtime settings (Admin → Settings): confidence threshold (0.80), prompt version (`triage_v1`), escalate when there is no confidence (on), auto-triage new tickets (on), allow cloud for live tickets (off), retries on invalid output (1), batch concurrency (8).

## Run with Docker

```bash
docker compose up --build                 # PostgreSQL + backend + frontend, seeded with demo data
docker compose --profile gpu up --build   # + vLLM on an NVIDIA GPU (put the LoRA adapter in ./adapters/zain-triage-lora)
```

## Tests

```bash
cd backend && python -m pytest                    # 37 tests: confidence, checks, pipeline + fallback, API flows, roles, batches + cost
cd frontend && pnpm exec tsc --noEmit && pnpm lint && pnpm build
```

## Project structure

```text
backend/            FastAPI app: routers, pipeline, checks, confidence, LLM providers, seed, tests
frontend/           Next.js app: staff workspace, admin console, shared components
data/               dataset download target (git-ignored; the dataset lives on Hugging Face)
schemas/            ticket.schema.json (dataset row format)
docs/               api-contract.md, vllm.md
docker-compose.yml  PostgreSQL + backend + frontend (+ vLLM with --profile gpu)
```

## Dataset

The dataset is published on Hugging Face: **[murtadha-lap/iraqi-wallet-support-tickets](https://huggingface.co/datasets/murtadha-lap/iraqi-wallet-support-tickets)**. It has 1,200 synthetic tickets (train 900 / val 100 / test 200, the test split locked) in the format of [`schemas/ticket.schema.json`](schemas/ticket.schema.json). They cover the nine categories, five regions plus generic dialect, very short to long tickets, and planted edge cases: no reference, two problems in one, amounts in words, Arabizi, English mix, text that tries to instruct the model.

It is the training data for the triage model: **train** (900) fine-tunes the Qwen3.5-4B LoRA adapter, **val** (100) calibrates the confidence threshold and picks checkpoints, and **test** (200) is held out for the final comparison (prompt-only vs fine-tuned vs cloud). Corrections that staff make in the app export as more training rows (`/api/export/corrections.jsonl`) for the next LoRA round.

Download the splits into `data/` (git-ignored), where the demo seed and the examples below expect them:

```bash
hf download murtadha-lap/iraqi-wallet-support-tickets data/train.jsonl data/val.jsonl data/test.jsonl data/examples.json --repo-type dataset --local-dir .
```

The 48 per-agent source files the splits were built from are in the dataset's `raw/` folder.

To evaluate a model, start a batch in **Admin → Batches → New batch** and pick the model: it runs over `data/test.jsonl` (downloaded automatically if missing) and the batch page shows category accuracy, macro F1, per-category F1, field exact match, invented references, escalation agreement and the most confused category pairs.

## Failure modes and how they are handled

| failure | handling |
| --- | --- |
| Model invents a reference or amount | grounding check: values must appear in the text, otherwise blanked and escalated |
| Model is confidently wrong | confidence from token logprobs, threshold calibrated on validation; below it → a person |
| Two problems in one ticket | escalated, never split by guessing |
| Ticket text tries to instruct the model | ticket is data only; output forced to the schema; flagged and escalated; the model can take no action |
| Invalid JSON | schema-constrained decoding, one retry, then escalated (`model_error`) |
| Cloud model sees live customer text | blocked unless an admin enables it; cloud is for synthetic comparison |
| Phone numbers in logs | masked by a logging filter |

## Troubleshooting

| symptom | fix |
| --- | --- |
| `Program 'pip.exe' / 'uvicorn.exe' failed to run: An Application Control policy has blocked this file` | use `python -m pip …`, `python -m uvicorn …`, `python -m pytest` |
| `cd frontend` fails from the backend terminal | open a second terminal in the repo folder; the frontend is a sibling of `backend/` |
| VS Code Source Control shows thousands of `.venv` files | the view is stale: press ↻ Refresh in Source Control; `.venv/` is ignored |
| Arabic sent with `curl` from Git Bash on Windows arrives as `???` | a Windows command-line encoding issue, not the app; send JSON from a file (`curl -d @ticket.json`) or use the browser / Python |
| Port 3000 or 8000 already in use | stop the old server (Ctrl+C in its terminal) or start on another port |

## Roadmap

From the design brief, MVP on 8 November:

- [x] Synthetic dataset with planted edge cases, test split locked
- [x] End-to-end pipeline with checks, routing, escalation and human approval
- [x] Review screen, team queues, Telegram bot intake, admin console
- [ ] Interview 2–3 support agents; confirm categories, teams and priority rules
- [ ] Prompt-only baseline numbers for Qwen3.5-4B on the test split
- [ ] LoRA fine-tune; calibrate the threshold on validation
- [ ] Final comparison: prompt-only vs fine-tuned vs cloud, with 95% bootstrap intervals
- [ ] 50 human-written tickets and injection tests
- [ ] Stretch: weekly pattern report; GRPO/DAPO with code-computed rewards

## Disclosure: models, tools, data, AI assistants

| item | use |
| --- | --- |
| Qwen3.5-4B (open weights, Apache 2.0) + LoRA | main triage model, served with vLLM on one GPU |
| Claude Opus 5.5 via the Claude API | optional cloud comparison on the synthetic test set |
| Claude (Anthropic) as AI assistant | generated the synthetic dataset (multi-agent, checked by scripts), and helped write the code, docs and plan |
| Data | 100% synthetic; names, numbers and references are invented. No real customer data |
| Libraries | FastAPI, SQLModel, Pydantic, openai and anthropic SDKs, Next.js, shadcn/ui, TanStack, Recharts, MDXEditor, PostgreSQL, vLLM, Docker |
