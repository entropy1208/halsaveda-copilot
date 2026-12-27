"""
Section-aware chunker.

  1. A chunk never crosses a top-level (H2) heading, so two conditions on the
     same page never share a chunk.
  2. Every chunk starts with its breadcrumb (title > H2 > ...), so a rule is
     embedded and shown to the LLM together with the entity it applies to.
  3. Neighbouring subsections share a chunk while they fit in MAX_CHARS. A longer
     one is split on blocks, then sentences, then words. There is no overlap:
     each piece repeats its headings instead.
  4. Nothing is dropped for being short.
  5. Text published at several URLs is kept once. The other URLs are recorded in
     url_aliases, so citations and evals can accept any of them. Identical text
     under different titles is kept, because the title is what tells it apart.
"""

import hashlib
import re
from collections import Counter
from dataclasses import asdict, dataclass, field

from .scrapers.base_scraper import ScrapedPage
from .scrapers.html_extract import Section

MAX_CHARS = 1400            # body size, excluding the breadcrumb
BOILERPLATE_MIN_PAGES = 5
MIN_SHARED_CHUNKS = 3

_ABBREV = r"(?<!\bt\.ex\.)(?<!\bbl\.a\.)(?<!\bm\.m\.)(?<!\bca\.)(?<!\bdvs\.)(?<!\bkl\.)"
_SENTENCE_RE = re.compile(rf"(?<=[.!?]){_ABBREV}\s+(?=[A-ZÅÄÖ0-9\"”–-])")


@dataclass
class Chunk:
    vector_id: str
    text: str                    # breadcrumb + body: what is embedded and shown
    source: str
    category: str
    url: str
    title: str
    section: str
    chunk_index: int
    total_chunks: int
    content_hash: str
    language: str = "sv"
    last_updated: str = ""
    url_aliases: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def split_sentences(text: str) -> list[str]:
    return [p.strip() for p in _SENTENCE_RE.split(text) if p.strip()]


def _units(block: str, limit: int):
    """Yield (separator, text) units of one block, none longer than the limit."""
    if len(block) <= limit:
        yield "\n", block
        return
    sep = "\n"
    for sentence in split_sentences(block):
        for part in [sentence] if len(sentence) <= limit else sentence.split():
            yield sep, part
            sep = " "


def _split(blocks: list[str], limit: int) -> list[str]:
    pieces: list[str] = []
    for block in blocks:
        for sep, unit in _units(block, limit):
            if pieces and len(pieces[-1]) + len(sep) + len(unit) <= limit:
                pieces[-1] += sep + unit
            else:
                pieces.append(unit)
    return pieces


def _pack(sections: list[Section]) -> list[tuple[list[str], str]]:
    """Pack sections into (heading path, body) pairs."""
    packed: list[tuple[list[str], list[tuple[str, str]]]] = []
    for section in sections:
        path = section.heading_path
        label = " > ".join(path[1:]) + ":\n" if path[1:] else ""
        for piece in _split(section.blocks, MAX_CHARS - len(label)):
            if packed and packed[-1][0][:1] == path[:1]:
                parts = packed[-1][1]
                used = sum(len(lb) + len(p) + 1 for lb, p in parts)
                if used + len(label) + len(piece) <= MAX_CHARS:
                    packed[-1] = (path[:1], [*parts, (label, piece)])
                    continue
            packed.append((path, [(label, piece)]))
    # A chunk with a single part already names its subsection in the breadcrumb.
    return [(path, parts[0][1] if len(parts) == 1 else "\n".join(lb + p for lb, p in parts))
            for path, parts in packed]


def chunk_page(page: ScrapedPage, skip: set[str] | None = None) -> list[Chunk]:
    skip = skip or set()
    packed = _pack([s for s in page.sections if section_key(s) not in skip])
    bodies = {" > ".join([page.title, *path]) + "\n" + body: path for path, body in packed}

    chunks = []
    for i, (text, path) in enumerate(bodies.items()):
        # Based on the text, not its position: editing one section leaves the
        # IDs of all other chunks on the page unchanged.
        raw_id = f"{page.url}\n{text}"
        chunks.append(Chunk(
            vector_id=hashlib.sha256(raw_id.encode()).hexdigest()[:40],
            text=text,
            source=page.source,
            category=page.category,
            url=page.url,
            title=page.title,
            section=" > ".join(path),
            chunk_index=i,
            total_chunks=len(bodies),
            content_hash=page.content_hash,
            language=page.language,
            last_updated=page.last_updated,
            url_aliases=list(page.url_aliases),
        ))
    return chunks


def section_key(section: Section) -> str:
    return " > ".join(section.heading_path) + "\n" + section.text


def _untitled(chunk: Chunk) -> str:
    return chunk.section + "\n" + chunk.text.split("\n", 1)[1]


def merge_copies(per_page: list[list[Chunk]]) -> list[Chunk]:
    """
    Merge a chunk into an earlier one when the full text is identical, or when
    both pages are versions of one article (half the smaller page is shared).
    """
    by_text: dict[str, Chunk] = {}
    by_body: dict[str, dict[int, Chunk]] = {}
    kept: list[Chunk] = []
    for i, chunks in enumerate(per_page):
        shared = Counter(j for c in chunks for j in by_body.get(_untitled(c), {}))
        versions = {j for j, n in shared.items()
                    if n >= MIN_SHARED_CHUNKS and n * 2 >= min(len(chunks), len(per_page[j]))}
        for chunk in chunks:
            owners = by_body.setdefault(_untitled(chunk), {})
            original = by_text.get(chunk.text) or next(
                (c for j, c in owners.items() if j in versions), None)
            if original is None:
                original = by_text[chunk.text] = chunk
                kept.append(chunk)
            else:
                for url in [chunk.url, *chunk.url_aliases]:
                    if url != original.url and url not in original.url_aliases:
                        original.url_aliases.append(url)
            owners[i] = original
    return kept


def chunk_pages(pages: list[ScrapedPage]) -> list[Chunk]:
    page_counts = Counter(k for p in pages for k in {section_key(s) for s in p.sections})
    boilerplate = {k for k, n in page_counts.items() if n >= BOILERPLATE_MIN_PAGES}
    emitted: set[str] = set()
    per_page: list[list[Chunk]] = []
    for page in pages:
        per_page.append(chunk_page(page, skip=boilerplate & emitted))
        emitted |= boilerplate & {section_key(s) for s in page.sections}
    return merge_copies(per_page)
