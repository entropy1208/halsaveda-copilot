# HälsaVeda RAG — Evaluation Findings

**Date:** 2026-07-07
**Scope:** Retrieval quality, data integrity, generation faithfulness
**Corpus:** 1,126 pages / 7,561 chunks from 1177.se
**Golden set:** 34 hand-curated Q&A pairs (`eval/golden_set.jsonl`), hybrid-generated
(GPT-4o-mini draft, human-curated — see commit history for the original 40-question
draft and what was cut)

---

## Summary verdict

Retrieval works well with two known, unfixed weaknesses. The generation layer
(GPT-4o-mini via `chatbot.py`) showed **zero confirmed hallucinations** across
manual verification of ~20 individually flagged claims spanning six eval runs.
The automated faithfulness judge itself proved unreliable in at least four
distinct ways and should not be trusted as a standalone metric — every flag it
produces needs manual verification against source text before being treated as
real. This is the actual deliverable of this phase: not a faithfulness
percentage, but a verified, evidence-based account of where the system's real
risk lives (retrieval ranking on ambiguous symptoms) versus where it doesn't
(generation fabricating facts).

---

## 1. Retrieval

**Method:** URL-level recall@k and MRR (`eval/retrieval_eval.py`). URL-level,
not chunk-level — a hit counts if any chunk from the correct source article
appears in top-k, so arbitrary chunk-boundary placement doesn't corrupt the
metric. Medical strictness lives in faithfulness, not retrieval matching.

**Result (stable across every pipeline change made tonight, including the
metadata-truncation fix — confirming embedding vectors were never corrupted):**

| Metric | Value |
|---|---|
| recall@1 | 73.5% |
| recall@3 | 91.2% |
| recall@5 | 94.1% |
| MRR | 0.820 |

**Known, unresolved misses (2/34):**
- *"What should I do if I have a sore throat and feel sick?"* → retrieves
  förkylning (common cold) instead of ont i halsen (sore throat specifically).
  Symptom-vs-common-condition conflation.
- *"How can I support my teenager who seems upset about a family member being
  seriously ill?"* → retrieves content about supporting someone with psychosis
  instead of general serious-illness support. Lowest-confidence wrong answer
  observed (score 0.478) — the system itself was least sure here.

Neither fixed. Both logged as real, reproducible weaknesses for future work
(re-ranking, better chunking, or query rewriting).

---

## 2. Data integrity — critical bug found and fixed

**Bug:** `embedder.py` truncated `metadata["text"]` to 1000 characters on
storage, based on an unverified assumption about Pinecone's metadata limit
(actual limit: 40KB total per vector, not 1000 chars on one field). This
silently affected every chunk over 1000 chars — the majority of the corpus
(median chunk size: 1,422 chars).

**What was NOT affected:** embedding vectors (`values`) were computed from
full, untruncated chunk text *before* the metadata dict was built. Retrieval
ranking was never corrupted — confirmed by identical recall@5 before and
after the fix.

**What WAS affected:** every `.search()` call returned truncated text,
meaning every chatbot answer generated since first embedding — not just
during eval runs — was built from incomplete context. This was found by
accident while investigating what looked like a hepatitis-A hallucination;
manual byte-length checks on retrieved chunks confirmed a hard 1000-char cap
with mid-word truncation.

**Fix:** removed the `[:1000]` slice, wiped the Pinecone index, re-embedded
all 7,561 chunks. Verified: chunk lengths now vary correctly (246–6,628
chars), no mid-word cutoffs, full sentences intact.

**Lesson:** every faithfulness score computed before this fix (0.538 through
0.965 across multiple early runs) is void — not slightly off, invalid. They
measured a broken data pipeline, not the chatbot's actual behavior.

---

## 3. Faithfulness — judge reliability, not chatbot reliability

**Method:** translate-first, monolingual LLM-as-judge (`eval/faithfulness_eval_v2b.py`).
Swedish source chunks translated to English once, judge compares English
answer against English context — removes cross-lingual entailment as a
confound.

**Judge failure modes found, in order of discovery:**

1. **203-char preview truncation** (v1) — judge context came from `chatbot.py`'s
   UI-display preview field, not full chunk text. Score 0.538, invalid.
2. **4000-char context cap** (v1.1) — fixed the preview bug, introduced a
   smaller truncation cap. Score 0.641, invalid. Manually verified all 6
   flagged claims on the tinnitus question WERE present in source text —
   confirmed cross-lingual entailment failure, not truncation, as root cause.
3. **Single-sentence reasoning over multiple claims** (v2) — even after
   removing cross-lingual mismatch, one `reasoning` string covered every
   flagged claim per question, so the judge gave vague impressions instead of
   real per-claim checks. Worst case: birth-control question flagged 6
   claims in one run; all 6 independently verified grounded by hand.
4. **Full-answer atomization category error** (v3) — attempted fix required
   every sentence in the answer to get a verdict. This caused the judge to
   flag transitional/empathetic language and — critically — the chatbot's
   own required safety-fallback sentence ("contact 1177 or your healthcare
   provider for this detail") as an ungrounded medical claim. Category error:
   a procedural safety redirect is not a factual claim.

**Final version (v2 base + quotation fix):** per-flagged-claim `search_note`
required, explicit exclusion list for transitional/empathetic/safety-redirect
language, single `.format()` call (avoids a double-format brace-collision bug
introduced and caught during v3 development, before it was ever run for
real).

**Result of final run:** 0.974 automated score, 4 claims flagged. **All 4
manually verified against source text and confirmed grounded** (hepatitis A
duration figures, birth-control 36-hour/7-day thresholds, adopted-child
two-week timeframe, stoma "three to six months" reversal timeframe — all
directly quotable from retrieved chunks).

**Corrected, hand-verified faithfulness: 34/34.**

---

## What this phase actually demonstrates

Not "99% faithful, ship it." The real findings:

1. A real, systemic data-corruption bug was silently degrading the live
   deployed app (not just eval scores) since first embedding — found, fixed,
   verified.
2. Six iterations of a faithfulness judge each fixed one failure mode while
   introducing or leaving another. LLM-as-judge for this task has a real
   reliability ceiling that prompt engineering alone did not close.
3. Manual verification against source text — not the automated score — was
   the only reliable signal all night. Every flagged claim across ~20 checked
   instances, across 6 runs, resolved to "grounded, judge wrong."
4. Two real, unresolved retrieval weaknesses exist and are documented, not
   hidden: symptom/condition conflation and illness/psychosis conflation.

## Open items for future work

- [ ] Retrieval: address sore-throat/cold and teenager/psychosis misses
      (re-ranking, chunking strategy, or query rewriting)
- [ ] Judge: automated faithfulness score should be treated as a triage
      signal (which answers to check first), never as ground truth
- [ ] Golden set: n=34 is small; ±1 flipped question moves recall@5 by ~3pp.
      Expand to 50-60 for tighter confidence before final portfolio numbers
- [ ] Untested: whether `top_k=3` provides adequate coverage for long,
      multi-section articles (some pages have 39 chunks; only 3 are ever seen
      by generation)
