# MVP update: one page

**Project:** Support ticket triage for an Iraqi mobile wallet (Topic 06, Support Pipeline Automation).
**Date:** 15 November 2026. Details: [statistics](statistics.md) · [errors and failures](failure-modes.md) ·
[README](../README.md).

## What works

- **The main flow, end to end.** A customer writes to the Telegram bot → a local model proposes category,
  priority, fields and a draft reply → code checks the proposal → the ticket goes to a team queue or to an
  agent → a person edits and approves → the reply is delivered to the customer's chat.
- **Code decides, the model talks.** Four checks in code: valid schema, every extracted value appears in the
  text, confidence from token logprobs above the threshold, one problem only. One failed check sends the
  ticket to a person. No reply is sent without a person, and the system cannot touch money.
- **Staff app.** Agent review queue, team queues, ticket workspace, and an admin console (models and live
  order, batches, routing, users, settings, exports).
- **Model-agnostic.** Model calls are in one place. Local vLLM models, Claude, Gemini, Groq and OpenRouter are
  rows in a table, tried in a live order with fallback.
- **A dataset we built.** 1,200 synthetic Iraqi-dialect tickets (900 train, 100 validation, 200 test) on
  Hugging Face. The 200 test tickets are in the repository, locked by a checksum that code verifies.
- **First test results** (200 test tickets, gemma-4-E4B, prompt only):

| | result |
| --- | --- |
| Category accuracy | 94.0% (188 of 200) |
| Routed straight to a team | 164, of which 97.0% in the right category |
| Prompt-injection tickets sent to a person | 8 of 8 |
| Tickets that need a person and reached one | 68.6% (24 of 35) |
| Model errors | 0 |

- **Engineering.** Backend tests on SQLite and PostgreSQL in CI, a Docker image, role checks on every
  endpoint, API keys stored encrypted and never in the repository.

## What does not work yet

- **The model is not trained.** All results are prompt only. The LoRA fine-tune has not been done.
- **Unclear tickets are routed instead of escalated.** 11 of 35 tickets that need a person went to a team;
  only 3 of 12 unclear tickets were caught.
- **The test split was used more than once** (five full runs), and the reply prompt was improved after
  reading test drafts. The numbers above are development numbers, not a clean final result.
- **No message from a real customer in the test data.** Everything is synthetic, and the labels were not
  reviewed by a person.
- **Routing needs a GPU.** A free cloud model gives no logprobs, so every one of its tickets is escalated.
- **No human-edit data yet.** Nobody has reviewed a batch, and the AI reviewer failed on 130 of 166 tickets
  because of a free-tier rate limit.

## What is next

1. **Train the model**: fine-tune a LoRA adapter on the 900 training tickets of our Hugging Face dataset,
   pick the checkpoint and recalibrate the confidence threshold on the validation split.
2. **A new locked test set** with messages written by people in Iraqi dialect, run once.
3. **Final comparison**: prompt only against fine-tuned, on that set, with intervals.
4. **Catch unclear tickets**: the first target of the fine-tune, measured on the new set.
5. **A no-GPU path for reviewers**, and a retry on rate limits for the AI reviewer.
6. **People review a batch**, to measure how much they edit the drafts.
