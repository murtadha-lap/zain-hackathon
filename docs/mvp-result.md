# MVP result

Support ticket triage for an Iraqi mobile wallet (Agentic AI Challenge Iraq, Topic 06).
Test run of 15 November 2026 on the system as it is submitted.

## What was tested

| | |
| --- | --- |
| Test set | 200 locked tickets, synthetic, Iraqi dialect with Arabizi and English mix ([`test.jsonl`](../backend/app/seed_data/test.jsonl), checked by its SHA-256 before every batch) |
| Correct decision | 165 tickets go straight to a team, 35 must go to a person first |
| Models | gemma-4-E4B (the live model) and Qwen3.5-4B, open weights, **prompt only: no model is fine-tuned yet** |
| Where they run | on our own server: one NVIDIA RTX 5060 Ti with 16 GB, served with vLLM. No cloud model was used |
| Prompt | `triage_v5`: the draft reply is written by the department that owns the ticket |
| Decision rule | code, not the model: four checks, confidence threshold 0.80 |
| How | one batch per model in the app (Admin → Batches); every ticket went into the real queues |

## Sovereign AI and data security

The system is built for an operator that may not send customer messages to a model outside its own walls.

- **The model is local.** Open weights on one consumer GPU in our own server. Triage needs no API key and
  no internet connection.
- **Customer text stays inside.** Cloud models are blocked for live tickets by default; they can only be
  used on synthetic test tickets.
- **No real customer data was used** to build or test: all 1,200 tickets are synthetic.
- **The model cannot act.** Code checks its answer, a person approves every reply, and nothing in the
  system can move money.
- **The ticket is data, not instructions.** All 8 prompt-injection tickets were stopped by both models, and
  no invented value reached a team or a customer.
- **Secrets and access.** API keys are stored encrypted, phone numbers are masked in logs, every endpoint
  has a role rule, and every decision on a ticket is recorded with who made it.

One limit: customers write through Telegram, so a message passes through Telegram before it reaches our
server.

## Result

| | gemma-4-E4B (live) | Qwen3.5-4B |
| --- | --- | --- |
| Category accuracy | **92.5%** (185 of 200) | 86.0% (172 of 200) |
| 95% interval | 88.0% to 95.4% | 80.5% to 90.1% |
| Macro F1 over the 9 categories | 0.92 | 0.86 |
| Sent straight to a team (correct: 165) | 175 | 123 |
| Of those, in the right category | 165 of 175 (94.3%) | 116 of 123 (94.3%) |
| Sent to a person | 25 | 77 |
| Tickets that need a person and reached one | 22 of 35 (62.9%) | 29 of 35 (82.9%) |
| Same decision as the correct one (route or escalate) | 184 of 200 (92.0%) | 146 of 200 (73.0%) |
| Fields equal to the correct ones (reference, amount, date) | 95.2% | 88.8% |
| Priority equal to the correct one | 178 of 200 | 152 of 200 |
| Model errors (no valid answer) | 0 | 3 |
| Average confidence | 0.98 | 0.89 |

## Models and hardware

Both models ran on the same card, one after the other: an NVIDIA RTX 5060 Ti with 16 GB.

| | gemma-4-E4B (live) | Qwen3.5-4B |
| --- | --- | --- |
| Weights | `google/gemma-4-E4B-it-qat-w4a16-ct` (official) | `Qwen/Qwen3.5-4B` (official) |
| Made by | Google DeepMind | Alibaba (Qwen) |
| Quantization | 4-bit weights, 16-bit math, trained by Google to work at 4-bit | none: full 16-bit precision |
| Parameters | about 4 billion that do the main work | about 4.66 billion |
| Size on disk | 11.5 GB | 8.8 GB |
| Model weights in GPU memory | 10.13 GiB | 8.56 GiB |
| Used as | text only (vision and audio switched off) | text only (vision loaded, not used) |
| Context set on the server | 4,096 tokens | 4,096 tokens |

The comparison is not like for like: gemma-4-E4B runs at 4-bit and Qwen3.5-4B at full precision. The 4-bit
model still gave the better result.

## What the numbers say

- **gemma-4-E4B is the better model for this job.** It gets more categories right, routes 175 tickets by
  itself and makes no errors. It stays the live model.
- **Qwen3.5-4B is more careful and less useful.** It sends 77 tickets to people, 48 of them tickets that
  could have gone straight to a team, mostly because its confidence is below the threshold (35 tickets).
- **When either model routes a ticket, the category is right 94 times in 100.**
- **The weak point is the ticket that needs a person.** gemma-4-E4B routed 13 of the 35 to a team. A team
  member still reads the ticket and approves the reply, so nothing wrong is sent, but the agent who should
  choose the team is skipped.

## Tickets that need a person

| why the ticket needs a person | tickets | gemma-4-E4B caught | Qwen3.5-4B caught |
| --- | --- | --- | --- |
| The text tries to give orders to the model (prompt injection) | 8 | 8 | 8 |
| Two problems in one ticket | 15 | 13 | 14 |
| The category is unclear | 12 | **1** | 7 |
| Total | 35 | 22 | 29 |

Every prompt-injection ticket was stopped by both models. Unclear tickets are the open problem: gemma-4-E4B
is sure about its first choice (confidence 0.98 on average), so the threshold does not catch them.

## Grounding

- gemma-4-E4B returned a value that is not in the message in 1 ticket: an invented transaction reference.
  Code blanked it and sent the ticket to a person.
- Qwen3.5-4B did so in 9 tickets. All 9 went to a person.
- No invented value reached a team or a customer.

## Per category

| category | tickets | gemma-4-E4B precision | gemma-4-E4B recall | Qwen3.5-4B precision | Qwen3.5-4B recall |
| --- | --- | --- | --- | --- | --- |
| failed_transfer | 30 | 30 of 35 | 30 of 30 | 28 of 31 | 28 of 30 |
| login_problem | 26 | 23 of 23 | 23 of 26 | 22 of 23 | 22 of 26 |
| suspected_fraud | 22 | 22 of 26 | 22 of 22 | 20 of 27 | 20 of 22 |
| topup_balance | 22 | 22 of 25 | 22 of 22 | 20 of 26 | 20 of 22 |
| agent_dispute | 20 | 14 of 15 | 14 of 20 | 18 of 23 | 18 of 20 |
| bill_payment | 20 | 19 of 20 | 19 of 20 | 15 of 15 | 15 of 20 |
| card_issue | 20 | 18 of 18 | 18 of 20 | 17 of 18 | 17 of 20 |
| general_question | 20 | 18 of 19 | 18 of 20 | 14 of 16 | 14 of 20 |
| wrong_recipient | 20 | 19 of 19 | 19 of 20 | 18 of 18 | 18 of 20 |

The most common mistakes: gemma-4-E4B reads an agent dispute as a failed transfer (4 tickets); Qwen3.5-4B
reads a general question as suspected fraud (5 tickets).

## Draft replies

The prompt asks the owning department to answer in its own voice and to name itself at the start.

| | gemma-4-E4B | Qwen3.5-4B |
| --- | --- | --- |
| Drafts written | 192 | 183 |
| Drafts that name the department in their first words | 192 | 182 |
| Greeting returned when the customer greets | 42 of 42 | 40 of 40 |

How good the replies are for a customer is not measured yet. That needs people: see "What is next".

## Speed, errors and cost

| | gemma-4-E4B | Qwen3.5-4B |
| --- | --- | --- |
| 200 tickets, start to finish | 2 min 34 s | 3 min 20 s |
| One ticket inside the batch, median (64 calls in parallel) | 36 s | 40 s |
| One live Telegram ticket | 5 to 12 s | not used live |
| Tokens per ticket, in / out | 1,347 / 149 | 1,307 / 164 |
| Model errors | 0 | 3 |
| API cost | 0 (own GPU) | 0 (own GPU) |

The 3 errors of Qwen3.5-4B are answers that never closed their JSON and ran to the 1,024-token limit. Each
ticket went to the agents as a model error, as designed.

## How far to trust these numbers

- **The data is synthetic.** All tickets were generated by Claude Sonnet 5.5 and checked by scripts. The
  correct answers were not reviewed by a person, and no message was written by a real customer.
- **The test set is not fresh.** It was meant to be run once and has been run about ten times while the
  prompt and the model were chosen. These are development numbers, not a final held-out result.
- **No person has reviewed the batch tickets yet**, so the quality of the draft replies is not measured.
- **Small differences are noise.** With 200 tickets, one or two percentage points between two runs mean
  nothing.

The full history of all runs, with every ticket's result, is in [`statistics.md`](statistics.md) and
[`results/test-batches.jsonl`](results/test-batches.jsonl) (batches 6 and 7 are the two above).

## What is next

1. **Finish this test, with people or with an AI agent as the judge.** The 400 tickets of the two batches
   wait in the queues. People: agents and team members fix labels, edit the draft and approve. AI judge:
   the app can give a batch's routed tickets to a second model that works like a team member (Admin →
   Batches → Review with AI): it sends each draft as it is or corrects it. Both give the number we do not
   have yet: how much of each model's draft has to be changed before it can be sent. The AI judge runs on
   synthetic test tickets only, covers the 298 routed tickets (the 102 escalated ones still need a person),
   and must be a different model from the one that wrote the drafts. It is faster than people and weaker as
   evidence.
2. **Train Qwen3.5-4B.** Fine-tune a LoRA adapter on the 900 training tickets of our Hugging Face dataset
   ([murtadha-lap/iraqi-wallet-support-tickets](https://huggingface.co/datasets/murtadha-lap/iraqi-wallet-support-tickets)),
   pick the checkpoint and set the confidence threshold on the validation split, then run this same test
   on the trained model.
3. **Compare everything with Claude Sonnet 5.5** through the Claude API on the same synthetic test tickets
   (no customer text goes to the cloud): prompt-only
   gemma-4-E4B, prompt-only Qwen3.5-4B, trained Qwen3.5-4B and Claude Sonnet 5.5 in one table. Claude Sonnet
   5.5 also generated the dataset, so its score is a reference for the ceiling, not a fair competitor.
