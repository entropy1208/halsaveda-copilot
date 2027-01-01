# HälsaVeda Copilot

**Sweden's national health information, answered in English, with sources.**

[Live application](https://halsaveda.app) · [Architecture](ARCHITECTURE.md) · [Evaluation](EVAL_FINDINGS.md)

<img src="docs/screenshot.png" alt="HälsaVeda home page" width="640">

## Overview

[1177.se](https://www.1177.se) is Sweden's national source of health information, but most of it is written in Swedish. That is a real barrier for people who have recently moved there.

HälsaVeda lets them ask in plain English. It searches 1,553 Swedish articles, writes an answer from what it finds, and links to the original pages so that every answer can be checked.

The project covers the full path from raw web pages to a live product: data collection, search, answer generation, evaluation, API and web application.

## Results

| Measure | Result |
|---|---|
| **Coverage** | 1,553 articles, split into 15,965 searchable passages |
| **Data completeness** | No unexplained missing text, checked against every original page |
| **Search quality** | The needed information was found for 28 of 34 test questions |
| **Answer safety** | No incorrect medical facts in the reviewed answers to nine high-risk questions. One answer left out important time limits |

The methods and limitations are described in [Evaluation](EVAL_FINDINGS.md).

## How it works

```mermaid
flowchart LR
  subgraph Offline["Prepared in advance"]
    A[1177.se articles] --> B[Split by heading] --> C[(Vector index)]
  end
  subgraph Online["For each question"]
    Q[English question] --> S[Search] --> X[Add surrounding text<br/>and care advice] --> L[Generate answer] --> R[Answer with sources]
  end
  C --> S
```

This approach is known as retrieval-augmented generation (RAG). The language model is instructed to answer only from the retrieved articles, and to say so when they don't contain the answer.

## Engineering highlights

- **Built for a domain where mistakes matter.** Passages never mix separate sections of an article, which helps keep the rules for one condition or medicine from being applied to another.
- **Safety advice is retrieved deliberately.** Guidance on when to seek care rarely matches the wording of a question, so the system looks for it separately.
- **Data quality is verified.** An automated audit compares the stored text with the original pages and reports anything missing.
- **Safe to update.** New data is built in a separate index and compared with the current one before going live. Large accidental deletions are blocked.

## Technology

| Area | Tools |
|---|---|
| Web application | Next.js, TypeScript, Tailwind CSS, hosted on Vercel |
| API | Python, FastAPI, hosted on Railway |
| Search | Pinecone, OpenAI `text-embedding-3-large` |
| Answer generation | OpenAI `gpt-6-luna` |
| Quality | pytest, with custom retrieval and safety evaluations |

I also explored an agent that plans its own searches and a fine-tuned Llama 3.1 8B model. Neither is part of the live application, but the code is available under the [`experiments`](https://github.com/entropy1208/halsaveda-copilot/tree/experiments/backend) tag.

## Disclaimer

HälsaVeda is an independent portfolio project. It is not affiliated with 1177 and does not replace medical advice. In Sweden, call 1177 for health advice and 112 in an emergency.

## Author

**Kushang Patel**, Applied AI Engineer<br>
[LinkedIn](https://www.linkedin.com/in/entropy-1208/) · [entropy1208@protonmail.com](mailto:entropy1208@protonmail.com)
