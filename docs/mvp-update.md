# MVP update: one page

**Project:** Support ticket triage for an Iraqi mobile wallet (Topic 06, Support Pipeline Automation).
**Date:** 15 November 2026. Details: [MVP result](mvp-result.md) · [statistics](statistics.md) · [errors and failures](failure-modes.md) ·
[README](../README.md).

## What works

- **The main flow, end to end.** A customer writes to the Telegram bot → a local model proposes category,
  priority, fields and a draft reply → code checks the proposal → the ticket goes to a team queue or to an
  agent → a person edits and approves → the reply is delivered to the customer's chat.
- **Sovereign by design.** Open-weight models on our own GPU (one RTX 5060 Ti, 16 GB). Customer text does
  not leave the server: cloud models are blocked for live tickets by default.
- **Code decides, the model talks.** Four checks in code: valid schema, every extracted value appears in the
  text, confidence from token logprobs above the threshold, one problem only. One failed check sends the
  ticket to a person. No reply is sent without a person, and the system cannot touch money.
- **Staff app.** Agent review queue, team queues, ticket workspace, and an admin console (models and live
  order, batches, routing, users, settings, exports).
- **Model-agnostic.** Model calls are in one place. Local vLLM models, Claude, Gemini, Groq and OpenRouter are
  rows in a table, tried in a live order with fallback.
- **A dataset we built.** 1,200 synthetic Iraqi-dialect tickets (900 train, 100 validation, 200 test) on
  Hugging Face. The 200 test tickets are in the repository, locked by a checksum that code verifies.
- **Test results** (200 test tickets, prompt `triage_v5`, both models prompt only):

| | gemma-4-E4B (live) | Qwen3.5-4B |
| --- | --- | --- |
| Category accuracy | 92.5% (185 of 200) | 86.0% (172 of 200) |
| Routed straight to a team | 175, of which 94.3% in the right category | 123, of which 94.3% in the right category |
| Prompt-injection tickets sent to a person | 8 of 8 | 8 of 8 |
| Tickets that need a person and reached one | 62.9% (22 of 35) | 82.9% (29 of 35) |
| Model errors | 0 | 3 |

- **Engineering.** Backend tests on SQLite and PostgreSQL in CI, a Docker image, role checks on every
  endpoint, API keys stored encrypted and never in the repository.

## What does not work yet

- **The model is not trained.** All results are prompt only. The LoRA fine-tune has not been done.
- **The test split was used more than once** (about ten full runs), and the reply prompt was improved after
  reading test drafts. The numbers above are development numbers, not a clean final result.
- **No message from a real customer in the test data.** Everything is synthetic, and the labels were not
  reviewed by a person.
- **Routing needs a GPU.** A free cloud model gives no logprobs, so every one of its tickets is escalated.

## What is next

1. **Finish the test, with people or with an AI agent as the judge**: the 400 batch tickets are reviewed
   (fix labels, edit the draft, approve), which measures how much of each model's draft has to be changed.
   The AI judge is built (*Review with AI* on a batch); it covers routed tickets and synthetic data only.
2. **Train Qwen3.5-4B and test it**: fine-tune a LoRA adapter on the 900 training tickets of our Hugging Face
   dataset, pick the checkpoint and the confidence threshold on the validation split, run the same test.
3. **Compare all results with Claude Sonnet 5.5** through the Claude API, in one table, on synthetic test
   tickets only.

Later: a new locked test set with messages written by people in Iraqi dialect, and a no-GPU path for
reviewers.
