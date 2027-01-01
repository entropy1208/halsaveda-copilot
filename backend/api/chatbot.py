"""Answers a question from the 1177 articles that the search finds."""

import logging
import os

from openai import OpenAI

from vectordb.query import HealthQueryEngine

from .prompts import SYSTEM_PROMPT, USER_PROMPT

logger = logging.getLogger(__name__)

CHAT_MODEL = os.getenv("CHAT_MODEL", "gpt-6-luna")
PREVIEW_CHARS = 200


def model_options(model: str) -> dict:
    """Newer OpenAI models reason before answering and take other parameters."""
    if model.startswith("gpt-4"):
        return {"temperature": 0.2, "max_tokens": 900}
    # The limit includes hidden reasoning, so it must be well above the answer.
    # extra_body, because the pinned client predates reasoning_effort.
    return {"extra_body": {"reasoning_effort": "low", "max_completion_tokens": 4000}}


def group_by_article(chunks: list[dict]) -> list[dict]:
    """
    One source per article, holding the text of all its retrieved chunks.

    The user sees each article once, and [Source N] matches that list. Articles
    are ordered by their best chunk, and the text inside each follows the page.
    """
    articles: dict[str, list[dict]] = {}
    for chunk in chunks:
        articles.setdefault(chunk["url"], []).append(chunk)
    return [{**parts[0],
             "text": "\n\n".join(p["text"] for p in sorted(parts, key=lambda c: c["position"]))}
            for parts in articles.values()]


def format_context(articles: list[dict]) -> str:
    return "".join(f"\n[Source {i}]: {a['title']}\n{a['text']}\nURL: {a['url']}\n"
                   for i, a in enumerate(articles, 1))


class HalsaVedaChatbot:
    def __init__(self):
        self.query_engine = HealthQueryEngine()
        self.openai_client = OpenAI()

    def generate_answer(self, question: str, articles: list[dict]) -> str:
        response = self.openai_client.chat.completions.create(
            model=CHAT_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": USER_PROMPT.format(
                    question=question, context=format_context(articles))},
            ],
            **model_options(CHAT_MODEL),
        )
        return response.choices[0].message.content

    def chat(self, question: str, top_k: int = 10) -> dict:
        articles = group_by_article(self.query_engine.search_with_context(question, top_k=top_k))
        logger.info("Answering from %d articles", len(articles))
        return {
            "question": question,
            "answer": self.generate_answer(question, articles),
            "sources": [{"title": a["title"], "url": a["url"], "score": a["score"],
                         "preview": a["text"][:PREVIEW_CHARS] + "..."} for a in articles],
            "metadata": {"model": CHAT_MODEL, "num_sources": len(articles)},
        }
