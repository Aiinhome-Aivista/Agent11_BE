"""
ChromaDB Local Vector Store — RAG for InfluenceAI
Stores: brand playbooks, campaign rules, product info, FAQs
Uses: chromadb.PersistentClient (local disk, no server needed)
"""
import chromadb
from chromadb.utils import embedding_functions
import logging
import uuid
from typing import List, Dict, Any, Optional
from core.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

# ── ChromaDB client (persistent local) ───────────────────────────────────────

_client: Optional[chromadb.PersistentClient] = None
_collection = None

def get_chroma_client() -> chromadb.PersistentClient:
    global _client
    if _client is None:
        _client = chromadb.PersistentClient(path=settings.CHROMADB_PATH)
        logger.info("ChromaDB connected at: %s", settings.CHROMADB_PATH)
    return _client

def get_collection():
    global _collection
    if _collection is None:
        client = get_chroma_client()
        # Use default embedding function (chromadb's built-in all-MiniLM)
        ef = embedding_functions.DefaultEmbeddingFunction()
        _collection = client.get_or_create_collection(
            name="influenceai_knowledge",
            embedding_function=ef,
            metadata={"hnsw:space": "cosine"},
        )
        logger.info("ChromaDB collection ready. Docs: %d", _collection.count())
    return _collection

# ── CRUD ──────────────────────────────────────────────────────────────────────

def upsert_document(
    doc_id: str,
    content: str,
    title: str,
    category: str,
    metadata: Optional[Dict] = None,
) -> str:
    """Add or update a document in ChromaDB."""
    col = get_collection()
    meta = {
        "title": title,
        "category": category,
        **(metadata or {}),
    }
    col.upsert(
        ids=[doc_id],
        documents=[content],
        metadatas=[meta],
    )
    logger.info("Upserted doc: %s (%s)", doc_id, category)
    return doc_id

def delete_document(doc_id: str):
    col = get_collection()
    col.delete(ids=[doc_id])

def query_knowledge(query: str, n_results: int = 5, where: Optional[Dict] = None) -> List[Dict]:
    """
    Semantic search over knowledge base.
    Returns list of {id, content, metadata, distance} sorted by relevance.
    """
    col = get_collection()
    if col.count() == 0:
        return []
    
    kwargs = {"query_texts": [query], "n_results": min(n_results, col.count())}
    if where:
        kwargs["where"] = where
    
    results = col.query(**kwargs)
    
    docs = []
    for i, doc_id in enumerate(results["ids"][0]):
        docs.append({
            "id": doc_id,
            "content": results["documents"][0][i],
            "metadata": results["metadatas"][0][i],
            "distance": results["distances"][0][i] if "distances" in results else 0,
        })
    return docs

def get_collection_stats() -> Dict:
    col = get_collection()
    return {"total_documents": col.count()}


def list_documents() -> List[Dict]:
    """Return all documents with their metadata."""
    col = get_collection()
    if col.count() == 0:
        return []
    result = col.get(include=["metadatas", "documents"])
    docs = []
    for i, doc_id in enumerate(result["ids"]):
        content = result["documents"][i]
        docs.append({
            "id": doc_id,
            "title": result["metadatas"][i].get("title", "Untitled"),
            "category": result["metadatas"][i].get("category", ""),
            "excerpt": content[:150] + "..." if len(content) > 150 else content,
        })
    return docs

# ── Seed initial knowledge base ───────────────────────────────────────────────

def seed_knowledge_base():
    """Seed ChromaDB only if completely empty."""
    col = get_collection()
    if col.count() > 0:
        logger.info("Knowledge base already has %d docs — skipping seed", col.count())
        return
    logger.info("ChromaDB is empty — no seed docs loaded. Add documents via Admin → Knowledge Base.")

# ── RAG Query with context ────────────────────────────────────────────────────

def build_rag_context(query: str, campaign_id: Optional[int] = None) -> str:
    """
    Query ChromaDB and build context string for LLM.
    Optionally filter by campaign.
    """
    where_filter = None
    if campaign_id:
        where_filter = {"campaign_id": str(campaign_id)}
    
    docs = query_knowledge(query, n_results=4, where=where_filter)
    
    # Fallback to unfiltered if no campaign-specific docs found
    if not docs and campaign_id:
        docs = query_knowledge(query, n_results=4)
    
    if not docs:
        return "No specific knowledge base entries found. Answer based on general knowledge."
    
    context_parts = []
    for doc in docs:
        meta = doc["metadata"]
        context_parts.append(
            f"[{meta.get('category', 'info').upper()}] {meta.get('title', 'Info')}:\n{doc['content']}"
        )
    
    return "\n\n---\n\n".join(context_parts)
