"""
1177.se scraper.

Strategy:
  1. Parse sitemap index → individual sitemaps → all URLs
  2. Filter to patient-facing content sections
  3. Skip region-specific duplicates (same article under /stockholm/ etc.)
  4. Use improved_scraper content extraction logic, hardened further
"""

import logging
import time
import xml.etree.ElementTree as ET
from typing import Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from .base_scraper import BaseScraper, ScrapedPage

logger = logging.getLogger(__name__)

NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"

# 1177 has a HUGE sitemap including regional variants.
# We only want national (non-region-prefixed) content.
NATIONAL_SECTIONS = [
    "/sjukdomar--besvar/",
    "/barn--gravid/",
    "/liv--halsa/",
    "/behandling--hjalpmedel/",
    "/hitta-vard/",
]

# Regional path prefixes — skip these to avoid 20x duplicate content
REGION_PREFIXES = [
    "/blekinge/", "/dalarna/", "/gavleborg/", "/gotland/",
    "/halland/", "/jamtland-harjedalen/", "/jonkoping/",
    "/kalmar/", "/kronoberg/", "/norrbotten/", "/orebro/",
    "/ostergotland/", "/skane/", "/sodermanland/", "/stockholm/",
    "/Uppsala/", "/varmland/", "/vasterbotten/",
    "/vasternorrland/", "/vastmanland/", "/vastra-gotaland/",
]


class Scraper1177(BaseScraper):
    SOURCE = "1177"
    BASE_URL = "https://www.1177.se"
    REQUEST_DELAY = 1.5    # be polite; 1177 has rate limiting

    INCLUDE_PATH_PREFIXES = NATIONAL_SECTIONS
    EXCLUDE_PATH_FRAGMENTS = BaseScraper.EXCLUDE_PATH_FRAGMENTS + [
        "/om-1177/", "/om-webbplatsen/", "/e-tjanster/",
        "/hitta-vard/",          # directory pages, not articles
    ]

    def _parse_sitemap(self, url: str) -> list[str]:
        """Recursively parse sitemap / sitemap-index."""
        try:
            resp = self.session.get(url, timeout=15)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
        except Exception as e:
            logger.warning("Sitemap error %s — %s", url, e)
            return []

        # Sitemap index?
        child_sitemaps = root.findall(f"{NS}sitemap")
        if child_sitemaps:
            all_urls: list[str] = []
            for sm in child_sitemaps:
                loc = sm.findtext(f"{NS}loc")
                if loc:
                    logger.info("  Sub-sitemap: %s", loc)
                    all_urls.extend(self._parse_sitemap(loc))
                    time.sleep(0.3)
            return all_urls

        # Regular sitemap — collect <loc>
        return [
            u.text for u in root.findall(f".//{NS}loc")
            if u.text
        ]

    def _is_regional(self, url: str) -> bool:
        path = urlparse(url).path.lower()
        return any(path.startswith(r) for r in REGION_PREFIXES)

    def discover_urls(self) -> list[str]:
        logger.info("Fetching 1177 sitemap index…")
        raw = self._parse_sitemap(f"{self.BASE_URL}/sitemap.xml")
        logger.info("Raw sitemap URLs: %d", len(raw))

        filtered = []
        for url in raw:
            if self._is_regional(url):
                continue
            if not self.is_allowed(url):
                continue
            filtered.append(url)

        logger.info("After filter: %d national content URLs", len(filtered))
        return filtered

    def extract_content(self, soup: BeautifulSoup, url: str) -> Optional[ScrapedPage]:
        """
        1177 uses a clean article layout. Main content lives in <main>.
        Strip the shared footer / "related articles" block.
        """
        title_tag = soup.find("h1")
        title = title_tag.get_text(" ", strip=True) if title_tag else ""

        # Soft-404 detection — 1177 serves "page not found" with HTTP 200
        SOFT_404_MARKERS = [
            "Sidan hittades inte",
            "Sidan kan ha tagits bort",
        ]
        page_text = soup.get_text(" ", strip=True)
        if any(marker in page_text for marker in SOFT_404_MARKERS):
            return None   # skip — not real content

        main = soup.find("main")
        if not main:
            return None

        # Remove noise
        for noise_cls in [
            "c-article-footer", "c-related", "c-feedback",
            "c-breadcrumb", "c-page-header__meta", "c-share",
            "c-article-aside", "c-cookie",
        ]:
            for tag in main.find_all(class_=noise_cls):
                tag.decompose()
        for tag in main.find_all(["nav", "footer", "script", "style", "noscript"]):
            tag.decompose()

        parts = []
        prev = None
        for el in main.find_all(["h1", "h2", "h3", "h4", "p", "li"]):
            text = el.get_text(" ", strip=True)
            if text and len(text) > 15 and text != prev:
                parts.append(text)
                prev = text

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
