# Architecture

HälsaVeda consists of an offline pipeline that prepares the data and an online service that answers questions.

## Data pipeline

| Stage | Description |
|---|---|
| **1. Scrape** | Collects articles from the six main sections of 1177.se |
| **2. Chunk** | Splits each article by its headings. Every chunk keeps its article title and headings, so it can be understood on its own |
| **3. Embed** | Converts each chunk into a vector and synchronises it with Pinecone |

## Answering a question

| Stage | Description |
|---|---|
| **1. Retrieve** | Finds the chunks that best match the question |
| **2. Expand** | Adds the rest of the matching sections and any advice on when to seek care |
| **3. Generate** | Writes an answer in English, instructed to use only the retrieved text |
| **4. Cite** | Returns the answer with links to its source articles |

## Project structure

```
halsaveda-copilot/
├── frontend/          Web application
└── backend/
    ├── api/           API and answer generation
    ├── vectordb/      Retrieval
    ├── ingestion/     Scraping, chunking and embedding
    ├── eval/          Quality and safety evaluation
    ├── tests/         Automated tests
    ├── agentic/       Experiment: multi-step retrieval agent
    └── lora/          Experiment: fine-tuned Llama 3.1 8B
```

The two experiments are not part of the live application.

## Building the index

Run from `backend/`, with dependencies installed and API keys configured:

```bash
python -m ingestion.run_scraper    # Scrape and chunk (takes over an hour)
python -m ingestion.audit          # Check completeness
python -m ingestion.embedder       # Upload to Pinecone
```

## Configuration

| Variable | Description | Default |
|---|---|---|
| `OPENAI_API_KEY` | OpenAI API key | Required |
| `PINECONE_API_KEY` | Pinecone API key | Required |
| `PINECONE_INDEX` | Search index to use | `halsaveda-v2` |
| `CHAT_MODEL` | Model that writes the answers | `gpt-6-luna` |
