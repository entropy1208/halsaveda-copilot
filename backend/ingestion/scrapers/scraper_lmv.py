"""
Läkemedelsverket.se (Medical Products Agency) scraper.

Target: patient-facing drug information and safety notices.
  - /privatperson/        (consumer drug info)
  - /alla-nyheter/        (safety alerts — filtered)
  
Skip: regulatory/approval documents, company-facing content,
      detailed scientific monographs.
"""

import logging
import time
import xml.etree.ElementTree as ET
from typing import Optional
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from .base_scraper import BaseScraper, ScrapedPage

logger = logging.getLogger(__name__)
NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


class ScraperLakemedelverket(BaseScraper):
    SOURCE = "lakemedelverket"
    BASE_URL = "https://www.lakemedelsverket.se"
    REQUEST_DELAY = 2.0

    INCLUDE_PATH_PREFIXES = [
        "/privatperson/",
    ]
    EXCLUDE_PATH_FRAGMENTS = BaseScraper.EXCLUDE_PATH_FRAGMENTS + [
        "/foretag/", "/alla-nyheter/",
        "/om-lakemedelsverket/", "/press/",
        "/blanketter/", "/publicerat/",
    ]

    def _parse_sitemap(self, url: str) -> list[str]:
        try:
            resp = self.session.get(url, timeout=15)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
        except Exception as e:
            logger.warning("Sitemap error %s — %s", url, e)
            return []

        children = root.findall(f"{NS}sitemap")
        if children:
            urls: list[str] = []
            for sm in children:
                loc = sm.findtext(f"{NS}loc")
                if loc:
                    urls.extend(self._parse_sitemap(loc))
                    time.sleep(0.3)
            return urls

        return [u.text for u in root.findall(f".//{NS}loc") if u.text]

    def discover_urls(self) -> list[str]:
        raw = self._parse_sitemap(f"{self.BASE_URL}/sitemap.xml")
        logger.info("LMV raw URLs: %d", len(raw))
        return [u for u in raw if self.is_allowed(u)]

    def extract_content(self, soup: BeautifulSoup, url: str) -> Optional[ScrapedPage]:
        title_tag = soup.find("h1")
        title = title_tag.get_text(" ", strip=True) if title_tag else ""

        main = soup.find("main") or soup.find("div", {"class": "article-body"})
        if not main:
            return None

        for tag in main.find_all(["nav", "footer", "script", "style", "aside"]):
            tag.decompose()

        parts = []
        for el in main.find_all(["h1", "h2", "h3", "h4", "p", "li"]):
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
