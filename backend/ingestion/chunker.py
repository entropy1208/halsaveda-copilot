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
"""

import hashlib
import re
from collections import Counter
from dataclasses import asdict, dataclass, field

from .scrapers.base_scraper import ScrapedPage
from .scrapers.html_extract import Section

MAX_CHARS = 1400            # body size, excluding the breadcrumb
BOILERPLATE_MIN_PAGES = 5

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
    out: list[tuple[list[str], str]] = []
    for section in sections:
        top, sub = section.heading_path[:1], section.heading_path[1:]
        label = " > ".join(sub) + ":\n" if sub else ""
        for piece in _split(section.blocks, MAX_CHARS - len(label)):
            piece = label + piece
            if out and out[-1][0][:1] == top and len(out[-1][1]) + 1 + len(piece) <= MAX_CHARS:
                out[-1] = (top, out[-1][1] + "\n" + piece)
            else:
                out.append((section.heading_path, piece))
    return out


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
            url_aliases=page.url_aliases,
        ))
    return chunks


def section_key(section: Section) -> str:
    return " > ".join(section.heading_path) + "\n" + section.text


def chunk_pages(pages: list[ScrapedPage]) -> list[Chunk]:
    page_counts = Counter(k for p in pages for k in {section_key(s) for s in p.sections})
    boilerplate = {k for k, n in page_counts.items() if n >= BOILERPLATE_MIN_PAGES}
    emitted: set[str] = set()
    chunks: list[Chunk] = []
    for page in pages:
        chunks.extend(chunk_page(page, skip=boilerplate & emitted))
        emitted |= boilerplate & {section_key(s) for s in page.sections}
    return chunks
