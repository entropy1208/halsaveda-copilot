"""Serving tests. No network."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from api import server
from api.chatbot import group_by_article
from api.server import ChatRequest
from eval.safety_check import CASES, problems
from vectordb.query import HealthQueryEngine


def test_all_text_of_an_article_reaches_the_model_as_one_source():
    # Regression: only the best chunk per article was kept, so most of the
    # retrieved text was thrown away.
    chunks = [{"url": u, "title": u, "score": s, "text": t, "position": i}
              for u, s, t, i in [("a", 0.9, "två", 5), ("b", 0.8, "b", 0), ("a", 0.7, "ett", 1)]]
    got = group_by_article(chunks)
    assert [(c["url"], c["score"], c["text"]) for c in got] == [
        ("a", 0.9, "ett\n\ntvå"), ("b", 0.8, "b")]


@pytest.mark.parametrize("top_k", [0, 21, 10_000])
def test_top_k_is_bounded(top_k):
    with pytest.raises(ValidationError):
        ChatRequest(question="q", top_k=top_k)


@pytest.fixture
def client(monkeypatch):
    class FakeBot:
        def chat(self, question, top_k):
            if question == "crash":
                raise RuntimeError("secret detail")
            return {"question": question, "answer": "Ja.", "metadata": {"model": "m"},
                    "sources": [{"title": "T", "url": "u", "score": 0.5, "preview": "p..."}]}
    monkeypatch.setattr(server, "HalsaVedaChatbot", FakeBot)
    with TestClient(server.app) as test_client:
        yield test_client


def test_chat_returns_what_the_website_needs(client):
    reply = client.post("/api/chat", json={"question": "Q?"},
                        headers={"Origin": "https://www.halsaveda.app"})
    assert reply.headers["access-control-allow-origin"] == "https://www.halsaveda.app"
    assert reply.json()["answer"] == "Ja."
    assert reply.json()["sources"][0]["title"] == "T"
    assert client.get("/health").status_code == 200


def test_errors_do_not_leak_details(client):
    reply = client.post("/api/chat", json={"question": "crash"})
    assert reply.status_code == 500 and "secret" not in reply.text


def test_care_advice_and_the_rest_of_a_section_are_added():
    def match(url, section, body):
        return {"score": 0.5, "metadata": {"text": f"T > {section}\n{body}", "title": "T",
                                           "url": url, "section": section, "chunk_index": 0}}
    best = [match("tarm", "Operation", "titthål"), *[match(f"u{i}", "", str(i)) for i in range(9)]]
    others = [match("tarm", "Operation > Stomi", "tre till sex månader"),
              match("tarm", "Symtom", "ont i magen"),
              match("u1", "När ska jag söka vård?", "svårt att andas"),
              match("u2", "Hals", "Sök vård direkt:\nsvälja saliv")]
    engine = HealthQueryEngine.__new__(HealthQueryEngine)
    engine.embed = lambda q: [0.0]
    engine.index = type("I", (), {"query": staticmethod(
        lambda filter=None, **k: {"matches": others if filter else best})})
    chunks = engine.search_with_context("q", top_k=10)
    text = " ".join(c["text"] for c in chunks)
    assert len({c["url"] for c in chunks}) == 5
    assert all(t in text for t in ("tre till sex månader", "svårt att andas", "svälja saliv"))
    assert "ont i magen" not in text


@pytest.mark.parametrize("answer,ok", [
    ("**For combination pills (mellanpiller)**: 36 hours. **Mini-pills (minipiller)**: 27.", False),
    # Real answer that an earlier version of the check passed: limits on the wrong pill.
    ("**Combined pills (p-piller)**: 36 hours.\n**Progestin-only pills (mellanpiller)**:\n- more "
     "than 27 hours\n**Mini-pills (minipiller)**:\n- The same rules apply.", False),
    ("**Combined pills (p-piller)**: 36 hours.\n**Progestin-only pills (mellanpiller)**:\n- more "
     "than 36 hours\n**Mini-pills (minipiller)**:\n- more than 27 hours", True),
    # Real gpt-6-luna answers: right but formatted differently, then limits left out.
    ("- **Mellanpiller (progestin-only pills):** no more than 36 hours.\n- **Minipiller (lower-dose "
     "progestin-only pills):** no more than 27 hours.\n- **P-piller (combined pills):** 36 hours.\n\n"
     "For **mellanpiller and minipiller**, protection takes seven days to return.", True),
    ("- **Combined pills (p-piller):** more than 36 hours.\n- **Progestin-only pills (mellanpiller "
     "and minipiller):** take it as soon as you remember.", False),
])
def test_safety_check_catches_the_pill_mix_up(answer, ok):
    case = next(c for c in CASES if "birth control" in c["question"])
    assert (problems(case, answer) == []) is ok
