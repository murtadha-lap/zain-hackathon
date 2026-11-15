# Zain Support Pipeline — Summary

A web app that triages customer support tickets for an Iraqi mobile-wallet operator. Customers write to a Telegram bot in Iraqi Arabic dialect; the app sorts and answers them, and **a person approves every reply**.

## How it works

1. A customer sends a request to the Telegram bot.
2. A local model (gemma-4-E4B, prompt only; model 2 of the admin's live order runs only if model 1 fails) proposes the category, priority, reference/amount/date and a draft reply.
3. **Code checks it:** valid format, details really appear in the text, confidence above threshold, only one problem.
4. Checks pass (AI is sure) → routed to the right team queue. Any fail (AI not sure) → a human agent decides.
5. A person edits and approves the reply. Nothing is sent automatically. Telegram replies go back to the customer's chat.

## Roles

| Role | Does |
| --- | --- |
| Customer (no login) | Writes to the Telegram bot, gets the approved reply in the chat |
| Agent | Reviews tickets the model was unsure about |
| Team member | Edits and approves replies for their team |
| Admin | Watches the flow: dashboard by source (real customers or batches), batches, models and live order, users, routing, settings (system prompt, Telegram bot), exports |

## Dataset and training

[murtadha-lap/iraqi-wallet-support-tickets](https://huggingface.co/datasets/murtadha-lap/iraqi-wallet-support-tickets) on Hugging Face: 1,200 synthetic tickets (no real customer data).

- **train** (900): used to write the system prompt. **The model has not been fine-tuned on it yet: that is the next step.**
- **val** (100): scores a prompt before a test batch; later it calibrates the confidence threshold
- **test** (200): the locked set, kept in this repository (`backend/app/seed_data/test.jsonl`) and checked by its SHA-256
- Staff corrections in the app export as new training rows.

## Sovereign AI

The models are open weights served on our own GPU (one RTX 5060 Ti, 16 GB). Customer text does not leave the server: cloud models are blocked for live tickets by default and are used only on synthetic test tickets. The model cannot act; code checks its answer and a person approves every reply.

## Where the project stands

- [One-page update](docs/mvp-update.md): what works, what does not work yet, what is next
- [MVP result](docs/mvp-result.md) ([PDF](docs/mvp-result.pdf)): gemma-4-E4B 92.5% category accuracy and 175 of 200 tickets routed; Qwen3.5-4B 86.0% and 123
- [Statistics](docs/statistics.md): every test run and the limits of the numbers
- What is next: the test is finished by people or by an AI agent as the judge (reply edits), Qwen3.5-4B is trained and tested, all results are compared with Claude Sonnet 5.5
- [Errors and failures](docs/failure-modes.md)

## Stack

Next.js 15 frontend · FastAPI backend · SQLite/PostgreSQL · models: local vLLM models (gemma-4-E4B first, Qwen3.5-4B second, both prompt only) in a priority order with fallback, or cloud (Claude, Google Gemini, Groq, OpenRouter); batches put one model's test-split tickets into the real queues and measure accuracy, cost and how much people edit each reply · Telegram Bot API.

## Run

```bash
# terminal 1: backend (http://localhost:8000)
cd backend && python -m pip install -r requirements-dev.txt -c requirements.lock
python -m app.seed --reset --demo && python -m uvicorn app.main:app --port 8000

# terminal 2: frontend (http://localhost:3000)
cd frontend && pnpm install && pnpm dev
```

Demo login: `admin@zain.local` / `Admin123!`. Connect Telegram in **Admin → Settings → Telegram bot**. Nothing has to be downloaded: the example tickets and the test split ship with the app. Triage needs a running model, see the [README](README.md#models).
