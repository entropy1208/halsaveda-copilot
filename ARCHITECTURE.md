# Architecture

HälsaVeda has two parts: one prepares the data, the other answers questions.

## 1. Preparing the data (`backend/ingestion/`)

| Step | What happens | Why |
|---|---|---|
| **Scrape** | Fetches every article in 1177.se's six main sections. Stops if a section comes back empty. | A renamed section once went missing unnoticed. |
| **Parse** | Keeps each text together with its headings. Records everything it skips, and why. | Lost medical text must be visible. |
| **Chunk** | Splits by heading, up to 1,400 characters. Each chunk starts with its page title and headings. | Two diseases never share a chunk, and each rule stays with its disease. |
| **Embed** | Turns each chunk into a vector and syncs it to Pinecone. Only changes are uploaded. | Cheap to update, and hard to wipe an index by mistake. |

An article published at several addresses is stored once.

## 2. Answering a question (`backend/vectordb/`, `backend/api/`)

1. **Search:** find the 10 best chunks, from at most 5 articles.
2. **Complete the context:** add the rest of any section that was only partly found, and those articles' "when to seek care" advice.
3. **Answer:** the model may use only this text. It must keep similar conditions and medicines apart, and say when the answer isn't there.
4. **Return** the answer with its source links.

## 3. Checking the answers (`backend/eval/`)

| Command (from `backend/`) | What it checks |
|---|---|
| `python -m ingestion.audit` | Is any text or page missing? |
| `python -m eval.safety_check` | Are answers right where a mistake could hurt someone? |
| `python -m eval.compare_indexes` | Which of two indexes finds better evidence? |
| `pytest` | Does the code work? No network needed. |

## Built, but not in production

- **Agent** (`backend/agentic/`): lets the model search again when results look weak. It sometimes made answers worse.
- **Fine-tuned Llama 3.1 8B** (`backend/lora/`): trained with QLoRA to stay closer to its sources. Not validly tested yet.

Both are explained in [EVAL_FINDINGS.md](EVAL_FINDINGS.md).

## Rebuild the data

From `backend/`, with the API keys in `backend/.env`:

```bash
python -m ingestion.run_scraper    # over an hour; resumes if interrupted
python -m ingestion.audit          # check that nothing is missing
python -m ingestion.view           # browse the chunks in a browser
python -m ingestion.embedder       # upload to Pinecone
```

After changing the parser or chunker, add `--rechunk-only` to the first command. It reuses the saved pages.

## Settings and deployment

| Variable | Default |
|---|---|
| `OPENAI_API_KEY`, `PINECONE_API_KEY` | required |
| `PINECONE_INDEX` | `halsaveda-v2` |
| `CHAT_MODEL` | `gpt-6-luna` |

Railway runs the backend and Vercel runs the frontend, both from `main`. To go back to the previous data, set `PINECONE_INDEX=halsaveda-index`.
