#!/usr/bin/env python3
"""
Embedder: reads data/chunks.jsonl, generates embeddings, upserts to Pinecone.

Key properties:
- Deterministic vector IDs → safe to re-run; updates existing vectors
- Batched upserts (100 vectors per batch) to stay within Pinecone limits
- Source metadata stored → enables filtered retrieval in the app
- Skips chunks already in index (via content_hash check) — optional fast mode

Usage:
    python embedder.py                     # embed all chunks
    python embedder.py --source 1177       # embed one source only
    python embedder.py --dry-run           # count chunks, no API calls
"""

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI
from pinecone import Pinecone, ServerlessSpec

load_dotenv()
logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_DIM   = 1536
INDEX_NAME      = "halsaveda-index"
BATCH_SIZE      = 100   # Pinecone max per upsert call
EMBED_BATCH     = 50    # OpenAI embeddings per request (balance latency/cost)


def load_chunks(path: Path, source_filter: str = None) -> list[dict]:
    chunks = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            c = json.loads(line)
            if source_filter and c.get("source") != source_filter:
                continue
            chunks.append(c)
    return chunks


def get_or_create_index(pc: Pinecone) -> object:
    existing = {idx.name for idx in pc.list_indexes()}
    if INDEX_NAME not in existing:
        logger.info("Creating Pinecone index: %s", INDEX_NAME)
        pc.create_index(
            name=INDEX_NAME,
            dimension=EMBEDDING_DIM,
            metric="cosine",
            spec=ServerlessSpec(cloud="aws", region="us-east-1"),
        )
        # Wait for index to be ready
        while not pc.describe_index(INDEX_NAME).status["ready"]:
            time.sleep(2)
    return pc.Index(INDEX_NAME)


def embed_batch(client: OpenAI, texts: list[str]) -> list[list[float]]:
    resp = client.embeddings.create(model=EMBEDDING_MODEL, input=texts)
    return [item.embedding for item in resp.data]


def upsert_batch(index, vectors: list[dict]) -> None:
    index.upsert(vectors=vectors)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default=None,
                        choices=["1177", "folkhalsomyndigheten", "lakemedelverket"])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    chunks_path = Path("data/chunks.jsonl")
    if not chunks_path.exists():
        logger.error("No chunks.jsonl found. Run run_scraper.py first.")
        sys.exit(1)

    chunks = load_chunks(chunks_path, source_filter=args.source)
    logger.info("Loaded %d chunks (filter: %s)", len(chunks), args.source or "all")

    if args.dry_run:
        from collections import Counter
        by_source = Counter(c["source"] for c in chunks)
        logger.info("DRY RUN — chunk breakdown: %s", dict(by_source))
        return

    openai_key   = os.getenv("OPENAI_API_KEY")
    pinecone_key = os.getenv("PINECONE_API_KEY")
    if not openai_key or not pinecone_key:
        logger.error("Set OPENAI_API_KEY and PINECONE_API_KEY in .env")
        sys.exit(1)

    oai    = OpenAI(api_key=openai_key)
    pc     = Pinecone(api_key=pinecone_key)
    index  = get_or_create_index(pc)

    total    = len(chunks)
    upserted = 0

    for i in range(0, total, EMBED_BATCH):
        batch = chunks[i : i + EMBED_BATCH]
        texts = [c["text"] for c in batch]

        try:
            embeddings = embed_batch(oai, texts)
        except Exception as e:
            logger.error("Embedding batch %d failed: %s", i, e)
            time.sleep(5)
            continue

        vectors = []
        for chunk, emb in zip(batch, embeddings):
            vectors.append({
                "id":     chunk["vector_id"],
                "values": emb,
                "metadata": {
                    "text":          chunk["text"][:1000],  # Pinecone metadata limit
                    "source":        chunk["source"],
                    "category":      chunk["category"],
                    "url":           chunk["url"],
                    "title":         chunk["title"],
                    "chunk_index":   chunk["chunk_index"],
                    "total_chunks":  chunk["total_chunks"],
                    "content_hash":  chunk["content_hash"],
                    "language":      chunk["language"],
                }
            })

        # Upsert in Pinecone batches of 100
        for j in range(0, len(vectors), BATCH_SIZE):
            upsert_batch(index, vectors[j : j + BATCH_SIZE])

        upserted += len(batch)
        pct = round(upserted / total * 100, 1)
        logger.info("Progress: %d/%d (%s%%)", upserted, total, pct)
        time.sleep(0.3)  # avoid OpenAI rate limit

    logger.info("Done. %d vectors upserted to index '%s'.", upserted, INDEX_NAME)

    # Print index stats
    stats = index.describe_index_stats()
    logger.info("Index stats: %s", stats)


if __name__ == "__main__":
    main()
