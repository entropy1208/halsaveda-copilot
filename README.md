# 🏥 HälsaVeda Copilot

> AI-powered Swedish healthcare assistant, built on 1,126 verified 1177.se articles, with a custom eval harness, an agentic retrieval extension, and a fine-tuned LoRA adapter.

[![Live Demo](https://img.shields.io/badge/demo-live-success)](https://halsaveda.app)
[![Backend](https://img.shields.io/badge/backend-railway-blueviolet)](https://api.halsaveda.app)

**[Try it live →](https://halsaveda.app)**

---

## 🚀 Project Overview

HälsaVeda Copilot is a RAG (Retrieval-Augmented Generation) system for
Swedish healthcare navigation, built to demonstrate real applied-AI
engineering — not a tutorial run-through. Every major claim below is
backed by a measured eval result, not an estimate (see `EVAL_FINDINGS.md`
for the full, honest account, including bugs found and fixed along the
way).

### Key results

✅ **1,126 pages** scraped from 1177.se (national content, regional
duplicates removed at both the URL and content-hash level)
✅ **7,561 chunks**, sentence-boundary chunking with overlap
✅ **100% recall@5** on a 34-question hand-curated golden set
(`text-embedding-3-large`) — measured, not estimated
✅ **Custom eval harness** — retrieval metrics + an LLM-as-judge
faithfulness checker that itself went through 6 debugging iterations
before being trustworthy (documented in full in `EVAL_FINDINGS.md`)
✅ **Agentic retrieval extension**, tested against real failure cases —
including one honestly-reported case where the retry mechanism made
results *worse*, not better
✅ **Fine-tuned LoRA adapter** (Llama 3.1 8B) targeting grounding
discipline, verified against the specific entity-conflation defect it
was built to fix
✅ **Full-stack deployment** on Railway (backend) + Vercel (frontend)

---

## 🎯 Features

### Core capabilities
- 🤖 AI-powered Q&A with GPT-4o-mini, grounded in retrieved 1177.se content
- 🔍 Semantic search across 1,126 healthcare articles
  (`text-embedding-3-large`, 3072-dim)
- 📚 Source citations for every answer
- 🌐 Cross-language support (English queries → Swedish content)
- 🧠 Explicit grounding rules: the system will say "I don't know" and
  point to 1177/a healthcare provider rather than guess when retrieved
  context doesn't answer the question

### Engineering depth
- **Custom evaluation harness** — URL-level retrieval recall/MRR, plus a
  from-scratch faithfulness judge (not RAGAS) so every metric is
  explainable, not a black box
- **Agentic extension** — native function-calling retrieval with
  confidence-aware retry, tested and honestly reported (including where
  it didn't help)
- **LoRA fine-tune** — QLoRA on Llama 3.1 8B, trained on data generated
  directly from confirmed eval-phase failure modes, with two real
  training-data bugs found and fixed before training
- **Data integrity fix** — found and fixed a metadata-truncation bug that
  had silently capped every stored chunk at 1,000 characters since first
  embedding, affecting every chatbot answer generated up to that point

---

## 📊 Corpus coverage

1,126 articles across 1177.se's national content sections:

- **Infections & common illnesses** — colds, flu, throat infections, ear
  infections, pneumonia
- **Pregnancy & children** — week-by-week pregnancy guide, prenatal care,
  children's health conditions
- **Mental health** — depression, anxiety, panic disorder, grief support
- **Chronic conditions** — diabetes, heart disease, arthritis
- **Reproductive health** — contraception, vaccination schedules
- **Healthcare navigation** — when and where to seek care

**Known, honestly logged limitation:** at `top_k=3`, some correct,
specific answers exist in the corpus but sit below the retrieval cutoff
(e.g. rubella isolation duration) — the system correctly defers rather
than fabricates in these cases. See `EVAL_FINDINGS.md`.

---

## 🛠️ Tech stack

### Backend
- **Framework:** FastAPI (Python 3.11)
- **Vector DB:** Pinecone (serverless, 7,561 vectors)
- **LLM:** OpenAI GPT-4o-mini
- **Embeddings:** `text-embedding-3-large`
- **Fine-tuning:** QLoRA (Unsloth) on Llama 3.1 8B Instruct
- **Deployment:** Railway

### Frontend
- **Framework:** Next.js (React)
- **Language:** TypeScript
- **Styling:** Tailwind CSS
- **Deployment:** Vercel

### Data & evaluation
- **Scraping:** BeautifulSoup4, custom multi-source scraper framework
- **Chunking:** Sentence-boundary chunking with overlap
- **Eval:** Custom retrieval + faithfulness harness (`backend/eval/`)
- **Agentic extension:** Native function-calling retrieval agent
  (`backend/agentic/`)

---

## 🚀 Getting started

### Prerequisites
- Python 3.11
- Node.js 18+
- OpenAI API key, Pinecone API key

### Local development

**Backend:**
```bash
cd backend
pip install -r requirements.txt
python api/server.py
# http://localhost:8000
```

**Frontend:**
```bash
cd frontend
npm install
npm run dev
# http://localhost:3000
```

---

## 📝 Project structure

```
halsaveda-copilot/
├── backend/
│   ├── api/              # FastAPI server & chatbot (production path)
│   ├── agentic/           # Agentic retrieval extension (not deployed —
│   │                       #   see EVAL_FINDINGS.md for why)
│   ├── ingestion/         # Scraper, chunker, embedder
│   │   └── scrapers/      #   Multi-source framework; 1177 active,
│   │                       #   FHM/LMV evaluated and excluded (documented)
│   ├── eval/              # Retrieval + faithfulness evaluation harness
│   │   ├── judge_iterations/  # Superseded judge versions, kept as
│   │   │                       #   evidence of the debugging process
│   │   └── results/       # Timestamped eval run outputs
│   ├── lora/              # LoRA fine-tune: data generation + training
│   └── vectordb/          # Retrieval query engine (production path)
├── frontend/               # Next.js app
├── EVAL_FINDINGS.md         # Full, honest account of the eval phase
├── LEARNING_SUMMARY.md      # Project retrospective
└── ARCHITECTURE.md          # Technical architecture detail
```

---

## 🔮 Open items (honestly logged, not hidden)

- [ ] Agentic extension — real negative result on one test case, not yet
      production-ready (see `EVAL_FINDINGS.md`)
- [ ] Golden eval set (n=34) — small; a larger set would tighten
      confidence on the now-saturated 100% recall@5 result
- [ ] `top_k=3` retrieval depth — known, bounded gap on some
      multi-section articles
- [ ] Corpus scraping-artifact sweep — one duplicated-navigation-menu
      chunk found via training-data outlier detection; not yet checked
      corpus-wide

---

## 👨‍💻 Author

**Kush**
Applied AI Engineer | RAG systems, agentic workflows, applied fine-tuning

- 🌐 [halsaveda.app](https://halsaveda.app)
- 💼 [LinkedIn](https://www.linkedin.com/in/entropy-1208/)
- 📧 entropy1208@protonmail.com

---

## 📄 License

Portfolio demonstration project. Healthcare content © 1177 Vårdguiden,
used for educational purposes.

---

## 🙏 Acknowledgments

Healthcare content from [1177.se](https://1177.se) — Sweden's national
health information portal. Built with OpenAI GPT-4o-mini, Pinecone, and
Unsloth.
