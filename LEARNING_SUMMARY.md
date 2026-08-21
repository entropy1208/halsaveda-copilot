# HälsaVeda Copilot — Project Summary

**Last updated:** July 2026
**Status:** Deployed, verified, multi-phase RAG system with a fine-tuned adapter
**Live:** halsaveda.app (frontend on Vercel, backend on Railway)

---

## What this actually is now

A production-deployed RAG system answering Swedish healthcare questions in
English or Swedish, grounded in 1,126 scraped 1177.se articles, with a
custom evaluation harness, a tested agentic extension, and a fine-tuned
LoRA adapter — built and hardened across several distinct engineering
phases, each with real bugs found, root-caused, and fixed, not a straight
tutorial run-through.

This document replaces an earlier `LEARNING_SUMMARY.md` written after the
first build session (November 2025), when the corpus was 3 pages / 20
chunks and the system was an unstructured MVP. Everything below reflects
where the project actually stands now.

---

## System architecture

```
User question (English or Swedish)
        │
        ▼
query.py — embeds the question (text-embedding-3-large, 3072-dim)
        │
        ▼
Pinecone — cosine similarity search over 7,561 vectors
        │
        ▼
chatbot.py — GPT-4o-mini reads retrieved chunks, generates a grounded,
             cited answer under an explicit entity-separation and
             "say-you-don't-know" system prompt
        │
        ▼
Answer + [Source N] citations + source URLs, returned to the user
```

An optional agentic variant (`agentic/agent_chatbot.py`) exists alongside
the standard path — the model can decide to re-query with a reformulated
question or wider `top_k` when retrieval confidence is low. Built, tested,
and **not currently deployed** (see Agentic Extension section — the
finding was more interesting than the feature).

---

## Corpus and ingestion

- **1,126 pages** scraped from 1177.se (national content only — 21
  regional URL variants deduplicated at the URL level before scraping,
  content-hash deduplicated again after)
- **7,561 chunks**, sentence-boundary chunking with overlap
- Extraction verified against real articles at 96–98% content coverage
  (checked by hand against raw HTML, not assumed)
- A critical **metadata truncation bug** was found and fixed mid-project:
  every stored chunk had silently been capped at 1,000 characters since
  first embedding, corrupting retrieval context for every chatbot answer
  ever generated up to that point. Embedding vectors themselves were
  unaffected (computed from full text pre-truncation); only the *stored,
  retrievable* text was cut. Fixed, corpus re-embedded, verified.

---

## Evaluation harness

Built a 34-question hand-curated golden set and two custom eval scripts —
not RAGAS, deliberately, so every metric is one I can explain and defend
rather than trust as a black box.

### Retrieval (`eval/retrieval_eval.py`)

URL-level recall@k and MRR — a hit counts if any chunk from the *correct
article* appears in top-k, so arbitrary chunk-boundary placement can't
corrupt the metric. Medical strictness lives in the faithfulness layer,
not here.

| Metric | Before embedding upgrade | After |
|---|---|---|
| recall@1 | 73.5% | 79.4% |
| recall@3 | 91.2% | 100.0% |
| recall@5 | 94.1% | 100.0% |
| MRR | 0.820 | 0.882 |

The upgrade (`text-embedding-3-small` → `text-embedding-3-large`) resolved
two previously-unfixable retrieval misses that had survived multiple
rounds of prompt engineering and a dedicated agentic retry mechanism —
real evidence that the fix belonged at the embedding layer, not the
prompt or retry layer where the symptoms first appeared.

### Faithfulness — and the more interesting finding

The faithfulness judge itself went through **six iterations**, each fixing
one real failure mode while sometimes introducing another:

1. Judge context was a 203-char UI preview field (14% of the real chunk)
2. Context capped at 4,000 chars — still failed on cross-lingual
   entailment (English answer vs. Swedish context)
3. Translate-first fix (monolingual judging) — but one reasoning sentence
   covered every flagged claim per question, producing vague, unreliable
   verdicts
4. Forced full-answer atomization — caused the judge to flag the
   chatbot's own required safety-fallback sentence as an "ungrounded
   medical claim" — a category error
5. Per-flagged-claim evidence requirement with explicit exclusions —
   final working version

Across every run, **manual verification against source text — not the
automated score — was the only reliable signal.** Of 8+ individually
checked flagged claims across the session, all but one resolved to
"grounded, judge wrong." The one real defect found (a rubella question)
turned out to be a **retrieval-depth issue**, not a hallucination — the
correct answer existed in the corpus but sat one rank below the system's
`top_k=3` cutoff, so the chatbot correctly said it didn't know rather than
guessing. Confirmed corrected faithfulness: **33–34/34**, hand-verified.

**Takeaway for anyone building similar evals:** an LLM-as-judge is not
ground truth. Treat its output as a triage signal — which answers to check
first — never as a number to report on its own.

---

## Agentic extension

Built a native-function-calling agent (`agentic/agent_chatbot.py`) that
decides whether to search once or retry with a reformulated query, based
on two confidence signals: an absolute score floor, and a *score-spread*
check (catches cases where results are individually plausible but too
close together to trust rank order — added after finding the absolute
floor alone missed exactly this pattern on a real query).

**Tested directly against the two known baseline retrieval misses:**

- Sore throat/cold conflation — retry sometimes found a reformulation that
  fixed ranking, sometimes didn't, across otherwise-identical runs.
  **Query reformulation can escape embedding-space ambiguity, but
  unreliably.**
- Teenager/family-illness vs. psychosis-support conflation — the retry
  mechanism triggered correctly, then made the result **actively worse**:
  the wrong article's score rose, and the generated answer explicitly
  cited it three times as grounding for otherwise-reasonable advice.

Both underlying issues were resolved by the embedding upgrade, not by the
agentic layer. **Honest conclusion: agentic retry is not a substitute for
retrieval quality, and can be actively counterproductive under
uncertainty** — a real, evidence-based negative result, kept in the repo
and documented rather than deployed as if it were a clean win.

---

## LoRA fine-tune

Trained a QLoRA adapter targeting **behavioral** grounding discipline
(RAG already handles knowledge; this targets the model's tendency to
fabricate or blend facts under uncertainty), using training examples built
directly from the eval phase's confirmed failure modes:

- Multi-entity separation (targets the hepatitis A/B and pill-type
  conflation defects)
- Insufficient-context deferral (targets the desired "say you don't know"
  behavior)
- Distractor-adjacent selection (targets picking the right source among
  several plausible ones)

**Two real, documented data-pipeline bugs found and fixed** before
training: a numeric-fabrication check that initially missed the citation
marker `[Source 1]` being misread as a factual claim, and a
category-blind length cap that nearly eliminated the "say you don't know"
training examples entirely (150 → 21) on two separate attempts before a
category-aware cap fixed it correctly.

**Hardware note, stated honestly:** local training on an RTX 5060 (8GB
VRAM) hit a genuine, evidence-backed ceiling across 5 separate
configurations — two model sizes, multiple dataset sizes, every standard
memory-reduction lever. Migrated to Google Colab's free T4 (16GB) to run
Llama 3.1 8B Instruct at full, uncompromised settings (r=16, batch_size=2,
seq_length=4096) rather than keep degrading training quality to force a
fit on undersized hardware.

**Verified result:** tested the adapter with a minimal system prompt (not
the full grounding-rules prompt) against the exact confirmed
entity-conflation defect. Three consecutive runs correctly separated all
distinct trigger conditions (pill-type thresholds, emergency-contraception
eligibility windows, illness-triggered condom-use duration) with zero
blending — the specific behavior the fine-tune was built to instill,
demonstrably present without prompt-level scaffolding.

Adapter weights (LoRA, ~177MB) are hosted outside git — see repo README
for the hosting link — rather than committed directly, to keep the
repository itself lightweight.

---

## Deployment

Live on Railway (backend) + Vercel (frontend). Verified in production
against the three defect classes found during the eval phase:

- **Retrieval quality** — sore-throat query correctly surfaces
  condition-specific sources close behind the general one, with the
  generation layer correctly weighting the more relevant source in its
  answer
- **Entity separation** — birth-control question correctly separates
  p-piller and mellanpiller rules into explicitly labeled, correctly
  sourced sections, zero cross-contamination of thresholds
- **Honest deferral** — rubella question correctly states the source
  doesn't specify the answer, rather than fabricating, while still
  offering appropriately-hedged general information

---

## What I'd tell an interviewer

This project's value isn't a clean success story — it's that almost every
claimed result has a documented chain of "found a bug, verified it was
real, fixed it, re-measured." The eval harness itself needed six
iterations before it was trustworthy. The agentic extension produced a
negative result I kept rather than hid. The LoRA fine-tune required
recognizing a genuine hardware constraint and migrating rather than
degrading quality to force a fit. That discipline — not trusting an
automated score, or a completed training run, or a green deploy checkmark,
until manually verified against ground truth — is the actual skill this
project demonstrates, more than any individual metric it produced.

---

## Open items, honestly logged

- Agentic extension not deployed — real negative result on one test case,
  worth more investigation before production use
- Golden set (n=34) is small; a larger set would tighten confidence on
  the now-saturated 100% recall@5 result
- Corpus contains at least one known scraping artifact (a duplicated
  navigation-menu chunk from a pregnancy-week-by-week page) — found via
  training-data length outlier detection, not yet swept across the full
  corpus for similar cases
- `top_k=3` retrieval depth means some correct, specific answers (like
  rubella's isolation duration) exist in the corpus but aren't reliably
  surfaced — a known, bounded gap, not a hallucination risk
