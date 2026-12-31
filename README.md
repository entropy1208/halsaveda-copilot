# HälsaVeda Copilot

Ask a health question in English and get an answer based on [1177.se](https://www.1177.se), Sweden's national health portal, with links to the pages it came from.

**[Try it →](https://halsaveda.app)**

1177.se is written mostly in Swedish. HälsaVeda finds the relevant pages, answers in English, and says so when the pages don't contain the answer.

> A portfolio project, not medical advice, and not affiliated with 1177. In an emergency in Sweden, call 112. For health advice, call 1177.

## How it works

```mermaid
flowchart LR
  subgraph Prepare["Prepare (run by hand)"]
    A[1177.se<br/>1,553 articles] --> B[Split by heading<br/>15,965 chunks] --> C[(Pinecone)]
  end
  subgraph Answer["Answer (every question)"]
    Q[Question] --> S[Find the best chunks] --> L[LLM writes an answer<br/>from those chunks only] --> R[Answer + sources]
  end
  C --> S
```

This is retrieval-augmented generation (RAG): the model answers from retrieved text instead of from memory.

## What I learned

- **A perfect score hid a big gap.** Retrieval scored 100%, but a third of the site was missing. The test questions came from the same incomplete data.
- **The parser was dropping first-aid instructions.** An audit of every skipped text found them.
- **An LLM judge approved the measles rule for a rubella question.** Reading the evidence caught it. The score did not.

The full story, including what didn't work, is in [EVAL_FINDINGS.md](EVAL_FINDINGS.md). The design is in [ARCHITECTURE.md](ARCHITECTURE.md).

## Tech

| Part | Built with |
|---|---|
| Frontend | Next.js, TypeScript, Tailwind (Vercel) |
| Backend | Python 3.11, FastAPI (Railway) |
| Search | Pinecone, OpenAI `text-embedding-3-large` |
| Answers | OpenAI `gpt-6-luna` |

## Run it locally

You need Python 3.11, Node 20.9+, and a `backend/.env` file with `OPENAI_API_KEY` and `PINECONE_API_KEY`. The index must be built first: see [ARCHITECTURE.md](ARCHITECTURE.md#rebuild-the-data).

```bash
# Backend: http://localhost:8000
cd backend
pip install -r requirements-dev.txt
pytest
uvicorn api.server:app --port 8000

# Frontend: http://localhost:3000 (second terminal)
cd frontend
npm install
npm run dev
```

## Author

**Kushang Patel**, Applied AI Engineer · [LinkedIn](https://www.linkedin.com/in/entropy-1208/) · entropy1208@protonmail.com
