#!/usr/bin/env python3
"""
Golden Q&A set generator (hybrid approach).

Samples chunks across topic categories, asks GPT-4o-mini to draft a question
that each chunk answers, and records the source URL as ground truth.

Output: golden_set_draft.jsonl  → YOU curate this by hand into golden_set.jsonl

Curation guidance (the step that makes it "golden"):
  - DELETE questions that are vague, unanswerable, or trivially keyword-matched
  - DELETE near-duplicates (e.g. 5 covid-vaccine-booking variants → keep 1)
  - ENSURE topic spread — don't let one category dominate
  - FIX questions that leak the answer or are awkwardly phrased
  - Aim: ~40 drafted → ~25 clean, diverse, genuinely-useful questions

Usage:
    python golden_set_generator.py --sample 40
    python golden_set_generator.py --sample 40 --seed 7
"""

import argparse
import json
import os
import random
import sys
import time
from collections import defaultdict
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

CHUNKS_PATH = Path(__file__).parent.parent / "ingestion" / "data" / "chunks.jsonl"
# Fallback if data lives at backend/data/
if not CHUNKS_PATH.exists():
    CHUNKS_PATH = Path(__file__).parent.parent / "data" / "chunks.jsonl"

OUT_PATH = Path(__file__).parent / "golden_set_draft.jsonl"

GEN_MODEL = "gpt-4o-mini"

DRAFT_PROMPT = """You are creating an evaluation question for a Swedish healthcare \
RAG system. Below is a chunk of text from a 1177.se article (in Swedish).

Write ONE natural question that a real patient or expat in Sweden might ask, \
which THIS chunk specifically answers. The question should:
- Be answerable from this chunk's content (not generic)
- Sound like a real person asking, not a quiz question
- NOT quote the chunk verbatim or leak the exact wording
- Be in English (the system supports English queries against Swedish content)

Chunk title: {title}
Chunk text: {text}

Respond with ONLY the question, nothing else."""


def load_chunks() -> list[dict]:
    if not CHUNKS_PATH.exists():
        print(f"ERROR: chunks not found at {CHUNKS_PATH}", file=sys.stderr)
        sys.exit(1)
    with open(CHUNKS_PATH, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def stratified_sample(chunks: list[dict], n: int, seed: int) -> list[dict]:
    """
    Sample across categories so one topic (e.g. covid FAQ) doesn't dominate.
    Also bias toward substantial chunks (longer text = more answerable).
    """
    random.seed(seed)

    # Group by category
    by_cat: dict[str, list] = defaultdict(list)
    for c in chunks:
        # Only consider chunks with enough substance to form a real question
        if len(c["text"]) >= 400:
            by_cat[c.get("category", "general")].append(c)

    cats = list(by_cat.keys())
    if not cats:
        return random.sample(chunks, min(n, len(chunks)))

    # Round-robin across categories for even spread
    per_cat = max(1, n // len(cats))
    sample: list[dict] = []
    for cat in cats:
        pool = by_cat[cat]
        sample.extend(random.sample(pool, min(per_cat, len(pool))))

    # Top up to n if rounding left us short
    if len(sample) < n:
        remaining = [c for c in chunks if c not in sample and len(c["text"]) >= 400]
        random.shuffle(remaining)
        sample.extend(remaining[: n - len(sample)])

    random.shuffle(sample)
    return sample[:n]


def draft_question(client: OpenAI, chunk: dict) -> str:
    prompt = DRAFT_PROMPT.format(
        title=chunk["title"],
        text=chunk["text"][:1200],  # cap to control token cost
    )
    resp = client.chat.completions.create(
        model=GEN_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.7,
        max_tokens=80,
    )
    return resp.choices[0].message.content.strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=40,
                        help="How many Q&A pairs to draft")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    chunks = load_chunks()
    print(f"Loaded {len(chunks)} chunks from {CHUNKS_PATH}")

    sample = stratified_sample(chunks, args.sample, args.seed)
    print(f"Sampled {len(sample)} chunks across categories")

    drafts = []
    for i, chunk in enumerate(sample, 1):
        try:
            q = draft_question(client, chunk)
        except Exception as e:
            print(f"  [{i}] draft failed: {e}", file=sys.stderr)
            continue

        drafts.append({
            "question": q,
            "expected_url": chunk["url"],          # ground truth for URL-level recall
            "expected_title": chunk["title"],
            "source_category": chunk.get("category", "general"),
            "source_chunk_id": chunk["vector_id"],
            "source_text_preview": chunk["text"][:200],
            "curated": False,                       # you flip this to true after review
        })
        print(f"  [{i}/{len(sample)}] {q[:70]}")
        time.sleep(0.2)

    with open(OUT_PATH, "w", encoding="utf-8") as f:
        for d in drafts:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")

    print(f"\nWrote {len(drafts)} drafts → {OUT_PATH}")
    print("NEXT: hand-curate into golden_set.jsonl (delete/fix/dedupe).")
    print("      Keep the strong ~25, set \"curated\": true on each you keep.")


if __name__ == "__main__":
    main()
