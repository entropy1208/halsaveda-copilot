# Architecture

There are two parts: a set of scripts that prepare the 1177 articles, and the app that answers questions.

## Preparing the articles

1. The scraper downloads articles from the six main sections of 1177.se.
2. Each article is split at its headings. Every piece keeps the article title and its headings, so it still makes sense on its own.
3. Each piece is turned into a vector with OpenAI's `text-embedding-3-large` and stored in Pinecone.

## Answering a question

1. The question is turned into a vector too, and Pinecone returns the closest pieces. This works across languages, so an English question can find Swedish text.
2. The app adds the rest of the sections it found, plus any advice on when to seek care.
3. `gpt-6-luna` writes the answer from that text, and the app returns it with links to the articles.

## Where things are

```
frontend/              the website (Next.js)
backend/api/           the API and the prompt
backend/vectordb/      search
backend/ingestion/     scraping, splitting, embedding
backend/eval/          quality and safety checks
backend/tests/         tests
```

Two earlier experiments, a search agent and a fine-tuned Llama 3.1 8B, are kept under the [`experiments`](https://github.com/entropy1208/halsaveda-copilot/tree/experiments/backend) tag. Neither is part of the live app.

## Running it locally

You need Python 3.11, Node.js 20.9 or later, and keys for OpenAI and Pinecone. Put the keys in `backend/.env`:

```
OPENAI_API_KEY=...
PINECONE_API_KEY=...
```

Build the index once. Scraping takes over an hour.

```bash
cd backend
pip install -r requirements.txt
python -m ingestion.run_scraper    # download and split
python -m ingestion.audit          # check nothing is missing
python -m ingestion.embedder       # upload to Pinecone
```

Start the API from `backend/`:

```bash
uvicorn api.server:app --port 8000
```

Then start the website in a second terminal and open http://localhost:3000:

```bash
cd frontend
npm install
npm run dev
```

To use a different index or model, set `PINECONE_INDEX` or `CHAT_MODEL`.
