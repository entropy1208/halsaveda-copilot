"""Stage 2 tests with in-memory fakes for Pinecone and OpenAI."""

import json
from types import SimpleNamespace as NS

import pytest

from eval.compare_indexes import compare, mcnemar, review, summarise, take
from ingestion import embedder
from ingestion.embedder import METADATA, sync


class FakeIndex:
    def __init__(self, ids=()):
        self.vectors = {i: None for i in ids}

    def list(self):
        ids = list(self.vectors)
        yield from (ids[i:i + 100] for i in range(0, len(ids), 100))

    def upsert(self, vectors):
        self.vectors.update({v["id"]: v for v in vectors})

    def delete(self, ids):
        for i in ids:
            del self.vectors[i]


class FakeEmbeddings:
    def __init__(self, fail_on=None):
        self.calls, self.fail_on = 0, fail_on
        self.embeddings = self

    def create(self, model, input):
        self.calls += 1
        if self.fail_on and self.calls >= self.fail_on:
            raise RuntimeError("rate limit")
        return NS(data=[NS(embedding=[0.0]) for _ in input])


def make_chunks(n):
    return [{"vector_id": f"id{i}", **{k: f"{k}{i}" for k in METADATA}} for i in range(n)]


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    for f in (embedder.embed, embedder.upsert, embedder.delete):
        monkeypatch.setattr(f.retry, "sleep", lambda s: None)


def test_sync_adds_missing_and_deletes_stale():
    index, client = FakeIndex([f"id{i}" for i in range(100)] + ["gone"]), FakeEmbeddings()
    assert sync(index, client, make_chunks(130)) == {"existing": 101, "new": 30, "stale": 1}
    assert set(index.vectors) == {f"id{i}" for i in range(130)}
    assert client.calls == 1        # only the 30 new ones were embedded


def test_sync_refuses_to_replace_a_different_corpus():
    index = FakeIndex([f"old{i}" for i in range(50)])
    with pytest.raises(SystemExit, match="Refusing"):
        sync(index, FakeEmbeddings(), make_chunks(50))
    assert set(index.vectors) == {f"old{i}" for i in range(50)}


def test_failed_batch_stops_and_can_be_resumed():
    index = FakeIndex()
    with pytest.raises(RuntimeError):
        sync(index, FakeEmbeddings(fail_on=2), make_chunks(120))
    assert len(index.vectors) == 50
    sync(index, FakeEmbeddings(), make_chunks(120))
    assert len(index.vectors) == 120


def test_budget_is_text_not_chunk_count():
    long, short = [{"text": "x" * 1400}] * 9, [{"text": "x" * 700}] * 9
    assert (len(take(long, 4500)), len(take(short, 4500)), len(take(long, 10))) == (3, 6, 1)


def test_unverified_quote_does_not_count():
    def client(reply):
        message = NS(message=NS(content=json.dumps(reply)))
        return NS(chat=NS(completions=NS(create=lambda **k: NS(choices=[message]))))

    def engine(text):
        return NS(search=lambda q, top_k: [{"title": "T", "text": text, "score": 0.5}])

    engines = {"old": engine("Något annat."), "new": engine("Barnet ska vara hemma i åtta dagar.")}
    reply = {"verdict": "full", "quotes": ["Barnet ska vara hemma i åtta dagar"]}
    rows = compare(engines, client(reply), "m", ["Q?"], [1000])
    s = summarise(rows, "old", "new")[0]
    assert (s["old"], s["new"], s["only_new"]) == (0, 1, 1)
    assert "no verified quote" in review(rows, "old", "new")


def test_mcnemar():
    assert mcnemar(0, 0) == 1.0
    assert mcnemar(0, 3) == 0.25
    assert mcnemar(1, 9) == pytest.approx(0.0215, abs=1e-3)


def test_search_collapses_repeats_and_still_fills_top_k():
    from vectordb.query import HealthQueryEngine
    texts = [f"Prov {i} > Svar\nsamma text" for i in range(82)] + ["A\nett", "B\ntvå"]
    matches = [{"score": 1 - i / 100, "metadata": {"text": t, "title": "", "url": ""}}
               for i, t in enumerate(texts)]
    engine = HealthQueryEngine.__new__(HealthQueryEngine)
    engine.generate_query_embedding = lambda q: [0.0]
    engine.index = NS(query=lambda top_k, **k: {"matches": matches[:top_k]})
    assert [c["text"] for c in engine.search("q", top_k=3)] == [texts[0], "A\nett", "B\ntvå"]


def test_local_comparison_hides_the_order_and_keeps_a_key():
    np = pytest.importorskip("numpy")
    from eval.compare_local import search, sheet

    chunks = [{"title": "T", "text": t} for t in ("A > Svar\nsamma", "B > Svar\nsamma", "C\nannat")]
    vectors = np.array([[1, 0], [0.9, 0.1], [0, 1]], dtype=np.float32)
    assert [c["text"] for c in search(np.array([1, 0]), vectors, chunks)] == [
        "A > Svar\nsamma", "C\nannat"]

    found = {"old": [[{"title": "T", "text": "gammal"}]] * 20,
             "new": [[{"title": "T", "text": "ny"}]] * 20}
    text, key = sheet([f"Q{i}" for i in range(20)], found, 100, seed=7)
    assert {k["A"] for k in key} == {"old", "new"}
    for i, k in enumerate(key, 1):
        side_a = text.split(f"## {i}A\n")[1].split("## ")[0]
        assert ("gammal" in side_a) == (k["A"] == "old")
