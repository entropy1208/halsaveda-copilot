# HälsaVeda Copilot

> Retrieval-augmented healthcare assistant over 1,126 articles from Sweden's national health portal (1177.se), with a custom evaluation harness, a function-calling retrieval agent, and a QLoRA adapter trained against a measured grounding defect.

[![Live Demo](https://img.shields.io/badge/demo-live-success)](https://halsaveda.app)
[![Backend](https://img.shields.io/badge/backend-railway-blueviolet)](https://api.halsaveda.app)
<!-- Add once .github/workflows/ci.yml exists:
[![CI](https://github.com/entropy1208/halsaveda-copilot/actions/workflows/ci.yml/badge.svg)](https://github.com/entropy1208/halsaveda-copilot/actions) -->

**[Try it live →](https://halsaveda.app)**

---

## Architecture

```mermaid
flowchart LR
  A[1177.se] -->|BeautifulSoup scraper<br/>dedupe: URL + content hash| B[Sentence-boundary chunker<br/>7,561 chunks]
  B -->|text-embedding-3-large<br/>3072-dim| C[(Pinecone<br/>serverless)]
  U[User] --> F[Next.js / Vercel]
  F --> API[FastAPI / Railway]
  API -->|query embedding| C
  C -->|top_k=3| API
  API -->|grounded prompt| G[GPT-4o-mini]
  G -->|answer + citations| F

  subgraph Off-path
    E[Eval harness<br/>recall / MRR / faithfulness judge]
    AG[Agentic retrieval<br/>function-calling + confidence retry]
    L[QLoRA adapter<br/>Llama 3.1 8B]
  end
  C -.-> E
  C -.-> AG
  E -.->|failure modes → training data| L
```

Detail in [`ARCHITECTURE.md`](ARCHITECTURE.md).

---

## What it does

- Grounded Q&A over 1177.se content with a source citation on every answer
- Semantic search across the full corpus (`text-embedding-3-large`, 3072-dim)
- Cross-lingual retrieval: the golden set is 34 English questions against a Swedish-only corpus — every recall figure above is a cross-language result. Swedish-language queries are not yet in the eval set (see open items).
- Explicit grounding rules: when retrieved context does not answer the question, the system says so and points to 1177 or a care provider instead of guessing

---

## Engineering notes

**Evaluation harness** (`backend/eval/`) — URL-level retrieval recall and MRR, plus a from-scratch faithfulness judge rather than RAGAS, so every metric is inspectable. The judge went through six iterations; what was wrong with each is recorded in `backend/eval/README.md`. It is still a triage signal, not ground truth.

**Agentic retrieval** (`backend/agentic/`) — native function-calling retrieval with confidence-aware retry. On one real failure case the retry made results worse. It is not deployed for that reason; the test case and analysis are in `EVAL_FINDINGS.md`.

**QLoRA fine-tune** (`backend/lora/`) — Llama 3.1 8B Instruct via Unsloth, trained on examples generated from confirmed eval-phase failure modes (entity conflation between similar conditions). Two training-data bugs were found and fixed before training. **No valid evaluation yet:** the question used to check it is also in the training data, and there is no base-model comparison. It is not served; production runs GPT-4o-mini.

**Data-integrity fix** — a metadata-truncation bug had silently capped every stored chunk at 1,000 characters since the first embedding run, affecting every answer generated up to that point. Found during eval, fixed, corpus re-embedded.

---

## Corpus coverage

1,126 articles from three of 1177.se's six main sections (`liv--halsa`, `barn--gravid`, `sjukdomar--besvar`): infections and common illnesses; pregnancy and children's health; mental health; chronic conditions; reproductive health and travel vaccination. Not covered yet: how the care system works, examinations and treatments, accidents and injuries. The scraper now includes them; the index has not been rebuilt.

Known limitation: at `top_k=3`, some correct, specific answers exist in the corpus but fall below the cutoff (e.g. rubella isolation duration). The system defers rather than fabricates in these cases.

---

## Tech stack

| Layer | |
|---|---|
| Backend | Python 3.11, FastAPI, Railway |
| Retrieval | Pinecone serverless, `text-embedding-3-large` |
| LLM | OpenAI GPT-4o-mini |
| Fine-tuning | QLoRA via Unsloth, Llama 3.1 8B Instruct, PEFT/PyTorch |
| Frontend | Next.js, TypeScript, Tailwind, Vercel |
| Ingestion | BeautifulSoup4, custom multi-source scraper framework |
| Testing | Pytest — ingestion (`backend/tests/`) |

---

## Getting started

Requires Python 3.11, Node 18+, and OpenAI + Pinecone API keys.

```bash
# backend
cd backend
pip install -r requirements.txt
python api/server.py          # http://localhost:8000

# frontend
cd frontend
npm install && npm run dev    # http://localhost:3000

# tests
cd backend && pip install -r requirements-dev.txt && pytest
```

---

## Project structure

```
halsaveda-copilot/
├── backend/
│   ├── api/               # FastAPI server & chatbot (serving path)
│   ├── vectordb/          # Retrieval query engine (serving path)
│   ├── ingestion/         # Scraper, chunker, embedder
│   │   └── scrapers/      #   1177.se
│   ├── eval/              # Retrieval + faithfulness harness
│   │   └── results/       #   Timestamped eval outputs
│   ├── agentic/           # Function-calling retrieval agent (not deployed)
│   ├── lora/              # Data generation + QLoRA training (not served)
│   └── tests/             # Pytest suite
├── frontend/              # Next.js app
├── EVAL_FINDINGS.md       # Methodology, bugs, negative results
└── ARCHITECTURE.md
```

---

## Open items

- Golden set is n=34 and English-only; recall@5 is saturated. Needs a larger set and Swedish-language queries — the production user base's native-language path is currently unmeasured
- Agentic retry has one negative result and is not production-ready
- `top_k=3` misses some multi-section articles (bounded, documented)
- One duplicated-navigation-menu chunk found via outlier detection; corpus-wide sweep not yet done

---

## Author

**Kushang Patel** — Applied AI Engineer (RAG, agentic workflows, applied fine-tuning)
[halsaveda.app](https://halsaveda.app) · [LinkedIn](https://www.linkedin.com/in/entropy1208/) · entropy1208@protonmail.com

## Content

Health information is retrieved from [1177.se](https://1177.se) at answer time and shown as excerpts with source links. HälsaVeda is a portfolio project and not a substitute for medical advice.
