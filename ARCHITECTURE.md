# Architecture

HälsaVeda has two parts: one prepares the data, the other answers questions.

## Preparing the data (`backend/ingestion/`)

1. **Scrape** the articles on 1177.se.
2. **Split** each article by its headings into chunks. Every chunk keeps its page title and headings.
3. **Embed** each chunk as a vector and store it in Pinecone.

## Answering a question (`backend/api/`, `backend/vectordb/`)

1. **Search** for the chunks that best match the question.
2. **Add** the rest of those sections and any advice on when to seek care.
3. **Write** an answer with an LLM, using only that text.
4. **Return** the answer with links to its sources.

## Folders

| Folder | Contents |
|---|---|
| `frontend/` | Website (Next.js, on Vercel) |
| `backend/api/` | API and answer writing (FastAPI, on Railway) |
| `backend/vectordb/` | Search |
| `backend/ingestion/` | Scraper, chunker and embedder |
| `backend/eval/` | Quality and safety checks |
| `backend/tests/` | Automated tests |
| `backend/agentic/` | Experiment: an agent that can search again |
| `backend/lora/` | Experiment: a fine-tuned Llama 3.1 8B |

The two experiments are not used by the live app.

## Rebuild the data

From `backend/`, with the API keys in `backend/.env`:

```bash
python -m ingestion.run_scraper    # download and split (over an hour)
python -m ingestion.audit          # check that nothing is missing
python -m ingestion.embedder       # upload to Pinecone
```

## Settings

| Variable | Default |
|---|---|
| `OPENAI_API_KEY`, `PINECONE_API_KEY` | required |
| `PINECONE_INDEX` | `halsaveda-v2` |
| `CHAT_MODEL` | `gpt-6-luna` |
