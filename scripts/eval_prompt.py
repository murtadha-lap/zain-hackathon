#!/usr/bin/env python3
"""Score a system prompt against the gold labels of the train or validation split.

It runs the real pipeline step (model call, parsing, confidence, checks) on dataset rows and prints the same
numbers a batch reports, plus how each field and flag did. Nothing is written to the database: no ticket,
no triage, no setting. The test split is locked and is refused here; measure on it once, with a batch.

Run it from backend/ with the backend's virtual environment, while the model server is up:

    cd backend
    python ../scripts/eval_prompt.py --prompt ../docs/prompts/triage_v3.txt --split val
    python ../scripts/eval_prompt.py --prompt live --split train --limit 150

--prompt live uses the prompt saved in Admin -> Settings. --model-id is the model's id in Admin -> Models.
Used for docs/failure-case-mixed-issue.md.
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import json
import logging
import random
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "backend"))

from app.db import new_session  # noqa: E402
from app.llm.base import ProviderConfig  # noqa: E402
from app.models import ModelConfig  # noqa: E402
from app.services.evaluation import EvalItem, compute_eval  # noqa: E402
from app.services.pipeline import run_triage  # noqa: E402
from app.services.routing import get_settings  # noqa: E402

FIELDS = ("transaction_ref", "amount_iqd", "amount_text", "date", "date_text")


def load_rows(split: str, limit: int | None, seed: int) -> list[dict]:
    path = REPO / "data" / f"{split}.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if limit:
        random.Random(seed).shuffle(rows)
        rows = rows[:limit]
    return rows


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--prompt", required=True, help="a prompt file, or 'live' for the prompt saved in Settings")
    parser.add_argument("--split", choices=("train", "val"), default="val")
    parser.add_argument("--limit", type=int, help="score a random sample of this many rows")
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--model-id", type=int, default=1)
    parser.add_argument("--concurrency", type=int, default=24)
    parser.add_argument("--out", help="write every ticket with the gold and the model answer to this JSON file")
    args = parser.parse_args()

    logging.disable(logging.CRITICAL)
    rows = load_rows(args.split, args.limit, args.seed)
    with new_session() as s:
        settings = dict(get_settings(s))
        model = s.get(ModelConfig, args.model_id)
        if model is None:
            sys.exit(f"no model with id {args.model_id}")
        cfg = ProviderConfig.from_row(model)
    if args.prompt != "live":
        settings["system_prompt"] = Path(args.prompt).read_text(encoding="utf-8")
    threshold = float(settings["confidence_threshold"])

    sem = asyncio.Semaphore(args.concurrency)

    async def one(row: dict):
        async with sem:
            return row, await run_triage(cfg, row["text"], datetime.fromisoformat(row["created_at"]), settings)

    results = await asyncio.gather(*(one(r) for r in rows))

    count: collections.Counter = collections.Counter()
    flags: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    items, records, tokens_in = [], [], []
    for row, comp in results:
        gold = row["labels"]
        items.append(EvalItem(text=row["text"], gold=gold, pred_category=comp.category, pred_fields=comp.fields,
                              raw_fields=comp.raw_fields, escalated=comp.decision == "escalated"))
        records.append({"id": row["id"], "text": row["text"], "gold": gold, "model": {
            "category": comp.category, "secondary_category": comp.secondary_category, "priority": comp.priority,
            "fields": comp.raw_fields, "flags": comp.flags, "draft_reply": comp.draft_reply, "decision": comp.decision,
            "escalation_reason": comp.escalation_reason, "confidence": comp.confidence, "error": comp.error}})
        if comp.tokens_in:
            tokens_in.append(comp.tokens_in)
        if comp.error:
            count["errors"] += 1
            continue
        count["valid"] += 1
        count["routed"] += comp.decision == "routed"
        if comp.decision == "escalated":
            count[f"reason {comp.escalation_reason}"] += 1
        count["secondary category where gold has none"] += bool(comp.secondary_category) and not gold.get("secondary_category")
        count["confidence at or above the threshold"] += (comp.confidence or 0) >= threshold
        count["priority right"] += comp.priority == gold["priority"]
        for key in FIELDS:
            count[f"field {key}"] += (comp.raw_fields or {}).get(key) == gold["fields"].get(key)
        for flag in set(gold["flags"]) | set(comp.flags):
            hit = "found" if flag in gold["flags"] and flag in comp.flags else "extra" if flag in comp.flags else "missed"
            flags[flag][hit] += 1

    ev = compute_eval(items) or {}
    n, valid = len(rows), count["valid"]
    print(f"prompt {args.prompt} | {args.split} split, {n} tickets | model {cfg.name}")
    print(f"input tokens per ticket: average {sum(tokens_in) // max(1, len(tokens_in))}, largest {max(tokens_in or [0])}")
    for key in ("category_accuracy", "macro_f1", "field_exact", "escalation_agreement", "routed_accuracy", "escalation_recall",
                "invented_refs"):
        print(f"{key:22} {ev.get(key)}")
    print(f"routed {count['routed']} of {n} (the gold labels route {sum(1 for r in rows if not r['labels']['escalate'])}), "
          f"model errors {count['errors']}")
    for key in sorted(k for k in count if k.startswith("reason ")):
        print(f"  escalated, {key[7:]}: {count[key]}")
    for key in ("secondary category where gold has none", "confidence at or above the threshold", "priority right"):
        print(f"{key}: {count[key]} of {valid}")
    print("fields equal to gold: " + ", ".join(f"{k} {count[f'field {k}']}/{valid}" for k in FIELDS))
    for flag in sorted(flags):
        f = flags[flag]
        print(f"  flag {flag}: found {f['found']}, extra {f['extra']}, missed {f['missed']}")
    print("most confused: " + ", ".join(f"{c['gold']} -> {c['predicted']} ({c['count']})" for c in ev.get("confusions", [])[:6]))
    if args.out:
        Path(args.out).write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
