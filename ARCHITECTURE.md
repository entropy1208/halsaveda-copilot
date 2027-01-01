# Architecture

HälsaVeda has two parts: an offline pipeline that turns 1177.se into a searchable index, and an online service that answers questions from it.

## Data pipeline

| Stage | What happens |
|---|---|
| **Collect** | Articles are downloaded from the six main sections of 1177.se |
| **Split** | Each article is divided at its headings into passages of up to about 1,400 characters |
| **Verify** | An audit compares the stored text with the original pages |
| **Index** | Each passage is converted into a vector and stored in Pinecone. Only new or changed passages are processed again |

## Answering a question

| Stage | What happens |
|---|---|
| **Search** | The question is compared with every passage by meaning, which lets an English question match Swedish text |
| **Expand** | The rest of each matching section is added, along with advice on when to seek care |
| **Generate** | The language model writes an answer in English and is instructed to use only the retrieved text |
| **Cite** | The answer is returned with links to its source articles |

## Design decisions

**Split by headings, not by meaning or fixed length.** 1177 articles are already well organised, and only 0.2% of their sections were too long to keep whole. Following the headings keeps related rules together. Each passage also carries its article title and headings, so it makes sense on its own.

**Retrieve whole sections.** A rule and its exceptions can end up in different passages. Adding the rest of a matching section helps the model see both.

**Retrieve care advice separately.** Advice such as "call 112 if..." rarely resembles the question, so ordinary search can miss it. In a health application, it is the part that matters most.

**Keep the index and model replaceable.** Both are set by configuration. A new version can be tested next to the live one, and rolled back without changing code.

## Project structure

```
halsaveda-copilot/
├── frontend/          Web application
└── backend/
    ├── api/           API, answer generation and the model's instructions
    ├── vectordb/      Search
    ├── ingestion/     Collecting, splitting, verifying and indexing
    ├── eval/          Search and safety evaluation
    └── tests/         Automated tests
```

## Running locally

Requires Python 3.11, Node.js 20.9 or later, and API keys for OpenAI and Pinecone.

**1. Configure.** Create `backend/.env`:

```
OPENAI_API_KEY=...
PINECONE_API_KEY=...
```

**2. Build the index.** This is needed once. Collecting the articles takes over an hour.

```bash
cd backend
pip install -r requirements.txt
python -m ingestion.run_scraper
python -m ingestion.audit
python -m ingestion.embedder
```

**3. Start the API** from `backend/`:

```bash
uvicorn api.server:app --port 8000
```

**4. Start the web application** in a second terminal, then open http://localhost:3000:

```bash
cd frontend
npm install
npm run dev
```

Two optional settings, `PINECONE_INDEX` and `CHAT_MODEL`, select a different index or language model.
