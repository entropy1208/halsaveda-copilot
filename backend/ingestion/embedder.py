#!/usr/bin/env python3
"""
Sync data/chunks.jsonl to a Pinecone index. Run from backend/.

    python -m ingestion.embedder --dry-run     # what would change, no writes
    python -m ingestion.embedder               # sync to halsaveda-v2

Embeds only chunks that are not in the index yet, then deletes vectors whose
text is no longer in the corpus. Any failure stops the run, and a re-run
continues where it stopped. A sync that would delete more than a fifth of an
index is refused without --force, so a wrong --index cannot wipe the live one.
"""

import argparse
import json
import logging
import os
import time

from dotenv import load_dotenv
from openai import OpenAI
from pinecone import Pinecone, ServerlessSpec
from tenacity import before_sleep_log, retry, stop_after_attempt, wait_exponential

from .run_scraper import DATA

EMBEDDING_MODEL = "text-embedding-3-large"
EMBEDDING_DIM = 3072
DEFAULT_INDEX = "halsaveda-v2"
BATCH = 50              # stays under Pinecone's 2 MB request limit at 3,072 dims
DELETE_BATCH = 1000
MAX_DELETE_SHARE = 0.2
METADATA = ("text", "source", "category", "url", "url_aliases", "title", "section",
            "last_updated", "chunk_index", "total_chunks", "content_hash", "language")

logger = logging.getLogger("embedder")
retrying = retry(stop=stop_after_attempt(5), wait=wait_exponential(min=2, max=60),
                 before_sleep=before_sleep_log(logger, logging.WARNING), reraise=True)


def batches(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i:i + size]


@retrying
def embed(client, texts: list[str]) -> list[list[float]]:
    response = client.embeddings.create(model=EMBEDDING_MODEL, input=texts)
    return [d.embedding for d in response.data]


@retrying
def upsert(index, vectors: list[dict]) -> None:
    index.upsert(vectors=vectors)


@retrying
def delete(index, ids: list[str]) -> None:
    index.delete(ids=ids)


def sync(index, client, chunks: list[dict], force: bool = False, dry_run: bool = False) -> dict:
    by_id = {c["vector_id"]: c for c in chunks}
    existing = {i for page in index.list() for i in page}
    new = [c for i, c in by_id.items() if i not in existing]
    stale = sorted(existing - by_id.keys())
    result = {"existing": len(existing), "new": len(new), "stale": len(stale)}
    logger.info("In index: %(existing)d, to add: %(new)d, to delete: %(stale)d", result)
    if dry_run:
        return result
    if existing and len(stale) > MAX_DELETE_SHARE * len(existing) and not force:
        raise SystemExit(f"Refusing to delete {len(stale)} of {len(existing)} vectors. "
                         "Check --index, or pass --force if this is intended.")
    done = 0
    for batch in batches(new, BATCH):
        embeddings = embed(client, [c["text"] for c in batch])
        upsert(index, [{"id": c["vector_id"], "values": e,
                        "metadata": {k: c[k] for k in METADATA}}
                       for c, e in zip(batch, embeddings, strict=True)])
        done += len(batch)
        logger.info("Embedded %d/%d", done, len(new))
    for batch in batches(stale, DELETE_BATCH):
        delete(index, batch)
    return result


def open_index(pc: Pinecone, name: str, create: bool):
    if name not in {i.name for i in pc.list_indexes()}:
        if not create:
            return None
        logger.info("Creating index %s", name)
        pc.create_index(name=name, dimension=EMBEDDING_DIM, metric="cosine",
                        spec=ServerlessSpec(cloud="aws", region="us-east-1"))
        while not pc.describe_index(name).status["ready"]:
            time.sleep(2)
    return pc.Index(name)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--index", default=DEFAULT_INDEX)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    load_dotenv()

    with open(DATA / "chunks.jsonl", encoding="utf-8") as f:
        chunks = [json.loads(line) for line in f]
    logger.info("%d chunks, %.1fM characters", len(chunks), sum(len(c["text"]) for c in chunks) / 1e6)

    index = open_index(Pinecone(api_key=os.environ["PINECONE_API_KEY"]), args.index, not args.dry_run)
    if index is None:
        logger.info("Index %s does not exist yet. All chunks would be added.", args.index)
        return
    sync(index, OpenAI(), chunks, force=args.force, dry_run=args.dry_run)
    logger.info("Done: %s", args.index)


if __name__ == "__main__":
    main()
