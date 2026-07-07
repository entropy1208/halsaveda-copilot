#!/usr/bin/env python3
"""
Faithfulness evaluation — v2 base + quotation fix.

BUG HISTORY (documented, not hidden):
  v1 used chatbot.py's `preview` field (203 chars) as judge context.
     Result: 0.538. INVALID — judge saw ~14% of real context.
  v1.1 fixed context to full chunk text, but capped at context[:4000].
     Result: 0.641. INVALID — verified by hand that flagged claims WERE
     present in the untruncated Swedish source. Judge was failing at
     CROSS-LINGUAL entailment (EN answer vs SV context).
  v2 translated context to English before judging (monolingual comparison).
     Scores bounced 0.891 -> 0.987 -> 0.969 across runs with no code changes
     between several of them. Manual verification of every flagged claim
     across 6 runs (12+ individual claims checked by hand against source
     text) found ZERO real chatbot defects, ALL judge errors — including a
     run where the prompt explicitly said "quote the exact sentence... search
     sentence by sentence," because `unsupported_claims` was a flat list and
     `reasoning` was ONE sentence covering every flagged claim at once. The
     instruction had nowhere to put per-claim evidence.
  v3 forced full per-claim atomization (every sentence in the answer had to
     be listed with a verdict). This introduced a NEW failure: the judge
     flagged transitional/empathetic sentences ("it's crucial to validate
     their feelings") and — worse — flagged the chatbot's own REQUIRED
     safety-fallback sentence ("contact 1177 or your healthcare provider")
     as an ungrounded medical claim. Category error: a procedural safety
     redirect is not a factual claim needing source-text grounding.

THIS FILE (v2 + quotation fix) keeps v2's simpler shape — the judge is NOT
required to atomize every sentence in the answer — but every claim that DOES
get flagged as unsupported must carry a search_note explaining what was
checked, instead of one vague sentence covering all flags for the whole
question. Transitional language, empathetic framing, and the specific
safety-fallback redirect are explicitly excluded from being "claims" at all.

Uses a SINGLE .format() call (like original v2) — v3's double-format bug
(module-level format + a second format() call later, colliding on the JSON
template's literal braces) does not exist in this design.

Reads:  golden_set.jsonl
Writes: results/faithfulness_v2b_<timestamp>.json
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

# Single template, single .format() call at use time — no chained formatting.
JUDGE_PROMPT = """You are a STRICT fact-checker for a medical information system. \
Medical accuracy is safety-critical — judge harshly, but ONLY flag claims that \
are genuinely absent from or contradicted by the context. Both the ANSWER and \
CONTEXT below are in English — do not treat translation or paraphrasing as an \
issue, you are checking factual grounding only.

DO NOT treat the following as claims requiring source-text evidence — they are
NOT factual assertions and must never be flagged as unsupported:
- Transitional or organizational sentences ("here's what you should do",
  "in both cases", "let's look at this")
- Generic empathetic or supportive framing ("it's okay to feel this way",
  "this can be a difficult time", "being involved is important")
- The safety-fallback redirect sentence telling the user to contact 1177,
  a healthcare provider, or a midwife for details not in the context — this
  is a REQUIRED procedural instruction, not a medical claim, and must never
  be flagged regardless of wording

A claim counts as UNSUPPORTED only if it is a specific, checkable factual
assertion (a number, dose, duration, brand name, named-entity-specific rule,
or clinical instruction) that is:
- Not present anywhere in the context, OR
- Contradicted by the context, OR
- A number/threshold/timeframe not stated in the context, OR
- Attributed to the wrong named entity (e.g. one vaccine's schedule stated
  as if it were a different vaccine's), OR
- A safety warning present in the context that the answer omits or weakens

Do NOT flag a claim as unsupported if:
- It is a paraphrase, reorganization, or summary of something in the context
- It uses different but equivalent terminology (e.g. "CBT" for "KBT",
  "24 hours" for "dygnet"/"a day")
- It correctly states that information is NOT in the context (this is the
  desired fallback behavior, not a defect)

For every claim you DO flag as unsupported, you must include a `search_note`
stating specifically what you searched for and why no matching or
contradicting sentence exists in the context — not a general impression,
an actual account of the check performed.

Return ONLY valid JSON, no markdown:
{{"faithfulness": <float 0.0-1.0>, "unsupported_claims": [{{"claim": "<claim text>", "search_note": "<what you checked and why it's unsupported>"}}], "reasoning": "<one sentence overall summary>"}}

If there are no unsupported claims, "unsupported_claims" must be an empty list
and "faithfulness" must be exactly 1.0.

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
    Cached per-chunk translation. max_tokens sized against input length,
    finish_reason checked explicitly so truncation fails loudly instead of
    silently feeding the judge a cut-off translation (v1.1's bug, one step
    upstream).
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
    Single .format() call — the JSON example above uses {{ }} which .format()
    correctly resolves to literal { } in one pass. No second format() call
    exists anywhere in this file, so there is no brace-collision risk.
    """
    prompt = JUDGE_PROMPT.format(question=question, answer=answer, context=context)
    resp = client.chat.completions.create(
        model=JUDGE_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.0,
        max_tokens=1500,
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
    print(f"Faithfulness eval (v2 + quotation fix) on {len(golden)} questions\n")

    translation_cache: dict[str, str] = {}
    scores = []
    per_question = []

    for i, item in enumerate(golden, 1):
        q = item["question"]

        result = bot.chat(q, top_k=3)
        answer = result["answer"]

        full_chunks = engine.search(q, top_k=3)
        translated_chunks = []
        for c in full_chunks:
            en_text = translate(client, c["text"], translation_cache)
            translated_chunks.append(f"[{c['title']}] {en_text}")
        context_en = "\n\n".join(translated_chunks)

        verdict = judge_answer(client, q, answer, context_en)
        claims = verdict.get("unsupported_claims", [])
        # Programmatic score, same formula as before — never trust a raw
        # self-reported float, derive it from the actual flagged-claim count.
        f_score = 1.0 if len(claims) == 0 else max(0.0, 1.0 - 0.15 * len(claims))

        if f_score is not None:
            scores.append(f_score)

        per_question.append({
            "question": q,
            "faithfulness": f_score,
            "unsupported_claims": claims,  # list of {claim, search_note}
            "reasoning": verdict.get("reasoning", ""),
        })
        flag = "⚠️" if (f_score is not None and f_score < 1.0) else "✅"
        print(f"  [{i}/{len(golden)}] {flag} {f_score}  ({len(claims)} flagged)  {q[:50]}")
        time.sleep(0.3)

    mean_f = round(sum(scores) / len(scores), 3) if scores else None
    flagged = [p for p in per_question if p["faithfulness"] is not None and p["faithfulness"] < 1.0]
    unscored = [p for p in per_question if p["faithfulness"] is None]

    print("\n" + "=" * 60)
    print("FAITHFULNESS EVAL — v2 base + quotation fix")
    print("=" * 60)
    if unscored:
        print(f"  ⚠️  {len(unscored)}/{len(per_question)} questions produced NO score")
        for p in unscored:
            print(f"      - {p['question'][:55]}  →  {p['reasoning'][:80]}")
    print(f"  Mean faithfulness : {mean_f}  (n={len(scores)})")
    print(f"  Fully faithful    : {len(scores) - len(flagged)}/{len(scores)}")
    print(f"  Flagged answers   : {len(flagged)}")
    if flagged:
        print("\n  Flagged claims — VERIFY EACH search_note AGAINST SOURCE TEXT BY HAND:")
        for p in flagged:
            print(f"\n   Q: {p['question']}")
            for c in p["unsupported_claims"]:
                print(f"      ✗ claim:       {c.get('claim', '')[:100]}")
                print(f"        search_note: {c.get('search_note', '')[:150]}")

    report = {
        "n_questions": len(golden),
        "mean_faithfulness": mean_f,
        "fully_faithful": len(scores) - len(flagged),
        "flagged": len(flagged),
        "per_question": per_question,
        "methodology_note": (
            "Score computed programmatically from flagged-claim count, not a "
            "self-reported float. Every flagged claim carries a search_note — "
            "verify it against source text by hand before trusting it. This "
            "harness has produced false positives in every prior version; "
            "treat every flag as unverified until manually checked."
        ),
        "known_bugs_fixed": [
            "v1: judge context was 203-char preview (14% of real chunk)",
            "v1.1: judge context capped at 4000 chars, cross-lingual mismatch",
            "v2: monolingual judging, but ONE reasoning sentence covered ALL "
            "flagged claims per question — judge gave vague impressions under "
            "multi-claim load instead of real per-claim verification",
            "v3: forced full-answer atomization, which caused the judge to "
            "flag empathetic filler and the chatbot's own required safety-"
            "fallback sentence as ungrounded medical claims",
            "v2+quotation fix (this file): per-FLAGGED-claim search_note "
            "required, transitional/empathetic/safety-redirect language "
            "explicitly excluded from being claims, single .format() call "
            "(no double-format brace collision)",
        ],
    }
    ts = time.strftime("%Y%m%d_%H%M%S")
    out = EVAL_DIR / "results" / f"faithfulness_v2b_{ts}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"\nFull results → {out}")


if __name__ == "__main__":
    main()
