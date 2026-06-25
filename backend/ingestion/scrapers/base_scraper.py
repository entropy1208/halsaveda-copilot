"""
Base scraper with production-grade retry, rate limiting, and content extraction.
All source-specific scrapers inherit from this.
"""

import hashlib
import logging
import time
from dataclasses import dataclass, field, asdict
from typing import Optional
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
    before_sleep_log,
)

logger = logging.getLogger(__name__)


@dataclass
class ScrapedPage:
    url: str
    title: str
    content: str                  # clean flat text for embedding
    source: str                   # "1177" | "folkhalsomyndigheten" | "lakemedelverket"
    category: str                 # top-level path segment
    language: str = "sv"
    content_hash: str = ""        # sha256 of content — used for dedup & idempotent upsert
    scraped_at: str = ""
    word_count: int = 0

    def __post_init__(self):
        self.content_hash = hashlib.sha256(self.content.encode()).hexdigest()
        self.word_count = len(self.content.split())
        if not self.scraped_at:
            self.scraped_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def is_useful(self) -> bool:
        """Reject stub pages and nav-only pages."""
        return self.word_count >= 80


RETRY_EXCEPTIONS = (
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.ChunkedEncodingError,
)


class BaseScraper:
    SOURCE = "unknown"
    BASE_URL = ""

    # Tune per-source. 1177 is sensitive to fast crawling.
    REQUEST_DELAY = 1.5      # seconds between requests
    REQUEST_TIMEOUT = 15     # seconds per request

    HEADERS = {
        "User-Agent": (
            "HälsaVeda-Research-Bot/1.0 "
            "(portfolio RAG project; contact: halsaveda@gmail.com)"
        ),
        "Accept-Language": "sv-SE,sv;q=0.9",
    }

    # Subclasses override these
    INCLUDE_PATH_PREFIXES: list[str] = []
    EXCLUDE_PATH_FRAGMENTS: list[str] = [
        "/search", "/sok", "/logga-in", "/login",
        "/globalassets/", "/siteassets/",
        ".pdf", ".jpg", ".png", ".gif", ".svg", ".zip",
        "/om-1177/", "/om-webbplatsen/",
        "/kontakt", "/press", "/nyheter/",
    ]

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update(self.HEADERS)
        self._seen_urls: set[str] = set()
        self._seen_hashes: set[str] = set()

    # ------------------------------------------------------------------ #
    #  URL helpers                                                         #
    # ------------------------------------------------------------------ #

    def normalise_url(self, url: str) -> str:
        """Strip query strings and fragments; ensure trailing slash for paths."""
        parsed = urlparse(url)
        # Drop query + fragment
        clean = parsed._replace(query="", fragment="").geturl()
        # Ensure trailing slash on path-only URLs (avoids 301 redirect overhead)
        if not parsed.path.endswith("/") and "." not in parsed.path.split("/")[-1]:
            clean = clean.rstrip("/") + "/"
        return clean

    def is_allowed(self, url: str) -> bool:
        if not url.startswith(self.BASE_URL):
            return False
        path = urlparse(url).path.lower()
        if not any(path.startswith(p) for p in self.INCLUDE_PATH_PREFIXES):
            return False
        if any(frag in path for frag in self.EXCLUDE_PATH_FRAGMENTS):
            return False
        return True

    # ------------------------------------------------------------------ #
    #  HTTP                                                                #
    # ------------------------------------------------------------------ #

    @retry(
        retry=retry_if_exception_type(RETRY_EXCEPTIONS),
        stop=stop_after_attempt(4),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )
    def _get(self, url: str) -> requests.Response:
        resp = self.session.get(url, timeout=self.REQUEST_TIMEOUT)
        resp.raise_for_status()
        return resp

    def fetch(self, url: str) -> Optional[BeautifulSoup]:
        try:
            resp = self._get(url)
            return BeautifulSoup(resp.content, "html.parser")
        except requests.exceptions.HTTPError as e:
            if e.response.status_code in (404, 410):
                logger.debug("Skip %s — %s", url, e)
            else:
                logger.warning("HTTP error %s — %s", url, e)
        except Exception as e:
            logger.error("Failed fetching %s — %s", url, e)
        return None

    # ------------------------------------------------------------------ #
    #  Content extraction — override in subclass if site differs          #
    # ------------------------------------------------------------------ #

    def extract_content(self, soup: BeautifulSoup, url: str) -> Optional[ScrapedPage]:
        """
        Default extractor: grabs <main> or <article>, strips nav/footer,
        collects headings + paragraphs + lists in reading order.
        """
        title_tag = soup.find("h1")
        title = title_tag.get_text(" ", strip=True) if title_tag else ""

        container = (
            soup.find("main")
            or soup.find("article")
            or soup.find("div", {"id": "content"})
            or soup.find("div", {"class": lambda c: c and "content" in c})
        )
        if not container:
            return None

        # Nuke known noise blocks
        for noise in container.find_all(
            ["nav", "footer", "aside", "script", "style",
             "form", "button", "noscript"]
        ):
            noise.decompose()
        for noise in container.find_all(
            True,
            {"class": lambda c: c and any(
                x in " ".join(c) for x in
                ["breadcrumb", "cookie", "banner", "footer",
                 "sidebar", "share", "related", "feedback", "print"]
            )}
        ):
            noise.decompose()

        parts = []
        for el in container.find_all(
            ["h1", "h2", "h3", "h4", "p", "li"]
        ):
            text = el.get_text(" ", strip=True)
            if text and len(text) > 20:
                parts.append(text)

        content = " ".join(parts)
        if not content.strip():
            return None

        path = urlparse(url).path.strip("/").split("/")
        category = path[0] if path else "general"

        return ScrapedPage(
            url=url,
            title=title,
            content=content,
            source=self.SOURCE,
            category=category,
        )

    # ------------------------------------------------------------------ #
    #  URL discovery — override with sitemap logic in subclass            #
    # ------------------------------------------------------------------ #

    def discover_urls(self) -> list[str]:
        raise NotImplementedError

    # ------------------------------------------------------------------ #
    #  Main scrape loop                                                    #
    # ------------------------------------------------------------------ #

    def scrape_all(self, limit: Optional[int] = None) -> list[ScrapedPage]:
        logger.info("[%s] Discovering URLs…", self.SOURCE)
        urls = self.discover_urls()
        logger.info("[%s] %d URLs to scrape", self.SOURCE, len(urls))

        if limit:
            urls = urls[:limit]

        results: list[ScrapedPage] = []

        for i, url in enumerate(urls, 1):
            url = self.normalise_url(url)
            if url in self._seen_urls:
                continue
            self._seen_urls.add(url)

            logger.info("[%s] [%d/%d] %s", self.SOURCE, i, len(urls), url)

            soup = self.fetch(url)
            if not soup:
                time.sleep(self.REQUEST_DELAY)
                continue

            page = self.extract_content(soup, url)
            if not page or not page.is_useful:
                logger.debug("Skip %s — too short or empty", url)
                time.sleep(self.REQUEST_DELAY)
                continue

            # Content-level dedup (same article on multiple URLs)
            if page.content_hash in self._seen_hashes:
                logger.debug("Skip %s — duplicate content", url)
                time.sleep(self.REQUEST_DELAY)
                continue
            self._seen_hashes.add(page.content_hash)

            results.append(page)
            time.sleep(self.REQUEST_DELAY)

        logger.info("[%s] Done. %d pages scraped.", self.SOURCE, len(results))
        return results
