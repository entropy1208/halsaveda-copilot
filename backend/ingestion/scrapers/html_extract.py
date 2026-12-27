"""
Structure-preserving HTML extraction.

Turns an article into Sections, each carrying its full heading path. Flat text
is not enough: 1177's childhood-illness guide repeats the heading
"Ska barnet stanna hemma?" under every disease, and only the parent heading
says which disease the rule belongs to.

No length filter is applied. The previous extractor dropped every element of
15 characters or fewer, which removed headings such as "Röda hund" (rubella).
"""

import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, NavigableString, Tag

HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
SKIP_TAGS = {
    "nav", "footer", "script", "style", "noscript", "form",
    "button", "svg", "dialog", "template", "iframe", "input", "select",
}
INLINE_TAGS = {
    "a", "abbr", "b", "bdi", "br", "cite", "code", "em", "i", "mark", "q",
    "s", "small", "span", "strong", "sub", "sup", "time", "u", "wbr",
}

# Page furniture that sits inside <main>. A heading that matches starts a
# section to discard, up to the next heading of the same or higher level.
FURNITURE_HEADINGS = {
    "tipsa & dela artikeln", "mer på 1177.se", "aktuella artiklar",
    "hitta på sidan", "skriv ut", "vad vill du skriva ut?",
}


@dataclass
class Section:
    heading_path: list[str]            # below the page title, e.g. ["Röda hund", "Symtom"]
    blocks: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(self.blocks)


def clean_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text.replace("\xa0", " ").replace("\xad", "")).strip()
    return re.sub(r"\s+([.,;:!?)])", r"\1", text)


class _Walker:
    def __init__(self) -> None:
        self.title = ""
        self.sections: list[Section] = [Section([])]
        self._stack: list[tuple[int, str]] = []
        self._skip_level: int | None = None
        self._skip_reason = ""
        self._inline: list[str] = []
        self.skipped: list[tuple[str, str]] = []      # (reason, text), for the audit

    def _emit(self, text: str, prefix: str = "") -> None:
        text = clean_text(text)
        if not text:
            return
        if self._skip_level is None:
            self.sections[-1].blocks.append(prefix + text)
        else:
            self.skipped.append((self._skip_reason, text))

    def _flush(self, prefix: str = "") -> None:
        if self._inline:
            self._emit("".join(self._inline), prefix)
            self._inline = []

    def _heading(self, level: int, text: str) -> None:
        if not text:
            return
        if self._skip_level is not None:
            if level > self._skip_level:
                self.skipped.append((self._skip_reason, text))
                return
            self._skip_level = None
        if text.lower() in FURNITURE_HEADINGS:
            self._skip_level = level
            self._skip_reason = text
            self.skipped.append((text, text))
            return
        if level == 1 and not self.title:
            self.title = text
            return
        while self._stack and self._stack[-1][0] >= level:
            self._stack.pop()
        self._stack.append((level, text))
        self.sections.append(Section([t for _, t in self._stack]))

    def walk(self, node: Tag, prefix: str = "") -> None:
        for child in node.children:
            if isinstance(child, NavigableString):
                if type(child) is NavigableString:      # not a comment
                    self._inline.append(str(child))
                continue
            name = child.name
            if name in SKIP_TAGS:
                if name not in {"script", "style", "noscript", "template", "svg"}:
                    text = clean_text(child.get_text(" "))
                    if text:
                        self.skipped.append((f"<{name}>", text))
                continue
            if name == "aside":
                self._aside(child, prefix)
            elif name == "br":
                self._inline.append(" ")
            elif name in INLINE_TAGS:
                self.walk_inline(child, prefix)
            elif name in HEADINGS:
                self._flush(prefix)
                self._heading(HEADINGS[name], clean_text(child.get_text(" ")))
            elif name == "li":
                self._flush(prefix)
                self.walk(child, "- ")
                self._flush("- ")
            elif name == "tr":
                self._flush(prefix)
                cells = [clean_text(c.get_text(" ")) for c in child.find_all(["td", "th"])]
                self._emit(" | ".join(c for c in cells if c))
            else:
                self._flush(prefix)
                self.walk(child, prefix)
                self._flush(prefix)

    def _aside(self, node: Tag, prefix: str) -> None:
        """
        Fact boxes hold real content: on 1177 one tells you how to stop a severe
        bleeding. Their headings apply only inside the box, so the text after it
        goes back to the heading it had before.
        """
        self._flush(prefix)
        if self._skip_level is not None:
            self.skipped.append((self._skip_reason, clean_text(node.get_text(" "))))
            return
        before = list(self._stack)
        self.walk(node, prefix)
        self._flush(prefix)
        self._skip_level = None
        if self._stack != before:
            self._stack = before
            self.sections.append(Section([t for _, t in before]))

    def walk_inline(self, node: Tag, prefix: str) -> None:
        # Some CMS markup nests block elements inside <a> or <span>.
        if node.find(list(HEADINGS) + ["p", "li", "div", "tr"]):
            self._flush(prefix)
            self.walk(node, prefix)
            self._flush(prefix)
        else:
            self._inline.append(node.get_text())


def extract_sections(container: Tag) -> tuple[str, list[Section]]:
    """Return (page title, non-empty sections in reading order)."""
    walker = _Walker()
    walker.walk(container)
    walker._flush()
    sections = []
    for section, following in zip(walker.sections, [*walker.sections[1:], Section([])]):
        path = section.heading_path
        if section.blocks:
            sections.append(section)
        elif path and following.heading_path[:len(path)] != path:
            # A heading with nothing below it, such as the caption of a picture step.
            sections.append(Section(path[:-1], [path[-1]]))
    return walker.title, sections


def skipped_text(container: Tag) -> list[tuple[str, str]]:
    """What extract_sections leaves out, with the rule responsible."""
    walker = _Walker()
    walker.walk(container)
    walker._flush()
    return walker.skipped


def parse_html(html: bytes | str) -> BeautifulSoup:
    return BeautifulSoup(html, "lxml")
