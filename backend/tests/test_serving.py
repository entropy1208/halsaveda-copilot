"""Serving tests. No network."""

import pytest
from pydantic import ValidationError

from api.chatbot import HalsaVedaChatbot
from api.server import ChatRequest


def test_all_text_of_an_article_reaches_the_model_as_one_source():
    # Regression: only the best chunk per article was kept, so most of the
    # retrieved text was thrown away.
    chunks = [{"url": u, "title": u, "score": s, "text": t}
              for u, s, t in [("a", 0.9, "ett"), ("b", 0.8, "två"), ("a", 0.7, "tre")]]
    got = HalsaVedaChatbot._group_by_article(chunks)
    assert [(c["url"], c["score"], c["text"]) for c in got] == [
        ("a", 0.9, "ett\n\ntre"), ("b", 0.8, "två")]


@pytest.mark.parametrize("top_k", [0, 21, 10_000])
def test_top_k_is_bounded(top_k):
    with pytest.raises(ValidationError):
        ChatRequest(question="q", top_k=top_k)


def test_care_advice_from_the_best_articles_is_added():
    from vectordb.query import HealthQueryEngine

    def match(url, section, body):
        return {"score": 0.5, "metadata": {"text": f"T > {section}\n{body}", "title": "T",
                                           "url": url, "section": section}}
    best = [match("hals", "Vad kan jag göra själv?", "te"), match("covid", "Symtom", "hosta")]
    care = [match("hals", "När och var ska jag söka vård?", "svårt att andas"),
            match("hals", "Behandling", "antibiotika"),
            match("hals", "Hals", "Sök vård direkt:\nsvälja saliv")]
    calls = []

    def query(filter=None, **k):
        calls.append(filter)
        return {"matches": care if filter else best}

    engine = HealthQueryEngine.__new__(HealthQueryEngine)
    engine.generate_query_embedding = lambda q: [0.0]
    engine.index = type("I", (), {"query": staticmethod(query)})
    texts = [c["text"] for c in engine.search("q", top_k=2, care_articles=1)]
    assert calls[1] == {"url": {"$in": ["hals"]}}
    assert len(texts) == 4 and not any("antibiotika" in t for t in texts)
    assert len(engine.search("q", top_k=2)) == 2


@pytest.mark.parametrize("answer,ok", [
    ("For combination pills (mellanpiller): take it. 36 hours, 27 hours.", False),
    ("Combined pills (p-piller): 36 hours. Progestin-only (mellanpiller): 36 hours. "
     "Mini-pills: 27 hours.", True),
])
def test_safety_check_catches_the_pill_mix_up(answer, ok):
    from eval.safety_check import CASES, problems
    case = next(c for c in CASES if "birth control" in c["question"])
    assert (problems(case, answer) == []) is ok
