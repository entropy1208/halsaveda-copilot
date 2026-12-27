import os
from typing import List, Dict
from openai import OpenAI
from pinecone import Pinecone
from dotenv import load_dotenv
import httpx

load_dotenv()

# The index the app serves from. Set PINECONE_INDEX to switch.
DEFAULT_INDEX = os.getenv('PINECONE_INDEX', 'halsaveda-index')

# One standard section can repeat on 80 pages, so look well past top_k.
SEARCH_DEPTH = 100


class HealthQueryEngine:
    def __init__(self, index_name: str = DEFAULT_INDEX):
        # Clean OpenAI initialization
        openai_key = os.getenv('OPENAI_API_KEY')
        if not openai_key:
            raise ValueError("OPENAI_API_KEY not found")
        
        # Create clean HTTP client to avoid proxy issues
        http_client = httpx.Client()
        
        self.openai_client = OpenAI(
            api_key=openai_key,
            http_client=http_client
        )
        self.embedding_model = 'text-embedding-3-large'
        
        # Pinecone
        pinecone_key = os.getenv('PINECONE_API_KEY')
        self.pc = Pinecone(api_key=pinecone_key)
        self.index_name = index_name
        self.index = self.pc.Index(index_name)
        
        print("✅ Query engine ready!")
    
    def generate_query_embedding(self, query: str) -> List[float]:
        """Generate embedding for query using OpenAI"""
        response = self.openai_client.embeddings.create(
            model=self.embedding_model,
            input=query
        )
        return response.data[0].embedding
    
    def search(self, query: str, top_k: int = 3) -> List[Dict]:
        """
        Best-matching chunks. When several differ only in their title line, only
        the best is returned: 1177 repeats standard sections on many pages.
        """
        # Generate query embedding
        query_embedding = self.generate_query_embedding(query)
        
        # Search Pinecone
        results = self.index.query(
            vector=query_embedding,
            top_k=max(top_k, SEARCH_DEPTH),
            include_metadata=True
        )
        
        # Format results
        chunks = []
        seen = set()
        for match in results['matches']:
            body = match['metadata']['text'].split('\n', 1)[-1]
            if body in seen:
                continue
            seen.add(body)
            chunk = {
                'text': match['metadata']['text'],
                'title': match['metadata']['title'],
                'url': match['metadata']['url'],
                'score': match['score']
            }
            chunks.append(chunk)
        
        return chunks[:top_k]
