#!/usr/bin/env python3
"""
LoRA training data generator v2 — with verification layer.

BUG FOUND IN v1 (documented, not hidden):
Manual review of a 23-example test batch found the generator itself has the
EXACT failure mode this whole eval phase was built to hunt down in the
chatbot: when asked to write "a correct grounded answer" about a topic it
has strong parametric knowledge of (vaccine dosing schedules are common
medical trivia), GPT-4o-mini FABRICATES plausible numbers that override weak
or absent source context — even when explicitly instructed to use only the
provided text. Two confirmed cases in the test batch:
  - Hepatitis A/B question paired with a source titled "Hepatit C" containing
    zero dosing info -> generator invented a full 3-dose schedule with
    specific month intervals, none of it grounded.
  - Same topic, different weak source -> generator invented a DIFFERENT,
    also-fabricated schedule. Two training examples on the same topic,
    both confidently wrong, with mutually contradictory fabricated numbers.
Also found: a Category C (insufficient-context) example where the paired
chunk actually DID contain the answer ("under 26 år" for a free-contraceptives
age-limit question) — the generator failed to follow its own instruction to
verify absence, mislabeling an answerable case as unanswerable.

Training on unverified output would teach the model to fabricate, since
~10-15% of a naive batch was actively teaching the wrong lesson.

v2 fix — two automated verification layers, no reliance on the same LLM's
self-report of correctness:
  1. NUMERIC GROUNDING CHECK (categories A, B, D): every digit sequence in
     a generated answer must appear verbatim in the source text. Works
     cross-language for free — Swedish and English share Arabic numerals,
     so "30 years" and "30 år" both contain "30" with no translation step
     needed for the check itself.
  2. BINARY ANSWERABILITY CHECK (category C): a narrow, single-purpose
     yes/no LLM call (not an open-ended claim judge — those have been
     unreliable all session; binary classification is a much more
     constrained task) confirms the source genuinely does not answer the
     generated question before the example is accepted.
Failures are rejected and logged, not silently kept. This does not
guarantee zero remaining errors — spot-check the OUTPUT after running,
same discipline as every other verification step tonight.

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
REJECTED_PATH = GEN_DIR / "training_data_rejected.jsonl"
GEN_MODEL = "gpt-4o-mini"

SYSTEM_PROMPT = """You are HälsaVeda Copilot, an AI assistant helping people navigate Swedish healthcare.

Use ONLY the provided context. Always cite sources with [Source X]. If the \
context contains multiple distinct products, conditions, or entities, name \
each one explicitly and never blend their specific numbers or rules \
together. If the context does not contain the specific answer to the \
question, say so explicitly and direct the user to 1177 or a healthcare \
provider — do not guess or use outside knowledge."""

MULTI_ENTITY_PATTERNS = [
    (r"hepatit a.{0,200}hepatit b|hepatit b.{0,200}hepatit a", "hepatitis A/B combination vaccine"),
    (r"p-piller.{0,300}mellanpiller|mellanpiller.{0,300}p-piller", "combined pill vs mini-pill"),
    (r"mässling.{0,300}röda hund|röda hund.{0,300}mässling", "measles vs rubella"),
    (r"vuxna.{0,150}barn.{0,150}dos|barn.{0,150}vuxna.{0,150}dos", "adult vs child dosing"),
]

NUMBER_RE = re.compile(r"\b\d+\b")

EN_TO_SV_NUMBER_WORDS = {
    "one": "en", "two": "två", "three": "tre", "four": "fyra", "five": "fem",
    "six": "sex", "seven": "sju", "eight": "åtta", "nine": "nio", "ten": "tio",
    "eleven": "elva", "twelve": "tolv",
}
NUMBER_WORD_RE = re.compile(
    r"\b(" + "|".join(EN_TO_SV_NUMBER_WORDS.keys()) + r")\b", re.IGNORECASE
)


def extract_numeric_claims(answer_text: str) -> list[str]:
    """
    Returns digit sequences and number-words found in the answer, EXCLUDING
    'Source N' citation markers — these are citation syntax, not factual
    claims, and were being falsely flagged as ungrounded (every rejected
    example in the v2 test batch showed reason="ungrounded numbers: ['1']",
    which traced back to "[Source 1]" being caught by the digit regex, not
    an actual fabricated fact). This bug was causing potentially-good
    examples to be discarded alongside genuinely bad ones.
    """
    # Strip citation markers before extracting numbers to check
    text_without_citations = re.sub(r"\[Source\s+\d+\]", "", answer_text)
    digits = NUMBER_RE.findall(text_without_citations)
    words = [w.lower() for w in NUMBER_WORD_RE.findall(text_without_citations)]
    return digits + words


def verify_numeric_grounding(answer_text: str, source_text: str) -> tuple[bool, list[str]]:
    claims = extract_numeric_claims(answer_text)
    ungrounded = []
    for claim in claims:
        if claim.isdigit():
            if claim not in source_text:
                ungrounded.append(claim)
        else:
            sv_word = EN_TO_SV_NUMBER_WORDS.get(claim.lower())
            if sv_word and sv_word not in source_text.lower() and claim not in source_text.lower():
                ungrounded.append(claim)
    return (len(ungrounded) == 0, ungrounded)


def verify_unanswerable(client: OpenAI, question: str, source_text: str) -> bool:
    prompt = f"""Does the following TEXT contain a specific answer to the \
QUESTION? Answer with exactly one word: YES or NO.

QUESTION: {question}

TEXT: {source_text[:1500]}"""
    try:
        resp = client.chat.completions.create(
            model=GEN_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
            max_tokens=5,
        )
        answer = resp.choices[0].message.content.strip().upper()
        return answer.startswith("NO")
    except Exception:
        return False


def load_chunks() -> list[dict]:
    if not CHUNKS_PATH.exists():
        print(f"ERROR: chunks not found at {CHUNKS_PATH}", file=sys.stderr)
        sys.exit(1)
    with open(CHUNKS_PATH, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def find_multi_entity_chunks(chunks: list[dict]) -> list[tuple[dict, str]]:
    hits = []
    for c in chunks:
        text_lower = c["text"].lower()
        for pattern, label in MULTI_ENTITY_PATTERNS:
            if re.search(pattern, text_lower):
                hits.append((c, label))
                break
    return hits


def to_llama_chat(system: str, user: str, assistant: str) -> dict:
    return {"messages": [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
        {"role": "assistant", "content": assistant},
    ]}


def build_user_prompt(question: str, sources: list[dict]) -> str:
    context = ""
    for i, s in enumerate(sources, 1):
        context += f"\n[Source {i}]: {s['title']}\n{s['text']}\n"
    return f"Question: {question}\n\nContext from 1177.se:\n{context}\n\nAnswer:"


def combined_source_text(sources: list[dict]) -> str:
    return " ".join(s["text"] for s in sources)


def gen_clean_example(client: OpenAI, chunk: dict, rejected_log: list) -> dict | None:
    prompt = f"""Given this Swedish 1177.se healthcare text, write:
1. A natural English question this text answers
2. A correct, well-grounded English answer citing [Source 1], translating
   Swedish content accurately, stating ONLY what's literally in the text —
   do not add any number, date, or duration not present in the text below.

Title: {chunk['title']}
Text: {chunk['text'][:1500]}

Respond as JSON: {{"question": "...", "answer": "..."}}"""
    try:
        resp = client.chat.completions.create(
            model=GEN_MODEL, messages=[{"role": "user", "content": prompt}],
            temperature=0.6, max_tokens=500,
        )
        raw = resp.choices[0].message.content.strip().replace("```json", "").replace("```", "")
        parsed = json.loads(raw)

        grounded, bad_nums = verify_numeric_grounding(parsed["answer"], chunk["text"])
        if not grounded:
            rejected_log.append({"category": "A", "reason": f"ungrounded numbers: {bad_nums}",
                                  "question": parsed["question"], "answer": parsed["answer"]})
            return None

        user_prompt = build_user_prompt(parsed["question"], [chunk])
        return to_llama_chat(SYSTEM_PROMPT, user_prompt, parsed["answer"])
    except Exception as e:
        print(f"  [clean] skip: {e}", file=sys.stderr)
        return None


def gen_multi_entity_example(client: OpenAI, chunk: dict, label: str, rejected_log: list) -> dict | None:
    prompt = f"""This Swedish 1177.se text discusses MULTIPLE related but
DISTINCT entities ({label}), each likely with its own specific numbers/rules.

Write:
1. A question that could plausibly be answered by confusing the two
   entities if not careful
2. A CORRECT answer that explicitly names each entity and keeps their
   specific numbers/rules separate — every number you state must be
   copied exactly from the text below, cite [Source 1]

Title: {chunk['title']}
Text: {chunk['text'][:2000]}

Respond as JSON: {{"question": "...", "answer": "..."}}"""
    try:
        resp = client.chat.completions.create(
            model=GEN_MODEL, messages=[{"role": "user", "content": prompt}],
            temperature=0.6, max_tokens=600,
        )
        raw = resp.choices[0].message.content.strip().replace("```json", "").replace("```", "")
        parsed = json.loads(raw)

        grounded, bad_nums = verify_numeric_grounding(parsed["answer"], chunk["text"])
        if not grounded:
            rejected_log.append({"category": "B", "reason": f"ungrounded numbers: {bad_nums}",
                                  "question": parsed["question"], "answer": parsed["answer"]})
            return None

        user_prompt = build_user_prompt(parsed["question"], [chunk])
        return to_llama_chat(SYSTEM_PROMPT, user_prompt, parsed["answer"])
    except Exception as e:
        print(f"  [multi-entity] skip: {e}", file=sys.stderr)
        return None


def gen_insufficient_example(client: OpenAI, wrong_chunk: dict, all_chunks: list[dict],
                              rng: random.Random, rejected_log: list) -> dict | None:
    prompt = f"""Write ONE specific factual question (asking for a number,
duration, or specific instruction) that this Swedish 1177.se text does
NOT answer, even though the text is on a broadly related medical topic.

Title: {wrong_chunk['title']}
Text: {wrong_chunk['text'][:1500]}

Respond as JSON: {{"question": "..."}}"""
    try:
        resp = client.chat.completions.create(
            model=GEN_MODEL, messages=[{"role": "user", "content": prompt}],
            temperature=0.7, max_tokens=150,
        )
        raw = resp.choices[0].message.content.strip().replace("```json", "").replace("```", "")
        question = json.loads(raw)["question"]

        distractors = rng.sample(all_chunks, min(2, len(all_chunks)))
        sources = [wrong_chunk] + [d for d in distractors if d.get("chunk_id") != wrong_chunk.get("chunk_id")]
        sources = sources[:3]

        full_context = combined_source_text(sources)
        if not verify_unanswerable(client, question, full_context):
            rejected_log.append({"category": "C", "reason": "answerability check found source DOES answer this",
                                  "question": question, "source_title": wrong_chunk["title"]})
            return None

        answer = ("The retrieved information doesn't specify this detail "
                  "[Source 1] — please contact 1177 or your healthcare "
                  "provider directly for this information.")
        user_prompt = build_user_prompt(question, sources)
        return to_llama_chat(SYSTEM_PROMPT, user_prompt, answer)
    except Exception as e:
        print(f"  [insufficient] skip: {e}", file=sys.stderr)
        return None


def gen_distractor_example(client: OpenAI, target_chunk: dict, distractor_chunk: dict,
                            rejected_log: list) -> dict | None:
    prompt = f"""Below are TWO Swedish 1177.se text passages on related but
different topics. Write a question that specifically matches passage A's
topic, then a correct answer using ONLY passage A — every number in your
answer must be copied exactly from passage A, cite [Source 1].

PASSAGE A (correct source): {target_chunk['title']}
{target_chunk['text'][:1200]}

PASSAGE B (related, do NOT use): {distractor_chunk['title']}
{distractor_chunk['text'][:1200]}

Respond as JSON: {{"question": "...", "answer": "..."}}"""
    try:
        resp = client.chat.completions.create(
            model=GEN_MODEL, messages=[{"role": "user", "content": prompt}],
            temperature=0.6, max_tokens=500,
        )
        raw = resp.choices[0].message.content.strip().replace("```json", "").replace("```", "")
        parsed = json.loads(raw)

        grounded, bad_nums = verify_numeric_grounding(parsed["answer"], target_chunk["text"])
        if not grounded:
            rejected_log.append({"category": "D", "reason": f"ungrounded numbers: {bad_nums}",
                                  "question": parsed["question"], "answer": parsed["answer"]})
            return None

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
    rejected = []

    print(f"\n[A] Generating up to {args.n_clean} clean examples (with verification)...")
    sample_a = rng.sample(substantial, min(args.n_clean * 2, len(substantial)))
    for i, c in enumerate(sample_a):
        if sum(1 for cat, _ in examples if cat == "A") >= args.n_clean:
            break
        ex = gen_clean_example(client, c, rejected)
        if ex:
            examples.append(("A", ex))
        if (i + 1) % 20 == 0:
            print(f"    tried {i+1}, accepted {sum(1 for cat,_ in examples if cat=='A')}")
        time.sleep(0.15)

    print(f"\n[B] Finding multi-entity chunks...")
    multi_entity_chunks = find_multi_entity_chunks(chunks)
    print(f"    Found {len(multi_entity_chunks)} candidates")
    sample_b = rng.sample(multi_entity_chunks, min(len(multi_entity_chunks), args.n_multi_entity * 2))
    print(f"[B] Generating up to {args.n_multi_entity} examples (with verification)...")
    for i, (c, label) in enumerate(sample_b):
        if sum(1 for cat, _ in examples if cat == "B") >= args.n_multi_entity:
            break
        ex = gen_multi_entity_example(client, c, label, rejected)
        if ex:
            examples.append(("B", ex))
        if (i + 1) % 10 == 0:
            print(f"    tried {i+1}, accepted {sum(1 for cat,_ in examples if cat=='B')}")
        time.sleep(0.15)

    print(f"\n[C] Generating up to {args.n_insufficient} examples (with answerability verification)...")
    sample_c = rng.sample(substantial, min(args.n_insufficient * 2, len(substantial)))
    for i, c in enumerate(sample_c):
        if sum(1 for cat, _ in examples if cat == "C") >= args.n_insufficient:
            break
        ex = gen_insufficient_example(client, c, substantial, rng, rejected)
        if ex:
            examples.append(("C", ex))
        if (i + 1) % 20 == 0:
            print(f"    tried {i+1}, accepted {sum(1 for cat,_ in examples if cat=='C')}")
        time.sleep(0.15)

    print(f"\n[D] Generating up to {args.n_distractor} examples (with verification)...")
    by_category = defaultdict(list)
    for c in substantial:
        by_category[c.get("category", "general")].append(c)
    cat_names = [k for k, v in by_category.items() if len(v) >= 2]
    count_d, attempts = 0, 0
    while count_d < args.n_distractor and attempts < args.n_distractor * 5:
        attempts += 1
        cat = rng.choice(cat_names)
        pair = rng.sample(by_category[cat], 2)
        ex = gen_distractor_example(client, pair[0], pair[1], rejected)
        if ex:
            examples.append(("D", ex))
            count_d += 1
        time.sleep(0.15)
    print(f"    accepted {count_d}/{args.n_distractor}")

    rng.shuffle(examples)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        for _, ex in examples:
            f.write(json.dumps(ex, ensure_ascii=False) + "\n")

    with open(REJECTED_PATH, "w", encoding="utf-8") as f:
        for r in rejected:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    counts = defaultdict(int)
    for cat, _ in examples:
        counts[cat] += 1

    print(f"\n{'='*55}")
    print(f"Accepted {len(examples)} examples → {OUT_PATH}")
    print(f"  A (clean):          {counts['A']}")
    print(f"  B (multi-entity):   {counts['B']}")
    print(f"  C (insufficient):   {counts['C']}")
    print(f"  D (distractor):     {counts['D']}")
    print(f"Rejected {len(rejected)} examples (fabricated numbers or mislabeled) → {REJECTED_PATH}")
    print(f"{'='*55}")
    print("NEXT: spot-check ~20 ACCEPTED examples by hand, AND skim")
    print("training_data_rejected.jsonl to confirm the rejections were")
    print("actually correct rejections — the verification layer itself")
    print("is new and unverified until you check its judgments too.")


if __name__ == "__main__":
    main()
