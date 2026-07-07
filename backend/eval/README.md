# HälsaVeda RAG Evaluation Harness

Custom evaluation harness for the HälsaVeda Copilot RAG pipeline. Measures
retrieval and generation quality separately, because they fail independently
and a bad answer must be traced to the stage that caused it.

## Design decisions

**URL-level retrieval matching (not chunk-level).** A question is "retrieved
correctly" if any chunk from the *correct article* appears in top-k. Chunk-level
matching would conflate retrieval quality with arbitrary chunk-boundary
placement — moving a boundary 50 tokens shouldn't flip a pass to a fail.
Medical strictness instead lives in the faithfulness layer, where harm actually
occurs.

**Custom, not RAGAS.** Every metric here is implemented transparently so each
number can be explained and defended. RAGAS can be added later as a cross-check.

## Components

| File | Measures | Priority |
|---|---|---|
| `golden_set_generator.py` | Drafts Q&A from chunks (hybrid: LLM draft → human curate) | — |
| `retrieval_eval.py` | recall@{1,3,5}, MRR — URL-level | 1 |
| `faithfulness_eval.py` | Hallucination check, LLM-as-judge, strict | 2 |
| `crosslingual_eval.py` | EN vs SV query gap; tests query-translation fix | 3 |
| `run_eval.py` | Runs all, writes combined report | — |

## Workflow

```bash
# 1. Generate draft golden set (~40 Q&A)
python golden_set_generator.py --sample 40

# 2. HAND-CURATE golden_set_draft.jsonl → golden_set.jsonl
#    Delete weak/duplicate questions, fix phrasing, ensure topic spread.
#    Set "curated": true on each keeper. Aim for ~25 strong questions.

# 3. Run retrieval eval (priority 1 — no LLM, fast, cheap)
python retrieval_eval.py

# 4. Run faithfulness eval (priority 2 — runs full chatbot + judge)
python faithfulness_eval.py

# 5. Run cross-lingual eval (priority 3)
python crosslingual_eval.py

# Or all at once:
python run_eval.py
```

## Metrics explained

**recall@k** — fraction of questions where the correct article appears in the
top k retrieved results. recall@1 is strictest; recall@5 most lenient. A large
gap between recall@1 and recall@5 means the right article is *found* but
*ranked poorly* — a re-ranking problem, not a retrieval-coverage problem.

**MRR** (Mean Reciprocal Rank) — averages 1/rank of the first correct result.
Rewards ranking the right article higher. MRR=1.0 means always rank 1;
MRR=0.5 means typically rank 2.

**faithfulness** — 1.0 if every clinical claim in the answer is grounded in the
retrieved context. Catches hallucination: invented doses, added thresholds,
softened safety warnings. Judged strictly because this is where medical harm
lives.

**cross-lingual gap** — difference in retrieval score between an English query
and its Swedish translation. Quantifies the EN→SV embedding-alignment cost and
tests whether pre-translating queries closes it.

## Re-running as you tune

This harness is the measurement instrument for every downstream change:
swapping the embedding model, trying heading-aware chunking, adjusting top_k,
or adding a re-ranker. Run it before and after each change; keep the timestamped
`results/` JSONs to show the metric moving. That before/after delta is the
portfolio evidence.
