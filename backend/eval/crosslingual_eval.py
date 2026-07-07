#!/usr/bin/env python3
"""
Cross-lingual retrieval gap (priority #3).

Your real usage is English query → Swedish corpus. This measures the cost of
crossing languages: for each golden question, we run the English version AND a
Swedish translation of it, then compare retrieval quality and scores.

The blåssten (0.702 SV) vs (0.508 EN) gap you observed is exactly what this
quantifies systematically across the whole golden set.

Also tests a hypothesis worth a portfolio paragraph:
  "Does translating the query to Swedish BEFORE embedding close the gap?"

Reads:  golden_set.jsonl
Writes: results/crosslingual_<timestamp>.json
"""

import json
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

sys.path.append(str(Path(__file__).parent.parent))
from vectordb.query import HealthQueryEngine

load_dotenv()

EVAL_DIR = Path(__file__).parent
GOLDEN = EVAL_DIR / "golden_set.jsonl"
if not GOLDEN.exists():
    GOLDEN = EVAL_DIR / "golden_set_draft.jsonl"

TRANSLATE_MODEL = "gpt-4o-mini"
MAX_K = 5


def load_golden() -> list[dict]:
    with open(GOLDEN, encoding="utf-8") as f:
        items = [json.loads(line) for line in f]
    curated = [it for it in items if it.get("curated")]
    return curated if curated else items


def translate_to_swedish(client: OpenAI, question: str) -> str:
    resp = client.chat.completions.create(
        model=TRANSLATE_MODEL,
        messages=[{"role": "user",
                   "content": f"Translate this health question to natural Swedish. "
                              f"Return ONLY the translation:\n\n{question}"}],
        temperature=0.0,
        max_tokens=80,
    )
    return resp.choices[0].message.content.strip()


def rank_of(results: list[dict], url: str) -> int | None:
    for r, res in enumerate(results, 1):
        if res["url"] == url:
            return r
    return None


def main():
    engine = HealthQueryEngine()
    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    golden = load_golden()
    print(f"Cross-lingual eval on {len(golden)} questions\n")

    rows = []
    en_top_scores, sv_top_scores = [], []
    en_hits, sv_hits = 0, 0

    for i, item in enumerate(golden, 1):
        q_en = item["question"]
        expected = item["expected_url"]

        # English query
        en_results = engine.search(q_en, top_k=MAX_K)
        en_rank = rank_of(en_results, expected)
        en_top = en_results[0]["score"] if en_results else 0.0

        # Swedish-translated query
        q_sv = translate_to_swedish(client, q_en)
        sv_results = engine.search(q_sv, top_k=MAX_K)
        sv_rank = rank_of(sv_results, expected)
        sv_top = sv_results[0]["score"] if sv_results else 0.0

        if en_rank and en_rank <= MAX_K:
            en_hits += 1
        if sv_rank and sv_rank <= MAX_K:
            sv_hits += 1
        en_top_scores.append(en_top)
        sv_top_scores.append(sv_top)

        rows.append({
            "question_en": q_en,
            "question_sv": q_sv,
            "en_rank": en_rank, "sv_rank": sv_rank,
            "en_top_score": round(en_top, 3), "sv_top_score": round(sv_top, 3),
            "score_delta": round(sv_top - en_top, 3),
        })
        print(f"  [{i}/{len(golden)}] EN#{en_rank} ({en_top:.3f}) | "
              f"SV#{sv_rank} ({sv_top:.3f})  {q_en[:40]}")
        time.sleep(0.3)

    n = len(golden)
    avg_en = sum(en_top_scores) / n
    avg_sv = sum(sv_top_scores) / n

    print("\n" + "=" * 55)
    print("CROSS-LINGUAL GAP")
    print("=" * 55)
    print(f"  recall@{MAX_K}  EN: {en_hits/n:.1%}   SV: {sv_hits/n:.1%}")
    print(f"  avg top score  EN: {avg_en:.3f}   SV: {avg_sv:.3f}")
    print(f"  avg SV→EN gain: {avg_sv - avg_en:+.3f}")
    print("=" * 55)
    if avg_sv - avg_en > 0.03:
        print("  → Translating queries to Swedish before retrieval HELPS.")
        print("    Worth wiring into the pipeline as a pre-retrieval step.")
    else:
        print("  → Translation gain is marginal; English queries are fine as-is.")

    report = {
        "n_questions": n,
        "recall_en": round(en_hits / n, 3),
        "recall_sv": round(sv_hits / n, 3),
        "avg_top_score_en": round(avg_en, 3),
        "avg_top_score_sv": round(avg_sv, 3),
        "avg_gain_sv": round(avg_sv - avg_en, 3),
        "per_question": rows,
    }
    ts = time.strftime("%Y%m%d_%H%M%S")
    out = EVAL_DIR / "results" / f"crosslingual_{ts}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"\nFull results → {out}")


if __name__ == "__main__":
    main()
