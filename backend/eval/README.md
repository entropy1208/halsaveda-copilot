# HälsaVeda RAG Evaluation Harness

Custom evaluation harness for the HälsaVeda Copilot RAG pipeline. Measures
retrieval and generation quality separately, because they fail independently
and a bad answer must be traced to the stage that caused it.

**Last updated:** July 2026 — corrects references to superseded faithfulness
judge versions; the original version of this README pointed at
`faithfulness_eval.py`, which no longer exists at that path (archived in
`judge_iterations/` — see below).

## Design decisions

**URL-level retrieval matching (not chunk-level).** A question is "retrieved
correctly" if any chunk from the *correct article* appears in top-k. Chunk-level
matching would conflate retrieval quality with arbitrary chunk-boundary
placement — moving a boundary 50 tokens shouldn't flip a pass to a fail.
Medical strictness instead lives in the faithfulness layer, where harm actually
occurs.

**Custom, not RAGAS.** Every metric here is implemented transparently so each
number can be explained and defended, not trusted as a black box.

**Manual verification over automated trust.** The single biggest lesson from
building this harness: the automated faithfulness score is a triage signal,
never ground truth on its own. See "Judge iteration history" below — every
version of the judge produced *some* false positives, and the only reliable
check, every time, was reading the flagged claim against the actual source
text by hand.

## Components

| File | Measures | Priority |
|---|---|---|
| `golden_set_generator.py` | Drafts Q&A from chunks (hybrid: LLM draft → human curate) | — |
| `retrieval_eval.py` | recall@{1,3,5}, MRR — URL-level | 1 |
| `faithfulness_eval_v2b.py` | Hallucination check, LLM-as-judge, strict — **current, working version** | 2 |
| `crosslingual_eval.py` | EN vs SV query gap; tests query-translation fix | 3 |
| `judge_iterations/` | Four superseded faithfulness judge versions, kept as documented evidence of the debugging process — not dead code, not currently run | — |

## Judge iteration history

The faithfulness judge went through 6 versions before being trustworthy.
Each fixed one real failure mode, and — with one exception — introduced or
left another:

1. **v1** (`judge_iterations/faithfulness_eval.py`) — judge context was a
   203-char UI preview field, ~14% of the real retrieved chunk. Score
   0.538, invalid.
2. **v1.1** (also in `judge_iterations/`) — fixed context length, but capped
   at 4,000 chars; still failed on cross-lingual entailment (English answer
   checked against Swedish context directly). Score 0.641, invalid.
3. **v2** (`judge_iterations/faithfulness_eval_v2.py`) — translate-first,
   monolingual judging fixed the cross-lingual problem, but one `reasoning`
   sentence covered *every* flagged claim per question — vague, unreliable
   verdicts under multi-claim load.
4. **v3** (`judge_iterations/faithfulness_eval_v3.py`) — forced full-answer
   atomization (every sentence gets a verdict). This caused the judge to
   flag the chatbot's own required safety-fallback sentence ("contact 1177
   for this detail") as an *ungrounded medical claim* — a category error.
   A procedural safety redirect is not a factual claim.
5. **v2b** (`faithfulness_eval_v2b.py`, current) — reverted to v2's simpler
   shape (no forced atomization), but requires a `search_note` for every
   *flagged* claim specifically, and explicitly excludes
   transitional/empathetic/safety-redirect language from being "claims" at
   all. Score computed programmatically from the flagged-claim count, never
   trusted as a raw self-reported float.

**v2b is not perfect either.** It has a documented pattern of false
positives on long chunks describing multiple parallel regimens for the same
condition (e.g. a hepatitis A/B combination-vaccine article), and on claims
requiring cross-referencing distant parts of a long chunk. Every flagged
claim still needs manual verification — this harness reduces false positives,
it does not eliminate the need to check.

## Workflow

```bash
# 1. Generate draft golden set
python golden_set_generator.py --sample 40

# 2. HAND-CURATE golden_set_draft.jsonl → golden_set.jsonl
#    Delete weak/duplicate/mislabeled questions, ensure topic spread.
#    Set "curated": true on each keeper. (Shipped set: 34 questions —
#    smaller than the ~25 originally targeted turned out fine; size less
#    important than curation quality.)

# 3. Retrieval eval (priority 1 — no LLM, fast, cheap)
python retrieval_eval.py

# 4. Faithfulness eval (priority 2 — runs full chatbot + judge)
python faithfulness_eval_v2b.py
#    ^ NOT faithfulness_eval.py — that's the archived v1, invalid.

# 5. Cross-lingual eval (priority 3)
python crosslingual_eval.py
```

**Every flagged claim from step 4 needs a manual check** — pull the
`search_note`, verify it against the actual source chunk. Do not report a
faithfulness score without doing this. See `results/` for examples of runs
where this manual step changed the reported number significantly (e.g.
`faithfulness_v2b_20260707_175629.json` — automated score 0.978, manually
verified corrected score 33/34 after two false positives were caught).

## Metrics explained

**recall@k** — fraction of questions where the correct article appears in the
top k retrieved results. recall@1 is strictest; recall@5 most lenient. A
large gap between recall@1 and recall@5 means the right article is *found*
but *ranked poorly* — a re-ranking problem, not a retrieval-coverage problem.

**MRR** (Mean Reciprocal Rank) — averages 1/rank of the first correct result.
MRR=1.0 means always rank 1; MRR=0.5 means typically rank 2.

**faithfulness** — computed as (supported claims / total flagged claims),
not a self-reported model float. Catches hallucination and cross-entity
attribute conflation (e.g. attributing one vaccine's dosing schedule to a
different one). Judged strictly because this is where medical harm lives —
but "strict" only helps if the judge itself is reliable, which required 6
iterations to get approximately right.

**cross-lingual gap** — difference in retrieval score between an English
query and its Swedish translation. Quantifies the EN→SV embedding-alignment
cost.

## Re-running as you tune

This harness is the measurement instrument for every downstream change —
swapping the embedding model, adjusting `top_k`, adding a re-ranker. Run it
before and after each change; keep the timestamped `results/` JSONs. The
before/after delta is the actual evidence — see `EVAL_FINDINGS.md` at the
repo root for the full account of what this harness found across the
project's evaluation phase, including the embedding-model upgrade that
resolved two retrieval failures the harness itself surfaced.
