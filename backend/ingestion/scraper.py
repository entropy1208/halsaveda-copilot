"""
1177.se scraper: finds the patient-facing articles in the sitemap and downloads
them politely.

Raw HTML is cached, so parsing and chunking can change without fetching the site
again. Every URL that is not kept is recorded with the reason.
"""

import gzip
import hashlib
import logging
import re
import time
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from tenacity import before_sleep_log, retry, retry_if_exception, stop_after_attempt, wait_exponential

from .html_extract import Section, extract_sections, parse_html

logger = logging.getLogger(__name__)

SOURCE = "1177"
BASE_URL = "https://www.1177.se"

# The six sections in the site's main menu, checked 2026-12-26. Requiring the
# prefix also excludes region-specific pages.
SECTIONS = (
    "/liv--halsa/",
    "/barn--gravid/",
    "/olyckor--skador/",
    "/sjukdomar--besvar/",
    "/undersokning-behandling/",
    "/sa-fungerar-varden/",
)
# Whole path segments. Substring matching would also reject real articles:
# "/sok" is inside "/soka-vard/", "/press" inside "/pressar/".
EXCLUDED_SEGMENTS = {
    "search", "sok", "logga-in", "login", "globalassets", "siteassets",
    "om-1177", "om-webbplatsen", "kontakt", "press", "nyheter",
}
EXCLUDED_SUFFIXES = (".pdf", ".jpg", ".png", ".gif", ".svg", ".zip")

HEADERS = {
    "User-Agent": "HalsaVeda-Research-Bot/2.0 (portfolio RAG project; contact: halsaveda@gmail.com)",
    "Accept-Language": "sv-SE,sv;q=0.9",
}
REQUEST_DELAY = 2.0         # seconds. At 1.5, about one request in five gets a 429
REQUEST_TIMEOUT = 15
MAX_RETRY_AFTER = 120
RETRY_STATUS = {429, 500, 502, 503, 504}

MIN_WORDS = 20              # short FAQ answers are real content
NOT_FOUND_MARKERS = ("sidan hittades inte", "sidan kan ha tagits bort")
SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
MODIFIED_RE = re.compile(r'"dateModified":\s*"(\d{4}-\d{2}-\d{2})')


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
    content: str = field(init=False)
    content_hash: str = field(init=False)
    word_count: int = field(init=False)

    def __post_init__(self):
        self.content = "\n\n".join(
            f"{' > '.join(s.heading_path)}\n{s.text}".strip() for s in self.sections)
        self.content_hash = hashlib.sha256(f"{self.title}\n{self.content}".encode()).hexdigest()
        self.word_count = len(self.content.split())
        self.scraped_at = self.scraped_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def to_dict(self) -> dict:
        return asdict(self)


# -- URLs

def normalise_url(url: str) -> str:
    parsed = urlparse(url.strip())
    path = parsed.path or "/"
    if not path.endswith("/") and "." not in path.rsplit("/", 1)[-1]:
        path += "/"
    return parsed._replace(path=path, query="", fragment="").geturl()


def is_allowed(url: str) -> bool:
    parsed = urlparse(url)
    path = parsed.path.lower()
    return (parsed.netloc == urlparse(BASE_URL).netloc
            and path.startswith(SECTIONS)
            and not path.endswith(EXCLUDED_SUFFIXES)
            and not EXCLUDED_SEGMENTS.intersection(path.strip("/").split("/")))


def site_section(url: str) -> str:
    return "/" + urlparse(url).path.split("/")[1] + "/"


# -- Parsing

def reject_reason(soup: BeautifulSoup) -> str | None:
    main = soup.find("main")
    if not main:
        return "no_main"
    top = " ".join(h.get_text(" ", strip=True) for h in main.find_all(["h1", "h2"])[:2]).lower()
    if any(marker in top for marker in NOT_FOUND_MARKERS):
        return "soft_404"
    if any(h.get_text(" ", strip=True).startswith("Innehåll - ") for h in main.find_all("h2")):
        return "index_page"            # section landing page, only links
    return None


def parse_page(soup: BeautifulSoup, url: str) -> ScrapedPage | None:
    title, sections = extract_sections(soup.find("main"))
    if not sections:
        return None
    # From the JSON-LD metadata, the same date the page footer shows.
    scripts = " ".join(s.string or "" for s in soup.find_all("script"))
    modified = MODIFIED_RE.search(scripts)
    return ScrapedPage(url=url, title=title, sections=sections, source=SOURCE,
                       category=site_section(url).strip("/"),
                       last_updated=modified.group(1) if modified else "")


# -- Fetching

def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, requests.exceptions.HTTPError):
        return exc.response is not None and exc.response.status_code in RETRY_STATUS
    return isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.Timeout,
                            requests.exceptions.ChunkedEncodingError))


_backoff = wait_exponential(multiplier=1, min=2, max=30)


def _wait(state) -> float:
    """Wait as long as the server asks, otherwise back off exponentially."""
    response = getattr(state.outcome.exception(), "response", None)
    header = response.headers.get("Retry-After", "") if response is not None else ""
    return min(int(header), MAX_RETRY_AFTER) if header.isdigit() else _backoff(state)


class Scraper:
    def __init__(self, cache_dir: Path | None = None, refresh: bool = False):
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.cache_dir = Path(cache_dir) / SOURCE if cache_dir else None
        self.refresh = refresh
        self.outcomes: Counter = Counter()
        self.dropped: list[dict] = []

    @retry(retry=retry_if_exception(_is_retryable), stop=stop_after_attempt(5), wait=_wait,
           before_sleep=before_sleep_log(logger, logging.WARNING), reraise=True)
    def _get(self, url: str) -> requests.Response:
        response = self.session.get(url, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        return response

    def _cache_path(self, url: str) -> Path | None:
        if not self.cache_dir:
            return None
        return self.cache_dir / (hashlib.sha256(url.encode()).hexdigest()[:32] + ".html.gz")

    def is_cached(self, url: str) -> bool:
        path = self._cache_path(normalise_url(url))
        return path is not None and path.exists()

    def fetch_html(self, url: str) -> tuple[bytes, str]:
        """Return (html, final URL after redirects). Raises on failure."""
        path = self._cache_path(url)
        if path and path.exists() and not self.refresh:
            final_url, _, html = gzip.decompress(path.read_bytes()).partition(b"\n")
            return html, final_url.decode()
        response = self._get(url)
        final_url = normalise_url(response.url)
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(gzip.compress(final_url.encode() + b"\n" + response.content))
            tmp.replace(path)
        time.sleep(REQUEST_DELAY)
        return response.content, final_url

    def _parse_sitemap(self, url: str) -> list[str]:
        """
        Failures raise. A sitemap that cannot be read means a silently smaller
        corpus, which is worse than a stopped run.
        """
        root = ET.fromstring(self._get(url).content)
        urls = [e.text.strip() for e in root.findall(f"{SITEMAP_NS}url/{SITEMAP_NS}loc") if e.text]
        for child in root.findall(f"{SITEMAP_NS}sitemap/{SITEMAP_NS}loc"):
            if child.text and "healthunit" not in child.text:      # clinic directory, not articles
                time.sleep(REQUEST_DELAY / 4)
                urls += self._parse_sitemap(child.text.strip())
        return urls

    def discover_urls(self) -> list[str]:
        found = [normalise_url(u) for u in self._parse_sitemap(f"{BASE_URL}/sitemap.xml")]
        urls = list(dict.fromkeys(u for u in found if is_allowed(u)))
        per_section = Counter(map(site_section, urls))
        for section in SECTIONS:
            logger.info("  %-28s %5d URLs", section, per_section[section])
        empty = [s for s in SECTIONS if not per_section[s]]
        if empty:
            raise RuntimeError(f"No URLs for {empty}. The site has probably renamed a section; "
                               "update SECTIONS before scraping.")
        return urls

    def _drop(self, url: str, reason: str) -> None:
        self.outcomes[reason] += 1
        self.dropped.append({"url": url, "reason": reason})

    def scrape_all(self, urls: list[str], limit: int | None = None) -> list[ScrapedPage]:
        urls = list(dict.fromkeys(map(normalise_url, urls)))[:limit]
        logger.info("%d URLs to scrape", len(urls))

        pages: list[ScrapedPage] = []
        by_url: dict[str, ScrapedPage] = {}
        by_hash: dict[str, ScrapedPage] = {}

        for i, url in enumerate(urls, 1):
            if i % 50 == 0 or i == len(urls):
                logger.info("Page %d of %d, kept %d, dropped %d",
                            i, len(urls), len(pages), len(self.dropped))
            try:
                html, final_url = self.fetch_html(url)
            except requests.exceptions.HTTPError as e:
                self._drop(url, f"http_{e.response.status_code}")
                continue
            except requests.exceptions.RequestException as e:
                logger.error("Failed %s: %s", url, e)
                self._drop(url, "network_error")
                continue

            aliases = [url] if url != final_url else []
            if final_url in by_url:
                by_url[final_url].url_aliases.extend(aliases)
                self._drop(url, "alias_redirect")
                continue

            soup = parse_html(html)
            reason = reject_reason(soup)
            page = None if reason else parse_page(soup, final_url)
            if page is None:
                self._drop(url, reason or "no_content")
            elif page.word_count < MIN_WORDS:
                self._drop(url, "too_short")
            elif original := by_hash.get(page.content_hash):
                # One article published under two sections. Keep one copy but
                # remember the other address: evaluations must accept either.
                original.url_aliases.extend([final_url, *aliases])
                self._drop(url, "alias_duplicate")
            else:
                page.url_aliases = aliases
                by_url[final_url] = by_hash[page.content_hash] = page
                pages.append(page)
                self.outcomes["kept"] += 1

        return pages
