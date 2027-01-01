"""
Checks that no article text was lost between the original pages and the chunks.
Reads data/ and changes nothing. Run after a scrape:  python -m ingestion.audit
"""

import gzip
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from bs4 import Tag

from .html_extract import clean_text, parse_html, skipped_text
from .run_scraper import DATA
from .scraper import SOURCE

GOLDEN_SET = Path(__file__).parent.parent / "eval" / "golden_set.jsonl"


def load(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def squash(text: str) -> str:
    """Letters and digits only, so spacing and punctuation never count as a difference."""
    return "".join(re.findall(r"\w+", text.lower()))


def lost_in_chunking(pages: list[dict], chunks: list[dict]) -> list[tuple[str, str]]:
    """(url, text) for every parsed block that is in no chunk of its page."""
    chunk_text = defaultdict(str)
    for chunk in chunks:
        for url in [chunk["url"], *chunk["url_aliases"]]:
            chunk_text[url] += squash(chunk["text"])
    return [(page["url"], block) for page in pages for section in page["sections"]
            for block in section["blocks"] if squash(block)[:200] not in chunk_text[page["url"]]]


def lost_in_parsing(main: Tag, kept: str) -> tuple[list[tuple[str, str]], set[str]]:
    """
    Compare one original page with the text kept from it. Returns the text left
    out on purpose as (rule, text), and the text that no rule explains.
    """
    skipped = skipped_text(main)
    by_rule = [(rule, text) for rule, text in skipped if rule != "<nav>" and squash(text) not in kept]
    for tag in main.find_all(["script", "style", "svg"]):
        tag.decompose()
    known = kept + squash("".join(text for _, text in skipped))
    unexplained = {text for text in map(clean_text, main.stripped_strings) if squash(text) not in known}
    return by_rule, unexplained


def cached_pages():
    """Yield (url, <main> element) for every page in the HTML cache."""
    for file in (DATA / "raw" / SOURCE).glob("*.html.gz"):
        url, _, html = gzip.decompress(file.read_bytes()).partition(b"\n")
        main = parse_html(html).find("main")
        if main:
            yield url.decode(), main


def show(title: str, texts: Counter, limit: int = 15) -> None:
    print(f"{title}: {len(texts)}")
    for text, n in texts.most_common(limit):
        print(f"  {n:>5}  {text[:100]}")


def main() -> None:
    pages, chunks = load(DATA / "scraped_pages.jsonl"), load(DATA / "chunks.jsonl")
    print(f"{len(pages)} pages, {len(chunks)} chunks")

    kept = {page["url"]: squash(page["title"] + page["content"]) for page in pages}
    unexplained, left_out = Counter(), defaultdict(Counter)
    for url, element in cached_pages():
        if url not in kept:
            continue
        by_rule, missing = lost_in_parsing(element, kept[url])
        unexplained.update(missing)
        for rule, text in by_rule:
            left_out[rule][text] += 1

    show("Text lost between the page and the parser, unexplained", unexplained)
    show("Text lost between the parser and the chunks",
         Counter(f"{url}  {text}" for url, text in lost_in_chunking(pages, chunks)))

    urls = {url for page in pages for url in [page["url"], *page["url_aliases"]]}
    show("Test questions whose article is missing",
         Counter(q["expected_url"] for q in load(GOLDEN_SET) if q["expected_url"] not in urls))

    print("\nLeft out on purpose. Check that none of it is real content:")
    for rule, texts in sorted(left_out.items()):
        show(f"{rule}", texts, limit=5)


if __name__ == "__main__":
    main()
