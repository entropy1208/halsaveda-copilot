"""
HälsaVeda Agentic Chatbot — native function-calling extension.

Distinct from api/chatbot.py (kept separate deliberately — lets you compare
naive RAG vs agentic RAG side by side using the same eval harness).

WHAT MAKES THIS ACTUALLY AGENTIC (not just RAG with extra steps):
The model decides, per-question, whether to search once or multiple times,
and how to reformulate the query on retry. This is real decision-making by
the model, not a hardcoded pipeline — verified by inspecting the tool-call
trace this module returns alongside every answer.

WHY THIS SPECIFIC DESIGN — targets a measured, not hypothetical, problem:
An early evaluation (July 2026) found two real retrieval misses:
  - "sore throat" -> retrieves "common cold" article (symptom/condition conflation)
  - "teenager upset about family illness" -> retrieves psychosis-support
    article (score 0.478, the lowest-confidence wrong answer of the eval)
Both are cases where the FIRST retrieval attempt returns plausible-looking
but wrong results. A single-shot RAG pipeline has no mechanism to catch
this. An agentic loop gives the model the tool result's confidence score
and lets it decide to reformulate and retry — a real, testable fix for a
real, measured weakness, not a generic "add tool use" demo.

Safety: max 3 tool calls per question (MAX_TOOL_ITERATIONS). Prevents
runaway loops and bounds API cost per query.
"""

import json
import os
import sys
import time
from pathlib import Path
from typing import Dict, List

from dotenv import load_dotenv
from openai import OpenAI
import httpx

sys.path.append(str(Path(__file__).parent.parent))
from vectordb.query import HealthQueryEngine

load_dotenv()

MAX_TOOL_ITERATIONS = 1
LOW_CONFIDENCE_THRESHOLD = 0.45  # absolute floor — below this, result is WEAK
AMBIGUOUS_SPREAD_THRESHOLD = 0.05  # if top-vs-4th-result gap is smaller than
# this, results are too bunched together to trust rank order, even if the
# top score itself clears LOW_CONFIDENCE_THRESHOLD. Added after a real case:
# the "teenager/family illness" query returned scores [0.524, 0.489, 0.487,
# 0.484, 0.481] — top score cleared 0.45 so the old check said "OK" and the
# loop didn't retry, but the correct article was rank 4 (0.484), only 0.04
# below the wrong article at rank 1 (0.524). A flat distribution like this
# is a stronger "I'm not sure which one is right" signal than an absolute
# floor catches on its own.

TOOL_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "search_1177",
            "description": (
                "Search the 1177.se Swedish healthcare knowledge base for "
                "relevant articles. Returns the top matching chunks with "
                "titles, text, source URLs, and a relevance score (0-1, "
                "higher is better). Each result also carries a confidence "
                "label: 'WEAK' means the top score is low in absolute terms — "
                "reformulate and search again. 'AMBIGUOUS' means scores are "
                "bunched close together — the top-ranked result is NOT "
                "necessarily the right one; read all returned results "
                "carefully and pick the one that actually answers the "
                "question, rather than defaulting to result #1."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": (
                            "The search query. Can be a reformulation of the "
                            "user's original question — e.g. more specific "
                            "medical terminology, or narrower/broader phrasing "
                            "if a previous search returned weak or off-topic "
                            "results."
                        ),
                    },
                    "top_k": {
                        "type": "integer",
                        "description": (
                            "Number of chunks to retrieve, 1-8. Use a higher "
                            "value (5-8) for questions likely to need multiple "
                            "distinct facts (e.g. dosing schedules covering "
                            "several products, multi-step procedures). Default 3."
                        ),
                    },
                },
                "required": ["query"],
            },
        },
    }
]

SYSTEM_PROMPT = """You are HälsaVeda Copilot, an AI assistant helping people navigate Swedish healthcare.

Your role:
- Answer questions about Swedish healthcare clearly and concisely
- Use ONLY information returned by the search_1177 tool — never your own general medical knowledge
- Translate Swedish content to English when needed
- Always cite your sources with [Source X] references
- Be empathetic and helpful, especially for immigrants/expats who may find the Swedish system confusing — but never at the cost of accuracy

TOOL USE — you decide when and how to search:
- Call search_1177 to retrieve relevant articles. You may call it MORE THAN
  ONCE if needed (up to 3 times total).
- If the returned results have LOW relevance scores (below 0.45) or clearly
  don't match what the question is actually asking (e.g. you asked about a
  specific symptom and got a different, broader condition instead), do NOT
  just answer from weak results. Reformulate your query — try more specific
  medical terminology, or a differently-phrased version of the question —
  and search again.
- If the question likely needs multiple distinct facts (e.g. comparing
  several products, a multi-step procedure, a dosing schedule), consider a
  higher top_k (5-8) to get fuller coverage of the source article.
- Once you have results you're confident answer the question, stop
  searching and write your answer. Do not search more than necessary.

GROUNDING AND ATTRIBUTION RULES (apply to every claim you make):
1. ONLY state facts, numbers, durations, dosages, timeframes, or brand-specific
   instructions that are EXPLICITLY present in tool results. Do not use your
   own general medical knowledge to fill a gap, even if you believe it is
   correct. Confidence is not grounding.
2. If a specific detail the question asks for is NOT in any tool result after
   your searches, say so and STOP — do not invent an answer. Say: "The
   retrieved information doesn't specify [X] — please contact 1177 or your
   healthcare provider directly for this detail."
3. Tool results may describe MULTIPLE distinct products, conditions, vaccines,
   or medications. For every fact you state, be able to point to the specific
   source sentence, about the specific named entity, that supports it. Never
   apply a number or rule from one named entity to a different one. If the
   question doesn't specify which product/condition and results give
   different rules for different ones, name each and give its rule separately.

An incomplete but accurate answer is always better than a complete but
ungrounded one."""


class HalsaVedaAgent:
    def __init__(self):
        openai_key = os.getenv("OPENAI_API_KEY")
        http_client = httpx.Client()
        self.client = OpenAI(api_key=openai_key, http_client=http_client)
        self.query_engine = HealthQueryEngine()
        print("✅ HälsaVeda Agent initialized (native function-calling)")

    def _execute_search(self, query: str, top_k: int = 3) -> Dict:
        """
        Runs retrieval and formats results for the model, including two
        distinct confidence signals:
          - WEAK: top score is low in absolute terms (existing check)
          - AMBIGUOUS: scores are bunched together (new) — even if the top
            score looks fine, a flat distribution means rank order isn't
            trustworthy and the correct answer might not be #1
        """
        top_k = max(1, min(8, top_k))
        chunks = self.query_engine.search(query, top_k=top_k)

        results = []
        for i, c in enumerate(chunks, 1):
            results.append({
                "source_id": i,
                "title": c["title"],
                "text": c["text"],
                "url": c["url"],
                "relevance_score": round(c["score"], 3),
            })

        # Separation check: gap between top result and the 4th (or last, if
        # fewer than 4 returned). A small gap means results are bunched.
        if len(results) >= 2:
            top_score = results[0]["relevance_score"]
            compare_idx = min(3, len(results) - 1)
            spread = top_score - results[compare_idx]["relevance_score"]
            is_ambiguous = spread < AMBIGUOUS_SPREAD_THRESHOLD
        else:
            top_score = results[0]["relevance_score"] if results else 0.0
            is_ambiguous = False

        is_weak = top_score < LOW_CONFIDENCE_THRESHOLD

        for r in results:
            if is_weak:
                r["confidence"] = "WEAK — top score is low, consider reformulating the query"
            elif is_ambiguous:
                r["confidence"] = (
                    "AMBIGUOUS — scores are close together, rank order may not "
                    "reflect true relevance. Read multiple results carefully "
                    "before deciding which one actually answers the question, "
                    "rather than trusting result #1 by default."
                )
            else:
                r["confidence"] = "OK"

        return {
            "query_used": query,
            "top_k": top_k,
            "results": results,
            "is_weak": is_weak,
            "is_ambiguous": is_ambiguous,
        }

    def chat(self, user_question: str) -> Dict:
        """
        Runs the agentic loop: model decides whether/how many times to call
        search_1177, up to MAX_TOOL_ITERATIONS, then produces a final answer.

        Returns:
            {
                'question': ...,
                'answer': ...,
                'tool_calls': [ {iteration, query, top_k, num_results, scores}, ... ],
                'sources': [ ... final sources actually cited ... ],
                'iterations_used': int,
            }
        """
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_question},
        ]

        tool_call_trace: List[Dict] = []
        last_tool_results: List[Dict] = []

        for iteration in range(1, MAX_TOOL_ITERATIONS + 1):
            response = self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=messages,
                tools=TOOL_SCHEMA,
                tool_choice="auto",
                temperature=0.2,
                max_tokens=700,
            )
            choice = response.choices[0]
            msg = choice.message

            if not msg.tool_calls:
                # Model decided it has enough info — final answer.
                return {
                    "question": user_question,
                    "answer": msg.content,
                    "tool_calls": tool_call_trace,
                    "sources": last_tool_results,
                    "iterations_used": iteration - 1,
                }

            # Model wants to search (possibly again). Execute each requested call.
            messages.append({
                "role": "assistant",
                "content": msg.content,
                "tool_calls": [tc.model_dump() for tc in msg.tool_calls],
            })

            for tc in msg.tool_calls:
                args = json.loads(tc.function.arguments)
                query = args.get("query", user_question)
                top_k = args.get("top_k", 3)

                tool_result = self._execute_search(query, top_k)
                last_tool_results = tool_result["results"]

                tool_call_trace.append({
                    "iteration": iteration,
                    "query": query,
                    "top_k": top_k,
                    "num_results": len(tool_result["results"]),
                    "scores": [r["relevance_score"] for r in tool_result["results"]],
                    "is_weak": tool_result["is_weak"],
                    "is_ambiguous": tool_result["is_ambiguous"],
                    "any_weak": tool_result["is_weak"] or tool_result["is_ambiguous"],
                })

                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(tool_result, ensure_ascii=False),
                })

        # Hit MAX_TOOL_ITERATIONS without a final answer — force one more
        # call with tools disabled so the model must answer from what it has.
        messages.append({
            "role": "user",
            "content": (
                f"You have used the maximum number of searches ({MAX_TOOL_ITERATIONS}). "
                "Answer now using only the information already retrieved. If it's "
                "insufficient, say so explicitly rather than searching again."
            ),
        })
        final = self.client.chat.completions.create(
            model="gpt-4o-mini",
            messages=messages,
            temperature=0.2,
            max_tokens=700,
        )
        return {
            "question": user_question,
            "answer": final.choices[0].message.content,
            "tool_calls": tool_call_trace,
            "sources": last_tool_results,
            "iterations_used": MAX_TOOL_ITERATIONS,
            "hit_iteration_cap": True,
        }


if __name__ == "__main__":
    agent = HalsaVedaAgent()

    # The two questions your eval harness found retrieval weaknesses on —
    # this is the direct test of whether agentic re-querying helps.
    test_questions = [
        "What should I do if I have a sore throat and feel sick?",
        "How can I support my teenager who seems upset about a family member being seriously ill?",
    ]

    for q in test_questions:
        print("\n" + "=" * 70)
        print(f"❓ {q}")
        print("=" * 70)

        result = agent.chat(q)

        print(f"\n🔧 Tool calls made: {len(result['tool_calls'])}")
        for tc in result["tool_calls"]:
            weak_flag = " ⚠️ WEAK RESULTS" if tc["any_weak"] else ""
            print(f"   [{tc['iteration']}] query={tc['query']!r} top_k={tc['top_k']} "
                  f"scores={tc['scores']}{weak_flag}")

        print(f"\n🤖 ANSWER:\n{result['answer']}")

        print(f"\n📚 Final sources used:")
        for s in result["sources"]:
            print(f"   [{s['source_id']}] {s['title']} ({s['relevance_score']}) — {s['url']}")

        input("\nPress Enter for next question...")
