#!/usr/bin/env python3
"""
Scrape and chunk. Run from backend/.

    python -m ingestion.run_scraper --dry-run        # list URLs per section
    python -m ingestion.run_scraper --limit 20       # small trial
    python -m ingestion.run_scraper                  # full run, resumable
    python -m ingestion.run_scraper --rechunk-only   # cached HTML, no network
    python -m ingestion.run_scraper --refresh        # ignore cache, fetch again

Writes to backend/data/ (gitignored): raw/ (HTML cache), scraped_pages.jsonl,
chunks.jsonl, dropped_urls.jsonl, run_stats.json. Outputs are replaced only
after a run succeeds. Trials (--limit, --urls) write to data/trial/ so they never
overwrite the full corpus.
"""

import argparse
import json
import logging
import time
from collections import Counter
from pathlib import Path

from .chunker import MAX_CHARS, chunk_pages
from .scrapers.scraper_1177 import Scraper1177

DATA = Path(__file__).resolve().parent.parent / "data"
SOURCES = {"1177": Scraper1177}    # FHM and LMV: evaluated, excluded (ARCHITECTURE.md)

logger = logging.getLogger("ingestion")


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def to_jsonl(records: list[dict]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)


def percentile(values: list[int], q: float) -> int:
    return sorted(values)[min(len(values) - 1, int(q * len(values)))] if values else 0


def build_stats(pages, chunks, outcomes) -> dict:
    sizes = [len(c.text) for c in chunks]
    sections = [s for p in pages for s in p.sections]
    return {
        "run_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "pages": len(pages),
        "chunks": len(chunks),
        "outcomes": dict(outcomes),
        "pages_by_section": dict(Counter(p.category for p in pages)),
        "pages_without_date": sum(not p.last_updated for p in pages),
        "chunk_chars": {"p5": percentile(sizes, .05), "p50": percentile(sizes, .5),
                        "p95": percentile(sizes, .95), "max": max(sizes, default=0)},
        "sections": len(sections),
        # Only these are cut by size. Decides whether semantic splitting is worth testing.
        "sections_over_limit": sum(len(s.text) > MAX_CHARS for s in sections),
        "chunks_with_aliases": sum(bool(c.url_aliases) for c in chunks),
        "duplicate_chunk_texts": len(sizes) - len({c.text.split("\n", 1)[1] for c in chunks}),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", choices=SOURCES, default="1177")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--urls", nargs="+", help="scrape only these URLs")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--rechunk-only", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")

    scraper = SOURCES[args.source](cache_dir=DATA / "raw", refresh=args.refresh)
    url_list = DATA / f"urls_{args.source}.json"

    if args.rechunk_only:
        if args.refresh:
            parser.error("--rechunk-only and --refresh contradict each other")
        urls = [u for u in args.urls or json.loads(url_list.read_text())
                if scraper._cache_path(scraper.normalise_url(u)).exists()]
    elif args.urls:
        urls = args.urls
    else:
        urls = scraper.discover_urls()
        if args.dry_run:
            logger.info("Dry run: %d URLs. Nothing written.", len(urls))
            return
        write_atomic(url_list, json.dumps(urls))

    pages = scraper.scrape_all(limit=args.limit, urls=urls)
    if not pages:
        raise SystemExit("No pages kept. Existing output left untouched.")
    chunks = chunk_pages(pages)
    stats = build_stats(pages, chunks, scraper.outcomes)
    out = DATA / "trial" if args.limit or args.urls else DATA

    write_atomic(out / "scraped_pages.jsonl", to_jsonl([p.to_dict() for p in pages]))
    write_atomic(out / "chunks.jsonl", to_jsonl([c.to_dict() for c in chunks]))
    write_atomic(out / "dropped_urls.jsonl", to_jsonl(scraper.dropped))
    write_atomic(out / "run_stats.json", json.dumps(stats, indent=2, ensure_ascii=False))
    print(json.dumps(stats, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
