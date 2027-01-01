"""HälsaVeda API. Run from backend/:  uvicorn api.server:app --port 8000"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from vectordb.query import EMBEDDING_MODEL

from .chatbot import CHAT_MODEL, HalsaVedaChatbot

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.chatbot = HalsaVedaChatbot()
    yield


app = FastAPI(title="HälsaVeda Copilot API", version="2.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "https://halsaveda.app", "https://www.halsaveda.app"],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


class ChatRequest(BaseModel):
    question: str
    top_k: int = Field(default=10, ge=1, le=20)


class Source(BaseModel):
    title: str
    url: str
    score: float
    preview: str


class ChatResponse(BaseModel):
    question: str
    answer: str
    sources: list[Source]
    metadata: dict


@app.get("/")
@app.get("/health")
def health() -> dict:
    return {"status": "healthy", "service": "HälsaVeda Copilot"}


# These endpoints are not async: they block, so FastAPI runs them in a thread.

@app.post("/api/chat", response_model=ChatResponse)
def chat(request: ChatRequest):
    try:
        return app.state.chatbot.chat(request.question, top_k=request.top_k)
    except Exception:
        logger.exception("Could not answer")
        raise HTTPException(status_code=500, detail="Could not answer the question.")


@app.get("/api/stats")
def stats() -> dict:
    """What the live app is running on."""
    engine = app.state.chatbot.query_engine
    index = engine.index.describe_index_stats()
    return {
        "vector_database": {"index_name": engine.index_name, "total_vectors": index.total_vector_count,
                            "dimension": index.dimension},
        "models": {"embedding": EMBEDDING_MODEL, "llm": CHAT_MODEL},
    }
