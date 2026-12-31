# HälsaVeda Copilot

**An AI assistant that makes Swedish healthcare information accessible in English.**

[![Live demo](https://img.shields.io/badge/demo-halsaveda.app-1D4E4A)](https://halsaveda.app)
![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688)
![Next.js](https://img.shields.io/badge/frontend-Next.js-black)

HälsaVeda answers health questions in English using content from [1177.se](https://www.1177.se), Sweden's national health portal. Every answer is generated from retrieved 1177 articles and links back to them.

> [!IMPORTANT]
> HälsaVeda is an independent portfolio project. It is not affiliated with 1177 and does not replace medical advice. In an emergency in Sweden, call **112**. For health advice, call **1177**.

## Features

- **Cross-language search:** English questions, answered from Swedish sources
- **Source links:** every answer lists the articles it is based on
- **Care guidance:** answers draw on 1177's advice about when to seek care
- **Grounded answers:** designed to say when the sources do not contain an answer
- **Broad coverage:** 1,553 articles on conditions, treatments, pregnancy and children, first aid, and the Swedish healthcare system

## How it works

HälsaVeda uses retrieval-augmented generation (RAG): relevant text is retrieved first, and the language model answers from that text.

```mermaid
flowchart LR
  subgraph Prepare["Data preparation"]
    A[1177.se<br/>1,553 articles] --> B[Split by heading<br/>15,965 chunks] --> C[(Vector index)]
  end
  subgraph Answer["Question answering"]
    Q[Question] --> S[Retrieve relevant text] --> L[Generate answer] --> R[Answer and sources]
  end
  C --> S
```

## Technology

| Component | Stack |
|---|---|
| Frontend | Next.js, TypeScript, Tailwind CSS |
| Backend | Python, FastAPI |
| Retrieval | Pinecone, OpenAI `text-embedding-3-large` |
| Generation | OpenAI `gpt-6-luna` |
| Hosting | Vercel (frontend), Railway (backend) |

## Getting started

**Prerequisites:** Python 3.11, Node.js 20.9 or later, and API keys for OpenAI and Pinecone.

1. Install the backend:

   ```bash
   cd backend
   pip install -r requirements.txt
   ```

2. Add your keys to `backend/.env`:

   ```
   OPENAI_API_KEY=...
   PINECONE_API_KEY=...
   ```

3. [Build the search index](ARCHITECTURE.md#building-the-index).

4. From `backend/`, start the API at `http://localhost:8000`:

   ```bash
   uvicorn api.server:app --port 8000
   ```

5. In a second terminal, start the frontend at `http://localhost:3000`:

   ```bash
   cd frontend
   npm install
   npm run dev
   ```

## Documentation

- [Architecture](ARCHITECTURE.md): system design, project structure and configuration
- [Evaluation](EVAL_FINDINGS.md): test methods, results and limitations

## Author

**Kushang Patel**, Applied AI Engineer<br>
[LinkedIn](https://www.linkedin.com/in/entropy-1208/) · [entropy1208@protonmail.com](mailto:entropy1208@protonmail.com)
