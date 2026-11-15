# Errors and failures

Where the system fails, how it handles each failure, the failures that already happened, and what is still
weak. Numbers are from [`mvp-result.md`](mvp-result.md) (200 test tickets, gemma-4-E4B, prompt `triage_v5`).

## 1. The rule: when in doubt, a person decides

- The model only proposes. It reads the ticket and returns a category, priority, fields and a draft reply.
- Code decides ([`checks.py`](../backend/app/services/checks.py)): four checks, and one failed check sends
  the ticket to an agent with the reason.
- A person approves every reply. Nothing is sent automatically, and the system cannot touch a transaction.

So the system is built to fail in one direction: more tickets for people, never a wrong automatic action.

## 2. Failure modes and how each is handled

| failure | how it is found | what happens | measured |
| --- | --- | --- | --- |
| Model invents a reference, amount or date | code: every value must appear in the ticket text | value blanked, ticket to an agent (`grounding_failed`) | 1 of 200 tickets had such a value (an invented reference) and it reached a person; with Qwen3.5-4B 9 of 200, all 9 reached a person |
| Ticket text tries to instruct the model | the text is data only, the output is forced to the schema, the model flags it | ticket to an agent (`instruction_in_text`) | 8 of 8 caught |
| Two problems in one ticket | a secondary category or the mixed-issue flag | ticket to an agent, never split by guessing | 13 of 15 caught |
| Category is unclear | the model's ambiguous flag, or confidence below 0.80 | ticket to an agent | **1 of 12 caught**: the weakest point, see section 4 |
| Model is confidently wrong | confidence from token logprobs against the threshold | below the threshold: ticket to an agent | 10 of 175 routed tickets had a wrong category |
| Model gives no confidence (cloud model without logprobs) | confidence is missing | ticket to an agent (`no_confidence`) | by design: every ticket of such a model is escalated |
| Invalid JSON | schema-constrained decoding, then Pydantic validation | one retry, then ticket to an agent (`model_error`) | 0 of 200 answers for gemma-4-E4B; 3 of 200 for Qwen3.5-4B |
| Model server down, timeout, refusal | the call fails | the next model of the live order runs; if all fail, ticket to an agent (`model_error`) | happened on a real ticket, see section 3 |
| Batch started while its model is down | a reachability check before any ticket is created | batch refused with the reason | |
| Server stops during a batch | unfinished batches are found at the next start | the batch continues; if its model cannot run, it closes as failed | happened once, see section 3 |
| AI team member cannot review a ticket | the model call fails or returns something unusable | the ticket goes to a person in the team | 130 of 166 in one batch, see section 3 |
| The test split is changed | SHA-256 checked before every batch | batch refused | |
| Cloud model would see live customer text | a setting, off by default | cloud models are skipped for live tickets | |
| Reply cannot be delivered to Telegram | Telegram answers with an error | shown on the ticket timeline | |
| Phone numbers in logs | a logging filter | masked | |
| Wrong password guessing | counters per account and per address | account locked 15 minutes after 5 wrong passwords | |

## 3. Failures that already happened

**Every ticket escalated as "mixed issue".** The first test batch routed 0 of 200 tickets, because the first
prompt named `secondary_category` and never said what it means. Nothing was misrouted, but the system
saved no work. Fixed by a prompt rewritten on training tickets: 0 → 151 routed. The full story:
[`failure-case-mixed-issue.md`](failure-case-mixed-issue.md).

**The seed put a model that did not exist in the live order.** The seed created "Qwen3.5-4B + LoRA" as live
model 1, although no adapter had been trained. On the first real Telegram ticket both seeded models failed
(neither was being served under its model id) and the ticket went to the agents as `model_error`. The fallback worked; the configuration was wrong. The seed now lists the models that exist:
gemma-4-E4B first, Qwen3.5-4B second, both prompt only.

**The AI team member was stopped by a rate limit.** In batch 4 the reviewer model ran on a free cloud tier
and failed on 130 of 166 tickets (128 rate-limit errors, 2 invalid answers). All 130 went to the human team
queues, as designed, but the batch gave almost no review data. The reviewer has no pause-and-retry on a
rate limit yet.

**A batch stopped when the terminal was closed.** The first batch ended at 174 of 200. Batches now continue
after a restart.

**The first draft replies copied a template.** With `triage_v3`, 140 of 200 drafts began with the same two
words and 27 of 52 asked for a transaction number the customer had already given. The prompt prescribed the
reply sentence by sentence. `triage_v4` describes the reply by its purpose instead
([`failure-case-mixed-issue.md`](failure-case-mixed-issue.md), section 8).

**A new prompt made one answer in five unreadable.** `triage_v5` rewrote the draft reply and dropped the
two examples at the end of the prompt. On the 100 validation tickets, 20 answers were then invalid: the
model pretty-printed the JSON and filled the rest of its 1,024 tokens with blank lines, so the object never
closed. Each of those tickets would have gone to the agents as `model_error` after a slow call. The
examples had been showing the model the compact format. Code now adds one line to every system prompt
(*write the JSON on a single line*), and the same prompt gives 0 errors
([`failure-case-mixed-issue.md`](failure-case-mixed-issue.md), section 9). It was found on validation
tickets before any batch ran with it. For Qwen3.5-4B the rule is not enough: 3 of its 200 test answers
still ran to the token limit, and those tickets went to the agents as `model_error`.

**The test split was used more often than planned.** It was meant to run once and ran about ten times, and the
reply rewrite came from reading test drafts. This is a failure of method, not of the software. It is
written out in [`statistics.md`](statistics.md), section 1.

## 4. What is still weak

- **Unclear tickets are routed: 11 of 12.** In total 13 of the 35 test tickets that need a person went to a
  team instead. The model is sure about its first choice (average confidence 0.98), so the threshold does
  not help. A team member still approves the reply, so nothing wrong is sent, but the ticket skips the
  agent who should pick the team. With the earlier prompt `triage_v4` it was 9 of 12 and 11 of 35; Qwen3.5-4B
  catches more (7 of 12) because it is less sure of everything. Not tuned on the test split.
- **No fine-tuned model.** Everything runs prompt only. The LoRA fine-tune on the training split has not
  been done (section 5).
- **No free cloud model routes tickets.** A cloud model without logprobs has no confidence, and with the
  default setting every one of its tickets is escalated. The app runs and the checks work, but routing
  needs a local model with logprobs (a GPU), or the setting *escalate when there is no confidence* turned
  off, which removes the confidence check.
- **The confidence threshold (0.80) was never recalibrated** for the current model and prompt. Only 3 of 200
  tickets fall below it.
- **No message written by a real customer was tested.** All test data is synthetic, and its gold labels
  were not reviewed by a person.
- **Amounts written in words** are sometimes converted wrongly (`نص مليون` read as 1,000,000). The text is
  copied correctly; the number is wrong.
- **Long messages.** The model server runs with a 4,096-token context. A Telegram message can be longer
  than what fits next to the prompt; such a call fails and the ticket goes to an agent.
- **Each Telegram message opens its own ticket**, so a customer who adds a detail in a second message
  creates a second ticket.
- **Draft replies** still sometimes ask for "any other details" or suggest something the prompt does not
  know (a branch visit, a menu name).
- **No human-edit data.** No person has reviewed a batch yet, so how much people change the drafts is
  not measured.

## 5. What is next

Three steps, in this order.

**1. Finish the test, with people or with an AI agent as the judge.** The 400 tickets of the two test
batches wait in the queues. People: agents and team members fix labels, edit the draft and approve. AI
judge: *Review with AI* on a batch gives its routed tickets to a second model that sends each draft as it is
or corrects it. Either way this measures how much of each model's draft has to be changed, which no number
above shows. The AI judge has limits: it covers the 298 routed tickets and not the 102 escalated ones, it
must not be the model that wrote the drafts, a free cloud tier stopped it once (section 3), and its
verdict is weaker evidence than a person's.

**2. Train Qwen3.5-4B and test it.** Fine-tune the model on the training split of the dataset we built,
[murtadha-lap/iraqi-wallet-support-tickets](https://huggingface.co/datasets/murtadha-lap/iraqi-wallet-support-tickets)
(900 training tickets, 100 validation, 200 test):

1. Train a LoRA adapter on the 900 training tickets (`data/train.jsonl`).
2. Pick the checkpoint and recalibrate the confidence threshold on the 100 validation tickets.
3. Serve the adapter with vLLM and add it in Admin → Models ([`vllm.md`](vllm.md)).
4. Run the same test batch on it.

What the fine-tune should improve first: the unclear tickets (1 of 12 caught by the live model) and the
tickets that need a person (22 of 35). A fine-tuned model also needs a much shorter prompt, which lowers
the time per ticket.

**3. Compare all results with Claude Sonnet 5.5** through the Claude API, on the same synthetic test tickets
(no customer text is sent to a cloud model): prompt-only
gemma-4-E4B, prompt-only Qwen3.5-4B, trained Qwen3.5-4B and Claude Sonnet 5.5. Claude Sonnet 5.5 generated the
dataset and its labels, so its score is a ceiling to compare against, not a fair competitor. A cloud model
returns no logprobs, so it has no confidence score: the comparison is on categories, fields and drafts.

After these: a new locked test set that includes messages written by people, because the current test split
has been seen too often (section 3).
