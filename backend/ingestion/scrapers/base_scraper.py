"""
Base scraper: polite fetching with retries, an on-disk HTML cache, and an
account of every URL that was not kept.

Raw HTML is cached so extraction and chunking can be changed and re-run without
fetching the site again.
"""

import gzip
import hashlib
import logging
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from .html_extract import Section, extract_sections, parse_html

logger = logging.getLogger(__name__)

RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_RETRY_AFTER = 120   # seconds


@dataclass
class ScrapedPage:
    url: str
    title: str
    source: str
    category: str
    sections: list[Section] = field(default_factory=list)
    language: str = "sv"
    last_updated: str = ""              # date stated by the publisher
    url_aliases: list[str] = field(default_factory=list)
    scraped_at: str = ""
    content: str = ""
    content_hash: str = ""
    word_count: int = 0

    def __post_init__(self):
        if self.sections:
            parts = []
            for s in self.sections:
                parts.append("\n".join([" > ".join(s.heading_path), s.text]).strip())
            self.content = "\n\n".join(parts)
        self.content_hash = hashlib.sha256(
            f"{self.title}\n{self.content}".encode()).hexdigest()
        self.word_count = len(self.content.split())
        if not self.scraped_at:
            self.scraped_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def is_useful(self) -> bool:
        return self.word_count >= 20     # short FAQ answers are real content


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, requests.exceptions.HTTPError):
        return exc.response is not None and exc.response.status_code in RETRY_STATUS
    return isinstance(exc, (
        requests.exceptions.ConnectionError,
        requests.exceptions.Timeout,
        requests.exceptions.ChunkedEncodingError,
    ))


_backoff = wait_exponential(multiplier=1, min=2, max=30)


def _wait(state) -> float:
    exc = state.outcome.exception()
    resp = getattr(exc, "response", None)
    header = resp.headers.get("Retry-After", "") if resp is not None else ""
    if header.isdigit():
        return min(int(header), MAX_RETRY_AFTER)
    return _backoff(state)


class BaseScraper:
    SOURCE = "unknown"
    BASE_URL = ""
    REQUEST_DELAY = 2.0     # 1177.se answers 429 to about one request in five at 1.5
    REQUEST_TIMEOUT = 15

    HEADERS = {
        "User-Agent": (
            "HalsaVeda-Research-Bot/2.0 "
            "(portfolio RAG project; contact: halsaveda@gmail.com)"
        ),
        "Accept-Language": "sv-SE,sv;q=0.9",
    }

    INCLUDE_PATH_PREFIXES: list[str] = []
    # Whole path segments. Substring matching would also reject real articles:
    # "/sok" is inside "/soka-vard/", "/press" inside "/pressar/".
    EXCLUDE_SEGMENTS: set[str] = {
        "search", "sok", "logga-in", "login", "globalassets", "siteassets",
        "om-1177", "om-webbplatsen", "kontakt", "press", "nyheter",
    }
    EXCLUDE_SUFFIXES = (".pdf", ".jpg", ".png", ".gif", ".svg", ".zip")

    def __init__(self, cache_dir: Optional[Path] = None, refresh: bool = False):
        self.session = requests.Session()
        self.session.headers.update(self.HEADERS)
        self.cache_dir = Path(cache_dir) / self.SOURCE if cache_dir else None
        self.refresh = refresh
        self.outcomes: Counter = Counter()
        self.dropped: list[dict] = []

    # -- URLs ------------------------------------------------------------- #

    def normalise_url(self, url: str) -> str:
        parsed = urlparse(url.strip())
        path = parsed.path or "/"
        if not path.endswith("/") and "." not in path.rsplit("/", 1)[-1]:
            path += "/"
        return parsed._replace(path=path, query="", fragment="").geturl()

    def is_allowed(self, url: str) -> bool:
        parsed = urlparse(url)
        if parsed.netloc != urlparse(self.BASE_URL).netloc:
            return False
        path = parsed.path.lower()
        if not any(path.startswith(p) for p in self.INCLUDE_PATH_PREFIXES):
            return False
        if path.endswith(self.EXCLUDE_SUFFIXES):
            return False
        return not self.EXCLUDE_SEGMENTS.intersection(path.strip("/").split("/"))

    # -- HTTP ------------------------------------------------------------- #

    @retry(
        retry=retry_if_exception(_is_retryable),
        stop=stop_after_attempt(5),
        wait=_wait,
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )
    def _get(self, url: str) -> requests.Response:
        resp = self.session.get(url, timeout=self.REQUEST_TIMEOUT)
        resp.raise_for_status()
        return resp

    def _cache_path(self, url: str) -> Optional[Path]:
        if not self.cache_dir:
            return None
        return self.cache_dir / (hashlib.sha256(url.encode()).hexdigest()[:32] + ".html.gz")

    def fetch_html(self, url: str) -> tuple[bytes, str]:
        """Return (html, final URL after redirects). Raises on failure."""
        path = self._cache_path(url)
        if path and path.exists() and not self.refresh:
            final, _, html = gzip.decompress(path.read_bytes()).partition(b"\n")
            return html, final.decode()
        resp = self._get(url)
        final_url = self.normalise_url(resp.url)
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(gzip.compress(final_url.encode() + b"\n" + resp.content))
            tmp.replace(path)
        time.sleep(self.REQUEST_DELAY)
        return resp.content, final_url

    # -- Extraction ------------------------------------------------------- #

    def reject_reason(self, soup: BeautifulSoup) -> Optional[str]:
        return None

    def extract_content(self, soup: BeautifulSoup, url: str) -> Optional[ScrapedPage]:
        container = soup.find("main") or soup.find("article")
        if not container:
            return None
        title, sections = extract_sections(container)
        if not sections:
            return None
        return ScrapedPage(
            url=url, title=title, sections=sections, source=self.SOURCE,
            category=urlparse(url).path.strip("/").split("/")[0] or "general",
        )

    def discover_urls(self) -> list[str]:
        raise NotImplementedError

    # -- Main loop -------------------------------------------------------- #

    def _drop(self, url: str, reason: str) -> None:
        self.outcomes[reason] += 1
        self.dropped.append({"url": url, "reason": reason})

    def scrape_all(self, limit: Optional[int] = None,
                   urls: Optional[list[str]] = None) -> list[ScrapedPage]:
        if urls is None:
            urls = self.discover_urls()
        urls = list(dict.fromkeys(self.normalise_url(u) for u in urls))
        if limit:
            urls = urls[:limit]
        logger.info("[%s] %d URLs to scrape", self.SOURCE, len(urls))

        pages: list[ScrapedPage] = []
        by_url: dict[str, ScrapedPage] = {}
        by_hash: dict[str, ScrapedPage] = {}

        for i, url in enumerate(urls, 1):
            if i % 50 == 0 or i == len(urls):
                dropped = {k: n for k, n in self.outcomes.items() if k != "kept"}
                logger.info("[%s] page %d of %d, so far kept=%d dropped=%s",
                            self.SOURCE, i, len(urls), len(pages), dropped)
            try:
                html, final_url = self.fetch_html(url)
            except requests.exceptions.HTTPError as e:
                self._drop(url, f"http_{e.response.status_code}")
                continue
            except requests.exceptions.RequestException as e:
                logger.error("Failed %s: %s", url, e)
                self._drop(url, "network_error")
                continue

            if final_url in by_url:
                if url != final_url:
                    by_url[final_url].url_aliases.append(url)
                self._drop(url, "alias_redirect")
                continue

            soup = parse_html(html)
            reason = self.reject_reason(soup)
            if reason:
                self._drop(url, reason)
                continue
            page = self.extract_content(soup, final_url)
            if page is None:
                self._drop(url, "no_content")
                continue
            if not page.is_useful:
                self._drop(url, "too_short")
                continue

            aliases = [url] if url != final_url else []
            original = by_hash.get(page.content_hash)
            if original:
                # Same article published under two sections. Keep one copy but
                # remember the other address: evals must accept either.
                original.url_aliases.extend([final_url, *aliases])
                self._drop(url, "alias_duplicate")
                continue

            page.url_aliases = aliases
            by_url[final_url] = by_hash[page.content_hash] = page
            pages.append(page)
            self.outcomes["kept"] += 1

        return pages
