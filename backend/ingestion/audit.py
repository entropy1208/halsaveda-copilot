"""
Read-only checks on data/, run after a scrape: python -m ingestion.audit

If data/baseline-v1/ exists, pages missing from the new corpus are matched by
content, which separates articles that moved from articles that are gone.
"""

import gzip
import json
import re
from collections import Counter, defaultdict

from .run_scraper import DATA
from .scrapers.html_extract import clean_text, parse_html, skipped_text

GOLDEN = DATA.parent / "eval" / "golden_set.jsonl"


def load(path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def shingles(text: str, n: int = 6) -> set[tuple[str, ...]]:
    words = re.findall(r"\w+", text.lower())
    return set(zip(*(words[i:] for i in range(n))))


def short(url: str) -> str:
    return url.replace("https://www.1177.se", "")


def squash(text: str) -> str:
    return "".join(re.findall(r"\w+", text.lower()))


def check_chunks(pages: list[dict], chunks: list[dict]) -> None:
    """Every sentence the parser found must be in some chunk of that page."""
    text = defaultdict(str)
    for c in chunks:
        body = squash(c["text"])
        for url in [c["url"], *c["url_aliases"]]:
            text[url] += body
    lost = [(p["url"], b) for p in pages for s in p["sections"] for b in s["blocks"]
            if squash(b)[:200] not in text[p["url"]]]
    print(f"text lost between parser and chunks: {len(lost)} blocks")
    for url, block in lost[:5]:
        print("  ", short(url), "|", block[:80])


def check_parser(pages: list[dict]) -> None:
    """Text inside <main> of the cached HTML that the parser did not keep."""
    kept = {p["url"]: squash(p["title"] + p["content"]) for p in pages}
    by_rule, unexplained = defaultdict(Counter), Counter()
    examples, pages_hit = {}, defaultdict(set)
    for file in (DATA / "raw" / "1177").glob("*.html.gz"):
        url, _, html = gzip.decompress(file.read_bytes()).partition(b"\n")
        url = url.decode()
        main = parse_html(html).find("main")
        if url not in kept or not main:
            continue
        lost = [(r, t) for r, t in skipped_text(main) if r != "<nav>" and squash(t) not in kept[url]]
        for rule, text in lost:
            by_rule[rule][text] += 1
            pages_hit[rule].add(url)
            examples.setdefault(text, url)
        known = kept[url] + squash("".join(t for _, t in skipped_text(main)))
        for tag in main.find_all(["script", "style", "noscript", "template", "svg"]):
            tag.decompose()
        for text in {clean_text(t) for t in main.stripped_strings}:
            if squash(text) not in known:
                unexplained[text] += 1
                examples.setdefault(text, url)
    print(f"text missing with no rule to explain it: {len(unexplained)}")
    for t, n in unexplained.most_common(15):
        print(f"  {n:>5}  {t[:90]!r}  {short(examples[t])}")
    print("text left out on purpose, by rule:")
    for rule in sorted(by_rule, key=lambda r: -len(pages_hit[r])):
        texts = by_rule[rule]
        print(f"  {rule!r}: {len(pages_hit[rule])} pages, {len(texts)} different texts")
        if rule.startswith("<") and rule != "<footer>":
            for t, n in texts.most_common(40):      # tags are where real content can hide
                print(f"      {n:>5}  {t[:90]!r}  {short(examples[t]).split('/')[-2]}")
            continue
        for t, n in texts.most_common(4):
            print(f"      {n:>5}  {t[:90]!r}")
        for t in sorted(texts, key=len, reverse=True)[:2]:
            print(f"      longest  {len(t)} chars {t[:110]!r}\n               {short(examples[t])}")


def main() -> None:
    pages, chunks = load(DATA / "scraped_pages.jsonl"), load(DATA / "chunks.jsonl")
    reasons = {d["url"]: d["reason"] for d in load(DATA / "dropped_urls.jsonl")}
    have = {u for r in [*pages, *chunks] for u in [r["url"], *r["url_aliases"]]}

    dates = sorted(p["last_updated"] for p in pages if p["last_updated"])
    print(f"pages {len(pages)}, chunks {len(chunks)}")
    print(f"dated {len(dates)}/{len(pages)}", f"oldest {dates[0]}, newest {dates[-1]}" if dates else "")
    for p in [p for p in pages if not p["last_updated"]][:5]:
        print("  no date:", short(p["url"]))

    check_chunks(pages, chunks)
    check_parser(pages)

    print("chunks with aliases:", sum(bool(c["url_aliases"]) for c in chunks))
    copies = defaultdict(list)
    for c in chunks:
        copies[c["text"].split("\n", 1)[1]].append(c)
    copies = sorted((v for v in copies.values() if len(v) > 1), key=len, reverse=True)
    print("same body, different title:", sum(len(v) - 1 for v in copies))
    for v in copies[:8]:
        print(f"  x{len(v)}", " || ".join(c["text"].split("\n")[0][:70] for c in v[:2]))

    golden = load(GOLDEN)
    missing = [g["expected_url"] for g in golden if g["expected_url"] not in have]
    print(f"golden set: {len(golden) - len(missing)}/{len(golden)} articles present", *map(short, missing))

    baseline = DATA / "baseline-v1" / "scraped_pages.jsonl"
    if not baseline.exists():
        return
    gone = [p for p in load(baseline) if p["url"] not in have]
    print(f"baseline pages not found by URL: {len(gone)}",
          dict(Counter(reasons.get(p["url"], "not in sitemap") for p in gone)))
    index = defaultdict(set)
    for i, p in enumerate(pages):
        for s in shingles(p["content"]):
            index[s].add(i)
    for old in gone:
        if old["url"] in reasons:
            continue
        old_shingles = shingles(old["content"])
        hits = Counter(i for s in old_shingles for i in index.get(s, ()))
        best, n = hits.most_common(1)[0] if hits else (None, 0)
        share = n / max(1, len(old_shingles))
        where = short(pages[best]["url"]) if best is not None and share >= 0.2 else "-"
        print(f"  {share:4.0%} {old['word_count']:>5}w {short(old['url'])}\n         -> {where}")


if __name__ == "__main__":
    main()
