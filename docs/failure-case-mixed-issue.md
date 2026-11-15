# Failure case: every ticket escalated as "mixed issue"

One documented failure of this project, from the first symptom to the measured fix.

**In short.** The first batch of the prompt-only model (Qwen3.5-4B, no fine-tuning) over the 200 test tickets
sent **0 tickets to a team** and 197 to the agents, 193 of them with the reason *mixed issue*. The model was
filling `secondary_category` on every ticket, and the pipeline treats a secondary category as a second
problem. The cause was the system prompt: it named the key but never said what it means. A prompt rewritten
from zero, developed on the training split only, brought the same model on the same 200 tickets to **151
routed with 97% of them in the right category**, and raised category accuracy from 75.5% to 91.5%. A second
rewrite then made the prompt a third shorter and fixed the draft replies (section 8).

No customer was affected and no ticket went to a wrong team: the failure made the system ask people for
everything, which is the direction it is designed to fail in.

## 1. What we saw

Admin → Batches, batch `test1`: model *Qwen3.5-4B base (vLLM)*, the locked test split (200 tickets),
prompt `triage_v1`, confidence threshold 0.80.

| | result |
| --- | --- |
| Routed to teams | **0** (0.0%) |
| Escalated to agents | 197 (98.5%): 193 *mixed issue*, 4 *instruction in text* |
| Model errors (invalid output) | 3 |
| Category accuracy | 75.5% |
| Agreement with the gold escalation decision | 17.5% |

The gold labels say 165 of these 200 tickets should be routed and 35 escalated. The dashboard card made the
problem impossible to miss: *Routed to teams 0*.

## 2. Finding the cause

The batch page compares every ticket with its gold label, so the first question was whether the test data
really contains that many mixed tickets. It does not:

| | tickets with a secondary category |
| --- | --- |
| Gold labels | 15 of 200 |
| Model answers | **197 of 197** valid answers |

More detail from the stored answers:

- In 30 answers the secondary category was the same as the main category, which cannot mean a second problem.
- The model's secondary category matched the gold secondary category once.
- The model never set the `mixed_issue` flag itself. The *single issue* check in
  [`checks.py`](../backend/app/services/checks.py) added the reason, because a secondary category counts as
  a second problem.

So the check worked as designed. The input to the check was wrong.

**Root cause: the prompt.** `triage_v1` ([`docs/prompts/triage_v1.txt`](prompts/triage_v1.txt)) was written as the short instruction a fine-tuned model is trained
with. It lists the keys of the answer and says nothing about what they mean:

> ... return ONLY a JSON object with keys: category, secondary_category, priority, fields{...}, flags,
> draft_reply. Categories: failed_transfer, wrong_recipient, ...

A fine-tuned model learns from 900 examples that `secondary_category` is null in 92% of tickets. A model
that only reads the prompt cannot know it. The JSON schema makes the key required, the prompt gives no
reason to leave it empty, so the model fills it with its second guess.

**Why nothing caught it earlier.** The test suite replaces the model with a keyword classifier
([`mock_provider.py`](../backend/tests/mock_provider.py)), so it tests the pipeline and not the prompt.
The prompt-only baseline on the test split was still an open roadmap item; this batch was its first run.

## 3. The fix, in two steps

### Step 1: one sentence (`triage_v2`)

To confirm the cause, one sentence was added to the end of the prompt:

> secondary_category is null for almost every message: fill it only when the message contains a second,
> separate problem that belongs to a different category than `category`.

That alone removed the false secondary categories (139 → 2 on 150 training tickets) and half of the
tickets were routed. It did not make the model better at anything else: category accuracy stayed at 75%,
and low confidence became the main reason for escalation.

### Step 2: a prompt designed from zero (`triage_v3`)

The one-sentence patch showed that the base model follows what the prompt says. The prompt was therefore
rewritten to say everything the labels assume: [`docs/prompts/triage_v3.txt`](prompts/triage_v3.txt).
It became the default prompt of the app, until `triage_v4` replaced it (section 8).

How it was built:

1. **Rules from the training split.** The 900 training rows were counted to find the labelling rules, and
   the prompt states them: what each category covers, when priority is raised, which six categories get
   `missing_reference`, that an escalated ticket has an empty draft, how amounts and dates are written.
2. **Tie-break rules from the model's own mistakes.** The category pairs the model confused on training
   tickets became explicit rules: cash handed to an agent is an agent dispute whatever it was for, a top-up
   from a bank card is not a card issue, a caller who claims to be an agent is fraud.
3. **Measured after every change**, with [`scripts/eval_prompt.py`](../scripts/eval_prompt.py): it runs the
   real pipeline step on dataset rows and writes nothing to the database.
4. **The test split was not used.** Drafts were scored on training tickets, the final prompt once on the
   validation split, and only then one batch ran on the test split.

Each draft failed in its own way, and each failure shaped the next one (150 training tickets):

| draft | size | category accuracy | routed (gold: 134) | what went wrong |
| --- | --- | --- | --- | --- |
| `triage_v1` | 186 tokens | 75.3% | 0 | secondary category on 139 tickets |
| `triage_v2` | 217 tokens | 74.7% | 75 | 56 tickets below the confidence threshold |
| A: definitions and rules | 1,741 tokens | 88.0% | 81 | 44 tickets failed the grounding check: the prompt listed date words as examples and the model wrote them into `date_text` when the message had no date |
| B: + close-case rules, number words, 4 examples | 2,650 tokens | 94.0% | 109 | too long for the server's 4,096-token context on long messages; amounts written in Latin letters (`120 alf`) were translated to Arabic and failed grounding |
| C: compact, with an Arabizi example | 1,832 tokens | 93.3% | 120 | priority wrong on 33 tickets, nearly all raised from medium to high |
| `triage_v3`: + priority rules, a balance example | 1,968 tokens | 90.7% | 123 | see "What still fails" |

Drafts C and `triage_v3` were too close to separate on 150 tickets, so both were scored on 400 training
tickets: the same category accuracy (93.8%), and `triage_v3` gets the priority right on 377 tickets instead
of 296.

## 4. Results

The same model, pipeline and threshold in every column. Only the system prompt changes.

**Test split, 200 tickets (one batch per prompt).** The gold labels route 165 and escalate 35.

| | `triage_v1` | `triage_v3` |
| --- | --- | --- |
| Routed to teams | 0 | **151** |
| Escalated to agents | 197 | 49 |
| Model errors | 3 | 0 |
| Category accuracy | 75.5% | **91.5%** |
| Macro F1 | 0.754 | 0.914 |
| Category accuracy of the routed tickets | – | 97.4% |
| Fields equal to gold (reference, amount, date) | 89.2% | 92.0% |
| Agreement with the gold escalation decision | 17.5% | 84.0% |
| Tickets that should escalate and did | 100% | 74.3% |
| Average confidence | 0.74 | 0.92 |
| Invented references | 0 | 0 |

The 49 escalations with `triage_v3`: 23 low confidence, 13 mixed issue, 9 instruction in text,
3 grounding failed, 1 ambiguous category.

**Validation split, 100 tickets (held out while the prompt was written).** The gold labels route 88.

| | `triage_v1` | `triage_v2` | `triage_v3` |
| --- | --- | --- | --- |
| Routed to teams | 0 | 43 | **78** |
| Category accuracy | 72% | 78% | **93%** |
| Category accuracy of the routed tickets | – | 93.0% | 96.2% |
| Agreement with the gold escalation decision | 12% | 53% | 86% |
| Tickets that should escalate and did | 100% | 91.7% | 83.3% |
| Model errors | 3 | 0 | 0 |

## 5. What still fails

The fix is not complete, and the open points are measured too.

- **Tickets that should go to a person but were routed: 9 of 35 on the test split.** `triage_v1` caught all
  35 only because it escalated everything. The weakest flag is `ambiguous_category`: the model found none of
  the 3 on validation. Those tickets go to the likelier team instead of an agent.
- **Low confidence is now the main reason for escalation** (23 of 49). The threshold of 0.80 was not
  recalibrated for this prompt.
- **Arithmetic on number words** still goes wrong at times (`نص مليون` read as 1,000,000). The amount text is
  copied correctly; the integer is wrong.
- **The prompt costs more.** 1,968 tokens instead of 186: about 2,080 input tokens per ticket instead of
  about 310, and a median of 20.8 seconds per ticket in a batch of 32 parallel calls.
- **Context limit.** With `--max-model-len 4096` and 1,024 output tokens, a message of about 1,100 tokens
  (roughly 3,000 Arabic characters) still fits. The longest training ticket has 972 characters; a Telegram
  message can have 4,096. Serving with `--max-model-len 8192` removes the limit.
- **The fine-tuned model was not tested with it.** The prompt is one setting for all models, and the LoRA
  adapter was not being served when this was done. An adapter trained with `triage_v1` has to be retrained
  or measured with `triage_v3` before it is used.
- **Existing databases keep their saved prompt.** The current default applies to a new database; a
  deployment that already runs gets it by pasting the file into Admin → Settings.

One disclosure on method: the test split is locked for prompt work. The failure was found on a test batch,
and the one-sentence patch was tried once on 60 test tickets before the rule was applied strictly. The
redesign and all of its drafts used training tickets only.

Said plainly: the test split was meant to be run once, and it has been run about ten times in full (`triage_v1`
and `triage_v3` on Qwen3.5-4B, `triage_v3` and `triage_v4` on gemma-4-E4B, `triage_v4` twice more, once to
try the AI team member and once as a repeat, and after the database was reset four more: two batches that
were deleted and `triage_v5` on each of the two models), plus the 60 tickets above. The list of runs and what it means for the numbers is in
[`statistics.md`](statistics.md), section 1.

## 6. What we took from it

- **A safe failure is still a failure.** The pipeline did what it should when the model is wrong: nothing
  was routed on a bad answer. But a triage system that escalates everything saves no work, and that has to
  be visible. The *Routed to teams* card showed it at a glance.
- **A prompt is part of the contract with the model.** The schema says which keys exist; only the prompt or
  the training data says what they mean. A prompt written for a fine-tuned model is not a prompt for a base
  model.
- **A mock model tests the pipeline, not the prompt.** Every model and prompt pair needs a run on real
  data before it is trusted. The scoring script now makes that a one-minute check.
- **Fix the cause before tuning around it.** Lowering the threshold or dropping the single-issue check would
  have raised the routed number and hidden the problem.
- **Measure each change, and expect it to break something else.** Three of the four drafts fixed one
  problem and created another (hallucinated dates, a prompt too long for the context, inflated priority).
  Without a number after each change, those would have reached the test batch.

## 7. Reproduce it

```bash
cd backend
# score any prompt on the validation split (writes nothing; --model-id is the model's id in Admin -> Models)
python ../scripts/eval_prompt.py --prompt ../docs/prompts/triage_v3.txt --split val --model-id 2
# the sample of 150 training tickets used for the drafts
python ../scripts/eval_prompt.py --prompt ../docs/prompts/triage_v3.txt --split train --limit 150 --model-id 2
# the current default prompt
python ../scripts/eval_prompt.py --prompt app/prompts/triage_v5.txt --split val --model-id 2
# the prompt before it
python ../scripts/eval_prompt.py --prompt ../docs/prompts/triage_v4.txt --split val --model-id 2
# the first prompt, to see the failure again
python ../scripts/eval_prompt.py --prompt ../docs/prompts/triage_v1.txt --split val --model-id 2
```

For the test numbers, paste a prompt into Admin → Settings → system prompt and start a batch with the base
model in Admin → Batches.

The same night showed a second, smaller failure: the first batch stopped at 174 of 200 when the terminal
running the server was closed. Batches now continue after a restart; see the
[changelog](../CHANGELOG.md).

## 8. After the fix: a shorter prompt and better replies (`triage_v4`)

`triage_v3` fixed the routing and left a second problem that the numbers above do not show: the draft
replies were poor. Reading them next to the gold replies showed why.

| the drafts of `triage_v3`, 200 test tickets, gemma-4-E4B | |
| --- | --- |
| Start with the same two words, `هلا بيك` | 140 of 200 |
| Answer `السلام عليكم` with `وعليكم السلام` | 0 of 42 |
| Ask for the transaction number although the customer gave it | 27 of 52 |
| Repeat the reference the customer gave | 22 of 52 |

The cause was again the prompt, this time by saying too much. It prescribed the reply sentence by
sentence, and both example replies opened with the same greeting and the same line, so the model copied the
template. The prompt was also 2,000 tokens long.

[`triage_v4`](prompts/triage_v4.txt) is a second rewrite with three aims: shorter, more
freedom for the model in the reply, and a reply a person would send. It describes the reply by its purpose
("the first answer a kind, experienced agent would send, in your own words, the way Iraqis talk") instead of
a template, tells the model to return the customer's greeting, to ask for the transaction number only when
none was given, and never to ask for a card number, a PIN or a code. It was developed on training tickets
with the model the project had moved to, gemma-4-E4B. The last three drafts were also scored on the
validation split, and the final one ran once on the test split.

**Test split, 200 tickets, gemma-4-E4B, one batch per prompt:**

| | `triage_v3` | `triage_v4` |
| --- | --- | --- |
| Prompt size | about 2,050 tokens | about 1,390 tokens |
| Routed to teams (gold: 165) | 156 | **164** |
| Category accuracy | 94.5% | 94.0% |
| Category accuracy of the routed tickets | 96.8% | 97.0% |
| Agreement with the gold escalation decision | 85.5% | 88.5% |
| Tickets that should escalate and did | 71.4% | 68.6% |
| Escalated because a copied value was not in the text | 15 | 6 |
| Median time per ticket in the batch | 31.9 s | 13.0 s |
| Drafts that answer `السلام عليكم` with `وعليكم السلام` | 0 of 42 | **41 of 42** |
| Drafts that start with the most common opener | 140 of 200 | 53 of 188 |
| Drafts that ask for a reference the customer gave | 27 of 52 | **1 of 48** |
| Drafts that repeat the reference the customer gave | 22 of 52 | 35 of 48 |

Classification stayed where it was and the replies changed.

**These reply numbers are not a held-out result.** The problem was found by reading the drafts of the
`triage_v3` test batch next to the gold replies, so the test tickets are the ones that caused the change.
The new prompt was written on training tickets and scored on validation tickets, but the before and after
in the table are counted on the same 200 test tickets that showed the problem. They show that the rewrite
did what it was meant to do; they do not show how it does on tickets nobody has looked at.

**The number that got worse.** With each prompt more tickets were routed and fewer of the tickets that
need a person were caught: 26 of 35 (`triage_v3`, Qwen3.5-4B), 25 (`triage_v3`, gemma-4-E4B), 24
(`triage_v4`). With `triage_v4`, 11 of 35 are routed to a team instead, and only 3 of the 12 tickets with an
unclear category are caught. This was not tuned on the test split. It is the first thing the fine-tune has
to improve ([`failure-modes.md`](failure-modes.md), section 4).

Shorter drafts of the prompt were tried and measured too, and two of them failed in ways worth recording:

- A 1,200-token draft lost the list of example amounts. The model went back to rewriting `١٣٠ الف` as
  `130 الف`, which fails the grounding check, and its shortened definition of *instruction in text*
  flagged 16 ordinary pleas such as "return my money" as instructions. 109 of 150 routed instead of 129.
- Without the list of which team takes which category, the reply named a wrong team in about a quarter of
  the drafts (top-ups sent to Accounts, login problems to Support).

So the prompt is as short as the measurements allowed, not as short as possible.

What is still weak in the replies: some still ask for "any other details", a few suggest something the
prompt does not know (visiting a branch, a menu name in the app), and the dialect is uneven. The draft is a
first version for a person to approve, and the edit size per model is measured in the batches. One more
tension is open: the gold replies of the dataset answer `السلام عليكم` with `سلام عليكم`, and the prompt now
asks for `وعليكم السلام`, so a fine-tune on the current gold replies would pull the other way.

`triage_v4` was measured on gemma-4-E4B only. Qwen3.5-4B was no longer being served when it was written.

Both models were used with the prompt only. No model has been fine-tuned yet; training a LoRA adapter on the
900 training tickets is the next step ([`mvp-update.md`](mvp-update.md)).

## 9. The department answers, and a second failure caught on validation (`triage_v5`)

The drafts of `triage_v4` read like a front desk: "قسم الحوالات راح يتابع الموضوع وياك". A routed ticket is
answered by the team that owns it, so the reply should come from that team.
[`triage_v5`](../backend/app/prompts/triage_v5.txt) keeps every classification rule of `triage_v4` and rewrites
only the reply: the model is the owning team, says which team is talking near the start
("وياك قسم الحوالات"), speaks as "we", and never says the case was sent or passed on. The two examples at
the end of the prompt were removed, because their replies were written in the old voice.

**What happened.** Before the prompt was used for a batch it was scored on the 100 validation tickets:

| | `triage_v4` | `triage_v5` |
| --- | --- | --- |
| Model errors | 0 | **20** |
| Category accuracy | 92 of 100 | 75 of 100 |
| Routed to a team (gold: 88) | 79 | 70 |

**The cause.** All 20 errors were the same: `Invalid JSON: EOF while parsing an object`. The raw answers
showed why. The model had started to pretty-print the JSON, with line breaks and indentation, and after a
few keys it produced only blank lines until it reached its limit of 1,024 output tokens (in one answer, 482
line breaks). The JSON-schema constraint allows whitespace between tokens, so it did not stop this. With
`triage_v4` every answer was on one line: the two examples in that prompt were compact JSON, and the model
copied their format. Removing the examples removed the only thing that told the model how to lay out its
answer. Each failed call also ran to the token limit, so it was slow as well as useless.

**What did not work.** The model server has a structured-output option to forbid whitespace
(`disable_any_whitespace`). The server accepted it and the answers were unchanged.

**The fix.** The output format is a contract between the pipeline and the model, so code now owns it:
`render_prompt` in [`pipeline.py`](../backend/app/services/pipeline.py) adds one line to every system prompt,
*Write the JSON object on a single line: no line breaks and no indentation.* The prompt in Settings stays
exactly as its author wrote it, and a later edit by an admin cannot bring the failure back.

| 100 validation tickets, gemma-4-E4B | `triage_v4` | `triage_v5` | `triage_v5` with the rule |
| --- | --- | --- | --- |
| Model errors | 0 | 20 | **0** |
| Category accuracy | 92 of 100 | 75 of 100 | 91 of 100 |
| Routed to a team (gold: 88) | 79 | 70 | 85 |
| Needed a person and reached one (of 12) | 10 | 10 | 10 |
| Drafts that name the department in their first words | 13 of 96 | – | 97 of 97 |

On the test split `triage_v5` was then run once on each model ([`mvp-result.md`](mvp-result.md)):
gemma-4-E4B 92.5% category accuracy with 175 of 200 tickets routed and no model error, Qwen3.5-4B 86.0% with
123 routed and 3 model errors. More validation numbers, and what is weaker with this prompt, are in
[`statistics.md`](statistics.md), section 7.

What we took from it: an example in a prompt teaches more than its content. Here it was also teaching the
format, and nobody had written that down. And the validation split did its job: the failure cost one
scoring run instead of a batch of tickets sent to the agents.
