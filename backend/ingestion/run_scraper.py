#!/usr/bin/env python3
"""
HälsaVeda multi-source scraper orchestrator.

Usage:
    python run_scraper.py                    # scrape all sources, no limit
    python run_scraper.py --sources 1177     # single source
    python run_scraper.py --limit 100        # cap per source (for testing)
    python run_scraper.py --dry-run          # URL discovery only, no page fetch

Output:
    data/scraped_pages.jsonl     — one ScrapedPage per line
    data/chunks.jsonl            — one Chunk per line (feed this to embedder)
    data/run_stats.json          — summary stats
"""

import argparse
import json
import logging
import sys
import time
from pathlib import Path

from .scrapers.scraper_1177 import Scraper1177
# Evaluated and excluded — see ARCHITECTURE.md:
# from .scrapers.scraper_fhm import ScraperFolkhalsomyndigheten
# from .scrapers.scraper_lmv import ScraperLakemedelverket
from .chunker import chunk_pages

LOG_DIR = Path(__file__).parent / "logs"
LOG_DIR.mkdir(exist_ok=True)

# ── Logging ────────────────────────────────────────────────────────────── #

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(LOG_DIR / "scraper.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger("orchestrator")

# ── Source registry ─────────────────────────────────────────────────────── #

SOURCES = {
    "1177": Scraper1177,
}

# ── Helpers ─────────────────────────────────────────────────────────────── #

def write_jsonl(path: Path, records: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    logger.info("Wrote %d records → %s", len(records), path)


def append_jsonl(path: Path, records: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


# ── Main ─────────────────────────────────────────────────────────────────── #

def main():
    parser = argparse.ArgumentParser(description="HälsaVeda multi-source scraper")
    parser.add_argument(
        "--sources", nargs="+",
        choices=list(SOURCES.keys()) + ["all"],
        default=["all"],
        help="Which sources to scrape (default: all)",
    )
    parser.add_argument(
        "--limit", type=int, default=None,
        help="Max pages per source (useful for testing)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Discover URLs only; don't fetch content",
    )
    args = parser.parse_args()

    sources_to_run = list(SOURCES.keys()) if "all" in args.sources else args.sources

    pages_path  = Path("data/scraped_pages.jsonl")
    chunks_path = Path("data/chunks.jsonl")

    # Clear previous run output
    pages_path.unlink(missing_ok=True)
    chunks_path.unlink(missing_ok=True)

    total_pages  = 0
    total_chunks = 0
    stats_by_source: dict = {}
    t_start = time.time()

    for source_name in sources_to_run:
        scraper_cls = SOURCES[source_name]
        scraper = scraper_cls()

        logger.info("=" * 60)
        logger.info("SOURCE: %s", source_name.upper())
        logger.info("=" * 60)

        if args.dry_run:
            urls = scraper.discover_urls()
            logger.info("[DRY RUN] Would scrape %d URLs from %s", len(urls), source_name)
            stats_by_source[source_name] = {"urls_discovered": len(urls)}
            continue

        pages = scraper.scrape_all(limit=args.limit)
        chunks = chunk_pages(pages)

        append_jsonl(pages_path,  [p.to_dict() for p in pages])
        append_jsonl(chunks_path, [
            {
                "vector_id":    c.vector_id,
                "text":         c.text,
                "source":       c.source,
                "category":     c.category,
                "url":          c.url,
                "title":        c.title,
                "chunk_index":  c.chunk_index,
                "total_chunks": c.total_chunks,
                "content_hash": c.content_hash,
                "language":     c.language,
            }
            for c in chunks
        ])

        stats_by_source[source_name] = {
            "pages_scraped": len(pages),
            "chunks_produced": len(chunks),
            "avg_chunks_per_page": round(len(chunks) / max(len(pages), 1), 1),
        }
        total_pages  += len(pages)
        total_chunks += len(chunks)

        logger.info(
            "[%s] %d pages → %d chunks",
            source_name, len(pages), len(chunks)
        )

    elapsed = round(time.time() - t_start, 1)

    stats = {
        "run_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_seconds": elapsed,
        "total_pages": total_pages,
        "total_chunks": total_chunks,
        "by_source": stats_by_source,
        "output_files": {
            "pages": str(pages_path),
            "chunks": str(chunks_path),
        }
    }

    stats_path = Path("data/run_stats.json")
    stats_path.parent.mkdir(exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=2, ensure_ascii=False))

    logger.info("=" * 60)
    logger.info("DONE in %ss", elapsed)
    logger.info("Total pages : %d", total_pages)
    logger.info("Total chunks: %d", total_chunks)
    logger.info("Stats       : %s", stats_path)
    logger.info("=" * 60)


if __name__ == "__main__":
    main()
