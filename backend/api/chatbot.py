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

    def _deduplicate_chunks_by_url(self, chunks: List[Dict]) -> List[Dict]:
        """
        Retrieval works at the chunk level, not the article level — a single
        long 1177 article can be split into multiple chunks during ingestion,
        and more than one of its chunks can independently land in the same
        top-k result set (e.g. two chunks of "Att vara närstående till någon
        som har en psykossjukdom" at different scores, seen live during eval
        testing). Left undeduped, the same article shows up twice in the
        source list with two different relevance percentages — reads as a
        bug to users, and wastes a context slot that could hold a genuinely
        different source.

        MUST run once, here, before `chunks` is used for anything else —
        both generate_answer()'s [Source N] citation numbering and the
        `sources` array returned to the frontend are built from this same
        list. Deduping only one of the two downstream uses would desync the
        LLM's citation numbers from what the user actually sees.

        Pinecone already returns matches sorted by score descending, so
        keeping the first occurrence of each URL is equivalent to keeping
        the highest-scoring chunk for that URL — no explicit score
        comparison needed.
        """
        seen_urls = set()
        deduped = []
        for chunk in chunks:
            url = chunk['url']
            if url not in seen_urls:
                seen_urls.add(url)
                deduped.append(chunk)
        return deduped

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
   do not blend them into one general answer.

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
   e.g. "For combination pills (p-piller): ... For mini-pills: ...". Do not
   give one blended answer when the source distinguishes between them.

Answer:"""

        # Call GPT-4o-mini
        # temperature lowered 0.7 -> 0.2: this system states medical facts,
        # not creative content. Higher temperature was measurably contributing
        # to ungrounded elaboration (see eval/results/faithfulness_v2_*.json —
        # birth-control question scored 0.0/1.0 with 8 fabricated claims before
        # this fix). Low temperature favors high-probability, context-grounded
        # tokens over inventive filler.
        response = self.openai_client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            temperature=0.2,
            max_tokens=500
        )
        
        return response.choices[0].message.content
    
    def chat(self, user_question: str, top_k: int = 3) -> Dict:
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
        chunks = self.query_engine.search(user_question, top_k=top_k)

        # 1b. Deduplicate by URL — must happen before chunks is used for
        # anything downstream (citation numbering AND the returned sources
        # array both need to see the same, already-deduped list).
        chunks = self._deduplicate_chunks_by_url(chunks)

        print(f"✅ Found {len(chunks)} relevant sources (after dedup)")
        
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
                'model': 'gpt-4o-mini',
                'num_sources': len(chunks)
            }
        }
        
        return response


if __name__ == "__main__":
    print("="*70)
    print("HÄLSAVEDA CHATBOT - TEST")
    print("="*70)
    
    # Initialize chatbot
    chatbot = HalsaVedaChatbot()
    
    # Test questions
    test_questions = [
        "What should I do if I have a cold?",
        "When should I see a doctor for a fever?",
        "How do I know if I need to go to the emergency room?",
        "Vad ska jag göra om jag har feber?"
    ]
    
    for question in test_questions:
        print(f"\n{'='*70}")
        print(f"❓ USER: {question}")
        print(f"{'='*70}")
        
        # Get response
        response = chatbot.chat(question)
        
        # Display answer
        print(f"\n🤖 ASSISTANT:\n{response['answer']}")
        
        # Display sources
        print(f"\n📚 SOURCES:")
        for i, source in enumerate(response['sources'], 1):
            print(f"   [{i}] {source['title']} (score: {source['score']:.3f})")
            print(f"       {source['url']}")
        
        print("\n" + "="*70)
        input("Press Enter for next question...")
    
    print("\n✅ Chatbot test complete!")
