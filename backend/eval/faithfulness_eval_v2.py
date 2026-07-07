#!/usr/bin/env python3
"""
Faithfulness evaluation v2 — translate-first.

BUG HISTORY (documented, not hidden):
  v1 used chatbot.py's `preview` field (203 chars) as judge context.
     Result: 0.538 faithfulness. INVALID — judge saw ~14% of real context.
  v1.1 fixed context to full chunk text via query_engine.search(), but
     capped at context[:4000]. Result: 0.641. Still INVALID — verified by
     hand that every one of 6 "unsupported" claims in the tinnitus answer
     WAS present in the (untruncated, 3036-char) Swedish source. The judge
     was failing at CROSS-LINGUAL entailment: matching an English answer
     claim against Swedish source text, not at detecting real hallucination.

v2 (this file) removes the cross-lingual step from the judge's task entirely:
  1. Retrieve full Swedish chunks (same as chatbot.py does internally)
  2. Translate them to English ONCE (cached, cheap)
  3. Judge English answer against ENGLISH context — monolingual comparison
This isolates "is this claim grounded" from "does this claim survive
translation," which is what corrupted v1.1's scores.

Reads:  golden_set.jsonl
Writes: results/faithfulness_v2_<timestamp>.json
"""

import json
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

sys.path.append(str(Path(__file__).parent.parent))
from api.chatbot import HalsaVedaChatbot
from vectordb.query import HealthQueryEngine

load_dotenv()

EVAL_DIR = Path(__file__).parent
GOLDEN = EVAL_DIR / "golden_set.jsonl"
if not GOLDEN.exists():
    GOLDEN = EVAL_DIR / "golden_set_draft.jsonl"

JUDGE_MODEL = "gpt-4o-mini"
TRANSLATE_MODEL = "gpt-4o-mini"

TRANSLATE_PROMPT = """Translate this Swedish medical text to clear English. \
Preserve every specific detail, recommendation, and clinical term exactly — \
do not summarize, do not omit anything, do not add anything. \
Return ONLY the translation.

SWEDISH TEXT:
{text}"""

JUDGE_PROMPT = """You are a STRICT fact-checker for a medical information system. \
Medical accuracy is safety-critical — judge harshly, but ONLY flag claims that \
are genuinely absent from or contradicted by the context. Both the ANSWER and \
CONTEXT below are in English, so do not treat translation or paraphrasing as \
an issue — you are checking factual grounding only, nothing else.

For EVERY claim in the answer, you must:
1. Quote the exact sentence from the context that supports or contradicts it (or state "no matching sentence found" if truly absent)
2. Only mark a claim unsupported if you can state affirmatively that no sentence in the context addresses it

Do not flag a claim as unsupported based on a general impression that the
context "doesn't specify" something — search the full context sentence by
sentence first.

A claim counts as UNSUPPORTED only if:
- It states information not present anywhere in the context, OR
- It contradicts the context, OR
- It adds a specific dose/threshold/timeframe not in the context, OR
- It omits or weakens a safety warning that IS in the context

Do NOT flag a claim as unsupported if:
- It is a paraphrase, reorganization, or summary of something in the context
- It uses a different (but equivalent) name for the same thing
  (e.g. "CBT" for "cognitive behavioral therapy" for "KBT")
- It is a transitional/organizational sentence with no factual content
  (e.g. "Here are some steps you can take")

Return ONLY valid JSON, no markdown:
{{"faithfulness": <float 0.0-1.0>, "unsupported_claims": ["claim1", ...], "reasoning": "<one sentence citing WHERE in the context each claim is or isn't found>"}}

QUESTION: {question}

ANSWER: {answer}

CONTEXT (English, translated from the original Swedish source):
{context}"""


def load_golden() -> list[dict]:
    with open(GOLDEN, encoding="utf-8") as f:
        items = [json.loads(line) for line in f]
    curated = [it for it in items if it.get("curated")]
    return curated if curated else items


def translate(client: OpenAI, swedish_text: str, cache: dict) -> str:
    """
    Translate with a simple in-run cache — same chunk may recur across questions.

    max_tokens is sized generously (assume ~3 chars/token for the source, +30%
    for English expansion, floor 2000) because English translations of Swedish
    medical text can run longer in tokens than the source. A tight cap here
    silently truncates the translation, which then makes the judge falsely flag
    real claims as "unsupported" — the same failure class as the earlier bug,
    just moved one step upstream.

    finish_reason is checked explicitly: if OpenAI reports the output was cut
    off, we raise loudly instead of silently returning a truncated translation.
    """
    if swedish_text in cache:
        return cache[swedish_text]

    safe_max_tokens = max(2000, int(len(swedish_text) / 3 * 1.3))

    resp = client.chat.completions.create(
        model=TRANSLATE_MODEL,
        messages=[{"role": "user", "content": TRANSLATE_PROMPT.format(text=swedish_text)}],
        temperature=0.0,
        max_tokens=safe_max_tokens,
    )
    choice = resp.choices[0]
    if choice.finish_reason == "length":
        raise RuntimeError(
            f"Translation TRUNCATED (finish_reason=length) even at "
            f"max_tokens={safe_max_tokens} for a {len(swedish_text)}-char chunk. "
            f"Raise safe_max_tokens further — do not silently proceed with "
            f"partial context."
        )
    translated = choice.message.content.strip()
    cache[swedish_text] = translated
    return translated


def judge_answer(client: OpenAI, question: str, answer: str, context: str) -> dict:
    """
    max_tokens raised from 500 -> 1200. At 500, a judge response with several
    flagged claims (each a full sentence) plus reasoning can exceed the cap and
    get cut off mid-JSON, which previously failed json.loads() and silently
    recorded faithfulness=None (excluded from the mean, size of dataset shrinks
    without anyone noticing). We now check finish_reason explicitly so a
    truncated judge response is a loud, visible failure instead of a silent one.
    """
    prompt = JUDGE_PROMPT.format(question=question, answer=answer, context=context)
    resp = client.chat.completions.create(
        model=JUDGE_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.0,
        max_tokens=1200,
    )
    choice = resp.choices[0]
    raw = choice.message.content.strip()
    raw = raw.replace("```json", "").replace("```", "").strip()

    if choice.finish_reason == "length":
        return {"faithfulness": None, "unsupported_claims": [],
                "reasoning": f"JUDGE_TRUNCATED (finish_reason=length): {raw[:150]}"}

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"faithfulness": None, "unsupported_claims": [],
                "reasoning": f"JUDGE_PARSE_ERROR (not truncation): {raw[:150]}"}


def main():
    bot = HalsaVedaChatbot()
    engine = HealthQueryEngine()
    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    golden = load_golden()
    print(f"Faithfulness eval v2 (translate-first) on {len(golden)} questions\n")

    translation_cache: dict[str, str] = {}
    scores = []
    per_question = []

    for i, item in enumerate(golden, 1):
        q = item["question"]

        # Generation (what the live app actually produces)
        result = bot.chat(q, top_k=3)
        answer = result["answer"]

        # Reconstruct the FULL Swedish context the chatbot actually used
        full_chunks = engine.search(q, top_k=3)

        # Translate each chunk to English (cached — cheap on repeats)
        translated_chunks = []
        for c in full_chunks:
            en_text = translate(client, c["text"], translation_cache)
            translated_chunks.append(f"[{c['title']}] {en_text}")
        context_en = "\n\n".join(translated_chunks)

        verdict = judge_answer(client, q, answer, context_en)
        claims = verdict.get("unsupported_claims", [])
        f_score = 1.0 if len(claims) == 0 else max(0.0, 1.0 - 0.15 * len(claims))
        if f_score is not None:
            scores.append(f_score)

        per_question.append({
            "question": q,
            "faithfulness": f_score,
            "unsupported_claims": verdict.get("unsupported_claims", []),
            "reasoning": verdict.get("reasoning", ""),
        })
        flag = "⚠️" if (f_score is not None and f_score < 1.0) else "✅"
        print(f"  [{i}/{len(golden)}] {flag} {f_score}  {q[:55]}")
        time.sleep(0.3)

    mean_f = round(sum(scores) / len(scores), 3) if scores else None
    flagged = [p for p in per_question if p["faithfulness"] is not None and p["faithfulness"] < 1.0]
    unscored = [p for p in per_question if p["faithfulness"] is None]

    print("\n" + "=" * 55)
    print("FAITHFULNESS EVAL v2 (translate-first, monolingual judging)")
    print("=" * 55)
    if unscored:
        print(f"  ⚠️  WARNING: {len(unscored)}/{len(per_question)} questions produced "
              f"NO score (truncated or unparseable judge output).")
        print(f"      Mean below is over {len(scores)} scored questions, NOT "
              f"{len(per_question)}. This is NOT the same denominator as your")
        print(f"      retrieval eval — do not compare them directly if this is nonzero.")
        for p in unscored:
            print(f"      - {p['question'][:55]}  →  {p['reasoning'][:80]}")
    print(f"  Mean faithfulness : {mean_f}  (n={len(scores)})")
    print(f"  Fully faithful    : {len(scores) - len(flagged)}/{len(scores)}")
    print(f"  Flagged answers   : {len(flagged)}")
    if flagged:
        print("\n  Unsupported-claim examples:")
        for p in flagged[:8]:
            print(f"   Q: {p['question'][:55]}")
            for c in p["unsupported_claims"][:2]:
                print(f"      ✗ {c[:90]}")
            print(f"      reasoning: {p['reasoning'][:120]}")

    report = {
        "n_questions": len(golden),
        "mean_faithfulness": mean_f,
        "fully_faithful": len(scores) - len(flagged),
        "flagged": len(flagged),
        "per_question": per_question,
        "known_bugs_fixed": [
            "v1: judge context was 203-char preview field (14% of real chunk)",
            "v1.1: judge context capped at 4000 chars (still cross-lingual EN-answer vs SV-context)",
            "v2: context translated to English before judging — monolingual comparison only",
        ],
    }
    ts = time.strftime("%Y%m%d_%H%M%S")
    out = EVAL_DIR / "results" / f"faithfulness_v2_{ts}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"\nFull results → {out}")


if __name__ == "__main__":
    main()
