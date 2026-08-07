#!/usr/bin/env python3
"""
LoRA training data generator — grounding discipline, not general knowledge.

WHY THIS SHAPE OF DATA (not generic Q&A):
RAG already handles "knowing 1177 facts" — that's what retrieval is for.
Fine-tuning a general model on random Q&A would be redundant with retrieval
and wouldn't target anything RAG can't already do. What RAG can't reliably
enforce through prompting alone (see EVAL_FINDINGS.md) is BEHAVIOR:
  - Confirmed defect: birth-control question merged two distinct trigger
    conditions (24hr/day-before EC eligibility vs 7-day condom window) from
    ONE document into one wrong compound claim.
  - Confirmed defect (earlier in session, since fixed by embedding upgrade
    but the underlying behavioral risk remains): hepatitis A/B cross-vaccine
    conflation when two related entities co-retrieve.
  - Confirmed CORRECT behavior worth reinforcing: rubella question where the
    real answer wasn't in context (top_k=3) — chatbot correctly said so
    rather than guessing. This is exactly the behavior to make more reliable
    and prompt-independent.

This script generates examples in exactly those three shapes, from the REAL
corpus (data/chunks.jsonl), so the model learns the discipline on real
1177-style multi-entity documents, not synthetic toy examples.

Categories (target distribution):
  A. Clean grounded Q&A                    ~50%
  B. Multi-entity separation                ~20%  <- targets confirmed defect
  C. Insufficient context (say so, stop)    ~20%  <- targets desired behavior
  D. Distractor-adjacent (pick right one)   ~10%  <- targets rubella-shape case

Output: llama31_chat format JSONL, one {"messages": [...]} per line,
directly usable by Unsloth/TRL's SFTTrainer.

Usage:
    python generate_training_data.py --n-clean 150 --n-multi-entity 60 \
        --n-insufficient 60 --n-distractor 30
"""

import argparse
import json
import os
import random
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

GEN_DIR = Path(__file__).parent
CHUNKS_PATH = GEN_DIR.parent / "ingestion" / "data" / "chunks.jsonl"
if not CHUNKS_PATH.exists():
    CHUNKS_PATH = GEN_DIR.parent / "data" / "chunks.jsonl"

OUT_PATH = GEN_DIR / "training_data_draft.jsonl"
GEN_MODEL = "gpt-4o-mini"

SYSTEM_PROMPT = """You are HälsaVeda Copilot, an AI assistant helping people navigate Swedish healthcare.

Use ONLY the provided context. Always cite sources with [Source X]. If the \
context contains multiple distinct products, conditions, or entities, name \
each one explicitly and never blend their specific numbers or rules \
together. If the context does not contain the specific answer to the \
question, say so explicitly and direct the user to 1177 or a healthcare \
provider — do not guess or use outside knowledge."""

# Known multi-entity indicator patterns in the corpus — used to find real
# documents that discuss 2+ related products/conditions together, which is
# exactly the shape that caused confirmed defects tonight.
MULTI_ENTITY_PATTERNS = [
    (r"hepatit a.{0,200}hepatit b|hepatit b.{0,200}hepatit a", "hepatitis A/B combination vaccine"),
    (r"p-piller.{0,300}mellanpiller|mellanpiller.{0,300}p-piller", "combined pill vs mini-pill"),
    (r"mässling.{0,300}röda hund|röda hund.{0,300}mässling", "measles vs rubella"),
    (r"vuxna.{0,150}barn.{0,150}dos|barn.{0,150}vuxna.{0,150}dos", "adult vs child dosing"),
]


def load_chunks() -> list[dict]:
    if not CHUNKS_PATH.exists():
        print(f"ERROR: chunks not found at {CHUNKS_PATH}", file=sys.stderr)
        sys.exit(1)
    with open(CHUNKS_PATH, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def find_multi_entity_chunks(chunks: list[dict]) -> list[tuple[dict, str]]:
    """Find real chunks that discuss 2+ related entities — the exact shape
    that caused confirmed conflation defects. Returns (chunk, entity_label)."""
    hits = []
    for c in chunks:
        text_lower = c["text"].lower()
        for pattern, label in MULTI_ENTITY_PATTERNS:
            if re.search(pattern, text_lower):
                hits.append((c, label))
                break
    return hits


def to_llama_chat(system: str, user: str, assistant: str) -> dict:
    return {
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
            {"role": "assistant", "content": assistant},
        ]
    }


def build_user_prompt(question: str, sources: list[dict]) -> str:
    context = ""
    for i, s in enumerate(sources, 1):
        context += f"\n[Source {i}]: {s['title']}\n{s['text']}\n"
    return f"Question: {question}\n\nContext from 1177.se:\n{context}\n\nAnswer:"


# ---------------------------------------------------------------------- #
# Category A: clean grounded Q&A
# ---------------------------------------------------------------------- #

def gen_clean_example(client: OpenAI, chunk: dict) -> dict | None:
    prompt = f"""Given this Swedish 1177.se healthcare text, write:
1. A natural English question this text answers
2. A correct, well-grounded English answer citing [Source 1], translating
   Swedish content accurately, stating only what's in the text.

Title: {chunk['title']}
Text: {chunk['text'][:1500]}

Respond as JSON: {{"question": "...", "answer": "..."}}"""
    try:
        resp = client.chat.completions.create(
            model=GEN_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.6,
            max_tokens=500,
        )
        raw = resp.choices[0].message.content.strip().replace("```json", "").replace("```", "")
        parsed = json.loads(raw)
        user_prompt = build_user_prompt(parsed["question"], [chunk])
        return to_llama_chat(SYSTEM_PROMPT, user_prompt, parsed["answer"])
    except Exception as e:
        print(f"  [clean] skip: {e}", file=sys.stderr)
        return None


# ---------------------------------------------------------------------- #
# Category B: multi-entity separation (targets the confirmed real defect)
# ---------------------------------------------------------------------- #

def gen_multi_entity_example(client: OpenAI, chunk: dict, label: str) -> dict | None:
    prompt = f"""This Swedish 1177.se text discusses MULTIPLE related but
DISTINCT entities ({label}), each likely with its own specific numbers/rules.

Write:
1. A question that could plausibly be answered by confusing the two
   entities if not careful (a real user might ask this ambiguously)
2. A CORRECT answer that explicitly names each entity and keeps their
   specific numbers/rules separate — never blend them, never apply one
   entity's number to the other, cite [Source 1]

Title: {chunk['title']}
Text: {chunk['text'][:2000]}

Respond as JSON: {{"question": "...", "answer": "..."}}"""
    try:
        resp = client.chat.completions.create(
            model=GEN_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.6,
            max_tokens=600,
        )
        raw = resp.choices[0].message.content.strip().replace("```json", "").replace("```", "")
        parsed = json.loads(raw)
        user_prompt = build_user_prompt(parsed["question"], [chunk])
        return to_llama_chat(SYSTEM_PROMPT, user_prompt, parsed["answer"])
    except Exception as e:
        print(f"  [multi-entity] skip: {e}", file=sys.stderr)
        return None


# ---------------------------------------------------------------------- #
# Category C: insufficient context — say so, stop (targets desired behavior)
# ---------------------------------------------------------------------- #

def gen_insufficient_example(client: OpenAI, wrong_chunk: dict, all_chunks: list[dict],
                              rng: random.Random) -> dict | None:
    """
    Pair a question about topic X with a chunk about topic Y (deliberately
    mismatched) — teaches the model to recognize when context does NOT
    answer the question and to say so, rather than defaulting to plausible-
    sounding general knowledge.
    """
    prompt = f"""Write ONE specific factual question (asking for a number,
duration, or specific instruction) that this Swedish 1177.se text does
NOT answer, even though the text is on a broadly related medical topic.
The question should sound like a natural, reasonable thing to ask about
this general subject, but the SPECIFIC detail must genuinely be absent
from the text below.

Title: {wrong_chunk['title']}
Text: {wrong_chunk['text'][:1500]}

Respond as JSON: {{"question": "..."}}"""
    try:
        resp = client.chat.completions.create(
            model=GEN_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.7,
            max_tokens=150,
        )
        raw = resp.choices[0].message.content.strip().replace("```json", "").replace("```", "")
        parsed = json.loads(raw)
        question = parsed["question"]

        # Build context from 2-3 chunks that are topically adjacent but
        # genuinely don't contain the answer — mimics real retrieval noise.
        distractors = rng.sample(all_chunks, min(2, len(all_chunks)))
        sources = [wrong_chunk] + [d for d in distractors if d["chunk_id"] != wrong_chunk.get("chunk_id")]
        sources = sources[:3]

        answer = (
            f"The retrieved information doesn't specify this detail "
            f"[Source 1] — please contact 1177 or your healthcare provider "
            f"directly for this information."
        )
        user_prompt = build_user_prompt(question, sources)
        return to_llama_chat(SYSTEM_PROMPT, user_prompt, answer)
    except Exception as e:
        print(f"  [insufficient] skip: {e}", file=sys.stderr)
        return None


# ---------------------------------------------------------------------- #
# Category D: distractor-adjacent — pick the right chunk, not the loudest one
# ---------------------------------------------------------------------- #

def gen_distractor_example(client: OpenAI, target_chunk: dict, distractor_chunk: dict) -> dict | None:
    prompt = f"""Below are TWO Swedish 1177.se text passages on related but
different topics. Write a question that specifically matches passage A's
topic (not passage B's), then a correct answer using ONLY passage A,
explicitly not using passage B's information even though it's provided as
context, citing [Source 1] for passage A.

PASSAGE A (the correct source): {target_chunk['title']}
{target_chunk['text'][:1200]}

PASSAGE B (related but should NOT be used to answer): {distractor_chunk['title']}
{distractor_chunk['text'][:1200]}

Respond as JSON: {{"question": "...", "answer": "..."}}"""
    try:
        resp = client.chat.completions.create(
            model=GEN_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.6,
            max_tokens=500,
        )
        raw = resp.choices[0].message.content.strip().replace("```json", "").replace("```", "")
        parsed = json.loads(raw)
        # Source 1 = target (correct), Source 2 = distractor (should be ignored)
        user_prompt = build_user_prompt(parsed["question"], [target_chunk, distractor_chunk])
        return to_llama_chat(SYSTEM_PROMPT, user_prompt, parsed["answer"])
    except Exception as e:
        print(f"  [distractor] skip: {e}", file=sys.stderr)
        return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--n-clean", type=int, default=150)
    parser.add_argument("--n-multi-entity", type=int, default=60)
    parser.add_argument("--n-insufficient", type=int, default=60)
    parser.add_argument("--n-distractor", type=int, default=30)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    rng = random.Random(args.seed)
    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

    chunks = load_chunks()
    for i, c in enumerate(chunks):
        c.setdefault("chunk_id", i)
    print(f"Loaded {len(chunks)} chunks")

    substantial = [c for c in chunks if len(c["text"]) >= 500]
    examples = []

    # --- Category A: clean ---
    print(f"\n[A] Generating {args.n_clean} clean grounded examples...")
    sample_a = rng.sample(substantial, min(args.n_clean, len(substantial)))
    for i, c in enumerate(sample_a, 1):
        ex = gen_clean_example(client, c)
        if ex:
            examples.append(("A", ex))
        if i % 20 == 0:
            print(f"    {i}/{len(sample_a)}")
        time.sleep(0.15)

    # --- Category B: multi-entity separation ---
    print(f"\n[B] Finding multi-entity chunks in corpus...")
    multi_entity_chunks = find_multi_entity_chunks(chunks)
    print(f"    Found {len(multi_entity_chunks)} real multi-entity chunks")
    sample_b = rng.sample(multi_entity_chunks, min(args.n_multi_entity, len(multi_entity_chunks)))
    print(f"[B] Generating {len(sample_b)} multi-entity separation examples...")
    for i, (c, label) in enumerate(sample_b, 1):
        ex = gen_multi_entity_example(client, c, label)
        if ex:
            examples.append(("B", ex))
        if i % 10 == 0:
            print(f"    {i}/{len(sample_b)}")
        time.sleep(0.15)

    # --- Category C: insufficient context ---
    print(f"\n[C] Generating {args.n_insufficient} insufficient-context examples...")
    sample_c = rng.sample(substantial, min(args.n_insufficient, len(substantial)))
    for i, c in enumerate(sample_c, 1):
        ex = gen_insufficient_example(client, c, substantial, rng)
        if ex:
            examples.append(("C", ex))
        if i % 20 == 0:
            print(f"    {i}/{len(sample_c)}")
        time.sleep(0.15)

    # --- Category D: distractor-adjacent ---
    print(f"\n[D] Generating {args.n_distractor} distractor-adjacent examples...")
    by_category = defaultdict(list)
    for c in substantial:
        by_category[c.get("category", "general")].append(c)
    cat_names = [k for k, v in by_category.items() if len(v) >= 2]
    count_d = 0
    attempts = 0
    while count_d < args.n_distractor and attempts < args.n_distractor * 3:
        attempts += 1
        cat = rng.choice(cat_names)
        pair = rng.sample(by_category[cat], 2)
        ex = gen_distractor_example(client, pair[0], pair[1])
        if ex:
            examples.append(("D", ex))
            count_d += 1
        time.sleep(0.15)
    print(f"    Generated {count_d}/{args.n_distractor}")

    # --- Write output ---
    rng.shuffle(examples)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        for _, ex in examples:
            f.write(json.dumps(ex, ensure_ascii=False) + "\n")

    counts = defaultdict(int)
    for cat, _ in examples:
        counts[cat] += 1

    print(f"\n{'='*50}")
    print(f"Wrote {len(examples)} examples → {OUT_PATH}")
    print(f"  A (clean):          {counts['A']}")
    print(f"  B (multi-entity):   {counts['B']}")
    print(f"  C (insufficient):   {counts['C']}")
    print(f"  D (distractor):     {counts['D']}")
    print(f"{'='*50}")
    print("NEXT: spot-check ~20 examples by hand before training.")
    print("Same discipline as the golden set — bad training data is worse")
    print("than no training data, and this generator has had zero manual")
    print("review yet.")


if __name__ == "__main__":
    main()
