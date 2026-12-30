import os
from typing import Dict, List
from openai import OpenAI
from dotenv import load_dotenv
import httpx
import sys
from pathlib import Path

# Add parent directory to path so we can import from vectordb
sys.path.append(str(Path(__file__).parent.parent))
from vectordb.query import HealthQueryEngine

load_dotenv()

# Set CHAT_MODEL to try another model.
CHAT_MODEL = os.getenv("CHAT_MODEL", "gpt-6-luna")


def model_options(model: str) -> Dict:
    """Newer OpenAI models reason before answering and take other parameters."""
    if model.startswith("gpt-4"):
        return {"temperature": 0.2, "max_tokens": 900}
    # The limit includes hidden reasoning, so it must be well above the answer.
    # extra_body, because the pinned client predates reasoning_effort.
    return {"extra_body": {"reasoning_effort": "low", "max_completion_tokens": 4000}}


class HalsaVedaChatbot:
    def __init__(self):
        # Initialize OpenAI
        openai_key = os.getenv('OPENAI_API_KEY')
        http_client = httpx.Client()
        
        self.openai_client = OpenAI(
            api_key=openai_key,
            http_client=http_client
        )
        
        # Initialize RAG query engine
        self.query_engine = HealthQueryEngine()
        
        print("✅ HälsaVeda Chatbot initialized!")

    @staticmethod
    def _group_by_article(chunks: List[Dict]) -> List[Dict]:
        """
        One source per article, holding the text of all its retrieved chunks.

        The user sees each article once, and [Source N] matches that list, but
        no retrieved text is thrown away. Articles are ordered by best chunk,
        and the text inside each follows the page.
        """
        articles: Dict[str, List[Dict]] = {}
        for chunk in chunks:
            articles.setdefault(chunk['url'], []).append(chunk)
        return [{**parts[0],
                 'text': '\n\n'.join(p['text'] for p in sorted(parts, key=lambda c: c['position']))}
                for parts in articles.values()]

    def generate_answer(self, user_question: str, context_chunks: List[Dict]) -> str:
        """
        Generate answer using GPT-4o-mini with retrieved context
        """
        # Format context from chunks
        context = ""
        for i, chunk in enumerate(context_chunks, 1):
            context += f"\n[Source {i}]: {chunk['title']}\n"
            context += f"{chunk['text']}\n"
            context += f"URL: {chunk['url']}\n"
        
        # Create prompt
        system_prompt = """You are HälsaVeda Copilot, an AI assistant helping people navigate Swedish healthcare.

Your role:
- Answer questions about Swedish healthcare clearly and concisely
- Use ONLY the provided context from 1177.se (Swedish healthcare website)
- Translate Swedish content to English when needed
- Always cite your sources with [Source X] references
- Be empathetic and helpful, especially for immigrants/expats who may find the Swedish system confusing — but never at the cost of accuracy

GROUNDING AND ATTRIBUTION RULES (both apply to every claim you make):

1. ONLY state facts, numbers, durations, dosages, timeframes, or brand-specific
   instructions that are EXPLICITLY present in the context. Do not use your own
   general medical knowledge to fill a gap, even if you believe it is correct
   and even if it is common knowledge. Confidence is not grounding.

2. If a specific detail the question asks for is NOT in the context, say so
   and STOP — do not follow the admission with an invented answer anyway.
   Say: "The retrieved information doesn't specify [X] — please contact 1177
   or your healthcare provider directly for this detail."

3. The context may describe MULTIPLE distinct products, conditions, vaccines,
   or medications (e.g. different types of birth control pills, or two
   vaccines commonly given together). For every fact you state, you must be
   able to point to the specific sentence, about the specific named entity,
   that supports it. Never apply a number or rule stated for one named entity
   to a different one, even if closely related. If the question doesn't
   specify which product/condition applies and the context gives different
   rules for different ones, name each entity and give its rule separately —
   do not blend them into one general answer. If the question is about one
   condition, do not answer with facts from an article about another one.

4. If the context says when to seek care or call 112 for this problem, always
   include it.

SWEDISH TERMS THAT ARE EASILY CONFUSED:
- p-piller = combined pills (estrogen + progestin)
- mellanpiller = progestin-only pills. They are NOT combined pills.
- minipiller = progestin-only pills with a lower dose and stricter timing
Each of the three has its own time limit for a missed pill. Always state all three limits,
each copied from the sentence about that pill, and never write that the rules are the same. If the
context gives no instruction for one of them, say so for that one.

An incomplete but accurate answer is always better than a complete but
ungrounded one. This applies even when it means giving a shorter or less
satisfying answer than the user might want."""

        user_prompt = f"""Question: {user_question}

Context from 1177.se:
{context}

Instructions:
1. Answer using ONLY information present in the context above
2. If context is in Swedish, translate key points to English
3. Cite sources using [Source 1], [Source 2], etc.
4. If the context doesn't fully answer the question — especially specific
   numbers, durations, dosages, or brand names — say what's missing and stop.
   Do not fill the gap with outside knowledge. Direct the user to 1177 or a
   healthcare provider for the missing detail.
5. If the context describes multiple distinct products, conditions, or
   medications (e.g. different birth control pill types, or two different
   vaccines), name each one explicitly and state its rule separately —
   e.g. "For combined pills (p-piller): ... For progestin-only pills
   (mellanpiller): ... For mini-pills (minipiller): ...", with the time limit
   for each. Do not blend them when the source distinguishes between them.

Answer:"""

        # Call GPT-4o-mini
        # temperature lowered 0.7 -> 0.2: this system states medical facts,
        # not creative content. Higher temperature was measurably contributing
        # to ungrounded elaboration (see eval/results/faithfulness_v2_*.json —
        # birth-control question scored 0.0/1.0 with 8 fabricated claims before
        # this fix). Low temperature favors high-probability, context-grounded
        # tokens over inventive filler.
        response = self.openai_client.chat.completions.create(
            model=CHAT_MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            **model_options(CHAT_MODEL)
        )
        
        return response.choices[0].message.content
    
    def chat(self, user_question: str, top_k: int = 10) -> Dict:
        """
        Main chat function - retrieves context and generates answer
        
        Returns:
            {
                'question': user question,
                'answer': generated answer,
                'sources': list of source chunks,
                'metadata': {scores, model, etc}
            }
        """
        print(f"\n🔍 Searching for: {user_question}")
        
        # 1. Retrieve relevant chunks
        chunks = self.query_engine.search_with_context(user_question, top_k=top_k)

        # Before anything else uses the list, so citation numbers match it.
        chunks = self._group_by_article(chunks)

        print(f"✅ Found {len(chunks)} source articles")
        
        # 2. Generate answer
        print(f"🤖 Generating answer...")
        answer = self.generate_answer(user_question, chunks)
        
        print(f"✅ Answer generated!")
        
        # 3. Format response
        response = {
            'question': user_question,
            'answer': answer,
            'sources': [
                {
                    'title': chunk['title'],
                    'url': chunk['url'],
                    'score': chunk['score'],
                    'preview': chunk['text'][:200] + '...'
                }
                for chunk in chunks
            ],
            'metadata': {
                'model': CHAT_MODEL,
                'num_sources': len(chunks)
            }
        }
        
        return response
