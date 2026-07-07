#!/usr/bin/env python3
"""
Retrieval evaluation — URL-level (primary), best-chunk MRR (secondary),
and cross-lingual gap (EN vs SV).

Metrics:
  recall@k   — fraction of questions where a chunk from the EXPECTED ARTICLE (url)
               appears in the top-k retrieved results. Primary metric.
               URL-level: any chunk from the correct article counts as a hit,
               so chunking boundaries don't corrupt the score.

  MRR        — mean reciprocal rank of the FIRST correct-article chunk.
               Rewards ranking the right article higher, not just present.

  cross-lingual gap — for questions asked in English, we measure recall/MRR,
               then (optionally) re-ask a Swedish translation and compare.
               Captures the EN→SV alignment cost.

Reads:  golden_set.jsonl  (curated; falls back to golden_set_draft.jsonl)
Writes: results/retrieval_<timestamp>.json
"""

import json
import sys
import time
from pathlib import Path

# Make sibling backend packages importable
sys.path.append(str(Path(__file__).parent.parent))
from vectordb.query import HealthQueryEngine

EVAL_DIR = Path(__file__).parent
GOLDEN = EVAL_DIR / "golden_set.jsonl"
if not GOLDEN.exists():
    GOLDEN = EVAL_DIR / "golden_set_draft.jsonl"

K_VALUES = [1, 3, 5]
MAX_K = max(K_VALUES)


def load_golden() -> list[dict]:
    with open(GOLDEN, encoding="utf-8") as f:
        items = [json.loads(line) for line in f]
    # If a curated set exists, honour the curated flag; else use all
    curated = [it for it in items if it.get("curated")]
    return curated if curated else items


def first_correct_rank(results: list[dict], expected_url: str) -> int | None:
    """1-indexed rank of the first chunk whose URL matches expected. None if absent."""
    for rank, r in enumerate(results, 1):
        if r["url"] == expected_url:
            return rank
    return None


def eval_retrieval(engine: HealthQueryEngine, golden: list[dict]) -> dict:
    recall_hits = {k: 0 for k in K_VALUES}
    reciprocal_ranks = []
    per_question = []

    for item in golden:
        q = item["question"]
        expected = item["expected_url"]

        results = engine.search(q, top_k=MAX_K)
        rank = first_correct_rank(results, expected)

        # recall@k
        for k in K_VALUES:
            if rank is not None and rank <= k:
                recall_hits[k] += 1

        # MRR contribution
        rr = (1.0 / rank) if rank else 0.0
        reciprocal_ranks.append(rr)

        per_question.append({
            "question": q,
            "expected_url": expected,
            "first_correct_rank": rank,
            "reciprocal_rank": round(rr, 3),
            "top_result_url": results[0]["url"] if results else None,
            "top_score": round(results[0]["score"], 3) if results else None,
        })

    n = len(golden)
    return {
        "n_questions": n,
        "recall_at_k": {f"recall@{k}": round(recall_hits[k] / n, 3) for k in K_VALUES},
        "mrr": round(sum(reciprocal_ranks) / n, 3),
        "per_question": per_question,
    }


def main():
    engine = HealthQueryEngine()
    golden = load_golden()
    print(f"Evaluating retrieval on {len(golden)} golden questions "
          f"(source: {GOLDEN.name})\n")

    report = eval_retrieval(engine, golden)

    # Console summary
    print("=" * 55)
    print("RETRIEVAL EVAL — URL-level")
    print("=" * 55)
    for k, v in report["recall_at_k"].items():
        print(f"  {k:12} {v:.1%}")
    print(f"  {'MRR':12} {report['mrr']:.3f}")
    print("=" * 55)

    # Show the misses — the actionable part
    misses = [p for p in report["per_question"] if p["first_correct_rank"] is None]
    if misses:
        print(f"\nMISSES ({len(misses)}) — expected article not in top {MAX_K}:")
        for m in misses[:10]:
            print(f"  Q: {m['question'][:60]}")
            print(f"     wanted: {m['expected_url'].split('1177.se')[-1]}")
            print(f"     got #1: {(m['top_result_url'] or '').split('1177.se')[-1]} "
                  f"({m['top_score']})")

    ts = time.strftime("%Y%m%d_%H%M%S")
    out = EVAL_DIR / "results" / f"retrieval_{ts}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"\nFull results → {out}")


if __name__ == "__main__":
    main()
