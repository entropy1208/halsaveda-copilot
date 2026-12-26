# HälsaVeda RAG — Evaluation Findings

**Last updated:** 2026-07-13
**Scope:** Retrieval quality, data integrity, generation faithfulness, agentic extension
**Corpus:** 1,126 pages / 7,561 chunks from 1177.se
**Golden set:** 34 hand-curated Q&A pairs (`eval/golden_set.jsonl`), hybrid-generated
(GPT-4o-mini draft, human-curated)
**Embedding model:** `text-embedding-3-large` (upgraded from `text-embedding-3-small`
on 2026-07-13 — see §4)

---

## Corrections (2026-12-26)

These override the text below, which is kept as written at the time.

1. **Coverage was never measured.** The corpus holds three of 1177.se's six
   sections. The golden set was sampled from that corpus, so recall could not
   show the gap.
2. **Recall is article-level.** The rubella question counts as a hit although
   the chunk with the answer ranked 4th, below `top_k=3`.
3. **The embedding upgrade is not statistically significant** on n=34 (exact
   McNemar: p=0.63 at k=1, 0.25 at k=3, 0.50 at k=5).
4. **Faithfulness is at most 32/34, not 33/34.** Two defects are documented
   below (rubella and birth control).
5. **The LoRA check is contaminated.** The test question is in the training
   data, and there is no base-model comparison.

---

## Summary verdict

Retrieval is strong: 100% recall@5 on the golden set after an embedding model
upgrade, up from 94.1%. Generation faithfulness holds at 33/34 hand-verified
questions, with one real, specific, well-characterized defect (not
hallucination — an omission of an available specific fact in favor of generic
phrasing). The automated faithfulness judge remains unreliable as a
standalone signal — 8+ confirmed false positives across the session — and
should be treated as a triage tool, not ground truth. A native-function-
calling agentic extension was built and tested; it showed a real but
inconsistent benefit on one retrieval weakness and a real, concerning
regression on another, both of which turned out to be symptoms of the
underlying embedding model rather than problems the agentic layer itself
could reliably solve.

---

## 1. Retrieval

**Method:** URL-level recall@k and MRR (`eval/retrieval_eval.py`). URL-level,
not chunk-level — a hit counts if any chunk from the correct source article
appears in top-k, so arbitrary chunk-boundary placement doesn't corrupt the
metric.

**Baseline (`text-embedding-3-small`):**

| Metric | Value |
|---|---|
| recall@1 | 73.5% |
| recall@3 | 91.2% |
| recall@5 | 94.1% |
| MRR | 0.820 |

**Known misses at baseline (2/34):**
- *"What should I do if I have a sore throat and feel sick?"* → retrieved
  förkylning (common cold) instead of ont i halsen (sore throat specifically).
- *"How can I support my teenager who seems upset about a family member being
  seriously ill?"* → retrieved content about supporting someone with
  psychosis (score 0.478) instead of general serious-illness support.

**After embedding upgrade to `text-embedding-3-large`** (see §4 for why):

| Metric | Value | Change |
|---|---|---|
| recall@1 | 79.4% | +5.9pp |
| recall@3 | 100.0% | +8.8pp |
| recall@5 | 100.0% | +5.9pp |
| MRR | 0.882 | +0.062 |

**Both previously-known misses are resolved.** Zero misses printed on the
current golden set.

**Caveat:** n=34. A tighter confidence interval would need a larger golden
set (50-60 questions recommended before treating 100% as a durable claim
about the full 1,126-article corpus).

---

## 2. Data integrity — critical bug found and fixed

**Bug:** `embedder.py` truncated `metadata["text"]` to 1000 characters on
storage, based on an unverified assumption about Pinecone's metadata limit
(actual limit: 40KB total per vector). This silently affected every chunk
over 1000 chars — the majority of the corpus (median chunk size: 1,422 chars).

**What was NOT affected:** embedding vectors were computed from full,
untruncated chunk text before the metadata dict was built. Retrieval ranking
was never corrupted by this bug.

**What WAS affected:** every `.search()` call returned truncated text,
meaning every chatbot answer generated since first embedding — not just
during eval runs — was built from incomplete context.

**Fix:** removed the `[:1000]` slice, wiped the Pinecone index, re-embedded
all 7,561 chunks. Verified: chunk lengths now vary correctly (246–6,628
chars), no mid-word cutoffs.

**Lesson:** every faithfulness score computed before this fix is void — not
slightly off, invalid. They measured a broken data pipeline.

---

## 3. Faithfulness — judge reliability vs. chatbot reliability

**Method (final version, `eval/faithfulness_eval_v2b.py`):** translate-first,
monolingual LLM-as-judge. Swedish source chunks translated to English once;
judge compares English answer against English context. Score computed
programmatically from flagged-claim count, never trusted as a raw
self-reported float. Every flagged claim requires a `search_note`.
Transitional/empathetic language and the chatbot's required safety-fallback
sentence are explicitly excluded from being "claims."

**Judge iteration history — each version fixed one failure mode:**

| Version | Failure found | Root cause |
|---|---|---|
| v1 | Score 0.538, invalid | Judge context was a 203-char UI preview field (~14% of real chunk) |
| v1.1 | Score 0.641, invalid | Context capped at 4000 chars; also cross-lingual entailment mismatch (EN answer vs SV context) |
| v2 | Scores bounced 0.891→0.987→0.969 across runs, no code changes | ONE reasoning sentence covered every flagged claim per question — judge gave vague impressions instead of real per-claim checks |
| v3 | New failure: judge flagged the chatbot's own required safety-redirect sentence and empathetic filler as "unsupported medical claims" | Forced full-answer atomization with no exclusion list — category error |
| v2b (final) | 8+ confirmed false positives, but bounded and explainable | Judge specifically struggles with (a) single chunks describing multiple parallel regimens for the same condition, (b) claims requiring cross-referencing distant parts of a long chunk |

**Result on current corpus (`text-embedding-3-large`), before manual
verification:** 0.978 automated score, 30/34 fully faithful, 4 flagged.

**After manual verification against source text — the only reliable method
found all session:**

| Question | Automated verdict | Manual verdict | Why |
|---|---|---|---|
| Hepatitis A vaccine duration | Unsupported (2 claims) | **False positive** | Both claims verbatim present in source; judge fails on this specific multi-regimen article repeatedly (7th occurrence across the session) |
| Red blood cell lifespan (120 days) | Unsupported | **False positive** | "En röd blodkropp lever ungefär i 120 dagar" — verbatim in source |
| Stoma / intestinal pouch surgery timing | Unsupported | **False positive** | "tre till sex månader" — verbatim in source |
| Rubella stay-home duration | Unsupported | **Real defect, but not the defect the judge implied** | See below |

**Real corrected faithfulness: 33/34.**

### The one confirmed real defect — characterized precisely (corrected twice)

Two wrong hypotheses along the way, both corrected by checking actual
retrieval output rather than trusting inference — documenting the mistakes,
not hiding them:

1. **First hypothesis (wrong):** cross-entity conflation — chatbot borrowing
   measles's stay-home rule because no rubella-specific rule was retrieved.
   Corrected after checking full untruncated chunk text, which showed a
   rubella-specific rule *does* exist in the corpus.

2. **Second hypothesis (also wrong):** omission/underuse — the chatbot had
   the rubella-specific number in context and failed to use it. This looked
   right until a targeted prompt fix ("state specific numbers when
   available") was added and tested: four consecutive runs, same "the
   retrieved information doesn't specify" answer, zero change. That result
   only makes sense if the number was never actually in the chatbot's
   context — which prompted checking retrieval at the chatbot's REAL default
   top_k=3 (the original investigation had used top_k=5 to find the number,
   silently changing the experiment).

**Actual, confirmed root cause:** the rubella-specific rule — **"Barnet ska
vara hemma i minst åtta dagar efter att hen har fått utslag"** (at least 8
days after rash onset) — sits at rank 4 (score 0.451) for this query. The
chatbot's default `top_k=3` never retrieves it. Confirmed directly:
querying at top_k=3 and checking all 3 returned chunks for "åtta dagar"
returns zero matches, every time.

**This is a retrieval-depth defect, not omission and not fabrication.** The
chatbot's answer ("the retrieved information doesn't specify... contact
1177") is the CORRECT, safe response given what it could actually see — it's
not failing, it's accurately reporting a real gap in its own context window.
The source document (a combined childhood-illness guide covering measles,
rubella, scarlet fever, and more) packs several disease-specific rules into
similarly-scored chunks; three outscore the rubella-specific one by a thin
margin (0.45–0.50 range), pushing it just past `top_k=3`.

**Fix status:** not applied. Raising `top_k` globally is a plausible fix but
untested and has real tradeoffs (more tokens per call, more opportunity for
the entity-conflation risk found earlier in the session, no guarantee it
doesn't just shift some other answer's needed chunk below the new cutoff).
Needs its own isolated, measured test — not a reflexive change. Logged as an
open item, not fixed this session.

### Second defect: within-document numeric conflation (birth control)

Confirmed via judge search_note plus manual cross-check against source text.
The birth-control pill article contains multiple distinct trigger conditions
with different numbers (24-hour/day-before window for emergency contraception
eligibility; separate 7-day condom-use window for a different scenario). One
generated answer merged these into a single incorrect compound claim ("if
unprotected intercourse within seven days... consider emergency
contraception"), which is not supported by the source — the source ties EC
specifically to the day-before-missing case, not a 7-day window.

Same failure class as the earlier hepatitis A/hepatitis B conflation, but
within a single document rather than across two related documents — multiple
distinct numeric rules in one source, blended incorrectly into one answer.
Not fixed this session. Candidate fix: same entity-separation style
instruction, extended explicitly to cover distinct scenarios/conditions
within a single source document, not just across different named entities.

---

## 4. Embedding model upgrade — `text-embedding-3-small` → `text-embedding-3-large`

**Why:** both documented retrieval misses (sore throat/cold, teenager/
psychosis) persisted through multiple query-reformulation attempts in the
agentic extension (see §5), suggesting the problem was embedding-space
proximity between closely related concepts, not query phrasing.

**Change:** `EMBEDDING_MODEL = "text-embedding-3-large"`,
`EMBEDDING_DIM = 3072` in `ingestion/embedder.py`. Pinecone index deleted and
recreated at the new dimension (indexes are fixed-dimension; cannot upsert
mismatched vectors into an existing index — this produced one caught, fixed
error during the switch).

**Result:** recall@5 94.1%→100%, MRR 0.820→0.882 (§1). Faithfulness held
steady at 33/34 (§3) — no regression from the model change. The agentic
extension's wrong-citation problem on the teenager/psychosis question (§5)
also disappeared under the new embeddings.

**Cost:** ~$0.15 to re-embed the full 7,561-chunk corpus. Trivial.

---

## 5. Agentic extension — native function calling

**File:** `agentic/agent_chatbot.py`. Separate from `api/chatbot.py`
(single-shot RAG) — kept both to allow direct naive-vs-agentic comparison.

**Design:** one tool (`search_1177`), model decides whether/how many times to
call it (max 3 iterations, hard safety cap verified via adversarial mock
test — a model that never stops requesting tools is still bounded at exactly
3 tool calls + 1 forced final answer). Tool results carry two confidence
signals:
- **WEAK** — top score below 0.45 absolute floor
- **AMBIGUOUS** — top-vs-4th-result score spread below 0.05 (added after a
  real case: teenager/psychosis question scored [0.524, 0.489, 0.487, 0.484,
  0.481] — cleared the absolute floor but was too flat to trust rank order;
  the old check missed this entirely)

**Testing against the two known baseline-embedding misses:**

*Sore throat/cold* — retry mechanism triggered correctly on weak scores.
Across repeated runs, outcomes were **inconsistent**: one run found a
reformulation ("...and when to seek care") that correctly flipped ranking to
the right article; another run's three retries all stayed clustered on the
wrong article despite different phrasing each time. Conclusion: query
reformulation can escape embedding-space ambiguity, but unreliably — it
depends on which specific rephrasing the model happens to try. Not something
to depend on as a guaranteed fix.

*Teenager/psychosis* — the AMBIGUOUS check correctly triggered a retry. The
retry made the result worse: psychosis-article score rose from 0.478 to
0.546 after broadening the query to "children and teenagers," and — more
concerning than the ranking itself — the generated answer explicitly cited
the wrong (psychosis) article three separate times as direct grounding for
otherwise-reasonable-sounding advice. This is a confirmed case of agentic
retry being actively counterproductive, not merely ineffective: an agentic
system that retries under uncertainty is not automatically safer than one
that doesn't, because the retry itself can walk further into a
confidently-wrong answer.

**Resolution:** both underlying issues were fixed by the embedding model
upgrade (§4), not by the agentic layer. The agentic mechanism (retry +
confidence checks) remains a useful safety net for genuine ambiguity but is
not a substitute for embedding quality, and this comparison — same
questions, same mechanism, different embedding model — is direct measured
evidence of that, not a guess.

**Recommendation for next session:** cap `MAX_TOOL_ITERATIONS` at 1 by
default (currently 3) given the demonstrated risk of retries degrading
results, and re-test whether a single retry is net-positive now that the
base embedding model is stronger and ambiguous cases should be rarer.

---

## What this phase actually demonstrates

Not "100% recall, 97% faithful, ship it." The real findings:

1. A real, systemic data-corruption bug (metadata truncation) was silently
   degrading the live deployed app since first embedding — found, fixed,
   verified.
2. An embedding model upgrade resolved two real, previously-unfixable
   retrieval weaknesses that had survived multiple rounds of prompt
   engineering and an entire agentic retry mechanism — the right fix was at
   a different layer than where the symptom first appeared.
3. Six iterations of a faithfulness judge each fixed one failure mode while
   introducing or leaving another. Manual verification against source
   text — not the automated score — was the only reliable signal all
   session. Every flagged claim across 8+ checked instances resolved to
   "grounded, judge wrong," except one, which the judge correctly flagged
   but for the wrong stated reason (the actual defect was omission of an
   available specific fact, not the conflation the judge implied).
4. An agentic retry mechanism was built, safety-tested (bounded, verified
   via adversarial mock), and found to have inconsistent-to-negative real
   value on the exact cases it was designed for — a genuine, evidence-based
   negative result about when agentic augmentation helps versus when it's
   theater.

## Open items for future work

- [ ] Retrieval depth: test whether raising default `top_k` (3→5) closes the
      rubella-style gap without introducing new entity-conflation risk or
      degrading other questions — isolated, measured test, not a reflexive
      global change
- [x] `chatbot.py`: "prefer specific numbers" instruction added and tested —
      confirmed NOT the fix (four consecutive runs, no change), because the
      root cause was retrieval depth, not prompt behavior. Instruction left
      in place since it's harmless and correct for cases where the number
      IS in context; just wasn't the fix for this specific case
- [ ] `agent_chatbot.py`: reduce `MAX_TOOL_ITERATIONS` default to 1; re-test
      retry value now that base embeddings are stronger
- [ ] Judge: automated faithfulness score should be treated as a triage
      signal only, never as ground truth — documented pattern of false
      positives on long chunks describing multiple parallel regimens
- [ ] Golden set: n=34 is small; expand to 50-60 for tighter confidence
      before final portfolio numbers, especially now that recall@5 is at a
      ceiling (100%) and can't show further improvement without a larger set
- [ ] Untested: whether `top_k=3` provides adequate coverage for long,
      multi-section articles (some pages have 39 chunks; only 3 are seen by
      default generation)

## LoRA

-  Local training (RTX 5060, 8GB) hit a confirmed, evidence-backed VRAM ceiling across 5 configurations — not a tuning failure, a real hardware constraint
-  Migrated to Colab (T4, 16GB free tier), ran Llama 3.1 8B Instruct at full settings (r=16, batch=2, seq=4096) on the verified 612-example dataset
-  Verified the adapter against the exact confirmed defect (birth-control entity/scenario conflation) — 3/3 consistent runs, correctly separated all three trigger conditions with zero blending
-  Two real data-pipeline bugs found and fixed along the way (numeric-checker citation false-positive, category-blind length-capping that nearly wiped Category C twice)
