"""Parsing, chunking, URL filter, fetching and audit tests. No network."""

import json
import sys

import pytest
import requests

from ingestion import run_scraper, scraper
from ingestion.audit import lost_in_chunking, lost_in_parsing, squash
from ingestion.chunker import MAX_CHARS, chunk_page, chunk_pages, split_sentences
from ingestion.html_extract import Section, parse_html, skipped_text
from ingestion.scraper import SECTIONS, ScrapedPage, Scraper, is_allowed, parse_page

URL = "https://www.1177.se/barn--gravid/guide/"
FILLER = "Detta är en vanlig mening som fyller ut texten. " * 6


def article(body, title="Smittguide"):
    # The metadata and footer markup are copied from real 1177.se pages.
    return f"""<html><head><script type="application/ld+json">{{"inLanguage":"sv",
      "dateModified":"2026-12-16T00:00:00+01:00"}}</script></head>
      <body><h1>Välj region:</h1><main>
      <nav><h2>Hitta på sidan</h2><ul><li>Röda hund</li></ul></nav>
      <h1>{title}</h1><p>{FILLER}</p>{body}
      <h2>Tipsa &amp; dela artikeln</h2><ul><li>Kopiera länk</li></ul>
      <div><span class="c-articlefooter__key">Senast uppdaterad<!-- -->:</span></div>
      <div><span class="c-articlefooter__value">2026-12-16</span></div>
      <h2>Mer på 1177.se</h2><h3>Annan artikel</h3><p>Reklamtext.</p>
    </main></body></html>""".encode()


DISEASES = "".join(
    f"<h2>{name}</h2><div><p>{FILLER}</p><h3>Symtom</h3><ul><li>feber</li></ul>"
    f"<h3>Ska barnet stanna hemma?</h3><p>Ja, i minst {days} dagar.</p></div>"
    for name, days in [("Mässling", "fyra"), ("Röda hund", "sju"), ("Kikhosta", "fem")])


def extract(html, url=URL):
    return parse_page(parse_html(html), url)


def make_page(sections, title="T", url=URL):
    return ScrapedPage(url=url, title=title, source="1177", category="x", sections=sections)


# -- extraction

def test_short_headings_and_items_survive():
    page = extract(article(DISEASES))
    assert ["Röda hund", "Symtom"] in [s.heading_path for s in page.sections]
    assert "- feber" in page.content


def test_furniture_is_removed_and_date_captured():
    page = extract(article(DISEASES))
    for text in ("Kopiera länk", "Reklamtext", "Hitta på sidan", "Välj region"):
        assert text not in page.content
    assert page.title == "Smittguide"
    assert page.last_updated == "2026-12-16"


def test_links_to_support_organisations_are_kept():
    page = extract(article("<h2>Mer på andra webbplatser</h2><p>Föreningen ger stöd.</p>"))
    assert "Föreningen ger stöd." in page.content


def test_fact_boxes_are_kept_and_do_not_capture_the_text_after_them():
    # Regression: the box on stopping a severe bleeding was dropped.
    page = extract(article("<h2>Blödning</h2><p>Före.</p>"
                           "<aside><h2>Stor blödning</h2><p>Ring 112.</p></aside><p>Efter.</p>"))
    got = [(s.heading_path, s.blocks) for s in page.sections if s.heading_path]
    assert got == [(["Blödning"], ["Före."]), (["Stor blödning"], ["Ring 112."]),
                   (["Blödning"], ["Efter."])]


def test_text_inside_a_form_is_kept_but_its_controls_are_not():
    # Regression: 1177 wraps a jellyfish warning ("Sök vård genast") in a <form>.
    page = extract(article("<h2>A</h2><form><p>Sök vård genast.</p><button>Skicka</button>"
                           "<select><option>Skåne</option></select></form>"))
    assert "Sök vård genast." in page.content
    assert "Skicka" not in page.content and "Skåne" not in page.content


def test_headings_without_text_are_kept():
    page = extract(article("<h2>Kamma</h2><h3>Steg ett</h3><p>Börja.</p><h3>Steg två</h3>"
                           "<h2>Sen</h2><p>Klart.</p>"))
    got = [(s.heading_path, s.blocks) for s in page.sections if s.heading_path]
    assert got == [(["Kamma", "Steg ett"], ["Börja."]), (["Kamma"], ["Steg två"]),
                   (["Sen"], ["Klart."])]


def test_everything_left_out_is_reported_with_its_rule():
    html = article("<h2>A</h2><p>x</p><button>Visa mer</button>")
    skipped = skipped_text(parse_html(html).find("main"))
    assert ("<button>", "Visa mer") in skipped
    assert ("Mer på 1177.se", "Reklamtext.") in skipped


def test_nested_lists_are_not_duplicated():
    page = extract(article("<h2>A</h2><ul><li>yttre<ul><li>inre punkt</li></ul></li></ul>"))
    assert page.content.count("inre punkt") == 1


def test_links_keep_punctuation_tight():
    page = extract(article("<h2>A</h2><p>Läs om <a href='#'>vaccin</a>.</p>"))
    assert "Läs om vaccin." in page.content


# -- chunking

def test_every_rule_carries_its_own_disease_only():
    chunks = chunk_page(extract(article(DISEASES)))
    for name, days in [("Mässling", "fyra"), ("Röda hund", "sju"), ("Kikhosta", "fem")]:
        hits = [c for c in chunks if f"minst {days} dagar" in c.text]
        assert len(hits) == 1
        assert name in hits[0].text.split("\n")[0]
        assert not any(o in hits[0].text for o in {"Mässling", "Röda hund", "Kikhosta"} - {name})


@pytest.mark.parametrize("words_per_sentence", [1, 12, 5000],
                         ids=["short_sentences", "normal_sentences", "no_sentences"])
def test_size_limit_is_hard_and_every_word_survives_once(words_per_sentence):
    words = [f"Ord{i}" + ("." if (i + 1) % words_per_sentence == 0 else "") for i in range(3000)]
    chunks = chunk_page(make_page([Section(["Rubrik", "Under"], [" ".join(words)])]))
    bodies = [c.text.split("\n", 1)[1] for c in chunks]
    assert all(len(b) <= MAX_CHARS for b in bodies)
    assert all(c.text.startswith("T > Rubrik > Under\n") for c in chunks)
    assert " ".join(bodies).split() == words


def test_short_sections_are_kept():
    chunks = chunk_page(make_page([Section(["A"], ["Ring 112."]), Section(["B"], ["Vila."])]))
    assert [c.text for c in chunks] == ["T > A\nRing 112.", "T > B\nVila."]


def test_editing_one_section_only_changes_that_id():
    before = [Section([h], [h * 5]) for h in "ABC"]
    after = [Section(["A"], ["nytt"]), *before[1:]]
    old = {c.vector_id for c in chunk_page(make_page(before))}
    new = {c.vector_id for c in chunk_page(make_page(after))}
    assert len(old & new) == 2


def test_text_repeated_on_one_page_is_kept_once():
    s = [Section(["A"], ["x"]), Section(["B"], ["y"]), Section(["A"], ["x"])]
    assert [c.text for c in chunk_page(make_page(s))] == ["T > A\nx", "T > B\ny"]


def test_subsections_are_labelled_only_when_they_share_a_chunk():
    small = [Section(["A", "Ett"], ["x"]), Section(["A", "Två"], ["y"])]
    assert [c.text for c in chunk_page(make_page(small))] == ["T > A\nEtt:\nx\nTvå:\ny"]
    alone = [Section(["A", "Ett"], ["x"])]
    assert [c.text for c in chunk_page(make_page(alone))] == ["T > A > Ett\nx"]


def test_versions_of_one_article_are_merged_with_aliases():
    shared = [Section([h], [h * 9]) for h in "ABCD"]
    one = make_page([*shared, Section(["E"], ["bara här"])], title="Guide", url=URL + "1/")
    two = make_page([*shared, Section(["E"], ["annat"])], title="Guide, bebis", url=URL + "2/")
    chunks = chunk_pages([one, two])
    assert len(chunks) == 6
    assert sum(c.url_aliases == [URL + "2/"] for c in chunks) == 4
    assert {"Guide > E\nbara här", "Guide, bebis > E\nannat"} <= {c.text for c in chunks}


def test_same_sentence_about_different_things_is_kept():
    def exam(name):
        return make_page([Section(["Om"], [f"Om {name}."]), Section(["Efter"], ["Du mår bra."])],
                         title=name, url=f"{URL}{name}/")
    chunks = chunk_pages([exam("Röntgen"), exam("Ultraljud")])
    assert len(chunks) == 4 and not any(c.url_aliases for c in chunks)


def test_standard_sections_stay_on_every_page():
    # Regression: "När får jag svar?" was removed from the HDL cholesterol page
    # because other blood tests use the same words.
    pages = [make_page([Section(["Om"], [f"unik {i}"]), Section(["När får jag svar?"], ["samma"])],
                       title=f"Prov {i}", url=f"{URL}{i}/") for i in range(8)]
    texts = [c.text for c in chunk_pages(pages)]
    assert all(f"Prov {i} > När får jag svar?\nsamma" in texts for i in range(8))


def test_sentence_split_respects_abbreviations():
    assert split_sentences("Du kan t.ex. Alvedon ta. Vila sedan.") == [
        "Du kan t.ex. Alvedon ta.", "Vila sedan."]


# -- audit

def test_audit_finds_text_missing_from_the_parser_or_the_chunks():
    html = article("<h2>A</h2><p>Viktigt.</p>")
    page = extract(html)
    main = parse_html(html).find("main")
    _, unexplained = lost_in_parsing(main, squash(page.title + page.content))
    assert not unexplained
    main = parse_html(html).find("main")
    _, unexplained = lost_in_parsing(main, squash(page.content.replace("Viktigt.", "")))
    assert "Viktigt." in unexplained

    chunks = [c.to_dict() for c in chunk_page(page)]
    assert lost_in_chunking([page.to_dict()], chunks) == []
    assert lost_in_chunking([page.to_dict()], chunks[:1]) == [(URL, "Viktigt.")]


# -- URL filter and discovery

@pytest.mark.parametrize("path,ok", [
    ("/sa-fungerar-varden/att-valja-vardmottagning/", True),
    ("/olyckor--skador/brannskador/", True),
    ("/undersokning-behandling/vaccinationer/", True),
    ("/sjukdomar--besvar/x/soka-vard/", True),      # contains "/sok"
    ("/hitta-vard/", False),
    ("/stockholm/liv--halsa/x/", False),
    ("/liv--halsa/kontakt/", False),
])
def test_url_filter(path, ok):
    assert is_allowed("https://www.1177.se" + path) is ok


def test_missing_section_stops_the_run(monkeypatch):
    s = Scraper()
    monkeypatch.setattr(s, "_parse_sitemap",
                        lambda url: [f"https://www.1177.se{p}a/" for p in SECTIONS[:-1]])
    with pytest.raises(RuntimeError, match="sa-fungerar-varden"):
        s.discover_urls()


# -- fetching

def response(status=200, body=b"", url=URL, headers=None):
    r = requests.Response()
    r.status_code, r._content, r.url = status, body, url
    r.headers.update(headers or {})
    return r


def test_rate_limited_request_is_retried(monkeypatch, tmp_path):
    s = Scraper(cache_dir=tmp_path)
    monkeypatch.setattr(scraper, "REQUEST_DELAY", 0)
    replies = [response(429, headers={"Retry-After": "0"}), response(body=b"ok")]
    monkeypatch.setattr(s.session, "get", lambda *a, **k: replies.pop(0))
    assert s.fetch_html(URL) == (b"ok", URL)
    assert s.fetch_html(URL) == (b"ok", URL)      # second read comes from the cache


def test_aliases_and_drops_are_recorded(monkeypatch):
    s = Scraper()
    other = "https://www.1177.se/liv--halsa/kopia/"
    moved = "https://www.1177.se/liv--halsa/flyttad/"
    html = article(DISEASES)
    index = article("<h2>Innehåll - Barn</h2>")
    bodies = {URL: (html, URL), other: (html, other), moved: (html, URL),
              URL + "i/": (index, URL + "i/")}
    monkeypatch.setattr(s, "fetch_html", lambda u: bodies[u])
    pages = s.scrape_all(list(bodies))
    assert len(pages) == 1
    assert set(pages[0].url_aliases) == {other, moved}
    assert s.outcomes == {"kept": 1, "alias_duplicate": 1, "alias_redirect": 1, "index_page": 1}


def test_dry_run_and_failed_run_leave_output_alone(monkeypatch, tmp_path):
    (tmp_path / "chunks.jsonl").write_text("old corpus")
    monkeypatch.setattr(run_scraper, "DATA", tmp_path)
    monkeypatch.setattr(Scraper, "discover_urls", lambda self: [URL])
    monkeypatch.setattr(sys, "argv", ["x", "--dry-run"])
    run_scraper.main()

    def fail(self, url):
        raise requests.exceptions.ConnectionError
    monkeypatch.setattr(Scraper, "fetch_html", fail)
    monkeypatch.setattr(sys, "argv", ["x"])
    with pytest.raises(SystemExit):
        run_scraper.main()
    assert (tmp_path / "chunks.jsonl").read_text() == "old corpus"


def test_trial_run_writes_embedder_fields_to_trial_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(run_scraper, "DATA", tmp_path)
    monkeypatch.setattr(Scraper, "fetch_html", lambda self, u: (article(DISEASES), u))
    monkeypatch.setattr(sys, "argv", ["x", "--urls", URL])
    run_scraper.main()
    chunk = json.loads((tmp_path / "trial/chunks.jsonl").read_text().splitlines()[0])
    assert {"vector_id", "text", "source", "category", "url", "title", "chunk_index",
            "total_chunks", "content_hash", "language"} <= set(chunk)
    assert not (tmp_path / "chunks.jsonl").exists()
