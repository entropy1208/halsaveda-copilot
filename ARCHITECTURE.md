# HälsaVeda Copilot — Technical Architecture

**Last updated:** July 2026. This document was substantially rewritten —
the previous version described a `scraper/` + `vectordb/chunker.py`/
`embedder.py` structure that was deleted and replaced by `ingestion/`
during a major rebuild. If you're reading an older copy of this file, the
architecture it describes no longer exists.

## System overview — production path

```
User Query
    ↓
Frontend (Next.js / Vercel)
    ↓
Backend API (FastAPI / Railway)
    ↓
Query embedding (text-embedding-3-large)
    ↓
Vector Search (Pinecone, 7,561 vectors)
    ↓
Context Assembly (top_k=3, with entity-separation and
                    grounding rules applied at generation time)
    ↓
LLM Generation (GPT-4o-mini)
    ↓
Response + Citations
```

A second, parallel path exists but is **not deployed**:

```
backend/agentic/agent_chatbot.py — native function-calling agent that
decides whether to retry retrieval with a reformulated query. Tested,
documented, held back from production — see "Agentic Extension" below.
```

---

## Data pipeline

### 1. Scraping (`backend/ingestion/scrapers/`)

> The production index still holds the July 2026 corpus (1,126 pages, 7,561
> chunks), built by the previous version of stages 1 and 2. It covers three of
> the site's six sections. The new corpus (2026-12-27) has 1,553 pages.

- **Source:** 1177.se, all six main sections. Discovery stops with an error if
  any section returns no URLs, because a renamed section otherwise shrinks the
  corpus silently.
- **Structure is preserved** (`html_extract.py`): each block of text keeps its
  heading path. There is no minimum text length.
- **Raw HTML is cached**, so extraction and chunking can be re-run offline
  with `--rechunk-only`.
- **Every dropped URL is logged with a reason** in `data/dropped_urls.jsonl`.
- **Aliases:** the same article can live at two URLs. One copy is kept and the
  other address is stored in `url_aliases`.
- **Evaluated and excluded:** Folkhälsomyndigheten (mostly surveillance
  reports) and Läkemedelsverket (blocks automated requests).

### 2. Chunking (`backend/ingestion/chunker.py`)

- A chunk never crosses an H2 heading, so two conditions never share a chunk.
- Each chunk starts with a breadcrumb: `title > H2 > H3`.
- Hard limit of 1,400 characters plus the breadcrumb. Longer sections split on
  paragraphs, then sentences. No overlap: each piece repeats its headings.
- Vector IDs hash the URL and chunk text, so an edit changes only the affected
  chunks. IDs of removed text are deleted by the embedder.
- An article published at several URLs is stored once, with the others in
  `url_aliases`. Standard sections stay on every page; search collapses repeats.

### 3. Embedding (`backend/ingestion/embedder.py`)

- **Sync, not append:** adds chunks missing from the index and deletes those no
  longer in the corpus. Refuses to delete more than a fifth without `--force`.
- **Two indexes:** the app serves `halsaveda-index` (July corpus) until
  `PINECONE_INDEX` says otherwise. The rebuilt corpus goes to `halsaveda-v2`,
  and `eval/compare_indexes.py` compares the two.
- **Model:** `text-embedding-3-large` (3072-dim) — upgraded from
  `text-embedding-3-small` after the smaller model's embedding space
  couldn't reliably separate closely-related medical concepts (measured:
  recall@5 94.1% → 100% after the upgrade, see `EVAL_FINDINGS.md`)
- **Known bug, fixed:** metadata storage was silently capped at 1,000
  characters per chunk since the first embedding run — affected every
  chunk over that length (the majority of the corpus). Embedding
  *vectors* were unaffected (computed pre-truncation); only the stored,
  *retrievable* text was corrupted. Found via a hepatitis-A dosing
  investigation, fixed, corpus re-embedded, verified.

### 4. Vector storage

- **Database:** Pinecone (serverless)
- **Metric:** cosine similarity
- **7,561 vectors**, metadata includes source, category, URL, title

---

## Retrieval & generation (`backend/vectordb/query.py`, `backend/api/chatbot.py`)

### System prompt — grounding rules

The generation layer enforces, via explicit system-prompt rules (not
relying on the model's default behavior):

1. Only state facts present in the retrieved context — no filling gaps
   from general knowledge, even when confident it's correct
2. If context doesn't specify an answer, say so explicitly and redirect
   to 1177/a healthcare provider — don't guess
3. When context describes multiple distinct entities (e.g. two vaccines,
   several pill types), keep their specific numbers/rules separate —
   never blend a rule from one entity onto another

These rules target confirmed, measured failure modes found during
evaluation, not hypothetical ones — see `EVAL_FINDINGS.md` for the
specific defects each rule was written against.

---

## Evaluation harness (`backend/eval/`)

Custom-built, not RAGAS — every metric is one that can be explained and
defended, not trusted as a black box.

- **`retrieval_eval.py`** — URL-level recall@k, MRR against a 34-question
  hand-curated golden set
- **`faithfulness_eval_v2b.py`** — the final, working faithfulness judge,
  after 5 earlier versions each fixed one real failure mode (truncated
  judge context, cross-lingual entailment mismatch, vague per-question
  reasoning, false-positive category errors on safety-fallback language)
- **`results/`** — raw output of the runs behind the numbers in
  `EVAL_FINDINGS.md`; earlier, invalid runs are in git history

**Core finding from this phase:** manual verification against source
text — not the automated judge score — was the only fully reliable
signal across the entire evaluation process. Treat any LLM-as-judge
output as a triage signal, never as ground truth on its own.

---

## Agentic extension (`backend/agentic/agent_chatbot.py`) — not deployed

Native OpenAI function-calling: the model can call `search_1177` more
than once, deciding whether to reformulate its query based on two
confidence signals — an absolute score floor, and a score-*spread* check
(catches cases where results are individually plausible but too close
together to trust rank order).

**Tested against the two real retrieval failures found during eval:**

- Sore throat/cold conflation — retry sometimes fixed ranking, sometimes
  didn't, across otherwise-identical runs
- Teenager/family-illness vs. psychosis-support conflation — retry
  **made the result worse**, and the generated answer explicitly cited
  the wrong article three times

Both underlying issues were later resolved by the embedding upgrade, not
the agentic layer — real, measured evidence that agentic retry is not a
substitute for retrieval quality, and can be actively counterproductive.
Held back from production on that basis.

---

## LoRA fine-tune (`backend/lora/`)

QLoRA (Unsloth) on Llama 3.1 8B Instruct, targeting grounding *behavior*
(RAG already handles knowledge retrieval — this targets the model's
tendency to fabricate or blend facts under uncertainty).

- **Training data** (`generate_training_data_v2.py`) built directly from
  confirmed eval-phase failure modes: multi-entity separation,
  insufficient-context deferral, distractor-adjacent source selection
- **Verification layer:** automated numeric-grounding check (every number
  in a generated answer must appear in its source) plus a binary
  answerability check — found and fixed two real data-generation bugs
  before training (a citation-marker false-positive, and a
  category-blind length cap that nearly eliminated the "say you don't
  know" training examples on two separate attempts)
- **Hardware constraint, honestly logged:** local training (RTX 5060,
  8GB VRAM) hit a confirmed ceiling across 5 configurations — not a
  tuning failure, a genuine hardware limit. Migrated to Google Colab's
  free T4 (16GB) to train at full, uncompromised settings rather than
  keep degrading quality to force a local fit
- **Not validly evaluated:** the birth-control question used to check the
  adapter is in the training data word for word, and there was no base-model
  comparison. The 3/3 result may be memorisation.

Adapter weights (~177MB) are not in this repository.

---

## API architecture

**Health check:**
```
GET /health
```

**Chat:**
```
POST /api/chat
Body: { "question": "...", "top_k": 3 }
Returns: { "answer": "...", "sources": [...] }
```

---

## Deployment

### Backend (Railway)
- Auto-deploy on push to `main`
- Python 3.11

### Frontend (Vercel)
- Auto-deploy on push to `main`
- Next.js, global CDN

**Verified live** against the three defect classes found during
evaluation (retrieval quality, entity separation, honest deferral) — see
`EVAL_FINDINGS.md` for the specific production test results.

---

## Security

- API keys via environment variables only
- CORS restricted to frontend domain
- No PII stored — queries logged without user identifying information

---

## Open items

- [ ] Cohere/cross-encoder re-ranking — untested, would specifically
      target the two known retrieval-ambiguity cases
- [ ] Golden eval set expansion (currently n=34)
- [ ] Corpus-wide sweep for scraping artifacts (one confirmed instance
      found via training-data outlier detection, not yet checked
      systemically)
- [ ] `top_k` depth tuning — current default (3) misses some
      lower-ranked-but-correct answers on multi-section source articles
