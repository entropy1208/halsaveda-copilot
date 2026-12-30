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


@pytest.mark.parametrize("top_k", [0, 11, 10_000])
def test_top_k_is_bounded(top_k):
    with pytest.raises(ValidationError):
        ChatRequest(question="q", top_k=top_k)
