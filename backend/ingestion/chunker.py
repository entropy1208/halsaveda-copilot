"""
Chunker for HälsaVeda ingestion pipeline.

Improvements over original chunker.py:
- Token-aware sizing (not word-count; embeddings are token-priced)
- Preserves sentence boundaries instead of hard word splits
- Attaches full metadata including source, category, content_hash
- Generates deterministic vector IDs: sha256(url + chunk_index)
  so re-ingestion updates existing vectors instead of duplicating
"""

import hashlib
import re
from dataclasses import dataclass
from typing import Generator

from .scrapers.base_scraper import ScrapedPage


# Rough chars-per-token ratio for Swedish text (slightly > English)
CHARS_PER_TOKEN = 4.2

# Target ~350 tokens per chunk with 50-token overlap
# At text-embedding-3-small pricing ($0.02/1M tokens), 
# 20K chunks × 350 tokens = 7M tokens ≈ $0.14 total. Negligible.
TARGET_TOKENS = 350
OVERLAP_TOKENS = 50

TARGET_CHARS = int(TARGET_TOKENS * CHARS_PER_TOKEN)   # ~1470 chars
OVERLAP_CHARS = int(OVERLAP_TOKENS * CHARS_PER_TOKEN)  # ~210 chars
MIN_CHUNK_CHARS = 200  # skip fragments


@dataclass
class Chunk:
    vector_id: str        # deterministic, safe to re-upsert
    text: str             # goes to embedding model
    source: str           # "1177" | "folkhalsomyndigheten" | "lakemedelverket"
    category: str         # top path segment
    url: str
    title: str
    chunk_index: int
    total_chunks: int
    content_hash: str     # parent page hash — for incremental updates
    language: str = "sv"

    def to_pinecone_record(self) -> dict:
        """Format ready for Pinecone upsert."""
        return {
            "id": self.vector_id,
            "values": [],  # filled by embedder
            "metadata": {
                "text": self.text,
                "source": self.source,
                "category": self.category,
                "url": self.url,
                "title": self.title,
                "chunk_index": self.chunk_index,
                "total_chunks": self.total_chunks,
                "content_hash": self.content_hash,
                "language": self.language,
            }
        }


def _split_sentences(text: str) -> list[str]:
    """Split on sentence boundaries, preserving the delimiter."""
    # Swedish text: split on . ! ? followed by space+capital or end
    pattern = r'(?<=[.!?])\s+(?=[A-ZÅÄÖ])'
    parts = re.split(pattern, text)
    return [p.strip() for p in parts if p.strip()]


def chunk_page(page: ScrapedPage) -> list[Chunk]:
    """
    Split a ScrapedPage into overlapping chunks at sentence boundaries.
    Returns empty list if page has too little content.
    """
    sentences = _split_sentences(page.content)
    if not sentences:
        return []

    chunks: list[str] = []
    current = ""

    for sentence in sentences:
        if len(current) + len(sentence) + 1 <= TARGET_CHARS:
            current = (current + " " + sentence).strip()
        else:
            if current:
                chunks.append(current)
            # Start new chunk with overlap from end of previous
            if current:
                # Take last OVERLAP_CHARS of previous chunk as context
                overlap = current[-OVERLAP_CHARS:]
                current = (overlap + " " + sentence).strip()
            else:
                current = sentence

    if current and len(current) >= MIN_CHUNK_CHARS:
        chunks.append(current)

    total = len(chunks)
    result = []

    for i, text in enumerate(chunks):
        if len(text) < MIN_CHUNK_CHARS:
            continue

        # Deterministic ID: content_hash:chunk_index
        # Re-scraping the same page with same content → same IDs → safe upsert
        raw_id = f"{page.content_hash}:{i}"
        vector_id = hashlib.sha256(raw_id.encode()).hexdigest()[:40]

        result.append(Chunk(
            vector_id=vector_id,
            text=text,
            source=page.source,
            category=page.category,
            url=page.url,
            title=page.title,
            chunk_index=i,
            total_chunks=total,
            content_hash=page.content_hash,
            language=page.language,
        ))

    return result


def chunk_pages(pages: list[ScrapedPage]) -> list[Chunk]:
    all_chunks: list[Chunk] = []
    for page in pages:
        all_chunks.extend(chunk_page(page))
    return all_chunks
