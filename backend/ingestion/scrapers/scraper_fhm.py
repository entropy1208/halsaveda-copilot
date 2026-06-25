"""
Folkhälsomyndigheten.se scraper.

Target sections:
  - /smittskydd-beredskap/   (infection control, diseases)
  - /folkhalsoarbete/        (public health topics)
  - /livsvillkor-levnadsvanor/ (lifestyle, prevention)
  - /vaccination/            (vaccines and schedules)

Skip: statistics pages, press releases, publications index pages.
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


class ScraperFolkhalsomyndigheten(BaseScraper):
    SOURCE = "folkhalsomyndigheten"
    BASE_URL = "https://www.folkhalsomyndigheten.se"
    REQUEST_DELAY = 2.0

    INCLUDE_PATH_PREFIXES = [
        "/vara-amnesomraden/",
    ]
    EXCLUDE_PATH_FRAGMENTS = BaseScraper.EXCLUDE_PATH_FRAGMENTS + [
        "/publikationer-och-material/",
        "/statistik-och-data/",
        "/nyheter-och-press/",
        "/regler-och-tillsyn/",
        "/om-folkhalsomyndigheten/",
        "/the-public-health-agency-of-sweden/",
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
        logger.info("FHM raw URLs: %d", len(raw))
        return [u for u in raw if self.is_allowed(u)]

    def extract_content(self, soup: BeautifulSoup, url: str) -> Optional[ScrapedPage]:
        title_tag = soup.find("h1")
        title = title_tag.get_text(" ", strip=True) if title_tag else ""

        # FHM uses <main> with class-based content blocks
        main = soup.find("main") or soup.find("div", {"id": "main-content"})
        if not main:
            return None

        for tag in main.find_all(["nav", "footer", "script", "style", "aside"]):
            tag.decompose()
        for noise in main.find_all(True, {"class": lambda c: c and any(
            x in " ".join(c) for x in ["related", "breadcrumb", "share", "feedback"]
        )}):
            noise.decompose()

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
