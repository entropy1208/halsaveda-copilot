#!/usr/bin/env python3
"""
Compare two indexes on one question: does the retrieved text contain the answer?
Run from backend/.

    python -m eval.compare_indexes

- Both indexes get the same amount of TEXT, not the same number of chunks.
  Equal k would favour whichever index has the longer chunks.
- The golden questions were written from the old index's chunks, so finding the
  original chunk is not used as the measure. It would favour the old index.
- A judge model must quote the sentence that answers the question. Quotes are
  checked against the retrieved text, and an answer without one does not count.
- The judge is a triage tool. Read results/compare_*_review.md before trusting
  the totals: it lists every question where the indexes disagree.
"""

import argparse
import json
import re
import time
from math import comb
from pathlib import Path

EVAL_DIR = Path(__file__).parent
FETCH_K = 30

PROMPT = """Decide whether the CONTEXT answers the QUESTION. Use only the context.
The context is Swedish; the question is English.

Reply in JSON:
{"verdict": "full" | "partial" | "none",
 "quotes": ["exact Swedish sentence copied from the context", ...]}

full: a reader could answer the question's main point, including any number,
      duration or instruction it asks for, about the right condition or product.
partial: relevant, but the specific thing asked for is missing.
none: does not help.
Copy at most three quotes, word for word. Never translate or shorten them.
"""


def normalise(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def take(results: list[dict], budget: int) -> list[dict]:
    """Best-ranked chunks that fit in the budget. Always at least one."""
    chosen, used = [], 0
    for r in results:
        if chosen and used + len(r["text"]) > budget:
            break
        chosen.append(r)
        used += len(r["text"])
    return chosen


def judge(client, model: str, question: str, chunks: list[dict]) -> dict:
    context = "\n\n".join(f"[{c['title']}]\n{c['text']}" for c in chunks)
    response = client.chat.completions.create(
        model=model, temperature=0, response_format={"type": "json_object"},
        messages=[{"role": "system", "content": PROMPT},
                  {"role": "user", "content": f"QUESTION: {question}\n\nCONTEXT:\n{context}"}])
    raw = json.loads(response.choices[0].message.content)
    haystack = normalise(context)
    quotes = [q for q in raw.get("quotes", []) if len(normalise(q)) > 10 and normalise(q) in haystack]
    verdict = raw.get("verdict", "none")
    return {"verdict": verdict if quotes else "none", "raw_verdict": verdict, "quotes": quotes}


def mcnemar(only_a: int, only_b: int) -> float:
    n = only_a + only_b
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(only_a, only_b) + 1)) / 2 ** n)


def compare(engines: dict, client, model: str, questions: list[str], budgets: list[int]) -> list[dict]:
    rows = []
    for i, question in enumerate(questions, 1):
        found = {name: e.search(question, top_k=FETCH_K) for name, e in engines.items()}
        for budget in budgets:
            row = {"question": question, "budget": budget}
            for name, results in found.items():
                chunks = take(results, budget)
                row[name] = {**judge(client, model, question, chunks), "chunks": chunks}
            rows.append(row)
        print(f"  {i}/{len(questions)} {question[:70]}")
    return rows


def summarise(rows: list[dict], old: str, new: str) -> list[dict]:
    out = []
    for budget in sorted({r["budget"] for r in rows}):
        subset = [r for r in rows if r["budget"] == budget]
        full = lambda r, name: r[name]["verdict"] == "full"
        only_old = sum(full(r, old) and not full(r, new) for r in subset)
        only_new = sum(full(r, new) and not full(r, old) for r in subset)
        out.append({
            "budget": budget, "n": len(subset),
            old: sum(full(r, old) for r in subset), new: sum(full(r, new) for r in subset),
            "only_old": only_old, "only_new": only_new,
            "p": round(mcnemar(only_old, only_new), 3),
            "chars_old": round(sum(len(c["text"]) for r in subset for c in r[old]["chunks"]) / len(subset)),
            "chars_new": round(sum(len(c["text"]) for r in subset for c in r[new]["chunks"]) / len(subset)),
            "chunks_old": round(sum(len(r[old]["chunks"]) for r in subset) / len(subset), 1),
            "chunks_new": round(sum(len(r[new]["chunks"]) for r in subset) / len(subset), 1)})
    return out


def review(rows: list[dict], old: str, new: str) -> str:
    lines = ["# Disagreements to check by hand", ""]
    for r in rows:
        if (r[old]["verdict"] == "full") == (r[new]["verdict"] == "full"):
            continue
        lines += [f"## {r['question']} ({r['budget']} characters)", ""]
        for name in (old, new):
            lines += [f"**{name}: {r[name]['verdict']}** (judge said {r[name]['raw_verdict']})", ""]
            lines += [f"> {q}" for q in r[name]["quotes"]] or ["> no verified quote"]
            lines += ["", *[f"- {c['score']:.3f} {c['text'][:110]!r}" for c in r[name]["chunks"]], ""]
    return "\n".join(lines)


def main() -> None:
    from openai import OpenAI
    from vectordb.query import HealthQueryEngine

    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--old", default="halsaveda-index")
    parser.add_argument("--new", default="halsaveda-v2")
    parser.add_argument("--judge", default="gpt-4o-mini")
    parser.add_argument("--budgets", type=int, nargs="+", default=[2500, 4500])
    args = parser.parse_args()

    with open(EVAL_DIR / "golden_set.jsonl", encoding="utf-8") as f:
        questions = [json.loads(line)["question"] for line in f]
    engines = {name: HealthQueryEngine(name) for name in (args.old, args.new)}
    rows = compare(engines, OpenAI(), args.judge, questions, args.budgets)
    summary = summarise(rows, args.old, args.new)

    stem = EVAL_DIR / "results" / f"compare_{time.strftime('%Y%m%d_%H%M%S')}"
    stem.parent.mkdir(exist_ok=True)
    Path(f"{stem}.json").write_text(
        json.dumps({"judge": args.judge, "summary": summary, "rows": rows}, ensure_ascii=False, indent=1))
    Path(f"{stem}_review.md").write_text(review(rows, args.old, args.new))
    print(json.dumps(summary, indent=2))
    print(f"Review by hand: {stem}_review.md")


if __name__ == "__main__":
    main()
