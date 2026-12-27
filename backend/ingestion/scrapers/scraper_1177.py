"""1177.se scraper: national, patient-facing articles from the sitemap."""

import logging
import re
import time
import xml.etree.ElementTree as ET
from collections import Counter
from typing import Optional
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from .base_scraper import BaseScraper, ScrapedPage

logger = logging.getLogger(__name__)

NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"

# The six sections in the site's main menu, checked 2026-12-26. Requiring the
# prefix also excludes region-specific pages.
SECTIONS = [
    "/liv--halsa/",
    "/barn--gravid/",
    "/olyckor--skador/",
    "/sjukdomar--besvar/",
    "/undersokning-behandling/",
    "/sa-fungerar-varden/",
]

SOFT_404_MARKERS = ("sidan hittades inte", "sidan kan ha tagits bort")
MODIFIED_RE = re.compile(r'"dateModified":\s*"(\d{4}-\d{2}-\d{2})')


class Scraper1177(BaseScraper):
    SOURCE = "1177"
    BASE_URL = "https://www.1177.se"
    INCLUDE_PATH_PREFIXES = SECTIONS

    def _parse_sitemap(self, url: str) -> list[str]:
        """
        Failures raise. A sitemap that cannot be read means a silently smaller
        corpus, which is worse than a stopped run.
        """
        root = ET.fromstring(self._get(url).content)
        children = [e.text.strip() for e in root.findall(f"{NS}sitemap/{NS}loc") if e.text]
        if children:
            urls: list[str] = []
            for child in children:
                if "healthunit" in child:      # clinic directory, not articles
                    continue
                time.sleep(self.REQUEST_DELAY / 4)
                found = self._parse_sitemap(child)
                logger.info("  %s: %d URLs", child, len(found))
                urls.extend(found)
            return urls
        return [e.text.strip() for e in root.findall(f"{NS}url/{NS}loc") if e.text]

    def discover_urls(self) -> list[str]:
        raw = [self.normalise_url(u) for u in self._parse_sitemap(f"{self.BASE_URL}/sitemap.xml")]
        kept = list(dict.fromkeys(u for u in raw if self.is_allowed(u)))
        per_section = Counter("/" + urlparse(u).path.split("/")[1] + "/" for u in kept)
        for section in SECTIONS:
            n = per_section[section]
            log = logger.info if n else logger.error
            log("  %-28s %5d URLs", section, n)
        empty = [s for s in SECTIONS if not per_section[s]]
        if empty:
            raise RuntimeError(
                f"No URLs for {empty}. The site has probably renamed a section; "
                "update SECTIONS before scraping.")
        rejected = Counter(
            "/" + urlparse(u).path.split("/")[1] + "/" for u in set(raw) - set(kept))
        logger.info("  Largest rejected path prefixes: %s", rejected.most_common(12))
        return kept

    def reject_reason(self, soup: BeautifulSoup) -> Optional[str]:
        main = soup.find("main")
        if not main:
            return "no_main"
        head = " ".join(h.get_text(" ", strip=True) for h in main.find_all(["h1", "h2"])[:2])
        if any(m in head.lower() for m in SOFT_404_MARKERS):
            return "soft_404"
        for h in main.find_all("h2"):
            if h.get_text(" ", strip=True).startswith("Innehåll - "):
                return "index_page"            # section landing page, only links
        return None

    def extract_content(self, soup: BeautifulSoup, url: str) -> Optional[ScrapedPage]:
        page = super().extract_content(soup, url)
        if page:
            # From the JSON-LD metadata, the same date the page footer shows.
            scripts = " ".join(s.string or "" for s in soup.find_all("script"))
            match = MODIFIED_RE.search(scripts)
            page.last_updated = match.group(1) if match else ""
        return page
