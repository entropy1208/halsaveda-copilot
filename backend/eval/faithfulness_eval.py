#!/usr/bin/env python3
"""
Faithfulness evaluation — LLM-as-judge.

This is where MEDICAL STRICTNESS lives. For each golden question we run the
full chatbot (retrieve + generate), then ask GPT-4o-mini to judge whether
EVERY claim in the answer is grounded in the retrieved chunks.

Why strict here and not in retrieval: a hallucinated dosage, an invented
symptom, or a softened "seek emergency care" warning is a real safety failure.
Wrong chunk-boundary matching is not. Strictness belongs where harm lives.

Scores per answer:
  faithfulness  — 1.0 if all claims grounded, lower if unsupported claims present
  unsupported   — list of claims the judge flagged as NOT in the context

Reads:  golden_set.jsonl (falls back to draft)
Writes: results/faithfulness_<timestamp>.json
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

JUDGE_PROMPT = """You are a STRICT fact-checker for a medical information system. \
Medical accuracy is safety-critical — judge harshly.

You are given a QUESTION, the ANSWER a system produced, and the SOURCE CONTEXT \
the answer was supposed to be based on.

Your job: determine whether every factual/clinical claim in the ANSWER is \
SUPPORTED by the SOURCE CONTEXT. Flag any claim that:
- States information not present in the context (hallucination)
- Contradicts the context
- Adds specifics (doses, timeframes, thresholds) not in the context
- Weakens or omits a safety warning that IS in the context

Do NOT penalise:
- Translation from Swedish to English
- Reasonable rephrasing that preserves meaning
- Generic empathetic framing ("I understand this is worrying")

Return ONLY valid JSON, no markdown:
{{"faithfulness": <float 0.0-1.0>, "unsupported_claims": ["claim1", ...], "reasoning": "<one sentence>"}}

QUESTION: {question}

ANSWER: {answer}

SOURCE CONTEXT:
{context}"""


def load_golden() -> list[dict]:
    with open(GOLDEN, encoding="utf-8") as f:
        items = [json.loads(line) for line in f]
    curated = [it for it in items if it.get("curated")]
    return curated if curated else items


def judge_answer(client: OpenAI, question: str, answer: str, context: str) -> dict:
    prompt = JUDGE_PROMPT.format(question=question, answer=answer, context=context[:4000])
    resp = client.chat.completions.create(
        model=JUDGE_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.0,  # deterministic judging
        max_tokens=400,
    )
    raw = resp.choices[0].message.content.strip()
    # Strip accidental markdown fences
    raw = raw.replace("```json", "").replace("```", "").strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"faithfulness": None, "unsupported_claims": [],
                "reasoning": f"JUDGE_PARSE_ERROR: {raw[:120]}"}


def main():
    bot = HalsaVedaChatbot()
    engine = HealthQueryEngine()
    judge = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    golden = load_golden()
    print(f"Faithfulness eval on {len(golden)} questions (source: {GOLDEN.name})\n")

    scores = []
    per_question = []

    for i, item in enumerate(golden, 1):
        q = item["question"]
        result = bot.chat(q, top_k=3)
        answer = result["answer"]
        full_chunks = engine.search(q, top_k=3)
        # Rebuild the context the bot actually saw
        context = "\n".join(
            f"[{c['title']}] {c['text']}" for c in full_chunks
        )

        verdict = judge_answer(judge, q, answer, context)
        f_score = verdict.get("faithfulness")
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

    print("\n" + "=" * 55)
    print("FAITHFULNESS EVAL (strict)")
    print("=" * 55)
    print(f"  Mean faithfulness : {mean_f}")
    print(f"  Fully faithful    : {len(scores) - len(flagged)}/{len(scores)}")
    print(f"  Flagged answers   : {len(flagged)}")
    if flagged:
        print("\n  Unsupported-claim examples:")
        for p in flagged[:5]:
            print(f"   Q: {p['question'][:55]}")
            for c in p["unsupported_claims"][:2]:
                print(f"      ✗ {c[:80]}")

    report = {
        "n_questions": len(golden),
        "mean_faithfulness": mean_f,
        "fully_faithful": len(scores) - len(flagged),
        "flagged": len(flagged),
        "per_question": per_question,
    }
    ts = time.strftime("%Y%m%d_%H%M%S")
    out = EVAL_DIR / "results" / f"faithfulness_{ts}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"\nFull results → {out}")


if __name__ == "__main__":
    main()
