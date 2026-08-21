#!/usr/bin/env python3
"""
Faithfulness evaluation v3 — structured per-claim evidence.

BUG HISTORY (documented, not hidden):
  v1 used chatbot.py's `preview` field (203 chars) as judge context.
     Result: 0.538 faithfulness. INVALID — judge saw ~14% of real context.
  v1.1 fixed context to full chunk text via query_engine.search(), but
     capped at context[:4000]. Result: 0.641. Still INVALID — verified by
     hand that flagged claims WERE present in the untruncated Swedish source.
     The judge was failing at CROSS-LINGUAL entailment.
  v2 translated context to English before judging (monolingual comparison).
     Result: scores bounced 0.891 -> 0.935 -> 0.956 -> 0.987 -> 0.969 across
     runs with NO code changes between several of them. Manual verification
     of every single flagged claim across 6 separate runs (12+ individual
     claims checked by hand against source text) found ZERO real chatbot
     defects. ALL were judge errors — including on a run where the judge
     prompt explicitly instructed "quote the exact sentence... search
     sentence by sentence." The instruction had nowhere to put the quote:
     `unsupported_claims` was a flat list, `reasoning` was ONE sentence
     covering however many claims got flagged. A judge asked to be rigorous
     with no structural place to show the rigor reverted to a vague
     "impression" verdict instead of doing real per-claim verification.
     Worst case: birth-control question flagged 6 claims in one run, all 6
     independently verified grounded by hand.

v3 (this file) fixes the SCHEMA, not just the prompt wording:
  - Every distinct claim in the answer gets its OWN entry
  - Every entry MUST carry either a real quoted supporting sentence, or the
    literal string "NO MATCHING SENTENCE FOUND after checking all context"
  - faithfulness score is computed PROGRAMMATICALLY from the supported/total
    ratio — never trust a raw float the model reports about itself
  - This does not guarantee correctness (the model could still write a
    fabricated "quote" that isn't real) — but every flag is now individually,
    quickly checkable against source text, rather than buried in one vague
    summary sentence covering multiple claims at once.

Reads:  golden_set.jsonl
Writes: results/faithfulness_v3_<timestamp>.json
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

NO_EVIDENCE_MARKER = "NO MATCHING SENTENCE FOUND after checking all context"

TRANSLATE_PROMPT = """Translate this Swedish medical text to clear English. \
Preserve every specific detail, recommendation, and clinical term exactly — \
do not summarize, do not omit anything, do not add anything. \
Return ONLY the translation.

SWEDISH TEXT:
{text}"""

JUDGE_PROMPT = """You are a STRICT fact-checker for a medical information system. \
Medical accuracy is safety-critical. Both the ANSWER and CONTEXT below are in \
English — do not treat translation, paraphrasing, or reorganization as an \
issue. You are checking factual grounding only.

STEP 1 — Break the ANSWER into its distinct factual claims. A "claim" is a
single checkable statement (a fact, number, instruction, or recommendation).
Transitional sentences with no factual content ("here's what you should do")
are NOT claims — skip them.

STEP 2 — For EVERY claim, search the CONTEXT sentence by sentence. You must
report ONE of two outcomes, with no exceptions:
  - SUPPORTED: quote the EXACT sentence (or tightly adjacent sentences) from
    the CONTEXT that grounds this claim. The quote must be copied verbatim
    from the CONTEXT, not paraphrased.
  - UNSUPPORTED: you searched the entire CONTEXT and found no sentence
    addressing this claim. Use the exact string "NO_EVIDENCE_MARKER_TOKEN"
    as the evidence — do not write your own explanation here.

Do NOT mark a claim UNSUPPORTED because of:
- Different wording for the same fact (e.g. "24 hours" for "dygnet"/"a day")
- Different but equivalent terminology (e.g. "CBT" for "KBT")
- The claim correctly stating information IS missing from the context
  (a claim like "the source doesn't specify X" is itself a TRUE, SUPPORTED
  claim if the context genuinely lacks that information — this is the model
  correctly admitting a gap, which is desired behavior, not a defect)

DO mark a claim UNSUPPORTED if it states a specific number, dose, timeframe,
or brand name that does not appear anywhere in the context, or that combines
facts from clearly different named entities (e.g. attributing one vaccine's
dosing schedule to a different vaccine).

Return ONLY valid JSON, no markdown, in this EXACT structure:
{
  "checked_claims": [
    {"claim": "<claim text from the answer>", "verdict": "SUPPORTED", "evidence": "<verbatim quoted sentence from context>"},
    {"claim": "<claim text from the answer>", "verdict": "UNSUPPORTED", "evidence": "NO_EVIDENCE_MARKER_TOKEN"}
  ]
}

List EVERY distinct claim as its own separate entry. Do not summarize
multiple claims into one entry. Do not omit any claim from the answer.

QUESTION: __QUESTION__

ANSWER: __ANSWER__

CONTEXT (English, translated from the original Swedish source):
__CONTEXT__"""


def load_golden() -> list[dict]:
    with open(GOLDEN, encoding="utf-8") as f:
        items = [json.loads(line) for line in f]
    curated = [it for it in items if it.get("curated")]
    return curated if curated else items


def translate(client: OpenAI, swedish_text: str, cache: dict) -> str:
    """
    Cached, per-chunk translation. max_tokens sized generously against input
    length + finish_reason checked explicitly — a tight cap here silently
    truncates the translation, which then makes the judge falsely flag real
    claims as unsupported (this was v1.1's bug, moved one step upstream).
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
    Returns raw checked_claims list. max_tokens is generous (2000) because
    every claim now needs its own quoted evidence, which is far more output
    than a one-sentence-total reasoning field required.

    Uses .replace() instead of .format() to fill the template — the JSON
    example inside JUDGE_PROMPT contains literal { } braces, which collided
    with a naive double .format() approach and crashed with KeyError on the
    first question (caught in testing before this file was ever run for real).
    """
    prompt = (
        JUDGE_PROMPT
        .replace("NO_EVIDENCE_MARKER_TOKEN", NO_EVIDENCE_MARKER)
        .replace("__QUESTION__", question)
        .replace("__ANSWER__", answer)
        .replace("__CONTEXT__", context)
    )
    resp = client.chat.completions.create(
        model=JUDGE_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.0,
        max_tokens=2000,
    )
    choice = resp.choices[0]
    raw = choice.message.content.strip()
    raw = raw.replace("```json", "").replace("```", "").strip()

    if choice.finish_reason == "length":
        return {"checked_claims": [], "_error": f"JUDGE_TRUNCATED: {raw[:150]}"}

    try:
        parsed = json.loads(raw)
        return {"checked_claims": parsed.get("checked_claims", []), "_error": None}
    except json.JSONDecodeError:
        return {"checked_claims": [], "_error": f"JUDGE_PARSE_ERROR: {raw[:150]}"}


def score_from_claims(checked_claims: list[dict]) -> tuple[float | None, list[dict]]:
    """
    Compute faithfulness PROGRAMMATICALLY — never trust a self-reported float.
    Also flags any entry that claims SUPPORTED but has a suspicious/empty
    evidence field, since a fabricated "quote" is a real risk this schema
    change does not eliminate on its own.
    """
    if not checked_claims:
        return None, []

    total = len(checked_claims)
    unsupported = []
    supported = 0

    for c in checked_claims:
        verdict = c.get("verdict", "").upper()
        evidence = c.get("evidence", "")
        if verdict == "SUPPORTED" and evidence and evidence != NO_EVIDENCE_MARKER:
            supported += 1
        else:
            unsupported.append(c)

    score = round(supported / total, 3)
    return score, unsupported


def main():
    bot = HalsaVedaChatbot()
    engine = HealthQueryEngine()
    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    golden = load_golden()
    print(f"Faithfulness eval v3 (structured per-claim evidence) on {len(golden)} questions\n")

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

        judge_result = judge_answer(client, q, answer, context_en)
        checked_claims = judge_result["checked_claims"]
        f_score, unsupported = score_from_claims(checked_claims)

        if f_score is not None:
            scores.append(f_score)

        per_question.append({
            "question": q,
            "faithfulness": f_score,
            "total_claims": len(checked_claims),
            "unsupported_claims": unsupported,  # full dicts: claim + verdict + evidence
            "all_checked_claims": checked_claims,  # keep everything for manual audit
            "judge_error": judge_result["_error"],
        })

        flag = "⚠️" if (f_score is not None and f_score < 1.0) else "✅"
        print(f"  [{i}/{len(golden)}] {flag} {f_score}  ({len(unsupported)}/{len(checked_claims)} flagged)  {q[:50]}")
        time.sleep(0.3)

    mean_f = round(sum(scores) / len(scores), 3) if scores else None
    flagged_q = [p for p in per_question if p["faithfulness"] is not None and p["faithfulness"] < 1.0]
    errored = [p for p in per_question if p["judge_error"]]

    print("\n" + "=" * 60)
    print("FAITHFULNESS EVAL v3 (structured per-claim evidence)")
    print("=" * 60)
    if errored:
        print(f"  ⚠️  {len(errored)} questions had judge errors (truncation/parse) — excluded from mean")
    print(f"  Mean faithfulness : {mean_f}  (n={len(scores)})")
    print(f"  Fully faithful    : {len(scores) - len(flagged_q)}/{len(scores)}")
    print(f"  Flagged answers   : {len(flagged_q)}")
    if flagged_q:
        print("\n  Flagged claims — VERIFY THESE BY HAND AGAINST SOURCE TEXT BEFORE TRUSTING THEM:")
        for p in flagged_q:
            print(f"\n   Q: {p['question']}")
            for c in p["unsupported_claims"]:
                print(f"      ✗ claim:    {c.get('claim', '')[:100]}")
                print(f"        verdict:  {c.get('verdict', '')}")
                print(f"        evidence: {c.get('evidence', '')[:100]}")

    report = {
        "n_questions": len(golden),
        "mean_faithfulness": mean_f,
        "fully_faithful": len(scores) - len(flagged_q),
        "flagged": len(flagged_q),
        "per_question": per_question,
        "methodology_note": (
            "Score is computed programmatically from supported/total claim ratio, "
            "not a self-reported float. Every UNSUPPORTED verdict requires the judge "
            "to have searched the full context and found no matching sentence. Every "
            "SUPPORTED verdict requires a verbatim quote. This does not guarantee the "
            "quote is real — spot-check flagged AND a sample of clean answers against "
            "source text before treating any run as final."
        ),
        "known_bugs_fixed": [
            "v1: judge context was 203-char preview field (14% of real chunk)",
            "v1.1: judge context capped at 4000 chars (still cross-lingual EN-answer vs SV-context)",
            "v2: context translated to English, but reasoning was ONE sentence covering "
            "ALL flagged claims — judge reverted to vague impressions under multi-claim load",
            "v3: every claim gets its own quote-or-absence entry, score computed programmatically",
        ],
    }
    ts = time.strftime("%Y%m%d_%H%M%S")
    out = EVAL_DIR / "results" / f"faithfulness_v3_{ts}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"\nFull results → {out}")


if __name__ == "__main__":
    main()
