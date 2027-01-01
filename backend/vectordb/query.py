"""Finds the 1177 text that answers a question."""

import os
import re

from dotenv import load_dotenv
from openai import OpenAI
from pinecone import Pinecone

load_dotenv()

EMBEDDING_MODEL = "text-embedding-3-large"
# The index the app serves from. Set PINECONE_INDEX to switch.
DEFAULT_INDEX = os.getenv("PINECONE_INDEX", "halsaveda-v2")

# One standard section can repeat on 80 pages, so look well past top_k.
SEARCH_DEPTH = 100
MAX_ARTICLES = 5
MAX_CONTEXT_CHARS = 16_000

CARE_HEADING = re.compile(r"\bsöka? (\w+ )?vård|bråttom", re.IGNORECASE)


def top_heading(chunk: dict) -> str:
    return chunk["section"].split(" > ")[0]


def is_care_advice(chunk: dict) -> bool:
    """True if a heading in the chunk is about seeking care or an emergency."""
    labels = [line for line in chunk["text"].split("\n")[1:] if line.endswith(":") and len(line) < 100]
    return any(CARE_HEADING.search(h) for h in [chunk["section"], *labels])


class HealthQueryEngine:
    def __init__(self, index_name: str = DEFAULT_INDEX):
        self.openai_client = OpenAI()
        self.index_name = index_name
        self.index = Pinecone(api_key=os.environ["PINECONE_API_KEY"]).Index(index_name)

    def embed(self, question: str) -> list[float]:
        response = self.openai_client.embeddings.create(model=EMBEDDING_MODEL, input=question)
        return response.data[0].embedding

    def _query(self, vector: list[float], where: dict | None = None, depth: int = SEARCH_DEPTH) -> list[dict]:
        """Matches in score order, without repeats that differ only in title."""
        results = self.index.query(vector=vector, top_k=depth,
                                   include_metadata=True, filter=where)
        chunks, seen = [], set()
        for match in results["matches"]:
            meta = match["metadata"]
            body = meta["text"].split("\n", 1)[-1]
            if body in seen:
                continue
            seen.add(body)
            chunks.append({"text": meta["text"], "title": meta["title"], "url": meta["url"],
                           "section": meta.get("section", ""),
                           "position": meta.get("chunk_index", 0), "score": match["score"]})
        return chunks

    def search(self, query: str, top_k: int = 3) -> list[dict]:
        """Best-matching chunks."""
        return self._query(self.embed(query))[:top_k]

    def search_with_context(self, query: str, top_k: int = 10) -> list[dict]:
        """
        Best-matching chunks from at most MAX_ARTICLES articles, plus from those
        same articles:
          - "when to seek care" sections, which rarely match the question's
            wording and are dangerous to leave out
          - the rest of any section that was only partly retrieved, so a rule
            and its exceptions arrive together
        """
        vector = self.embed(query)
        chunks = self._query(vector)[:top_k]
        urls = list(dict.fromkeys(c["url"] for c in chunks))[:MAX_ARTICLES]
        chunks = [c for c in chunks if c["url"] in urls]

        have = {c["text"] for c in chunks}
        opened = {(c["url"], top_heading(c)) for c in chunks if top_heading(c)}
        others = [c for c in self._query(vector, {"url": {"$in": urls}}, depth=300)
                  if c["text"] not in have]
        care = [c for c in others if is_care_advice(c)]
        rest = [c for c in others if not is_care_advice(c) and (c["url"], top_heading(c)) in opened]

        size = sum(len(c["text"]) for c in chunks)
        for chunk in care + rest:
            if size + len(chunk["text"]) <= MAX_CONTEXT_CHARS:
                chunks.append(chunk)
                size += len(chunk["text"])
        return chunks
