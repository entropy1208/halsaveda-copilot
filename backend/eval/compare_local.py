#!/usr/bin/env python3
"""
Compare the old and new chunks with a local embedding model. No API, no Pinecone.
Run from backend/ (PyTorch goes to uv's cache, not into .venv):

    uv run --isolated --no-project --python 3.11 --with sentence-transformers \\
        python -m eval.compare_local

Embeds data/baseline-v1/chunks.jsonl and data/chunks.jsonl, searches both with
the golden questions, and writes to data/local/:

    judge.md   each question with context A and B, in random order
    key.json   which side is which. Do not show it to the judge.

The order is hidden but the format is not: new chunks start with a breadcrumb,
so this is not a truly blind test. The result is about chunking under this
embedding model. It does not prove the same under text-embedding-3-large.
"""

import argparse
import hashlib
import json
import random
from pathlib import Path

import numpy as np

from .compare_indexes import EVAL_DIR, take

DATA = EVAL_DIR.parent / "data"
OUT = DATA / "local"
CORPORA = {"old": DATA / "baseline-v1" / "chunks.jsonl", "new": DATA / "chunks.jsonl"}


def load(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_model(name: str):
    import torch
    from sentence_transformers import SentenceTransformer

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = SentenceTransformer(name, device=device)
    model.max_seq_length = 1024         # the longest chunk is about 1,500 characters
    if device == "cuda":
        model.half()
    print(f"{name} on {device}")
    return model


def embed(model, name: str, texts: list[str], batch: int) -> np.ndarray:
    """Normalised embeddings, cached on disk by model and text."""
    digest = hashlib.sha256("\0".join([name, *texts]).encode()).hexdigest()[:16]
    path = OUT / f"{digest}.npy"
    if path.exists():
        return np.load(path)
    vectors = np.asarray(model.encode(texts, batch_size=batch, normalize_embeddings=True,
                                      show_progress_bar=True), dtype=np.float32)
    OUT.mkdir(parents=True, exist_ok=True)
    np.save(path, vectors)
    return vectors


def search(query: np.ndarray, vectors: np.ndarray, chunks: list[dict], k: int = 30) -> list[dict]:
    """Exact cosine search. Repeats that differ only in the title line are collapsed."""
    results, seen = [], set()
    for i in np.argsort(-(vectors @ query)):
        body = chunks[i]["text"].split("\n", 1)[-1]
        if body not in seen:
            seen.add(body)
            results.append(chunks[i])
        if len(results) == k:
            break
    return results


def sheet(questions: list[str], found: dict, budget: int, seed: int) -> tuple[str, list[dict]]:
    rng = random.Random(seed)
    lines, key = [], []
    for i, question in enumerate(questions):
        sides = ["old", "new"]
        rng.shuffle(sides)
        key.append({"question": question, "A": sides[0], "B": sides[1]})
        lines.append(f"# {i + 1}. {question}\n")
        for label, side in zip("AB", sides):
            chunks = take(found[side][i], budget)
            text = "\n---\n".join(f"[{c['title']}]\n{c['text']}" for c in chunks)
            lines.append(f"## {i + 1}{label}\n{text}\n")
    return "\n".join(lines), key


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default="BAAI/bge-m3")
    parser.add_argument("--batch", type=int, default=32)
    parser.add_argument("--budget", type=int, default=3000, help="characters of context per side")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()

    missing = [str(p) for p in CORPORA.values() if not p.exists()]
    if missing:
        raise SystemExit(f"Not found: {', '.join(missing)}")

    questions = [g["question"] for g in load(EVAL_DIR / "golden_set.jsonl")]
    model = load_model(args.model)
    queries = embed(model, args.model, questions, args.batch)
    found = {}
    for side, path in CORPORA.items():
        chunks = load(path)
        print(f"{side}: {len(chunks)} chunks")
        vectors = embed(model, args.model, [c["text"] for c in chunks], args.batch)
        found[side] = [search(q, vectors, chunks) for q in queries]

    text, key = sheet(questions, found, args.budget, args.seed)
    (OUT / "judge.md").write_text(text, encoding="utf-8")
    (OUT / "key.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Wrote {OUT / 'judge.md'} ({len(text) // 1000}k characters) and key.json")


if __name__ == "__main__":
    main()
