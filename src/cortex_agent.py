"""
Cortex AI Agent

AI-powered Second Brain agent using Google's Agent Development Kit (ADK)
with Gemini 2.5 Flash for intelligent memory classification and retrieval.

Architecture:
- Google Sheets: Stores plain text (human-readable master index)
- Firestore: Stores vector embeddings (for semantic search)
- 1:1 mapping: Every memory goes to both stores
"""

import os
import uuid
import math
from datetime import datetime, timezone, timedelta

# EST timezone (UTC-5)
EST = timezone(timedelta(hours=-5))
from typing import Optional, List
from dataclasses import dataclass
from enum import Enum

from google.adk import Agent
from google.adk.tools import FunctionTool

# =============================================================================
# Configuration
# =============================================================================

_USE_PRODUCTION = os.environ.get("ENVIRONMENT", "development").lower() == "production"
_PROJECT_ID = os.environ.get("PROJECT_ID", "")
_FIRESTORE_DATABASE = os.environ.get("FIRESTORE_DATABASE", "(default)")
_COLLECTION_NAME = "memories"
_EMBEDDING_MODEL = "text-embedding-004"
_EMBEDDING_DIMENSIONS = 768

# Lazy-loaded clients
_firestore_client = None
_embedding_model = None

# In-memory stores for development
_memory_store: dict[str, "Memory"] = {}


# =============================================================================
# Data Models
# =============================================================================

class MemoryType(Enum):
    """The 8 types of memories in Cortex."""
    TASK = "Task"
    EVENT = "Event"
    INVENTORY = "Inventory"
    NOTE = "Note"
    MEMORY = "Memory"
    PROJECT = "Project"
    IDEA = "Idea"
    TRANSACTION = "Transaction"  # Financial transactions from statements/receipts


class MemoryStatus(Enum):
    """Status of a memory item."""
    PENDING = "Pending"
    DONE = "Done"
    ARCHIVED = "Archived"
    ACTIVE = "Active"
    ON_HOLD = "On Hold"


@dataclass
class Memory:
    """A memory item in Cortex."""
    id: str
    text: str
    memory_type: MemoryType
    status: MemoryStatus
    confidence: float
    entities: dict
    created_at: str
    embedding: Optional[List[float]] = None
    updated_at: Optional[str] = None
    project_id: Optional[str] = None
    gcs_uri: Optional[str] = None


# =============================================================================
# Firestore Client
# =============================================================================

def _get_firestore_client():
    """Get or create the Firestore client."""
    global _firestore_client
    if _firestore_client is None and _USE_PRODUCTION:
        from google.cloud import firestore
        _firestore_client = firestore.Client(
            project=_PROJECT_ID,
            database=_FIRESTORE_DATABASE
        )
    return _firestore_client


def _memory_to_firestore_dict(memory: Memory) -> dict:
    """
    Convert Memory to Firestore-compatible dict.

    Firestore now stores comprehensive data for rich querying:
    - Core: id, text, embedding, created_at
    - Enhanced: enhanced_text, summary, domain, metadata, entities
    - Relationships: related memories, parent_id, supersedes
    """
    from google.cloud.firestore_v1.vector import Vector

    # CRITICAL: Embeddings must be wrapped in Vector type for find_nearest() to work
    embedding_value = None
    if memory.embedding is not None:
        embedding_value = Vector(memory.embedding)

    # Build the document with all available fields
    doc = {
        "id": memory.id,
        "text": memory.text,
        "embedding": embedding_value,
        "created_at": memory.created_at,
        "memory_type": memory.memory_type.value if hasattr(memory.memory_type, 'value') else str(memory.memory_type),
        "status": memory.status.value if hasattr(memory.status, 'value') else str(memory.status),
        "confidence": memory.confidence,
        "entities": memory.entities if isinstance(memory.entities, dict) else {},
    }

    # Add enhanced fields if available (for EnhancedMemory objects)
    if hasattr(memory, 'enhanced_text') and memory.enhanced_text:
        doc["enhanced_text"] = memory.enhanced_text
    if hasattr(memory, 'summary') and memory.summary:
        doc["summary"] = memory.summary
    if hasattr(memory, 'domain'):
        doc["domain"] = memory.domain.value if hasattr(memory.domain, 'value') else str(memory.domain)
    if hasattr(memory, 'metadata') and memory.metadata:
        doc["metadata"] = memory.metadata.to_dict() if hasattr(memory.metadata, 'to_dict') else memory.metadata
    if hasattr(memory, 'relationships') and memory.relationships:
        doc["relationships"] = memory.relationships.to_dict() if hasattr(memory.relationships, 'to_dict') else memory.relationships
    if hasattr(memory, 'updated_at') and memory.updated_at:
        doc["updated_at"] = memory.updated_at
    if hasattr(memory, 'project_id') and memory.project_id:
        doc["project_id"] = memory.project_id

    return doc


def _dict_to_memory(data: dict) -> Memory:
    """
    Convert Firestore document to Memory.

    Note: Firestore only stores minimal data (id, text, embedding, created_at).
    Other fields are set to defaults since full metadata lives in Sheets.
    """
    # Handle Vector type when reading back from Firestore
    embedding = data.get("embedding")
    if embedding is not None and hasattr(embedding, "to_map_value"):
        # It's a Firestore Vector object, extract the list
        embedding = list(embedding.to_map_value().get("value", []))

    return Memory(
        id=data["id"],
        text=data["text"],
        memory_type=MemoryType(data.get("memory_type", "Note")),  # Default if not stored
        status=MemoryStatus(data.get("status", "Pending")),  # Default if not stored
        confidence=data.get("confidence", 0.0),
        entities=data.get("entities", {}),
        created_at=data["created_at"],
        embedding=embedding,
        updated_at=data.get("updated_at"),
        project_id=data.get("project_id"),
        gcs_uri=data.get("gcs_uri"),
    )


# =============================================================================
# Vertex AI Embeddings
# =============================================================================

def _get_embedding_model():
    """Get or create the Vertex AI embedding model."""
    global _embedding_model
    if _embedding_model is None and _USE_PRODUCTION:
        from vertexai.language_models import TextEmbeddingModel
        import vertexai
        vertexai.init(project=_PROJECT_ID, location="us-central1")
        _embedding_model = TextEmbeddingModel.from_pretrained(_EMBEDDING_MODEL)
    return _embedding_model


def generate_embedding(text: str) -> Optional[List[float]]:
    """
    Generate a vector embedding for text using Vertex AI.

    Args:
        text: The text to embed

    Returns:
        768-dimensional float vector, or None in development
    """
    print(f"[Embedding] Generating embedding for: {text[:50]}...")
    print(f"[Embedding] Production mode: {_USE_PRODUCTION}, Project: {_PROJECT_ID}")

    if not _USE_PRODUCTION:
        print("[Embedding] Skipping - not in production mode")
        return None

    try:
        print("[Embedding] Initializing Vertex AI model...")
        model = _get_embedding_model()
        if model:
            print("[Embedding] Calling get_embeddings()...")
            embeddings = model.get_embeddings([text])
            if embeddings:
                vector = embeddings[0].values
                print(f"[Embedding] Success! Vector length: {len(vector)}")
                return vector
            else:
                print("[Embedding] No embeddings returned from model")
        else:
            print("[Embedding] Failed to get embedding model")
    except Exception as e:
        print(f"[Embedding] Error: {type(e).__name__}: {e}")

    return None


def generate_embeddings_batch(texts: List[str]) -> List[Optional[List[float]]]:
    """
    Generate embeddings for multiple texts in a SINGLE API call.

    Much faster than calling generate_embedding() for each text individually.
    Vertex AI supports up to 250 texts per batch.

    Args:
        texts: List of texts to embed

    Returns:
        List of 768-dimensional vectors (or None for failures)
    """
    if not texts:
        return []

    print(f"[Embedding] Batch generating {len(texts)} embeddings...")

    if not _USE_PRODUCTION:
        print("[Embedding] Skipping batch - not in production mode")
        return [None] * len(texts)

    try:
        model = _get_embedding_model()
        if model:
            # Use smaller batch size (50) to reduce memory pressure and avoid SIGSEGV
            # Vertex AI limit is 250, but smaller batches are safer for memory
            all_embeddings = []
            batch_size = 50

            for i in range(0, len(texts), batch_size):
                batch = texts[i:i + batch_size]
                print(f"[Embedding] Processing batch {i//batch_size + 1} ({len(batch)} texts)...")
                embeddings = model.get_embeddings(batch)
                all_embeddings.extend([e.values if e else None for e in embeddings])

            print(f"[Embedding] Batch complete! Generated {len(all_embeddings)} embeddings")
            return all_embeddings
        else:
            print("[Embedding] Failed to get embedding model")
    except Exception as e:
        print(f"[Embedding] Batch error: {type(e).__name__}: {e}")

    return [None] * len(texts)


def cosine_similarity(vec1: List[float], vec2: List[float]) -> float:
    """Calculate cosine similarity between two vectors."""
    if not vec1 or not vec2 or len(vec1) != len(vec2):
        return 0.0

    dot_product = sum(a * b for a, b in zip(vec1, vec2))
    norm1 = math.sqrt(sum(a * a for a in vec1))
    norm2 = math.sqrt(sum(b * b for b in vec2))

    if norm1 == 0 or norm2 == 0:
        return 0.0

    return dot_product / (norm1 * norm2)


# =============================================================================
# Storage Operations (Firestore + Sheets)
# =============================================================================

def _save_to_firestore(memory: Memory) -> bool:
    """
    Save memory to Firestore (vector store).

    Only stores minimal data: {id, text, embedding, created_at}
    Full metadata is stored in Google Sheets for human management.
    """
    if _USE_PRODUCTION:
        try:
            client = _get_firestore_client()
            if client:
                doc_ref = client.collection(_COLLECTION_NAME).document(memory.id)
                firestore_data = _memory_to_firestore_dict(memory)
                print(f"[Firestore] Saving {memory.id} with embedding: {memory.embedding is not None}")
                doc_ref.set(firestore_data)
                return True
        except Exception as e:
            print(f"[Firestore] Save error: {e}")
            return False
    else:
        # Development: in-memory
        _memory_store[memory.id] = memory
        return True


def _save_to_sheets(memory: Memory) -> bool:
    """Save memory plain text to Google Sheets."""
    try:
        from .sheets_sync import append_to_master_index
        append_to_master_index(memory)
        return True
    except Exception as e:
        print(f"[Sheets] Save error: {e}")
        return False


def save_transaction_to_firestore(
    date: str,
    description: str,
    amount: float,
    category: str,
    account: str,
    source: str = "Statement",
    tags: list = None
) -> bool:
    """
    Save a financial transaction to Firestore for semantic search.

    This allows queries like "What did I spend at Costco?" or "Show dining expenses".

    Args:
        date: Transaction date (YYYY-MM-DD)
        description: Merchant/payee name
        amount: Transaction amount (negative for expenses)
        category: Spending category
        account: Card/account name
        source: Where it came from (Statement, Receipt, Manual)
        tags: Optional list of tags

    Returns:
        True if saved successfully
    """
    # Create a rich text description for embedding
    amount_str = f"${abs(amount):.2f}"
    if amount < 0:
        text = f"Spent {amount_str} at {description} on {date}. Category: {category}. Account: {account}."
    else:
        text = f"Received {amount_str} from {description} on {date}. Category: {category}. Account: {account}."

    # Generate unique ID
    memory_id = f"txn_{_generate_memory_id().replace('cortex_', '')}"
    created_at = datetime.now(EST).strftime("%Y-%m-%d %H:%M:%S EST")

    # Generate embedding for semantic search
    embedding = generate_embedding(text)

    # Build entities
    entities = {
        "date": date,
        "amount": amount,
        "category": category,
        "account": account,
        "source": source,
        "merchant": description,
    }
    if tags:
        entities["tags"] = tags

    memory = Memory(
        id=memory_id,
        text=text,
        memory_type=MemoryType.TRANSACTION,
        status=MemoryStatus.DONE,  # Transactions are already complete
        confidence=1.0,
        entities=entities,
        created_at=created_at,
        embedding=embedding,
    )

    # Save to Firestore only (Sheets already has the transaction in Transactions tab)
    if not _save_to_firestore(memory):
        print(f"[Transaction] Failed to save {memory_id} to Firestore")
        return False

    print(f"[Transaction] Saved to Firestore: {description} ${abs(amount):.2f}")
    return True


def save_transactions_to_firestore_batch(transactions: List[dict]) -> int:
    """
    Save multiple transactions to Firestore with BATCH embedding generation.

    MUCH faster than individual saves - generates all embeddings in 1 API call,
    then writes all documents in a batch.

    Args:
        transactions: List of dicts with keys:
            - date, description, amount, category, account, source, tags

    Returns:
        Number of transactions successfully saved
    """
    if not transactions:
        return 0

    print(f"[Transaction Batch] Processing {len(transactions)} transactions...")

    # Step 1: Build text descriptions for all transactions
    texts = []
    for tx in transactions:
        amount = tx.get("amount", 0)
        amount_str = f"${abs(amount):.2f}"
        desc = tx.get("description", "Unknown")
        date = tx.get("date", "")
        category = tx.get("category", "Other")
        account = tx.get("account", "")

        if amount < 0:
            text = f"Spent {amount_str} at {desc} on {date}. Category: {category}. Account: {account}."
        else:
            text = f"Received {amount_str} from {desc} on {date}. Category: {category}. Account: {account}."
        texts.append(text)

    # Step 2: Generate ALL embeddings in ONE API call
    print(f"[Transaction Batch] Generating {len(texts)} embeddings in batch...")
    embeddings = generate_embeddings_batch(texts)

    # Step 3: Build Memory objects and save to Firestore
    created_at = datetime.now(EST).strftime("%Y-%m-%d %H:%M:%S EST")
    saved_count = 0

    if _USE_PRODUCTION:
        try:
            client = _get_firestore_client()
            if not client:
                print("[Transaction Batch] Failed to get Firestore client")
                return 0

            # Use Firestore batch write for efficiency
            batch = client.batch()
            batch_count = 0

            for i, tx in enumerate(transactions):
                memory_id = f"txn_{_generate_memory_id().replace('cortex_', '')}"

                entities = {
                    "date": tx.get("date", ""),
                    "amount": tx.get("amount", 0),
                    "category": tx.get("category", "Other"),
                    "account": tx.get("account", ""),
                    "source": tx.get("source", "Statement"),
                    "merchant": tx.get("description", "Unknown"),
                }
                if tx.get("tags"):
                    entities["tags"] = tx["tags"]

                memory = Memory(
                    id=memory_id,
                    text=texts[i],
                    memory_type=MemoryType.TRANSACTION,
                    status=MemoryStatus.DONE,
                    confidence=1.0,
                    entities=entities,
                    created_at=created_at,
                    embedding=embeddings[i] if i < len(embeddings) else None,
                )

                doc_ref = client.collection(_COLLECTION_NAME).document(memory_id)
                batch.set(doc_ref, _memory_to_firestore_dict(memory))
                batch_count += 1

                # Firestore batch limit is 500 writes
                if batch_count >= 500:
                    batch.commit()
                    saved_count += batch_count
                    print(f"[Transaction Batch] Committed {batch_count} documents")
                    batch = client.batch()
                    batch_count = 0

            # Commit remaining
            if batch_count > 0:
                batch.commit()
                saved_count += batch_count
                print(f"[Transaction Batch] Committed final {batch_count} documents")

            print(f"[Transaction Batch] Successfully saved {saved_count} transactions to Firestore")

        except Exception as e:
            print(f"[Transaction Batch] Error: {e}")
            import traceback
            traceback.print_exc()
    else:
        # Development mode - just count
        saved_count = len(transactions)
        print(f"[Transaction Batch] Dev mode - would have saved {saved_count} transactions")

    return saved_count


def _get_all_memories(limit: int = 100) -> List[Memory]:
    """Get all memories from Firestore."""
    if _USE_PRODUCTION:
        try:
            client = _get_firestore_client()
            if client:
                docs = client.collection(_COLLECTION_NAME).limit(limit).stream()
                return [_dict_to_memory(doc.to_dict()) for doc in docs]
        except Exception as e:
            print(f"[Firestore] Query error: {e}")
            return []
    else:
        return list(_memory_store.values())[:limit]


def migrate_embeddings_to_vector_type() -> dict:
    """
    Migration: Convert all existing embeddings from List[float] to Vector type.

    Firestore's find_nearest() requires embeddings to be stored as Vector objects,
    not plain Python lists. This function re-saves all documents with proper Vector type.

    Returns:
        dict with migration results
    """
    if not _USE_PRODUCTION:
        return {"error": "Migration only runs in production", "migrated": 0}

    from google.cloud.firestore_v1.vector import Vector

    client = _get_firestore_client()
    if not client:
        return {"error": "Could not get Firestore client", "migrated": 0}

    collection = client.collection(_COLLECTION_NAME)
    migrated = 0
    skipped = 0
    errors = []

    try:
        docs = collection.stream()
        for doc in docs:
            try:
                data = doc.to_dict()
                embedding = data.get("embedding")

                if embedding is None:
                    skipped += 1
                    print(f"[Migration] Skipping {doc.id}: no embedding")
                    continue

                # Check if already a Vector type (has to_map_value method)
                if hasattr(embedding, "to_map_value"):
                    skipped += 1
                    print(f"[Migration] Skipping {doc.id}: already Vector type")
                    continue

                # It's a list, convert to Vector
                if isinstance(embedding, list):
                    doc.reference.update({
                        "embedding": Vector(embedding)
                    })
                    migrated += 1
                    print(f"[Migration] Migrated {doc.id}: converted {len(embedding)}-dim embedding to Vector")
                else:
                    skipped += 1
                    print(f"[Migration] Skipping {doc.id}: unknown embedding type {type(embedding)}")

            except Exception as e:
                errors.append({"doc_id": doc.id, "error": str(e)})
                print(f"[Migration] Error on {doc.id}: {e}")

    except Exception as e:
        return {"error": f"Migration failed: {str(e)}", "migrated": migrated, "skipped": skipped}

    return {
        "success": True,
        "migrated": migrated,
        "skipped": skipped,
        "errors": errors
    }


# =============================================================================
# ADK Tool Functions
# =============================================================================

def save_task(text: str, due_date: str = "", people: str = "", tags: str = "") -> dict:
    """
    Save a task to Cortex. Use for action items, todos, and things to do.

    Args:
        text: The task description (e.g., "Buy groceries", "Call dentist")
        due_date: Optional due date (e.g., "tomorrow", "next Monday")
        people: Optional comma-separated names of people involved
        tags: Optional comma-separated tags for organization

    Returns:
        Confirmation with the saved task details
    """
    return _save_memory(text, MemoryType.TASK, due_date, people, tags)


def save_event(text: str, due_date: str = "", people: str = "", tags: str = "") -> dict:
    """
    Save an event to Cortex. Use for appointments, meetings, and scheduled activities.

    Args:
        text: The event description (e.g., "Team meeting at 3pm")
        due_date: The date/time of the event
        people: Optional comma-separated names of attendees
        tags: Optional comma-separated tags

    Returns:
        Confirmation with the saved event details
    """
    return _save_memory(text, MemoryType.EVENT, due_date, people, tags)


def save_note(text: str, people: str = "", tags: str = "") -> dict:
    """
    Save a note to Cortex. Use for facts, quotes, observations, and information.

    Args:
        text: The note content (e.g., "John said the budget is approved")
        people: Optional comma-separated names mentioned
        tags: Optional comma-separated tags

    Returns:
        Confirmation with the saved note details
    """
    return _save_memory(text, MemoryType.NOTE, "", people, tags)


def save_memory(text: str, people: str = "", tags: str = "") -> dict:
    """
    Save a personal memory/journal entry to Cortex. Use for life moments, experiences, feelings.

    Args:
        text: The memory content (e.g., "Amazing day! Emma took her first steps!")
        people: Optional comma-separated names of people in the memory
        tags: Optional comma-separated tags

    Returns:
        Confirmation with the saved memory details
    """
    return _save_memory(text, MemoryType.MEMORY, "", people, tags)


def save_idea(text: str, tags: str = "") -> dict:
    """
    Save an idea to Cortex. Use for brainstorms, hypotheticals, and creative thoughts.

    Args:
        text: The idea description (e.g., "What if we built an app for...")
        tags: Optional comma-separated tags

    Returns:
        Confirmation with the saved idea details
    """
    return _save_memory(text, MemoryType.IDEA, "", "", tags)


def save_project(text: str, tags: str = "") -> dict:
    """
    Save a project to Cortex. Use for ongoing initiatives and multi-step efforts.

    Args:
        text: The project description (e.g., "Kitchen renovation")
        tags: Optional comma-separated tags

    Returns:
        Confirmation with the saved project details
    """
    return _save_memory(text, MemoryType.PROJECT, "", "", tags, status=MemoryStatus.ACTIVE)


def save_inventory(text: str, location: str = "", tags: str = "") -> dict:
    """
    Save an inventory item to Cortex. Use for tracking what you have and where.

    Args:
        text: The inventory description (e.g., "Eggs, milk, cheese")
        location: Optional location (e.g., "fridge", "pantry")
        tags: Optional comma-separated tags

    Returns:
        Confirmation with the saved inventory details
    """
    entities_extra = {"location": location} if location else {}
    return _save_memory(text, MemoryType.INVENTORY, "", "", tags, entities_extra=entities_extra)


def _keyword_search_firestore(query: str, limit: int = 10) -> list[dict]:
    """
    Perform keyword search on Firestore documents.

    Searches text, summary, and enhanced_text fields for exact word matches.
    Returns results with keyword match scores.

    Args:
        query: Search query string
        limit: Maximum results to return

    Returns:
        List of result dicts with 'id', 'score', 'data', 'match_type'
    """
    import re

    if not _USE_PRODUCTION:
        return []

    client = _get_firestore_client()
    if not client:
        return []

    query_lower = query.lower()
    query_words = set(re.findall(r"\b[a-z0-9]+\b", query_lower))

    if not query_words:
        return []

    try:
        # Fetch all documents (for a personal second brain, this is fine)
        # For massive scale, consider Algolia or Elasticsearch
        collection = client.collection(_COLLECTION_NAME)
        docs = collection.stream()

        scored_results = []
        for doc in docs:
            data = doc.to_dict()

            # Combine searchable fields
            searchable_text = " ".join([
                data.get("text", ""),
                data.get("summary", ""),
                data.get("enhanced_text", ""),
                " ".join(data.get("entities", {}).get("tags", []) or []),
            ]).lower()

            text_words = set(re.findall(r"\b[a-z0-9]+\b", searchable_text))
            matches = query_words.intersection(text_words)

            if matches:
                # Score based on match percentage + bonus for exact phrase
                base_score = len(matches) / len(query_words)

                # Bonus for exact phrase match
                if query_lower in searchable_text:
                    base_score += 0.5  # 50% bonus for exact phrase

                # Bonus for match in summary (more relevant)
                summary_lower = data.get("summary", "").lower()
                if any(word in summary_lower for word in matches):
                    base_score += 0.2

                scored_results.append({
                    "id": data.get("id", doc.id),
                    "score": base_score,
                    "data": data,
                    "match_type": "keyword",
                    "matched_words": list(matches),
                })

        # Sort by score descending
        scored_results.sort(key=lambda x: x["score"], reverse=True)
        return scored_results[:limit]

    except Exception as e:
        print(f"[Search] Keyword search error: {e}")
        return []


def _vector_search_firestore(query_embedding: list[float], limit: int = 10) -> list[dict]:
    """
    Perform vector similarity search on Firestore.

    Args:
        query_embedding: Query embedding vector
        limit: Maximum results to return

    Returns:
        List of result dicts with 'id', 'score', 'data', 'match_type'
    """
    if not _USE_PRODUCTION or not query_embedding:
        return []

    try:
        from google.cloud.firestore_v1.vector import Vector
        from google.cloud.firestore_v1.base_vector_query import DistanceMeasure

        client = _get_firestore_client()
        if not client:
            return []

        collection = client.collection(_COLLECTION_NAME)

        vector_query = collection.find_nearest(
            vector_field="embedding",
            query_vector=Vector(query_embedding),
            distance_measure=DistanceMeasure.COSINE,
            limit=limit,
        )

        results = []
        for doc in vector_query.stream():
            data = doc.to_dict()
            results.append({
                "id": data.get("id", doc.id),
                "score": 1.0,  # Vector search doesn't return scores easily, use 1.0
                "data": data,
                "match_type": "semantic",
            })

        return results

    except Exception as e:
        print(f"[Search] Vector search error: {type(e).__name__}: {e}")
        return []


def _merge_search_results(vector_results: list[dict], keyword_results: list[dict], limit: int = 5) -> list[dict]:
    """
    Merge vector and keyword search results with intelligent ranking.

    Ranking strategy:
    - Exact keyword matches get priority (1.5x boost)
    - Semantic matches are valuable but secondary
    - Deduplicate by ID, keeping highest score
    - Results appearing in both get combined boost

    Args:
        vector_results: Results from vector search
        keyword_results: Results from keyword search
        limit: Maximum results to return

    Returns:
        Merged and ranked list of result dicts
    """
    # Track results by ID with scores
    merged = {}

    # Process keyword results first (higher priority for exact matches)
    for result in keyword_results:
        doc_id = result["id"]
        # Keyword matches get 1.5x boost
        score = result["score"] * 1.5
        merged[doc_id] = {
            "id": doc_id,
            "score": score,
            "data": result["data"],
            "match_types": ["keyword"],
            "matched_words": result.get("matched_words", []),
        }

    # Process vector results
    for result in vector_results:
        doc_id = result["id"]
        if doc_id in merged:
            # Appears in both - boost score
            merged[doc_id]["score"] += 0.5
            merged[doc_id]["match_types"].append("semantic")
        else:
            merged[doc_id] = {
                "id": doc_id,
                "score": result["score"],
                "data": result["data"],
                "match_types": ["semantic"],
                "matched_words": [],
            }

    # Sort by score descending
    sorted_results = sorted(merged.values(), key=lambda x: x["score"], reverse=True)

    return sorted_results[:limit]


def search_memories(query: str, limit: int = 5) -> dict:
    """
    Search through saved memories using hybrid search (semantic + keyword).

    Combines vector similarity search with keyword matching for best results:
    - Vector search: Finds semantically similar memories
    - Keyword search: Finds exact word matches (names, dates, specific terms)

    Args:
        query: What to search for (e.g., "dentist appointment", "Chloe")
        limit: Maximum number of results to return (default 5)

    Returns:
        List of matching memories with their details
    """
    print(f"[Search] Hybrid search for: {query}")

    vector_results = []
    keyword_results = []

    if _USE_PRODUCTION:
        # Run both searches
        # 1. Vector search (semantic similarity)
        query_embedding = generate_embedding(query)
        if query_embedding:
            print(f"[Search] Running vector search...")
            vector_results = _vector_search_firestore(query_embedding, limit=limit * 2)
            print(f"[Search] Vector search found {len(vector_results)} results")

        # 2. Keyword search (exact matches)
        print(f"[Search] Running keyword search...")
        keyword_results = _keyword_search_firestore(query, limit=limit * 2)
        print(f"[Search] Keyword search found {len(keyword_results)} results")

        # 3. Merge results
        merged_results = _merge_search_results(vector_results, keyword_results, limit=limit)
        print(f"[Search] Merged to {len(merged_results)} unique results")

        if merged_results:
            # Format results for response
            results = []
            for item in merged_results:
                data = item["data"]
                result = {
                    "id": item["id"],
                    "type": data.get("memory_type", "Note"),
                    "text": data.get("text", "")[:200] + "..." if len(data.get("text", "")) > 200 else data.get("text", ""),
                    "created_at": data.get("created_at", ""),
                    "match": "+".join(item["match_types"]),  # e.g., "keyword+semantic"
                }
                # Add matched words if keyword match
                if item.get("matched_words"):
                    result["matched"] = ", ".join(item["matched_words"][:5])
                # Add enhanced fields
                if data.get("summary"):
                    result["summary"] = data["summary"]
                if data.get("domain"):
                    result["domain"] = data["domain"]
                results.append(result)

            return {
                "message": f"Found {len(results)} result(s) for '{query}' (hybrid search).",
                "results": results
            }

    # Fallback: in-memory keyword matching (development mode)
    print("[Search] Using in-memory keyword matching (development mode)")
    all_memories = _get_all_memories(limit=100)

    if not all_memories:
        return {"message": "No memories found.", "results": []}

    import re
    query_lower = query.lower()
    query_words = set(re.findall(r"\b[a-z0-9]+\b", query_lower))

    if not query_words:
        return {"message": "Please provide search terms.", "results": []}

    scored = []
    for memory in all_memories:
        text_lower = memory.text.lower()
        text_words = set(re.findall(r"\b[a-z0-9]+\b", text_lower))
        matches = len(query_words.intersection(text_words))
        if matches > 0:
            scored.append((matches / len(query_words), memory))

    scored.sort(key=lambda x: x[0], reverse=True)

    results = []
    for score, memory in scored[:limit]:
        result = {
            "id": memory.id,
            "type": memory.memory_type.value if hasattr(memory.memory_type, 'value') else str(memory.memory_type),
            "text": memory.text[:200] + "..." if len(memory.text) > 200 else memory.text,
            "relevance": f"{score:.0%}",
            "created_at": memory.created_at,
        }
        if hasattr(memory, 'summary') and memory.summary:
            result["summary"] = memory.summary
        if hasattr(memory, 'domain') and memory.domain:
            result["domain"] = memory.domain.value if hasattr(memory.domain, 'value') else str(memory.domain)
        results.append(result)

    if not results:
        return {"message": f"No results found for '{query}'.", "results": []}

    return {
        "message": f"Found {len(results)} result(s) for '{query}'.",
        "results": results
    }


def list_tasks(status: str = "pending", limit: int = 10) -> dict:
    """
    List tasks with optional status filter.

    Args:
        status: Filter by status - "pending", "done", or "all" (default: pending)
        limit: Maximum number of tasks to return

    Returns:
        List of tasks matching the filter
    """
    return _list_by_type(MemoryType.TASK, status, limit)


def list_events(limit: int = 10) -> dict:
    """
    List upcoming events.

    Args:
        limit: Maximum number of events to return

    Returns:
        List of events sorted by date
    """
    return _list_by_type(MemoryType.EVENT, "all", limit)


def mark_task_done(task_id: str) -> dict:
    """
    Mark a task as completed.

    If the task has a recurrence pattern (e.g., "weekly", "every day"),
    automatically creates the next occurrence.

    Args:
        task_id: The ID of the task to mark as done

    Returns:
        Confirmation of the update, plus next occurrence if recurring
    """
    task_text = ""
    task_data = {}

    if _USE_PRODUCTION:
        try:
            client = _get_firestore_client()
            if client:
                doc_ref = client.collection(_COLLECTION_NAME).document(task_id)
                doc = doc_ref.get()
                if not doc.exists:
                    return {"error": f"Task {task_id} not found."}

                task_data = doc.to_dict()
                task_text = task_data.get("text", "")

                doc_ref.update({
                    "status": MemoryStatus.DONE.value,
                    "updated_at": datetime.now(EST).strftime("%Y-%m-%d %H:%M:%S EST")
                })

                # Also update Sheets
                try:
                    from .sheets_sync import update_master_index
                    update_master_index(task_id, {"Status": MemoryStatus.DONE.value})
                except Exception:
                    pass

        except Exception as e:
            return {"error": f"Failed to update: {str(e)}"}
    else:
        if task_id not in _memory_store:
            return {"error": f"Task {task_id} not found."}
        memory = _memory_store[task_id]
        task_text = memory.text
        task_data = {
            "text": memory.text,
            "entities": memory.entities if hasattr(memory, 'entities') else {}
        }
        from dataclasses import replace
        _memory_store[task_id] = replace(
            memory,
            status=MemoryStatus.DONE,
            updated_at=datetime.now(EST).strftime("%Y-%m-%d %H:%M:%S EST")
        )

    # Check for recurrence pattern and create next occurrence
    recurrence = _detect_recurrence_pattern(task_text)
    if recurrence.get("is_recurring"):
        next_task = _create_next_occurrence(task_data, recurrence)
        return {
            "message": f"Task {task_id} marked as done!",
            "recurring": True,
            "frequency": recurrence.get("frequency"),
            "next_occurrence": next_task.get("id"),
            "next_due": next_task.get("due_date"),
            "insight": f"This is a {recurrence.get('frequency')} task. Created next occurrence for {next_task.get('due_date')}."
        }

    return {"message": f"Task {task_id} marked as done!"}


def delete_memory_item(memory_id: str) -> dict:
    """
    Delete a memory from Cortex (removes from both Firestore and Sheets).

    Args:
        memory_id: The ID of the memory to delete

    Returns:
        Confirmation of deletion
    """
    if _USE_PRODUCTION:
        try:
            client = _get_firestore_client()
            if client:
                doc_ref = client.collection(_COLLECTION_NAME).document(memory_id)
                doc = doc_ref.get()
                if not doc.exists:
                    return {"error": f"Memory {memory_id} not found."}
                doc_ref.delete()

                # Also delete from Sheets
                try:
                    from .sheets_sync import delete_from_master_index
                    delete_from_master_index(memory_id)
                except Exception:
                    pass

                return {"message": f"Memory {memory_id} deleted."}
        except Exception as e:
            return {"error": f"Failed to delete: {str(e)}"}
    else:
        if memory_id not in _memory_store:
            return {"error": f"Memory {memory_id} not found."}
        del _memory_store[memory_id]
        return {"message": f"Memory {memory_id} deleted."}


def process_receipt(image_base64: str) -> dict:
    """
    Process a receipt image and extract structured data.

    Uses Gemini's vision capabilities to extract:
    - Date: The receipt date
    - Store: Merchant/store name
    - Total: Total amount paid
    - Category: Auto-detected expense category

    Args:
        image_base64: Base64-encoded image data

    Returns:
        dict with extracted receipt data or error
    """
    import base64
    from google import genai
    from google.genai import types

    print(f"[Receipt] Processing receipt image ({len(image_base64)} chars base64)...")

    try:
        # Initialize Gemini client
        client = genai.Client()

        # Decode base64 to bytes
        image_bytes = base64.b64decode(image_base64)

        # Create the prompt for receipt extraction
        extraction_prompt = """Analyze this receipt image and extract the following information:

1. Date: The date on the receipt (format: YYYY-MM-DD)
2. Store: The store or merchant name
3. Total: The total amount paid (include currency symbol, e.g., $45.67)
4. Category: Categorize this expense as one of:
   - Food & Dining (restaurants, cafes, fast food)
   - Groceries (supermarkets, grocery stores)
   - Transportation (gas, parking, transit, rideshare)
   - Shopping (retail, clothing, electronics)
   - Entertainment (movies, games, events)
   - Bills & Utilities (phone, internet, utilities)
   - Healthcare (pharmacy, medical)
   - Travel (hotels, flights, vacation)
   - Other (anything else)

Respond in this exact JSON format:
{
  "date": "YYYY-MM-DD",
  "store": "Store Name",
  "total": "$XX.XX",
  "category": "Category Name"
}

If you cannot read a field clearly, make your best guess based on context.
If the image is not a receipt, respond with:
{"error": "This doesn't appear to be a receipt"}"""

        # Call Gemini with the image
        response = client.models.generate_content(
            model="gemini-2.0-flash",
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"),
                extraction_prompt
            ]
        )

        # Parse the response
        response_text = response.text.strip()
        print(f"[Receipt] Gemini response: {response_text}")

        # Extract JSON from response (handle markdown code blocks)
        if "```json" in response_text:
            response_text = response_text.split("```json")[1].split("```")[0].strip()
        elif "```" in response_text:
            response_text = response_text.split("```")[1].split("```")[0].strip()

        import json
        receipt_data = json.loads(response_text)

        if "error" in receipt_data:
            return receipt_data

        # Parse amount from total string (e.g., "$45.67" -> 45.67)
        total_str = receipt_data.get("total", "$0.00")
        try:
            amount = float(total_str.replace("$", "").replace(",", "").strip())
        except ValueError:
            amount = 0.0

        # Save to Transactions sheet (unified financial tracker)
        from .sheets_sync import append_transaction
        success = append_transaction(
            date=receipt_data.get("date", "Unknown"),
            description=receipt_data.get("store", "Unknown"),
            amount=amount,
            category=receipt_data.get("category", "Other"),
            source="Receipt",
            account="",
            tags="",
            receipt_link="",
            matched=False,
            notes="Scanned receipt"
        )

        if success:
            return {
                "type": "receipt",
                "message": "Receipt processed and saved!",
                "date": receipt_data.get("date"),
                "store": receipt_data.get("store"),
                "total": receipt_data.get("total"),
                "category": receipt_data.get("category")
            }
        else:
            return {"error": "Failed to save receipt to spreadsheet"}

    except json.JSONDecodeError as e:
        print(f"[Receipt] JSON parse error: {e}")
        return {"error": f"Could not parse receipt data: {str(e)}"}
    except Exception as e:
        print(f"[Receipt] Error processing receipt: {e}")
        import traceback
        traceback.print_exc()
        return {"error": f"Failed to process receipt: {str(e)}"}


def detect_pdf_type(pdf_bytes: bytes) -> dict:
    """
    Detect the type of PDF document using Gemini.

    Quickly classifies the PDF to determine routing:
    - credit_card_statement: Credit card statement with transactions
    - bank_statement: Bank account statement with transactions
    - receipt: Receipt or invoice
    - other: Other document types

    Args:
        pdf_bytes: Raw PDF file bytes

    Returns:
        dict with "type" and "account_name" (if detected)
    """
    from google import genai
    from google.genai import types

    print(f"[PDF Detect] Classifying PDF ({len(pdf_bytes)} bytes)...")

    try:
        client = genai.Client()

        classification_prompt = """Quickly classify this PDF document. Look at the first page and determine:

1. Is this a CREDIT CARD STATEMENT? (shows credit card transactions, payments, balances)
2. Is this a BANK STATEMENT? (shows checking/savings account transactions, deposits, withdrawals)
3. Is this a RECEIPT or INVOICE? (single purchase, one merchant, one total)
4. Is this something else? (article, contract, form, etc.)

Also identify the bank/card issuer name if visible (e.g., "Chase", "Amex", "TD", "RBC", "Cathay", "Rogers").

Respond in this exact JSON format:
{
    "type": "credit_card_statement" or "bank_statement" or "receipt" or "other",
    "account_name": "Bank/Card Name" or "Unknown",
    "confidence": "high" or "medium" or "low"
}

Return ONLY the JSON, no other text."""

        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                classification_prompt
            ]
        )

        response_text = response.text.strip()
        print(f"[PDF Detect] Response: {response_text}")

        # Parse JSON
        if "```json" in response_text:
            response_text = response_text.split("```json")[1].split("```")[0].strip()
        elif "```" in response_text:
            response_text = response_text.split("```")[1].split("```")[0].strip()

        import json
        result = json.loads(response_text)

        doc_type = result.get("type", "other")
        account_name = result.get("account_name", "Unknown")

        print(f"[PDF Detect] Detected: {doc_type}, Account: {account_name}")

        return {
            "type": doc_type,
            "account_name": account_name if account_name != "Unknown" else None,
            "confidence": result.get("confidence", "medium")
        }

    except Exception as e:
        print(f"[PDF Detect] Error: {e}")
        return {"type": "other", "account_name": None, "confidence": "low"}


def process_pdf(pdf_bytes: bytes, filename: str = "document.pdf", user_id: str = "default") -> dict:
    """
    Process a PDF document - extract text and save as searchable memory.

    Uses Gemini's native PDF support to extract and understand content.

    Args:
        pdf_bytes: Raw PDF file bytes
        filename: Original filename
        user_id: User identifier for Cloud Storage organization

    Returns:
        dict with extracted content and saved memory info
    """
    import base64
    import json
    from google import genai
    from google.genai import types

    print(f"[PDF] Processing PDF: {filename} ({len(pdf_bytes)} bytes)")

    try:
        # Upload to Cloud Storage first
        from .cloud_storage import upload_file
        gcs_uri = upload_file(
            file_bytes=pdf_bytes,
            filename=filename,
            content_type="application/pdf",
            user_id=user_id
        )

        if not gcs_uri:
            print("[PDF] Warning: Failed to upload to Cloud Storage, continuing without GCS link")

        # Initialize Gemini client
        client = genai.Client()

        # Create extraction prompt
        extraction_prompt = """Analyze this PDF document and extract the following information:

1. Document Type: What kind of document is this? (invoice, receipt, contract, article, form, letter, manual, report, other)
2. Title/Subject: What is this document about?
3. Key Information: Extract the most important facts, dates, amounts, names, and details
4. Summary: A 2-3 sentence summary of the document content
5. Searchable Text: The main text content that should be searchable

Respond in this exact JSON format:
{
  "document_type": "invoice|receipt|contract|article|form|letter|manual|report|other",
  "title": "Document title or subject",
  "key_info": {
    "dates": ["YYYY-MM-DD"],
    "amounts": ["$XX.XX"],
    "people": ["Name"],
    "organizations": ["Org Name"],
    "other": ["Important detail"]
  },
  "summary": "2-3 sentence summary",
  "full_text": "The complete extracted text content (up to 2000 chars)"
}

If this is a receipt or invoice, include payment details in key_info.
If you cannot read the PDF clearly, provide your best interpretation."""

        # Call Gemini with the PDF
        response = client.models.generate_content(
            model="gemini-2.0-flash",
            contents=[
                types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                extraction_prompt
            ]
        )

        response_text = response.text.strip()
        print(f"[PDF] Gemini response: {response_text[:200]}...")

        # Parse JSON response
        if "```json" in response_text:
            response_text = response_text.split("```json")[1].split("```")[0].strip()
        elif "```" in response_text:
            response_text = response_text.split("```")[1].split("```")[0].strip()

        pdf_data = json.loads(response_text)

        # Determine memory type based on document type
        doc_type = pdf_data.get("document_type", "other").lower()
        if doc_type in ["invoice", "receipt"]:
            # Save as receipt if it's a financial document
            key_info = pdf_data.get("key_info", {})
            amounts = key_info.get("amounts", [])
            total_str = amounts[0] if amounts else "$0.00"
            dates = key_info.get("dates", [])
            date = dates[0] if dates else datetime.now(EST).strftime("%Y-%m-%d")
            orgs = key_info.get("organizations", [])
            store = orgs[0] if orgs else pdf_data.get("title", "Unknown")

            # Parse amount from total string
            try:
                amount = float(total_str.replace("$", "").replace(",", "").strip())
            except ValueError:
                amount = 0.0

            # Save to Transactions sheet (unified financial tracker)
            from .sheets_sync import append_transaction
            append_transaction(
                date=date,
                description=store,
                amount=amount,
                category="Other",
                source="Receipt",
                account="",
                tags="",
                receipt_link=gcs_uri or "",
                matched=False,
                notes="PDF receipt"
            )

            # Save to Firestore for semantic search
            save_transaction_to_firestore(
                date=date,
                description=store,
                amount=amount,
                category="Other",
                account="",
                source="Receipt",
                tags=["receipt", "pdf"]
            )

            return {
                "type": "receipt_pdf",
                "message": f"PDF receipt processed and saved!",
                "document_type": doc_type,
                "title": pdf_data.get("title"),
                "date": date,
                "store": store,
                "total": total_str,
                "gcs_uri": gcs_uri
            }

        # For other document types, save as Note
        title = pdf_data.get("title", filename)
        summary = pdf_data.get("summary", "")
        full_text = pdf_data.get("full_text", "")[:2000]  # Limit text length

        # Build memory text
        memory_text = f"[PDF: {title}]\n\n{summary}\n\n{full_text}"

        # Extract entities from key_info
        key_info = pdf_data.get("key_info", {})
        entities_extra = {}
        if key_info.get("dates"):
            entities_extra["dates"] = key_info["dates"]
        if key_info.get("people"):
            entities_extra["people"] = key_info["people"]
        if key_info.get("amounts"):
            entities_extra["amounts"] = key_info["amounts"]

        # Save the memory with gcs_uri
        save_result = _save_memory(
            text=memory_text,
            memory_type=MemoryType.NOTE,
            entities_extra=entities_extra,
            use_ai_enhancement=False,  # We already have AI analysis
            gcs_uri=gcs_uri
        )

        return {
            "type": "document_pdf",
            "message": f"PDF document saved: {title}",
            "document_type": doc_type,
            "title": title,
            "summary": summary,
            "key_info": key_info,
            "memory_id": save_result.get("memory_id") or save_result.get("id"),
            "gcs_uri": gcs_uri
        }

    except json.JSONDecodeError as e:
        print(f"[PDF] JSON parse error: {e}")
        return {"error": f"Could not parse PDF content: {str(e)}"}
    except Exception as e:
        print(f"[PDF] Error processing PDF: {e}")
        import traceback
        traceback.print_exc()
        return {"error": f"Failed to process PDF: {str(e)}"}


def process_credit_card_statement(
    pdf_bytes: bytes,
    account_name: str = "Credit Card",
    filename: str = "statement.pdf"
) -> dict:
    """
    Process a credit card statement PDF and extract all transactions.

    Uses Gemini Vision to parse the statement and extract individual transactions,
    then saves each to the unified Transactions sheet.

    Args:
        pdf_bytes: Raw PDF file content
        account_name: Name of the credit card account (e.g., "Chase", "Amex")
        filename: Original filename for storage

    Returns:
        dict with transaction count, total, category breakdown, and any matches
    """
    import json
    from google import genai
    from google.genai import types
    from .cloud_storage import upload_file
    from .sheets_sync import append_transactions_batch, get_transactions

    print(f"[CC Statement] Processing {account_name} statement ({len(pdf_bytes)} bytes)")

    # Upload to Cloud Storage
    gcs_uri = upload_file(
        file_bytes=pdf_bytes,
        filename=filename,
        content_type="application/pdf",
        user_id="statements"
    )
    print(f"[CC Statement] Uploaded to: {gcs_uri}")

    # Prepare Gemini prompt for transaction extraction
    extraction_prompt = """You are a financial document parser. Extract ALL individual transactions from this credit card statement PDF.

CRITICAL: Look for the transaction list/activity section. Each line item with a date, merchant name, and dollar amount is a transaction. Extract EVERY SINGLE ONE.

Return a JSON object with this exact structure:
{
    "statement_period": {
        "start_date": "YYYY-MM-DD",
        "end_date": "YYYY-MM-DD"
    },
    "account_info": {
        "last_4_digits": "1234",
        "total_balance": 1234.56,
        "minimum_payment": 25.00,
        "due_date": "YYYY-MM-DD"
    },
    "transactions": [
        {
            "date": "YYYY-MM-DD",
            "description": "MERCHANT NAME - cleaned up, no extra codes",
            "amount": 123.45,
            "category": "one of: Food & Dining, Groceries, Transportation, Shopping, Entertainment, Bills & Utilities, Healthcare, Travel, Subscriptions, Gas, Other"
        }
    ]
}

IMPORTANT RULES:
- Extract EVERY transaction line item - there may be 10, 20, 50+ transactions
- Each purchase, payment, fee, or credit should be a separate entry
- Amounts: POSITIVE for charges/purchases, NEGATIVE for payments/credits/refunds
- Clean merchant names: "AMAZON.COM*1A2B3C SEATTLE WA" → "Amazon"
- Dates in YYYY-MM-DD format (convert from MM/DD or other formats)
- DO NOT summarize - list each transaction individually
- Return ONLY valid JSON, no markdown code blocks"""

    try:
        # Initialize Gemini client (use new google.genai API for proper PDF handling)
        client = genai.Client()

        # Call Gemini with the PDF using proper Part.from_bytes
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                extraction_prompt
            ]
        )

        response_text = response.text.strip()
        print(f"[CC Statement] Raw response: {response_text[:500]}...")

        # Clean up markdown code blocks if present
        if "```json" in response_text:
            response_text = response_text.split("```json")[1].split("```")[0].strip()
        elif "```" in response_text:
            response_text = response_text.split("```")[1]
            if response_text.startswith("json"):
                response_text = response_text[4:]
            response_text = response_text.strip()

        result = json.loads(response_text)
        transactions = result.get("transactions", [])
        statement_period = result.get("statement_period", {})
        account_info = result.get("account_info", {})

        print(f"[CC Statement] Extracted {len(transactions)} transactions")

        # Track results
        saved_count = 0
        total_charges = 0.0
        total_credits = 0.0
        categories = {}
        duplicates_found = 0
        receipts_matched = 0

        # Collect transactions for batch saves (Sheets + Firestore)
        # This avoids 2N API calls by doing 2 batch calls instead
        sheets_batch = []
        firestore_batch = []

        # Get existing transactions to check for duplicates
        existing = get_transactions(
            start_date=statement_period.get("start_date"),
            end_date=statement_period.get("end_date")
        )
        existing_set = set()
        for tx in existing:
            # Create a key for duplicate detection: date + amount
            key = f"{tx.get('date')}|{tx.get('amount')}"
            existing_set.add(key)

        # Pre-fetch all receipts for the statement period ONCE (avoids N API calls)
        # Extend date range by 3 days on each side to account for fuzzy matching
        from datetime import datetime, timedelta
        try:
            period_start = datetime.strptime(statement_period.get("start_date", ""), "%Y-%m-%d")
            period_end = datetime.strptime(statement_period.get("end_date", ""), "%Y-%m-%d")
            receipt_start = (period_start - timedelta(days=3)).strftime("%Y-%m-%d")
            receipt_end = (period_end + timedelta(days=3)).strftime("%Y-%m-%d")
        except ValueError:
            # Fallback to None (will use per-transaction API calls)
            receipt_start, receipt_end = None, None

        cached_receipts = None
        if receipt_start and receipt_end:
            cached_receipts = get_transactions(
                start_date=receipt_start,
                end_date=receipt_end,
                source="Receipt"
            )
            print(f"[CC Statement] Pre-fetched {len(cached_receipts)} receipts for matching")

        # Process each transaction
        for tx in transactions:
            tx_date = tx.get("date", "")
            tx_desc = tx.get("description", "Unknown")
            tx_amount = float(tx.get("amount", 0))
            tx_category = tx.get("category", "Other")

            # Check for duplicates
            dup_key = f"{tx_date}|{tx_amount}"
            if dup_key in existing_set:
                duplicates_found += 1
                print(f"[CC Statement] Skipping duplicate: {tx_date} ${tx_amount} {tx_desc[:30]}")
                continue

            # Track totals
            if tx_amount >= 0:
                total_charges += tx_amount
            else:
                total_credits += abs(tx_amount)

            # Track categories
            categories[tx_category] = categories.get(tx_category, 0) + abs(tx_amount)

            # Try to match with existing receipts (using pre-fetched cache)
            matched = False
            receipt_link = ""
            matching_receipt = find_matching_receipt(tx_date, tx_amount, tx_desc, cached_receipts)
            if matching_receipt:
                matched = True
                receipt_link = f"receipt:{matching_receipt.get('id', '')}"
                receipts_matched += 1
                print(f"[CC Statement] Matched to receipt: {matching_receipt.get('description')}")

            # Collect for batch Sheets save (instead of individual API calls)
            sheets_batch.append({
                "date": tx_date,
                "description": tx_desc,
                "amount": tx_amount,
                "category": tx_category,
                "source": "CC",
                "account": account_name,
                "tags": "",
                "receipt_link": receipt_link,
                "matched": matched,
                "notes": f"From {account_name} statement"
            })

            # Collect for batch Firestore save
            firestore_batch.append({
                "date": tx_date,
                "description": tx_desc,
                "amount": tx_amount,
                "category": tx_category,
                "account": account_name,
                "source": "CC",
                "tags": ["credit_card", account_name.lower().replace(" ", "_")]
            })

            saved_count += 1
            existing_set.add(dup_key)  # Prevent duplicates within same statement

        # Batch save to Sheets (2 API calls instead of 2N)
        if sheets_batch:
            print(f"[CC Statement] Batch saving {len(sheets_batch)} transactions to Sheets...")
            success_count, fail_count = append_transactions_batch(sheets_batch)
            print(f"[CC Statement] Sheets batch result: {success_count} saved, {fail_count} failed")

        # Batch save to Firestore (1 API call for embeddings)
        if firestore_batch:
            print(f"[CC Statement] Batch saving {len(firestore_batch)} transactions to Firestore...")
            save_transactions_to_firestore_batch(firestore_batch)

        # Sort categories by amount
        sorted_categories = sorted(
            categories.items(),
            key=lambda x: x[1],
            reverse=True
        )

        return {
            "type": "credit_card_statement",
            "message": f"Processed {account_name} statement: {saved_count} transactions saved",
            "account": account_name,
            "statement_period": statement_period,
            "account_info": account_info,
            "transactions_found": len(transactions),
            "transactions_saved": saved_count,
            "duplicates_skipped": duplicates_found,
            "receipts_matched": receipts_matched,
            "total_charges": round(total_charges, 2),
            "total_credits": round(total_credits, 2),
            "net_total": round(total_charges - total_credits, 2),
            "categories": sorted_categories,
            "gcs_uri": gcs_uri
        }

    except json.JSONDecodeError as e:
        print(f"[CC Statement] JSON parse error: {e}")
        return {"error": f"Could not parse statement: {str(e)}"}
    except Exception as e:
        print(f"[CC Statement] Error: {e}")
        import traceback
        traceback.print_exc()
        return {"error": f"Failed to process statement: {str(e)}"}


def process_bank_statement(
    pdf_bytes: bytes,
    account_name: str = "Bank Account",
    filename: str = "statement.pdf"
) -> dict:
    """
    Process a bank statement PDF and extract all transactions.

    Similar to credit card statements but also handles:
    - Income detection (deposits, direct deposits)
    - Transfer detection (between own accounts)
    - Check deposits and withdrawals
    - ATM transactions

    Args:
        pdf_bytes: Raw PDF file content
        account_name: Name of the bank account (e.g., "Chase Checking")
        filename: Original filename for storage

    Returns:
        dict with transaction count, totals, income vs expenses breakdown
    """
    import json
    from google import genai
    from google.genai import types
    from .cloud_storage import upload_file
    from .sheets_sync import append_transactions_batch, get_transactions

    print(f"[Bank Statement] Processing {account_name} statement ({len(pdf_bytes)} bytes)")

    # Upload to Cloud Storage
    gcs_uri = upload_file(
        file_bytes=pdf_bytes,
        filename=filename,
        content_type="application/pdf",
        user_id="statements"
    )
    print(f"[Bank Statement] Uploaded to: {gcs_uri}")

    # Prepare Gemini prompt for bank statement extraction
    extraction_prompt = """You are a financial document parser. Extract ALL individual transactions from this bank statement PDF.

CRITICAL: Look for the transaction list/activity section. Each line item showing a date, description, and dollar amount is a transaction. Extract EVERY SINGLE ONE.

Return a JSON object with this exact structure:
{
    "statement_period": {
        "start_date": "YYYY-MM-DD",
        "end_date": "YYYY-MM-DD"
    },
    "account_info": {
        "account_type": "Checking or Savings",
        "last_4_digits": "1234",
        "beginning_balance": 1234.56,
        "ending_balance": 2345.67
    },
    "transactions": [
        {
            "date": "YYYY-MM-DD",
            "description": "Clean description of transaction",
            "amount": 123.45,
            "transaction_type": "one of: deposit, withdrawal, transfer, check, atm, fee, interest, direct_deposit, payment",
            "category": "one of: Income, Transfer, Food & Dining, Groceries, Transportation, Shopping, Entertainment, Bills & Utilities, Healthcare, Travel, Subscriptions, Gas, ATM, Fees, Other"
        }
    ]
}

IMPORTANT RULES:
- Extract EVERY transaction line item - there may be 10, 20, 50+ transactions
- Each deposit, withdrawal, transfer, fee, or payment should be a separate entry
- POSITIVE amounts for deposits/credits (money coming IN)
- NEGATIVE amounts for withdrawals/debits (money going OUT)
- Clean descriptions: Remove extra codes, reference numbers
- Identify direct deposits, payroll as "Income" category
- Identify Zelle, Venmo, PayPal as transfers
- Dates in YYYY-MM-DD format (convert from MM/DD or other formats)
- DO NOT summarize - list each transaction individually
- Return ONLY valid JSON, no markdown code blocks"""

    try:
        # Initialize Gemini client (use new google.genai API for proper PDF handling)
        client = genai.Client()

        # Call Gemini with the PDF using proper Part.from_bytes
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                extraction_prompt
            ]
        )

        response_text = response.text.strip()
        print(f"[Bank Statement] Raw response: {response_text[:500]}...")

        # Clean up markdown code blocks if present
        if "```json" in response_text:
            response_text = response_text.split("```json")[1].split("```")[0].strip()
        elif "```" in response_text:
            response_text = response_text.split("```")[1]
            if response_text.startswith("json"):
                response_text = response_text[4:]
            response_text = response_text.strip()

        result = json.loads(response_text)
        transactions = result.get("transactions", [])
        statement_period = result.get("statement_period", {})
        account_info = result.get("account_info", {})

        print(f"[Bank Statement] Extracted {len(transactions)} transactions")

        # Track results
        saved_count = 0
        total_income = 0.0
        total_expenses = 0.0
        total_transfers = 0.0
        categories = {}
        duplicates_found = 0
        receipts_matched = 0

        # Collect transactions for batch saves (Sheets + Firestore)
        # This avoids 2N API calls by doing 2 batch calls instead
        sheets_batch = []
        firestore_batch = []

        # Get existing transactions to check for duplicates
        existing = get_transactions(
            start_date=statement_period.get("start_date"),
            end_date=statement_period.get("end_date")
        )
        existing_set = set()
        for tx in existing:
            key = f"{tx.get('date')}|{tx.get('amount')}"
            existing_set.add(key)

        # Pre-fetch all receipts for the statement period ONCE (avoids N API calls)
        # Extend date range by 3 days on each side to account for fuzzy matching
        from datetime import datetime, timedelta
        try:
            period_start = datetime.strptime(statement_period.get("start_date", ""), "%Y-%m-%d")
            period_end = datetime.strptime(statement_period.get("end_date", ""), "%Y-%m-%d")
            receipt_start = (period_start - timedelta(days=3)).strftime("%Y-%m-%d")
            receipt_end = (period_end + timedelta(days=3)).strftime("%Y-%m-%d")
        except ValueError:
            # Fallback to None (will use per-transaction API calls)
            receipt_start, receipt_end = None, None

        cached_receipts = None
        if receipt_start and receipt_end:
            cached_receipts = get_transactions(
                start_date=receipt_start,
                end_date=receipt_end,
                source="Receipt"
            )
            print(f"[Bank Statement] Pre-fetched {len(cached_receipts)} receipts for matching")

        # Process each transaction
        for tx in transactions:
            tx_date = tx.get("date", "")
            tx_desc = tx.get("description", "Unknown")
            tx_amount = float(tx.get("amount", 0))
            tx_type = tx.get("transaction_type", "")
            tx_category = tx.get("category", "Other")

            # Check for duplicates
            dup_key = f"{tx_date}|{tx_amount}"
            if dup_key in existing_set:
                duplicates_found += 1
                print(f"[Bank Statement] Skipping duplicate: {tx_date} ${tx_amount} {tx_desc[:30]}")
                continue

            # Track totals by type
            if tx_type == "transfer" or tx_category == "Transfer":
                total_transfers += abs(tx_amount)
            elif tx_amount > 0:
                total_income += tx_amount
            else:
                total_expenses += abs(tx_amount)

            # Track categories (exclude transfers from category totals)
            if tx_category != "Transfer":
                categories[tx_category] = categories.get(tx_category, 0) + abs(tx_amount)

            # Add tags based on transaction type
            tags = []
            if tx_type in ("direct_deposit", "deposit") and tx_amount > 0:
                tags.append("income")
            if tx_type == "transfer":
                tags.append("transfer")

            # Try to match with existing receipts (using pre-fetched cache)
            matched = False
            receipt_link = ""
            matching_receipt = find_matching_receipt(tx_date, tx_amount, tx_desc, cached_receipts)
            if matching_receipt:
                matched = True
                receipt_link = f"receipt:{matching_receipt.get('id', '')}"
                receipts_matched += 1
                print(f"[Bank Statement] Matched to receipt: {matching_receipt.get('description')}")

            # Collect for batch Sheets save (instead of individual API calls)
            sheets_batch.append({
                "date": tx_date,
                "description": tx_desc,
                "amount": tx_amount,
                "category": tx_category,
                "source": "Bank",
                "account": account_name,
                "tags": ",".join(tags),
                "receipt_link": receipt_link,
                "matched": matched,
                "notes": f"From {account_name} statement"
            })

            # Collect for batch Firestore save
            firestore_tags = ["bank", account_name.lower().replace(" ", "_")] + tags
            firestore_batch.append({
                "date": tx_date,
                "description": tx_desc,
                "amount": tx_amount,
                "category": tx_category,
                "account": account_name,
                "source": "Bank",
                "tags": firestore_tags
            })

            saved_count += 1
            existing_set.add(dup_key)

        # Batch save to Sheets (2 API calls instead of 2N)
        if sheets_batch:
            print(f"[Bank Statement] Batch saving {len(sheets_batch)} transactions to Sheets...")
            success_count, fail_count = append_transactions_batch(sheets_batch)
            print(f"[Bank Statement] Sheets batch result: {success_count} saved, {fail_count} failed")

        # Batch save to Firestore (1 API call for embeddings)
        if firestore_batch:
            print(f"[Bank Statement] Batch saving {len(firestore_batch)} transactions to Firestore...")
            save_transactions_to_firestore_batch(firestore_batch)

        # Sort categories by amount
        sorted_categories = sorted(
            categories.items(),
            key=lambda x: x[1],
            reverse=True
        )

        return {
            "type": "bank_statement",
            "message": f"Processed {account_name} statement: {saved_count} transactions saved",
            "account": account_name,
            "statement_period": statement_period,
            "account_info": account_info,
            "transactions_found": len(transactions),
            "transactions_saved": saved_count,
            "duplicates_skipped": duplicates_found,
            "receipts_matched": receipts_matched,
            "total_income": round(total_income, 2),
            "total_expenses": round(total_expenses, 2),
            "total_transfers": round(total_transfers, 2),
            "net_cashflow": round(total_income - total_expenses, 2),
            "categories": sorted_categories,
            "gcs_uri": gcs_uri
        }

    except json.JSONDecodeError as e:
        print(f"[Bank Statement] JSON parse error: {e}")
        return {"error": f"Could not parse statement: {str(e)}"}
    except Exception as e:
        print(f"[Bank Statement] Error: {e}")
        import traceback
        traceback.print_exc()
        return {"error": f"Failed to process statement: {str(e)}"}


def _fuzzy_match_score(s1: str, s2: str) -> float:
    """
    Calculate similarity score between two strings (0.0 to 1.0).

    Uses a simple character-based approach suitable for merchant name matching.
    """
    if not s1 or not s2:
        return 0.0

    s1 = s1.lower().strip()
    s2 = s2.lower().strip()

    if s1 == s2:
        return 1.0

    # Remove common noise words
    noise = ["inc", "llc", "corp", "the", "co", "#", "*"]
    for word in noise:
        s1 = s1.replace(word, "")
        s2 = s2.replace(word, "")

    s1 = " ".join(s1.split())  # Normalize whitespace
    s2 = " ".join(s2.split())

    if s1 == s2:
        return 1.0

    # Check if one contains the other
    if s1 in s2 or s2 in s1:
        return 0.85

    # Character-based similarity (Jaccard on character pairs)
    def get_pairs(s):
        return set(s[i:i+2] for i in range(len(s) - 1)) if len(s) > 1 else {s}

    pairs1 = get_pairs(s1)
    pairs2 = get_pairs(s2)

    if not pairs1 or not pairs2:
        return 0.0

    intersection = len(pairs1 & pairs2)
    union = len(pairs1 | pairs2)

    return intersection / union if union > 0 else 0.0


def find_matching_receipt(
    date: str,
    amount: float,
    description: str,
    cached_receipts: list = None
) -> dict | None:
    """
    Find a receipt that matches a credit card or bank transaction.

    Uses fuzzy matching to account for:
    - Date differences (pending transactions can take 1-3 days)
    - Amount variations (tips added after authorization)
    - Merchant name variations (shortened names on statements)

    Args:
        date: Transaction date (YYYY-MM-DD)
        amount: Transaction amount
        description: Merchant/transaction description
        cached_receipts: Optional pre-fetched list of receipts (avoids API calls in loops)

    Returns:
        Matching receipt dict with id and match_score, or None
    """
    from datetime import datetime, timedelta
    from .sheets_sync import get_transactions

    print(f"[Match] Looking for receipt matching: {date} ${amount} {description[:30]}")

    try:
        # Parse transaction date
        tx_date = datetime.strptime(date, "%Y-%m-%d")

        # Use cached receipts if provided (batch optimization)
        if cached_receipts is not None:
            # Filter cached receipts by date range (±3 days)
            receipts = []
            for r in cached_receipts:
                try:
                    r_date = datetime.strptime(r.get("date", ""), "%Y-%m-%d")
                    if abs((tx_date - r_date).days) <= 3:
                        receipts.append(r)
                except ValueError:
                    pass
        else:
            # Fallback: fetch from API (for single-transaction use)
            start_date = (tx_date - timedelta(days=3)).strftime("%Y-%m-%d")
            end_date = (tx_date + timedelta(days=3)).strftime("%Y-%m-%d")
            receipts = get_transactions(
                start_date=start_date,
                end_date=end_date,
                source="Receipt"
            )

        if not receipts:
            print(f"[Match] No receipts found in date range")
            return None

        best_match = None
        best_score = 0.0

        for receipt in receipts:
            # Skip if already matched
            if receipt.get("matched"):
                continue

            # Amount matching (within $0.50 for tips)
            receipt_amount = abs(float(receipt.get("amount", 0)))
            tx_amount = abs(amount)
            amount_diff = abs(receipt_amount - tx_amount)

            if amount_diff > 0.50:
                continue  # Amount too different

            # Date matching (calculate days difference)
            try:
                receipt_date = datetime.strptime(receipt.get("date", ""), "%Y-%m-%d")
                days_diff = abs((tx_date - receipt_date).days)
            except ValueError:
                days_diff = 99  # Invalid date

            if days_diff > 3:
                continue  # Date too far

            # Merchant name matching
            receipt_desc = receipt.get("description", "")
            name_score = _fuzzy_match_score(description, receipt_desc)

            if name_score < 0.5:
                continue  # Names too different

            # Calculate overall match score
            # Weight: 40% name, 30% amount, 30% date
            amount_score = 1.0 - (amount_diff / 0.50) if amount_diff <= 0.50 else 0
            date_score = 1.0 - (days_diff / 3.0)

            overall_score = (name_score * 0.4) + (amount_score * 0.3) + (date_score * 0.3)

            if overall_score > best_score and overall_score >= 0.7:
                best_score = overall_score
                best_match = {
                    "id": receipt.get("id"),
                    "date": receipt.get("date"),
                    "description": receipt_desc,
                    "amount": receipt_amount,
                    "match_score": round(overall_score, 2)
                }

        if best_match:
            print(f"[Match] Found match: {best_match['description']} (score: {best_match['match_score']})")
        else:
            print(f"[Match] No matching receipt found")

        return best_match

    except Exception as e:
        print(f"[Match] Error finding receipt: {e}")
        return None


def link_receipt_to_transaction(
    transaction_date: str,
    transaction_amount: float,
    receipt_id: str,
    receipt_link: str = ""
) -> bool:
    """
    Link a receipt to a transaction by updating the Matched column.

    Args:
        transaction_date: Date of the transaction
        transaction_amount: Amount of the transaction
        receipt_id: ID of the matching receipt
        receipt_link: Optional GCS URI or link to the receipt

    Returns:
        True if linking succeeded
    """
    from .sheets_sync import update_transaction_matched

    print(f"[Link] Linking receipt {receipt_id} to transaction {transaction_date} ${transaction_amount}")

    try:
        # Update the transaction as matched
        success = update_transaction_matched(
            date=transaction_date,
            amount=transaction_amount,
            matched=True,
            receipt_link=receipt_link or f"receipt:{receipt_id}"
        )

        if success:
            print(f"[Link] Successfully linked: Receipt {receipt_id} <-> Transaction {transaction_date}")
        else:
            print(f"[Link] Could not find transaction to link")

        return success
    except Exception as e:
        print(f"[Link] Error linking: {e}")
        return False


# =============================================================================
# Phase D: Budget Tracking with Alerts
# =============================================================================

def check_budget_status(category: str | None = None) -> dict:
    """
    Check budget status for one or all categories.

    Calculates current spending against budget limits and returns status
    information including amount spent, remaining budget, and alert status.

    Args:
        category: Optional category to check. If None, checks all categories.

    Returns:
        dict with:
            - status: "ok", "warning", or "exceeded"
            - budgets: list of budget status objects with:
                - category: budget category name
                - budget: monthly budget amount
                - spent: amount spent this month
                - remaining: budget minus spent
                - percent_used: percentage of budget used (0-100+)
                - status: "ok", "warning", or "exceeded"
    """
    from .sheets_sync import get_budgets, get_transactions

    print(f"[Budget] Checking budget status for: {category or 'all categories'}")

    # Get current month date range
    today = datetime.now(EST)
    month_start = today.replace(day=1).strftime("%Y-%m-%d")
    month_end = today.strftime("%Y-%m-%d")

    # Fetch budgets and transactions
    budgets = get_budgets()
    transactions = get_transactions(start_date=month_start, end_date=month_end)

    print(f"[Budget] Found {len(budgets)} budgets and {len(transactions)} transactions this month")

    if not budgets:
        return {
            "status": "ok",
            "message": "No budgets configured",
            "budgets": []
        }

    # Calculate spending per category from transactions
    # Note: Amounts should be negative for expenses; we use abs() for comparison
    spending_by_category: dict[str, float] = {}
    for tx in transactions:
        tx_category = tx.get("Category", "Other")
        try:
            tx_amount = abs(float(tx.get("Amount", 0)))
        except (ValueError, TypeError):
            tx_amount = 0.0
        spending_by_category[tx_category] = spending_by_category.get(tx_category, 0.0) + tx_amount

    # Build budget status list
    budget_statuses = []
    overall_status = "ok"

    for budget in budgets:
        budget_category = budget.get("Category", "")

        # Skip if filtering by category and this isn't the one
        if category and budget_category.lower() != category.lower():
            continue

        try:
            monthly_budget = float(budget.get("Monthly_Budget", 0))
        except (ValueError, TypeError):
            monthly_budget = 0.0

        try:
            alert_threshold = int(budget.get("Alert_Threshold", 80))
        except (ValueError, TypeError):
            alert_threshold = 80

        # Get spending for this category (case-insensitive match)
        spent = 0.0
        for cat_name, cat_spending in spending_by_category.items():
            if cat_name.lower() == budget_category.lower():
                spent = cat_spending
                break

        # Calculate metrics
        remaining = monthly_budget - spent
        percent_used = (spent / monthly_budget * 100) if monthly_budget > 0 else 0.0

        # Determine status
        if percent_used >= 100:
            status = "exceeded"
            overall_status = "exceeded"
        elif percent_used >= alert_threshold:
            status = "warning"
            if overall_status != "exceeded":
                overall_status = "warning"
        else:
            status = "ok"

        budget_statuses.append({
            "category": budget_category,
            "budget": monthly_budget,
            "spent": round(spent, 2),
            "remaining": round(remaining, 2),
            "percent_used": round(percent_used, 1),
            "status": status,
            "alert_threshold": alert_threshold,
        })

    # If filtering by category and no match found, return empty
    if category and not budget_statuses:
        return {
            "status": "ok",
            "message": f"No budget found for category: {category}",
            "budgets": []
        }

    return {
        "status": overall_status,
        "period": f"{month_start} to {month_end}",
        "budgets": budget_statuses,
    }


def get_budget_alerts() -> list[dict]:
    """
    Get categories that have exceeded their alert threshold.

    Checks all configured budgets and returns those where spending
    has reached or exceeded the alert threshold percentage.

    Returns:
        List of alert dictionaries with:
            - category: budget category name
            - budget: monthly budget amount
            - spent: amount spent this month
            - percent_used: percentage of budget used
            - status: "warning" or "exceeded"
            - message: human-readable alert message
    """
    print("[Budget] Checking for budget alerts")

    # Use check_budget_status to get all budget statuses
    budget_result = check_budget_status()
    all_budgets = budget_result.get("budgets", [])

    # Filter to only those at or above alert threshold
    alerts = []
    for budget in all_budgets:
        status = budget.get("status", "ok")
        if status in ("warning", "exceeded"):
            # Build human-readable message
            category = budget.get("category", "Unknown")
            percent = budget.get("percent_used", 0)
            spent = budget.get("spent", 0)
            budget_amount = budget.get("budget", 0)
            remaining = budget.get("remaining", 0)

            if status == "exceeded":
                message = (
                    f"{category}: OVER BUDGET - Spent ${spent:.2f} of ${budget_amount:.2f} "
                    f"({percent:.0f}%). Over by ${abs(remaining):.2f}"
                )
            else:
                message = (
                    f"{category}: Warning - Spent ${spent:.2f} of ${budget_amount:.2f} "
                    f"({percent:.0f}%). Only ${remaining:.2f} remaining"
                )

            alerts.append({
                "category": category,
                "budget": budget_amount,
                "spent": spent,
                "percent_used": percent,
                "status": status,
                "message": message,
            })

    print(f"[Budget] Found {len(alerts)} budget alerts")
    return alerts


# =============================================================================
# Phase E: Recurring Transaction Detection
# =============================================================================

def detect_recurring_transactions() -> list[dict]:
    """
    Detect recurring transactions (subscriptions, bills) from transaction history.

    Analyzes the last 3 months of transactions to identify patterns:
    - Groups transactions by merchant name using fuzzy matching
    - Identifies monthly patterns (transactions 28-32 days apart)
    - Checks for similar amounts (within 10% variance)

    Returns:
        List of detected recurring transactions, each with:
            - merchant: Merchant/payee name
            - amount: Average transaction amount
            - frequency: Detected frequency ('monthly', 'weekly', etc.)
            - next_expected: Estimated next transaction date (YYYY-MM-DD)
            - annual_cost: Projected annual cost
            - occurrences: Number of occurrences found
            - confidence: Detection confidence (0.0 to 1.0)
            - transactions: List of matching transaction dates and amounts
    """
    from datetime import datetime, timedelta
    from .sheets_sync import get_transactions

    print("[Recurring] Detecting recurring transactions from last 3 months")

    # Get last 3 months of transactions
    today = datetime.now(EST)
    start_date = (today - timedelta(days=90)).strftime("%Y-%m-%d")
    end_date = today.strftime("%Y-%m-%d")

    try:
        transactions = get_transactions(start_date=start_date, end_date=end_date)
    except Exception as e:
        print(f"[Recurring] Error fetching transactions: {e}")
        return []

    if not transactions:
        print("[Recurring] No transactions found in the last 3 months")
        return []

    print(f"[Recurring] Analyzing {len(transactions)} transactions")

    # Group transactions by merchant using fuzzy matching
    merchant_groups: dict[str, list[dict]] = {}

    for tx in transactions:
        description = tx.get("Description", "").strip()
        if not description:
            continue

        # Parse amount (handle string formats like "$45.67" or "-45.67")
        amount_str = tx.get("Amount", "0")
        try:
            amount = abs(float(str(amount_str).replace("$", "").replace(",", "")))
        except (ValueError, TypeError):
            continue

        if amount <= 0:
            continue

        # Parse date
        date_str = tx.get("Date", "")[:10] if tx.get("Date") else ""
        if not date_str:
            continue

        tx_data = {
            "date": date_str,
            "amount": amount,
            "description": description
        }

        # Find matching merchant group or create new one
        matched_group = None
        for group_name in merchant_groups:
            score = _fuzzy_match_score(description, group_name)
            if score >= 0.7:  # 70% similarity threshold for grouping
                matched_group = group_name
                break

        if matched_group:
            merchant_groups[matched_group].append(tx_data)
        else:
            merchant_groups[description] = [tx_data]

    # Analyze each merchant group for recurring patterns
    recurring_transactions = []

    for merchant, txs in merchant_groups.items():
        # Need at least 2 transactions to detect a pattern
        if len(txs) < 2:
            continue

        # Sort by date
        txs.sort(key=lambda x: x["date"])

        # Calculate average amount and check variance
        amounts = [t["amount"] for t in txs]
        avg_amount = sum(amounts) / len(amounts)
        max_amount = max(amounts)
        min_amount = min(amounts)

        # Check if amounts are within 10% variance
        if avg_amount > 0:
            variance = (max_amount - min_amount) / avg_amount
            if variance > 0.10:  # More than 10% variance
                continue

        # Calculate intervals between transactions
        dates = [datetime.strptime(t["date"], "%Y-%m-%d") for t in txs]
        intervals = []
        for i in range(1, len(dates)):
            interval = (dates[i] - dates[i-1]).days
            intervals.append(interval)

        if not intervals:
            continue

        avg_interval = sum(intervals) / len(intervals)

        # Detect frequency pattern
        frequency = None
        confidence = 0.0

        if 28 <= avg_interval <= 32:
            # Monthly pattern (28-32 days apart)
            frequency = "monthly"
            # Higher confidence if interval variance is low
            interval_variance = max(intervals) - min(intervals) if len(intervals) > 1 else 0
            confidence = 1.0 - (interval_variance / 10.0)  # Lower variance = higher confidence
            confidence = max(0.5, min(1.0, confidence))
        elif 6 <= avg_interval <= 8:
            # Weekly pattern
            frequency = "weekly"
            interval_variance = max(intervals) - min(intervals) if len(intervals) > 1 else 0
            confidence = 1.0 - (interval_variance / 3.0)
            confidence = max(0.5, min(1.0, confidence))
        elif 13 <= avg_interval <= 15:
            # Bi-weekly pattern
            frequency = "bi-weekly"
            interval_variance = max(intervals) - min(intervals) if len(intervals) > 1 else 0
            confidence = 1.0 - (interval_variance / 5.0)
            confidence = max(0.5, min(1.0, confidence))
        elif 88 <= avg_interval <= 95:
            # Quarterly pattern
            frequency = "quarterly"
            confidence = 0.7 if len(txs) >= 2 else 0.5
        elif 360 <= avg_interval <= 370:
            # Annual pattern
            frequency = "annual"
            confidence = 0.6  # Lower confidence for annual (need more data)

        if not frequency:
            continue

        # Calculate next expected date
        last_date = dates[-1]
        if frequency == "monthly":
            next_expected = last_date + timedelta(days=30)
        elif frequency == "weekly":
            next_expected = last_date + timedelta(days=7)
        elif frequency == "bi-weekly":
            next_expected = last_date + timedelta(days=14)
        elif frequency == "quarterly":
            next_expected = last_date + timedelta(days=91)
        elif frequency == "annual":
            next_expected = last_date + timedelta(days=365)
        else:
            next_expected = last_date + timedelta(days=int(avg_interval))

        # Calculate annual cost
        if frequency == "monthly":
            annual_cost = avg_amount * 12
        elif frequency == "weekly":
            annual_cost = avg_amount * 52
        elif frequency == "bi-weekly":
            annual_cost = avg_amount * 26
        elif frequency == "quarterly":
            annual_cost = avg_amount * 4
        elif frequency == "annual":
            annual_cost = avg_amount
        else:
            annual_cost = avg_amount * (365 / avg_interval)

        recurring_transactions.append({
            "merchant": merchant,
            "amount": round(avg_amount, 2),
            "frequency": frequency,
            "next_expected": next_expected.strftime("%Y-%m-%d"),
            "annual_cost": round(annual_cost, 2),
            "occurrences": len(txs),
            "confidence": round(confidence, 2),
            "transactions": [{"date": t["date"], "amount": t["amount"]} for t in txs]
        })

    # Sort by annual cost (highest first)
    recurring_transactions.sort(key=lambda x: x["annual_cost"], reverse=True)

    print(f"[Recurring] Detected {len(recurring_transactions)} recurring transactions")
    return recurring_transactions


def get_subscriptions() -> dict:
    """
    Get all detected recurring transactions (subscriptions) with cost analysis.

    Provides a summary of all detected subscriptions including:
    - Individual subscription details
    - Total monthly and annual projected costs
    - Breakdown by frequency type

    Returns:
        dict containing:
            - subscriptions: List of detected recurring transactions
            - total_monthly: Total monthly cost projection
            - total_annual: Total annual cost projection
            - by_frequency: Breakdown of costs by frequency type
            - count: Number of subscriptions detected
            - message: Human-readable summary
    """
    print("[Subscriptions] Getting subscription summary")

    subscriptions = detect_recurring_transactions()

    if not subscriptions:
        return {
            "message": "No recurring transactions detected",
            "subscriptions": [],
            "total_monthly": "$0.00",
            "total_annual": "$0.00",
            "by_frequency": {},
            "count": 0
        }

    # Calculate totals
    total_annual = sum(s["annual_cost"] for s in subscriptions)
    total_monthly = total_annual / 12

    # Group by frequency
    by_frequency: dict[str, dict] = {}
    for sub in subscriptions:
        freq = sub["frequency"]
        if freq not in by_frequency:
            by_frequency[freq] = {
                "count": 0,
                "annual_cost": 0.0,
                "subscriptions": []
            }
        by_frequency[freq]["count"] += 1
        by_frequency[freq]["annual_cost"] += sub["annual_cost"]
        by_frequency[freq]["subscriptions"].append(sub["merchant"])

    # Format frequency breakdown
    by_frequency_formatted = {}
    for freq, data in by_frequency.items():
        by_frequency_formatted[freq] = {
            "count": data["count"],
            "annual_cost": f"${data['annual_cost']:.2f}",
            "subscriptions": data["subscriptions"]
        }

    # Generate summary message
    message_parts = [f"Found {len(subscriptions)} recurring transaction(s):"]
    for sub in subscriptions[:5]:  # Show top 5 in message
        message_parts.append(
            f"  - {sub['merchant']}: ${sub['amount']:.2f}/{sub['frequency']} "
            f"(${sub['annual_cost']:.2f}/year)"
        )
    if len(subscriptions) > 5:
        message_parts.append(f"  ... and {len(subscriptions) - 5} more")
    message_parts.append(f"\nTotal: ${total_monthly:.2f}/month (${total_annual:.2f}/year)")

    return {
        "message": "\n".join(message_parts),
        "subscriptions": subscriptions,
        "total_monthly": f"${total_monthly:.2f}",
        "total_annual": f"${total_annual:.2f}",
        "by_frequency": by_frequency_formatted,
        "count": len(subscriptions)
    }


def get_spending_analytics(period: str = "this_month") -> dict:
    """
    Get spending analytics from receipt data.

    Analyzes receipt data to provide spending summaries, category breakdowns,
    top stores, and AI-generated insights about spending patterns.

    Args:
        period: Time period to analyze. Options:
            - "this_week": Current week (Monday to today)
            - "this_month": Current month
            - "last_30_days": Rolling 30-day window
            - "last_month": Previous calendar month
            - "YYYY-MM-DD:YYYY-MM-DD": Custom date range (start:end)

    Returns:
        dict with spending summary, category breakdown, top stores, and insights
    """
    from datetime import datetime, timedelta

    print(f"[Analytics] Getting spending analytics for period: {period}")

    # Calculate date range based on period
    today = datetime.now(EST)
    start_date = None
    end_date = today.strftime("%Y-%m-%d")
    period_label = ""

    if period == "this_week":
        # Start from Monday of current week
        days_since_monday = today.weekday()
        start_date = (today - timedelta(days=days_since_monday)).strftime("%Y-%m-%d")
        period_label = "This Week"
    elif period == "this_month":
        start_date = today.replace(day=1).strftime("%Y-%m-%d")
        period_label = today.strftime("%B %Y")
    elif period == "last_30_days":
        start_date = (today - timedelta(days=30)).strftime("%Y-%m-%d")
        period_label = "Last 30 Days"
    elif period == "last_month":
        # First day of last month
        first_of_this_month = today.replace(day=1)
        last_month = first_of_this_month - timedelta(days=1)
        start_date = last_month.replace(day=1).strftime("%Y-%m-%d")
        end_date = last_month.strftime("%Y-%m-%d")
        period_label = last_month.strftime("%B %Y")
    elif ":" in period:
        # Custom range: "YYYY-MM-DD:YYYY-MM-DD"
        try:
            parts = period.split(":")
            start_date = parts[0].strip()
            end_date = parts[1].strip()
            period_label = f"{start_date} to {end_date}"
        except (IndexError, ValueError):
            return {"error": f"Invalid date range format: {period}. Use 'YYYY-MM-DD:YYYY-MM-DD'"}
    else:
        return {"error": f"Unknown period: {period}. Use 'this_week', 'this_month', 'last_30_days', 'last_month', or 'YYYY-MM-DD:YYYY-MM-DD'"}

    # Fetch receipts from Sheets
    try:
        from .sheets_sync import get_receipts_data
        receipts = get_receipts_data(start_date=start_date, end_date=end_date)
    except Exception as e:
        print(f"[Analytics] Error fetching receipts: {e}")
        return {"error": f"Failed to fetch receipt data: {str(e)}"}

    if not receipts:
        return {
            "message": f"No receipts found for {period_label}.",
            "period": period_label,
            "total": "$0.00",
            "receipt_count": 0,
            "by_category": {},
            "top_stores": [],
            "insight": "Start scanning receipts to track your spending!"
        }

    # Calculate spending summary
    summary = _calculate_spending_summary(receipts)

    # Generate AI insight
    insight = _generate_spending_insight(summary, period_label, start_date, end_date)

    # Format the response
    response = {
        "message": f"Spending Summary ({period_label})",
        "period": period_label,
        "total": f"${summary['total']:.2f}",
        "receipt_count": summary['receipt_count'],
        "by_category": summary['by_category'],
        "category_percentages": summary['category_percentages'],
        "top_stores": summary['top_stores'],
        "insight": insight
    }

    return response


def _parse_amount(amount_str: str) -> float:
    """
    Parse a monetary amount string to float.

    Handles formats like: "$45.67", "45.67", "$1,234.56", "CAD 50.00"

    Args:
        amount_str: The amount string to parse

    Returns:
        Float value, or 0.0 if parsing fails
    """
    if not amount_str:
        return 0.0

    try:
        # Remove currency symbols and whitespace
        cleaned = amount_str.strip()
        cleaned = cleaned.replace("$", "").replace("CAD", "").replace("USD", "")
        cleaned = cleaned.replace(",", "").strip()

        return float(cleaned)
    except (ValueError, TypeError):
        return 0.0


def _calculate_spending_summary(receipts: list[dict]) -> dict:
    """
    Calculate spending totals by category and store.

    Args:
        receipts: List of receipt dictionaries with Date, Store, Total, Category

    Returns:
        dict with total, by_category, category_percentages, top_stores, receipt_count
    """
    total = 0.0
    by_category: dict[str, float] = {}
    by_store: dict[str, float] = {}
    receipt_count = 0

    for receipt in receipts:
        amount = _parse_amount(receipt.get("Total", "0"))
        if amount <= 0:
            continue

        receipt_count += 1
        total += amount

        # Aggregate by category
        category = receipt.get("Category", "Other") or "Other"
        by_category[category] = by_category.get(category, 0.0) + amount

        # Aggregate by store
        store = receipt.get("Store", "Unknown") or "Unknown"
        by_store[store] = by_store.get(store, 0.0) + amount

    # Calculate percentages for categories
    category_percentages: dict[str, str] = {}
    if total > 0:
        for cat, amount in by_category.items():
            pct = (amount / total) * 100
            category_percentages[cat] = f"{pct:.0f}%"

    # Format category amounts as currency strings
    by_category_formatted: dict[str, str] = {}
    for cat, amount in sorted(by_category.items(), key=lambda x: x[1], reverse=True):
        by_category_formatted[cat] = f"${amount:.2f}"

    # Get top 5 stores by spending
    top_stores = []
    for store, amount in sorted(by_store.items(), key=lambda x: x[1], reverse=True)[:5]:
        top_stores.append({
            "store": store,
            "total": f"${amount:.2f}"
        })

    return {
        "total": total,
        "by_category": by_category_formatted,
        "category_percentages": category_percentages,
        "top_stores": top_stores,
        "receipt_count": receipt_count
    }


def _generate_spending_insight(summary: dict, period_label: str, start_date: str, end_date: str) -> str:
    """
    Generate an AI-powered insight about spending patterns.

    Args:
        summary: The spending summary dictionary
        period_label: Human-readable period description
        start_date: Start date of the period (YYYY-MM-DD)
        end_date: End date of the period (YYYY-MM-DD)

    Returns:
        A natural language insight about spending
    """
    total = summary.get("total", 0)
    by_category = summary.get("by_category", {})
    receipt_count = summary.get("receipt_count", 0)

    if receipt_count == 0:
        return "No spending data available for this period."

    # Get top spending category
    top_category = None
    top_amount = 0.0
    for cat, amount_str in by_category.items():
        amount = _parse_amount(amount_str)
        if amount > top_amount:
            top_amount = amount
            top_category = cat

    # Build insight based on patterns
    insights = []

    # Top category insight
    if top_category and total > 0:
        pct = (top_amount / total) * 100
        if pct >= 40:
            insights.append(f"{top_category} is your biggest expense at {pct:.0f}% of total spending.")
        else:
            insights.append(f"Your spending is well-distributed across categories, with {top_category} as the top at {pct:.0f}%.")

    # Frequency insight
    if receipt_count >= 10:
        insights.append(f"You made {receipt_count} purchases this period.")
    elif receipt_count <= 2:
        insights.append(f"Only {receipt_count} receipt(s) tracked. Scan more for better insights!")

    # Average transaction insight
    if receipt_count > 0:
        avg = total / receipt_count
        if avg > 100:
            insights.append(f"Average transaction: ${avg:.2f}. Consider if larger purchases align with your budget.")
        elif avg < 20:
            insights.append(f"Lots of small purchases averaging ${avg:.2f} each.")

    # Try to get comparison with previous period (if available)
    try:
        from .sheets_sync import get_receipts_data
        from datetime import datetime, timedelta

        # Calculate previous period for comparison
        start = datetime.strptime(start_date, "%Y-%m-%d")
        end = datetime.strptime(end_date, "%Y-%m-%d")
        period_days = (end - start).days + 1

        prev_end = (start - timedelta(days=1)).strftime("%Y-%m-%d")
        prev_start = (start - timedelta(days=period_days)).strftime("%Y-%m-%d")

        prev_receipts = get_receipts_data(start_date=prev_start, end_date=prev_end)
        if prev_receipts:
            prev_summary = _calculate_spending_summary(prev_receipts)
            prev_total = prev_summary.get("total", 0)

            if prev_total > 0:
                change = ((total - prev_total) / prev_total) * 100
                if change > 10:
                    insights.append(f"Spending is up {change:.0f}% compared to the previous period.")
                elif change < -10:
                    insights.append(f"Great job! Spending is down {abs(change):.0f}% compared to the previous period.")
    except Exception as e:
        print(f"[Analytics] Could not generate comparison: {e}")

    return " ".join(insights) if insights else "Keep tracking receipts to get personalized insights!"


# =============================================================================
# Tax Categorization and Reports (Phase F)
# =============================================================================

# Valid tax categories for transaction tagging
TAX_CATEGORIES = [
    "tax:deductible",
    "tax:business",
    "tax:medical",
    "tax:charity",
    "tax:education"
]


def tag_transaction_for_tax(date: str, amount: float, tax_category: str) -> dict:
    """
    Tag a transaction with a tax category for tax reporting.

    Validates the tax category and updates the transaction's Tags column
    to include the specified tax tag. Preserves any existing non-tax tags.

    Args:
        date: Transaction date (YYYY-MM-DD format)
        amount: Transaction amount (used to identify the specific transaction)
        tax_category: Tax category to apply. Must be one of:
            - "tax:deductible" - General tax-deductible expense
            - "tax:business" - Business expense
            - "tax:medical" - Medical expense
            - "tax:charity" - Charitable donation
            - "tax:education" - Education expense

    Returns:
        dict with success status and updated transaction details
    """
    print(f"[Tax] Tagging transaction: {date} ${amount} -> {tax_category}")

    # Validate tax category
    if tax_category not in TAX_CATEGORIES:
        return {
            "error": f"Invalid tax category: '{tax_category}'",
            "valid_categories": TAX_CATEGORIES,
            "success": False
        }

    try:
        from .sheets_sync import get_transactions, update_transaction_tags

        # Find the transaction to get its current tags
        transactions = get_transactions(start_date=date, end_date=date)

        target_tx = None
        for tx in transactions:
            try:
                tx_amount = float(tx.get("Amount", 0))
            except (ValueError, TypeError):
                tx_amount = 0.0

            if abs(tx_amount - amount) < 0.01:
                target_tx = tx
                break

        if not target_tx:
            return {
                "error": f"Transaction not found: {date} ${amount:.2f}",
                "success": False
            }

        # Get existing tags and merge with new tax category
        existing_tags = target_tx.get("Tags", "") or ""
        existing_tag_list = [t.strip() for t in existing_tags.split(",") if t.strip()]

        # Remove any existing tax: tags to avoid duplicates
        non_tax_tags = [t for t in existing_tag_list if not t.startswith("tax:")]

        # Add the new tax category
        new_tag_list = non_tax_tags + [tax_category]
        new_tags = ", ".join(new_tag_list)

        # Update the transaction
        success = update_transaction_tags(date=date, amount=amount, new_tags=new_tags)

        if success:
            return {
                "message": f"Transaction tagged as {tax_category}",
                "date": date,
                "amount": f"${amount:.2f}",
                "description": target_tx.get("Description", ""),
                "category": target_tx.get("Category", ""),
                "tax_category": tax_category,
                "all_tags": new_tags,
                "success": True
            }
        else:
            return {
                "error": "Failed to update transaction tags",
                "success": False
            }

    except Exception as e:
        print(f"[Tax] Error tagging transaction: {e}")
        import traceback
        traceback.print_exc()
        return {"error": str(e), "success": False}


def get_tax_report(year: int) -> dict:
    """
    Generate a tax report for a given year.

    Retrieves all transactions for the specified year that have tax tags,
    groups them by tax category, and calculates totals for tax preparation.

    Args:
        year: The tax year to report on (e.g., 2025, 2026)

    Returns:
        dict containing:
            - total_deductible: Sum of all tax-tagged transactions
            - by_category: Breakdown by tax category with totals
            - transactions: List of all tax-tagged transactions
            - summary: Human-readable summary
    """
    print(f"[Tax] Generating tax report for year: {year}")

    try:
        from .sheets_sync import get_transactions

        # Calculate date range for the year
        start_date = f"{year}-01-01"
        end_date = f"{year}-12-31"

        # Get all transactions for the year
        all_transactions = get_transactions(start_date=start_date, end_date=end_date)

        if not all_transactions:
            return {
                "message": f"No transactions found for {year}",
                "year": year,
                "total_deductible": "$0.00",
                "by_category": {},
                "transactions": [],
                "transaction_count": 0
            }

        # Filter to only tax-tagged transactions
        tax_transactions = []
        for tx in all_transactions:
            tags = tx.get("Tags", "") or ""
            tag_list = [t.strip().lower() for t in tags.split(",") if t.strip()]

            # Check if any tag starts with "tax:"
            tax_tags = [t for t in tag_list if t.startswith("tax:")]
            if tax_tags:
                # Parse amount
                try:
                    amount = abs(float(tx.get("Amount", 0)))
                except (ValueError, TypeError):
                    amount = 0.0

                tax_transactions.append({
                    "date": tx.get("Date", "")[:10] if tx.get("Date") else "",
                    "description": tx.get("Description", ""),
                    "amount": amount,
                    "category": tx.get("Category", ""),
                    "tax_categories": tax_tags,
                    "source": tx.get("Source", ""),
                    "account": tx.get("Account", ""),
                })

        if not tax_transactions:
            return {
                "message": f"No tax-deductible transactions found for {year}",
                "year": year,
                "total_deductible": "$0.00",
                "by_category": {},
                "transactions": [],
                "transaction_count": 0
            }

        # Group by tax category and calculate totals
        by_category: dict[str, dict] = {}
        total_deductible = 0.0

        for tx in tax_transactions:
            amount = tx["amount"]
            total_deductible += amount

            for tax_cat in tx["tax_categories"]:
                if tax_cat not in by_category:
                    by_category[tax_cat] = {
                        "total": 0.0,
                        "count": 0,
                        "transactions": []
                    }

                by_category[tax_cat]["total"] += amount
                by_category[tax_cat]["count"] += 1
                by_category[tax_cat]["transactions"].append({
                    "date": tx["date"],
                    "description": tx["description"],
                    "amount": f"${amount:.2f}",
                    "category": tx["category"]
                })

        # Format category totals for display
        by_category_summary = {}
        for cat, data in sorted(by_category.items()):
            by_category_summary[cat] = {
                "total": f"${data['total']:.2f}",
                "count": data["count"],
                "transactions": data["transactions"]
            }

        # Generate summary text
        summary_parts = [f"Tax Report for {year}:"]
        summary_parts.append(f"Total deductible: ${total_deductible:.2f}")
        summary_parts.append(f"Transactions: {len(tax_transactions)}")
        summary_parts.append("")
        summary_parts.append("By Category:")
        for cat, data in sorted(by_category.items()):
            summary_parts.append(f"  {cat}: ${data['total']:.2f} ({data['count']} transactions)")

        return {
            "message": f"Tax Report for {year}",
            "year": year,
            "total_deductible": f"${total_deductible:.2f}",
            "by_category": by_category_summary,
            "transactions": tax_transactions,
            "transaction_count": len(tax_transactions),
            "summary": "\n".join(summary_parts)
        }

    except Exception as e:
        print(f"[Tax] Error generating tax report: {e}")
        import traceback
        traceback.print_exc()
        return {"error": str(e), "year": year}


# =============================================================================
# Enhanced Financial Summary (Phase G)
# =============================================================================

def get_financial_summary(period: str = "this_month") -> dict:
    """
    Get a comprehensive financial summary for a given period.

    Provides a complete picture of finances including income, expenses,
    savings rate, budget status, recurring costs, and tax-deductible amounts.

    Args:
        period: Time period to analyze. Options:
            - "this_week": Current week (Monday to today)
            - "this_month": Current month
            - "last_30_days": Rolling 30-day window
            - "last_month": Previous calendar month
            - "YYYY-MM-DD:YYYY-MM-DD": Custom date range (start:end)

    Returns:
        dict with comprehensive financial data:
            - income: total income for period
            - expenses: total expenses for period
            - net_savings: income - expenses
            - savings_rate: percentage (net_savings / income * 100)
            - top_categories: list of top 5 spending categories
            - budget_status: budget vs actual for each budgeted category
            - recurring_costs: monthly and annual totals for recurring expenses
            - tax_deductible: total tax-deductible amount for period
    """
    from datetime import datetime, timedelta

    print(f"[Financial] Getting financial summary for period: {period}")

    # Calculate date range based on period (same logic as get_spending_analytics)
    today = datetime.now(EST)
    start_date = None
    end_date = today.strftime("%Y-%m-%d")
    period_label = ""

    if period == "this_week":
        # Start from Monday of current week
        days_since_monday = today.weekday()
        start_date = (today - timedelta(days=days_since_monday)).strftime("%Y-%m-%d")
        period_label = "This Week"
    elif period == "this_month":
        start_date = today.replace(day=1).strftime("%Y-%m-%d")
        period_label = today.strftime("%B %Y")
    elif period == "last_30_days":
        start_date = (today - timedelta(days=30)).strftime("%Y-%m-%d")
        period_label = "Last 30 Days"
    elif period == "last_month":
        # First day of last month
        first_of_this_month = today.replace(day=1)
        last_month = first_of_this_month - timedelta(days=1)
        start_date = last_month.replace(day=1).strftime("%Y-%m-%d")
        end_date = last_month.strftime("%Y-%m-%d")
        period_label = last_month.strftime("%B %Y")
    elif ":" in period:
        # Custom range: "YYYY-MM-DD:YYYY-MM-DD"
        try:
            parts = period.split(":")
            start_date = parts[0].strip()
            end_date = parts[1].strip()
            period_label = f"{start_date} to {end_date}"
        except (IndexError, ValueError):
            return {"error": f"Invalid date range format: {period}. Use 'YYYY-MM-DD:YYYY-MM-DD'"}
    else:
        return {"error": f"Unknown period: {period}. Use 'this_week', 'this_month', 'last_30_days', 'last_month', or 'YYYY-MM-DD:YYYY-MM-DD'"}

    # Fetch transactions and budgets
    try:
        from .sheets_sync import get_transactions, get_budgets
        transactions = get_transactions(start_date=start_date, end_date=end_date)
        budgets = get_budgets()
    except Exception as e:
        print(f"[Financial] Error fetching data: {e}")
        return {"error": f"Failed to fetch financial data: {str(e)}"}

    if not transactions:
        return {
            "message": f"No transactions found for {period_label}.",
            "period": period_label,
            "start_date": start_date,
            "end_date": end_date,
            "income": "$0.00",
            "expenses": "$0.00",
            "net_savings": "$0.00",
            "savings_rate": "0%",
            "top_categories": [],
            "budget_status": [],
            "recurring_costs": {"monthly_total": "$0.00", "annual_total": "$0.00", "count": 0},
            "tax_deductible": "$0.00"
        }

    # Process transactions to calculate all metrics
    total_income = 0.0
    total_expenses = 0.0
    total_tax_deductible = 0.0
    recurring_total = 0.0
    recurring_count = 0
    category_spending: dict[str, float] = {}

    for tx in transactions:
        # Parse amount
        try:
            amount = float(tx.get("Amount", 0))
        except (ValueError, TypeError):
            amount = _parse_amount(str(tx.get("Amount", "0")))

        # Get tags for classification
        tags_str = tx.get("Tags", "") or ""
        tags_lower = tags_str.lower()
        tag_list = [t.strip().lower() for t in tags_str.split(",") if t.strip()]

        # Get category
        category = tx.get("Category", "Other") or "Other"

        # Determine if this is income
        # Income = positive amounts with "income" tag OR from "Income" category
        is_income = False
        if "income" in tag_list or category.lower() == "income":
            is_income = True
        elif amount > 0 and "transfer" not in tags_lower:
            # Positive amount without transfer tag could be income
            is_income = True

        # Determine if this is a transfer (exclude from expenses)
        is_transfer = "transfer" in tags_lower

        if is_income:
            total_income += abs(amount)
        elif not is_transfer:
            # This is an expense (negative amount or not income/transfer)
            expense_amount = abs(amount)
            total_expenses += expense_amount

            # Track category spending for expense categories only
            category_spending[category] = category_spending.get(category, 0.0) + expense_amount

        # Check for tax-deductible tags
        for tag in tag_list:
            if tag.startswith("tax:"):
                total_tax_deductible += abs(amount)
                break  # Only count once per transaction

        # Check for recurring tag
        if "recurring" in tag_list:
            recurring_total += abs(amount)
            recurring_count += 1

    # Calculate net savings and savings rate
    net_savings = total_income - total_expenses
    if total_income > 0:
        savings_rate = (net_savings / total_income) * 100
    else:
        savings_rate = 0.0

    # Build top categories list (top 5 by spending)
    top_categories = []
    sorted_categories = sorted(category_spending.items(), key=lambda x: x[1], reverse=True)
    for category, amount in sorted_categories[:5]:
        percentage = (amount / total_expenses * 100) if total_expenses > 0 else 0.0
        top_categories.append({
            "category": category,
            "amount": f"${amount:.2f}",
            "percentage": f"{percentage:.1f}%"
        })

    # Build budget status
    budget_status = []
    budget_map = {b.get("Category", "").lower(): b for b in budgets}

    for category, spent in category_spending.items():
        budget_info = budget_map.get(category.lower())
        if budget_info:
            try:
                budget_amount = float(budget_info.get("Monthly_Budget", 0))
            except (ValueError, TypeError):
                budget_amount = _parse_amount(str(budget_info.get("Monthly_Budget", "0")))

            if budget_amount > 0:
                remaining = budget_amount - spent
                percent_used = (spent / budget_amount) * 100

                budget_status.append({
                    "category": category,
                    "budget": f"${budget_amount:.2f}",
                    "spent": f"${spent:.2f}",
                    "remaining": f"${remaining:.2f}",
                    "percent_used": f"{percent_used:.1f}%"
                })

    # Sort budget status by percent used (most used first)
    budget_status.sort(key=lambda x: float(x["percent_used"].rstrip("%")), reverse=True)

    # Calculate recurring costs (extrapolate to annual)
    # For recurring, we assume the period amount represents monthly recurring costs
    # This is a simplification - in production you might track billing cycles
    annual_recurring = recurring_total * 12

    # Build the response
    return {
        "message": f"Financial Summary for {period_label}",
        "period": period_label,
        "start_date": start_date,
        "end_date": end_date,
        "income": f"${total_income:.2f}",
        "expenses": f"${total_expenses:.2f}",
        "net_savings": f"${net_savings:.2f}",
        "savings_rate": f"{savings_rate:.1f}%",
        "top_categories": top_categories,
        "budget_status": budget_status,
        "recurring_costs": {
            "monthly_total": f"${recurring_total:.2f}",
            "annual_total": f"${annual_recurring:.2f}",
            "count": recurring_count
        },
        "tax_deductible": f"${total_tax_deductible:.2f}"
    }


# =============================================================================
# Productivity Insights (F073)
# =============================================================================

def get_productivity_insights(period: str = "this_week") -> dict:
    """
    Get productivity insights based on task completion patterns.

    Analyzes completed vs pending tasks to provide productivity metrics,
    completion rates, and AI-generated suggestions.

    Args:
        period: Time period to analyze (this_week, this_month, last_30_days)

    Returns:
        dict with productivity metrics, patterns, and suggestions
    """
    from datetime import datetime, timedelta

    print(f"[Productivity] Getting insights for period: {period}")

    today = datetime.now(EST)
    start_date = None
    period_label = ""

    if period == "this_week":
        days_since_monday = today.weekday()
        start_date = today - timedelta(days=days_since_monday)
        period_label = "This Week"
    elif period == "this_month":
        start_date = today.replace(day=1)
        period_label = today.strftime("%B %Y")
    elif period == "last_30_days":
        start_date = today - timedelta(days=30)
        period_label = "Last 30 Days"
    else:
        start_date = today - timedelta(days=7)
        period_label = "Last 7 Days"

    start_str = start_date.strftime("%Y-%m-%d")

    try:
        # Get all tasks (completed and pending)
        all_tasks = _get_all_memories(limit=200)
        tasks = [m for m in all_tasks if m.memory_type == MemoryType.TASK]

        # Filter by date and status
        completed_tasks = []
        pending_tasks = []
        overdue_tasks = []

        for task in tasks:
            created = task.created_at[:10] if task.created_at else ""
            if created < start_str:
                continue  # Before our period

            if task.status == MemoryStatus.DONE:
                completed_tasks.append(task)
            else:
                pending_tasks.append(task)
                # Check if overdue
                if hasattr(task, 'entities') and task.entities:
                    due_date = task.entities.get('due_date', '')
                    if due_date and due_date < today.strftime("%Y-%m-%d"):
                        overdue_tasks.append(task)

        total_tasks = len(completed_tasks) + len(pending_tasks)
        completion_rate = (len(completed_tasks) / total_tasks * 100) if total_tasks > 0 else 0

        # Calculate completion by day of week
        day_counts = {i: {"completed": 0, "created": 0} for i in range(7)}
        for task in completed_tasks:
            try:
                updated = task.updated_at or task.created_at
                if updated:
                    dt = datetime.strptime(updated[:10], "%Y-%m-%d")
                    day_counts[dt.weekday()]["completed"] += 1
            except:
                pass

        for task in tasks:
            try:
                created = task.created_at
                if created:
                    dt = datetime.strptime(created[:10], "%Y-%m-%d")
                    day_counts[dt.weekday()]["created"] += 1
            except:
                pass

        # Find most productive day
        day_names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        most_productive_day = max(day_counts.items(), key=lambda x: x[1]["completed"])
        most_productive_day_name = day_names[most_productive_day[0]]

        # Generate insight
        insights = []
        if completion_rate >= 80:
            insights.append(f"Excellent productivity! You completed {completion_rate:.0f}% of your tasks.")
        elif completion_rate >= 50:
            insights.append(f"Good progress with {completion_rate:.0f}% completion rate. Keep it up!")
        elif completion_rate > 0:
            insights.append(f"Room for improvement - {completion_rate:.0f}% completion rate this period.")
        else:
            insights.append("No tasks completed yet. Start checking things off your list!")

        if overdue_tasks:
            insights.append(f"You have {len(overdue_tasks)} overdue task(s). Consider prioritizing these.")

        if most_productive_day[1]["completed"] > 0:
            insights.append(f"You're most productive on {most_productive_day_name}s.")

        return {
            "message": f"Productivity Insights ({period_label})",
            "period": period_label,
            "total_tasks": total_tasks,
            "completed": len(completed_tasks),
            "pending": len(pending_tasks),
            "overdue": len(overdue_tasks),
            "completion_rate": f"{completion_rate:.0f}%",
            "most_productive_day": most_productive_day_name,
            "insight": " ".join(insights)
        }

    except Exception as e:
        print(f"[Productivity] Error: {e}")
        import traceback
        traceback.print_exc()
        return {"error": f"Failed to get productivity insights: {str(e)}"}


# =============================================================================
# Domain-Based Insights (F082)
# =============================================================================

def get_domain_insights(domain: str = None) -> dict:
    """
    Get insights for a specific life domain or all domains.

    Aggregates memories by domain (Health, Finance, Work, etc.) and
    provides domain-specific analytics and trends.

    Args:
        domain: Specific domain to analyze, or None for all domains

    Returns:
        dict with domain-specific insights and metrics
    """
    print(f"[Domain] Getting insights for domain: {domain or 'all'}")

    try:
        from .models import Domain

        # Get all memories
        all_memories = _get_all_memories(limit=500)

        # Group by domain
        domain_groups = {}
        for memory in all_memories:
            mem_domain = "General"
            if hasattr(memory, 'domain') and memory.domain:
                mem_domain = memory.domain.value if hasattr(memory.domain, 'value') else str(memory.domain)
            elif hasattr(memory, 'entities') and memory.entities and memory.entities.get('domain'):
                mem_domain = memory.entities.get('domain')

            if mem_domain not in domain_groups:
                domain_groups[mem_domain] = []
            domain_groups[mem_domain].append(memory)

        # If specific domain requested, filter
        if domain:
            domain_key = domain.title()
            if domain_key not in domain_groups:
                return {"message": f"No memories found for domain: {domain}", "items": []}
            filtered_groups = {domain_key: domain_groups[domain_key]}
        else:
            filtered_groups = domain_groups

        # Build domain summaries
        domain_summaries = {}
        for dom, memories in filtered_groups.items():
            tasks = [m for m in memories if m.memory_type == MemoryType.TASK]
            completed = [t for t in tasks if t.status == MemoryStatus.DONE]
            pending = [t for t in tasks if t.status == MemoryStatus.PENDING]

            # Get sentiment distribution if available
            sentiments = {"Positive": 0, "Neutral": 0, "Negative": 0}
            for m in memories:
                if hasattr(m, 'metadata') and m.metadata:
                    sent = m.metadata.get('sentiment', 'Neutral') if isinstance(m.metadata, dict) else getattr(m.metadata, 'sentiment', 'Neutral')
                    if hasattr(sent, 'value'):
                        sent = sent.value
                    sentiments[str(sent)] = sentiments.get(str(sent), 0) + 1

            domain_summaries[dom] = {
                "total_memories": len(memories),
                "tasks": len(tasks),
                "tasks_completed": len(completed),
                "tasks_pending": len(pending),
                "completion_rate": f"{(len(completed) / len(tasks) * 100):.0f}%" if tasks else "N/A",
                "sentiment": max(sentiments.items(), key=lambda x: x[1])[0] if any(sentiments.values()) else "Neutral",
                "recent_preview": memories[0].text[:100] if memories else ""
            }

        # Generate insights per domain
        insights = []
        for dom, summary in domain_summaries.items():
            if summary["tasks_pending"] > 5:
                insights.append(f"{dom}: {summary['tasks_pending']} pending tasks.")
            if summary["sentiment"] == "Negative" and summary["total_memories"] > 3:
                insights.append(f"{dom}: Consider some self-care - sentiment has been mostly negative.")

        return {
            "message": f"Domain Insights ({domain or 'All Domains'})",
            "domains": domain_summaries,
            "total_memories": len(all_memories),
            "domain_count": len(filtered_groups),
            "insight": " ".join(insights) if insights else "Your life domains are balanced!"
        }

    except Exception as e:
        print(f"[Domain] Error: {e}")
        import traceback
        traceback.print_exc()
        return {"error": f"Failed to get domain insights: {str(e)}"}


# =============================================================================
# Proactive Features
# =============================================================================

def get_anniversary_memories() -> dict:
    """
    Get memories from the same date in previous years ("On this day").

    Returns memories that were created on today's date in past years,
    enabling nostalgic "memory lane" notifications.

    Returns:
        dict with anniversary memories grouped by year
    """
    print("[Anniversary] Checking for 'On this day' memories...")

    try:
        today = datetime.now(EST)
        today_month_day = today.strftime("%m-%d")

        all_memories = _get_all_memories(limit=1000)

        # Find memories from this day in previous years
        anniversary_memories = []
        for memory in all_memories:
            created = memory.created_at[:10] if memory.created_at else ""
            if len(created) >= 10:
                memory_month_day = created[5:10]  # MM-DD
                memory_year = created[:4]

                if memory_month_day == today_month_day and memory_year != str(today.year):
                    years_ago = today.year - int(memory_year)
                    anniversary_memories.append({
                        "id": memory.id,
                        "text": memory.text[:200],
                        "type": memory.memory_type.value,
                        "year": memory_year,
                        "years_ago": years_ago,
                        "sentiment": getattr(memory.metadata, 'sentiment', 'Neutral') if hasattr(memory, 'metadata') and memory.metadata else "Neutral"
                    })

        if not anniversary_memories:
            return {
                "message": "No memories from this day in previous years.",
                "memories": [],
                "has_anniversaries": False
            }

        # Sort by most recent first
        anniversary_memories.sort(key=lambda x: x["years_ago"])

        return {
            "message": f"On This Day ({today.strftime('%B %d')})",
            "memories": anniversary_memories,
            "count": len(anniversary_memories),
            "has_anniversaries": True,
            "insight": f"You have {len(anniversary_memories)} memory/memories from this day in previous years!"
        }

    except Exception as e:
        print(f"[Anniversary] Error: {e}")
        return {"error": str(e), "memories": [], "has_anniversaries": False}


def get_related_suggestions(memory_id: str = None, text: str = None) -> dict:
    """
    Get context-aware suggestions based on a memory or text.

    Finds semantically similar memories, related projects, and
    surfaces relevant context.

    Args:
        memory_id: ID of memory to find suggestions for
        text: Or raw text to find suggestions for

    Returns:
        dict with related memories, projects, and suggestions
    """
    print(f"[Suggestions] Getting related items for: {memory_id or text[:30] if text else 'none'}...")

    try:
        search_text = text
        source_memory = None

        # If memory_id provided, get that memory's text
        if memory_id:
            all_memories = _get_all_memories(limit=500)
            for m in all_memories:
                if m.id == memory_id:
                    source_memory = m
                    search_text = m.text
                    break

        if not search_text:
            return {"error": "No text or memory_id provided", "suggestions": []}

        # Generate embedding and search for similar
        embedding = generate_embedding(search_text)
        if not embedding:
            return {"suggestions": [], "message": "Could not generate embedding"}

        # Get similar memories (excluding the source)
        all_memories = _get_all_memories(limit=200)
        similar = []
        for memory in all_memories:
            if source_memory and memory.id == source_memory.id:
                continue
            if memory.embedding:
                # Calculate cosine similarity
                sim = sum(a * b for a, b in zip(embedding, memory.embedding))
                mag1 = sum(a * a for a in embedding) ** 0.5
                mag2 = sum(b * b for b in memory.embedding) ** 0.5
                if mag1 > 0 and mag2 > 0:
                    similarity = sim / (mag1 * mag2)
                    if similarity > 0.7:  # Threshold for relevance
                        similar.append({
                            "id": memory.id,
                            "text": memory.text[:100],
                            "type": memory.memory_type.value,
                            "similarity": round(similarity, 2)
                        })

        # Sort by similarity
        similar.sort(key=lambda x: x["similarity"], reverse=True)
        similar = similar[:5]  # Top 5

        # Find related projects
        related_projects = []
        for memory in all_memories:
            if memory.memory_type == MemoryType.PROJECT:
                # Simple keyword match
                if any(word.lower() in memory.text.lower() for word in search_text.split()[:5]):
                    related_projects.append({
                        "id": memory.id,
                        "text": memory.text[:100],
                        "status": memory.status.value
                    })

        # Extract people mentioned for context
        people_context = []
        if source_memory and hasattr(source_memory, 'entities') and source_memory.entities:
            people = source_memory.entities.get('people', [])
            if people:
                # Find other memories about these people
                for person in people[:3]:
                    person_memories = [m for m in all_memories if person.lower() in m.text.lower() and m.id != memory_id]
                    if person_memories:
                        people_context.append({
                            "person": person,
                            "related_count": len(person_memories),
                            "preview": person_memories[0].text[:50]
                        })

        return {
            "message": "Related Suggestions",
            "similar_memories": similar,
            "related_projects": related_projects[:3],
            "people_context": people_context,
            "suggestion_count": len(similar) + len(related_projects)
        }

    except Exception as e:
        print(f"[Suggestions] Error: {e}")
        import traceback
        traceback.print_exc()
        return {"error": str(e), "suggestions": []}


def get_expiring_items(days_ahead: int = 7) -> dict:
    """
    Get items with upcoming expiration dates.

    Finds Inventory items, warranties, and other memories with
    expires_at dates within the specified window.

    Args:
        days_ahead: How many days ahead to check (default 7)

    Returns:
        dict with expiring items grouped by urgency
    """
    print(f"[Expiration] Checking for items expiring in {days_ahead} days...")

    try:
        today = datetime.now(EST)
        cutoff = (today + timedelta(days=days_ahead)).strftime("%Y-%m-%d")
        today_str = today.strftime("%Y-%m-%d")

        all_memories = _get_all_memories(limit=500)

        expired = []
        expiring_soon = []  # Within 2 days
        expiring_later = []  # 3-7 days

        for memory in all_memories:
            expires_at = None

            # Check metadata.expires_at
            if hasattr(memory, 'metadata') and memory.metadata:
                if isinstance(memory.metadata, dict):
                    expires_at = memory.metadata.get('expires_at')
                elif hasattr(memory.metadata, 'expires_at'):
                    expires_at = memory.metadata.expires_at

            # Check entities for expiration patterns
            if not expires_at and hasattr(memory, 'entities') and memory.entities:
                expires_at = memory.entities.get('expires_at') or memory.entities.get('expiration_date')

            if not expires_at:
                continue

            # Normalize to string
            if hasattr(expires_at, 'strftime'):
                expires_at = expires_at.strftime("%Y-%m-%d")
            expires_at = str(expires_at)[:10]

            if len(expires_at) != 10:
                continue

            item = {
                "id": memory.id,
                "text": memory.text[:100],
                "type": memory.memory_type.value,
                "expires_at": expires_at
            }

            if expires_at < today_str:
                item["status"] = "EXPIRED"
                expired.append(item)
            elif expires_at <= (today + timedelta(days=2)).strftime("%Y-%m-%d"):
                item["status"] = "URGENT"
                expiring_soon.append(item)
            elif expires_at <= cutoff:
                item["status"] = "UPCOMING"
                expiring_later.append(item)

        total = len(expired) + len(expiring_soon) + len(expiring_later)

        insight = ""
        if expired:
            insight += f"{len(expired)} item(s) have expired. "
        if expiring_soon:
            insight += f"{len(expiring_soon)} item(s) expire within 2 days! "
        if not insight:
            insight = "No items expiring soon. You're all set!"

        return {
            "message": f"Expiring Items (Next {days_ahead} days)",
            "expired": expired,
            "expiring_soon": expiring_soon,
            "expiring_later": expiring_later,
            "total": total,
            "insight": insight
        }

    except Exception as e:
        print(f"[Expiration] Error: {e}")
        return {"error": str(e), "expired": [], "expiring_soon": [], "expiring_later": []}


def detect_expiration_in_text(text: str) -> Optional[str]:
    """
    Detect expiration dates from text using pattern matching.

    Looks for patterns like "expires Jan 25", "best by 2025-02-01",
    "warranty until March 2027".

    Args:
        text: Text to scan for expiration dates

    Returns:
        ISO date string (YYYY-MM-DD) or None
    """
    import re

    text_lower = text.lower()

    # Patterns to detect
    patterns = [
        r'expires?\s+(?:on\s+)?(\w+\s+\d{1,2}(?:,?\s+\d{4})?)',
        r'best\s+by\s+(\d{4}-\d{2}-\d{2}|\w+\s+\d{1,2}(?:,?\s+\d{4})?)',
        r'expir(?:es?|ation)\s*(?:date)?:?\s*(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4})',
        r'warranty\s+until\s+(\w+\s+\d{4}|\d{4}-\d{2}-\d{2})',
        r'use\s+by\s+(\d{4}-\d{2}-\d{2}|\w+\s+\d{1,2}(?:,?\s+\d{4})?)',
    ]

    today = datetime.now(EST)

    for pattern in patterns:
        match = re.search(pattern, text_lower)
        if match:
            date_str = match.group(1)

            # Try to parse various formats
            formats = [
                "%Y-%m-%d",
                "%B %d, %Y",
                "%B %d %Y",
                "%b %d, %Y",
                "%b %d %Y",
                "%m/%d/%Y",
                "%m/%d/%y",
                "%B %Y",  # Just month and year
            ]

            for fmt in formats:
                try:
                    parsed = datetime.strptime(date_str, fmt)
                    # If only month/year, assume end of month
                    if fmt == "%B %Y":
                        # Go to next month, then back one day
                        if parsed.month == 12:
                            parsed = parsed.replace(year=parsed.year + 1, month=1, day=1)
                        else:
                            parsed = parsed.replace(month=parsed.month + 1, day=1)
                        parsed = parsed - timedelta(days=1)
                    return parsed.strftime("%Y-%m-%d")
                except ValueError:
                    continue

            # If no year in string, assume current or next year
            try:
                for fmt in ["%B %d", "%b %d"]:
                    try:
                        parsed = datetime.strptime(date_str.strip(), fmt)
                        parsed = parsed.replace(year=today.year)
                        if parsed < today:
                            parsed = parsed.replace(year=today.year + 1)
                        return parsed.strftime("%Y-%m-%d")
                    except ValueError:
                        continue
            except:
                pass

    return None


# =============================================================================
# Wellness & Habit Tracking (F065, F068, F076)
# =============================================================================

# In-memory habit store for development
_habit_store: dict[str, dict] = {}


def get_habit_stats(habit_name: str = None) -> dict:
    """
    Get habit tracking statistics.

    Analyzes completed tasks to detect habit patterns and streaks.

    Args:
        habit_name: Specific habit to analyze, or None for all detected habits

    Returns:
        dict with habit statistics, streaks, and insights
    """
    print(f"[Habit] Getting stats for: {habit_name or 'all habits'}")

    try:
        # Get completed tasks to detect habits
        all_memories = _get_all_memories(limit=500)
        completed_tasks = [m for m in all_memories if m.memory_type == MemoryType.TASK and m.status == MemoryStatus.DONE]

        # Group by similar task names to detect habits
        habit_groups = {}
        habit_keywords = {
            "workout": ["workout", "gym", "exercise", "run", "jog", "fitness"],
            "meditation": ["meditat", "mindful", "breathe"],
            "reading": ["read", "book", "chapter"],
            "journaling": ["journal", "diary", "write"],
            "water": ["water", "hydrat", "drink water"],
            "sleep": ["sleep", "bed", "rest"],
            "vitamins": ["vitamin", "supplement", "pill"],
            "walk": ["walk", "step", "hike"],
        }

        for task in completed_tasks:
            task_text = task.text.lower()
            matched_habit = None

            # Check against known habit keywords
            for habit, keywords in habit_keywords.items():
                if any(kw in task_text for kw in keywords):
                    matched_habit = habit
                    break

            if matched_habit:
                if matched_habit not in habit_groups:
                    habit_groups[matched_habit] = []
                habit_groups[matched_habit].append({
                    "id": task.id,
                    "text": task.text,
                    "date": task.updated_at[:10] if task.updated_at else task.created_at[:10]
                })

        if habit_name and habit_name.lower() in habit_groups:
            habit_groups = {habit_name.lower(): habit_groups[habit_name.lower()]}

        # Calculate streaks for each habit
        habits_stats = {}
        today = datetime.now(EST).strftime("%Y-%m-%d")

        for habit, completions in habit_groups.items():
            dates = sorted(set(c["date"] for c in completions), reverse=True)

            # Calculate current streak
            current_streak = 0
            if dates:
                check_date = datetime.strptime(today, "%Y-%m-%d")
                for date in dates:
                    date_obj = datetime.strptime(date, "%Y-%m-%d")
                    diff = (check_date - date_obj).days
                    if diff <= 1:
                        current_streak += 1
                        check_date = date_obj
                    else:
                        break

            # Calculate longest streak
            longest_streak = 1
            if len(dates) > 1:
                streak = 1
                for i in range(1, len(dates)):
                    d1 = datetime.strptime(dates[i-1], "%Y-%m-%d")
                    d2 = datetime.strptime(dates[i], "%Y-%m-%d")
                    if (d1 - d2).days == 1:
                        streak += 1
                    else:
                        longest_streak = max(longest_streak, streak)
                        streak = 1
                longest_streak = max(longest_streak, streak)

            habits_stats[habit] = {
                "total_completions": len(completions),
                "current_streak": current_streak,
                "longest_streak": longest_streak,
                "last_completed": dates[0] if dates else None,
                "this_week": sum(1 for d in dates if d >= (datetime.now(EST) - timedelta(days=7)).strftime("%Y-%m-%d"))
            }

        # Generate insight
        insights = []
        for habit, stats in habits_stats.items():
            if stats["current_streak"] >= 7:
                insights.append(f"Amazing! {stats['current_streak']}-day streak on {habit}!")
            elif stats["current_streak"] >= 3:
                insights.append(f"Great {habit} streak: {stats['current_streak']} days!")
            elif stats["current_streak"] == 0 and stats["total_completions"] > 0:
                insights.append(f"Your {habit} streak ended. Get back on track today!")

        return {
            "message": f"Habit Stats ({habit_name or 'All Habits'})",
            "habits": habits_stats,
            "total_habits_tracked": len(habits_stats),
            "insight": " ".join(insights) if insights else "Keep tracking habits to build streaks!"
        }

    except Exception as e:
        print(f"[Habit] Error: {e}")
        import traceback
        traceback.print_exc()
        return {"error": str(e), "habits": {}}


def get_mood_trends(period: str = "this_week") -> dict:
    """
    Get mood and sentiment trends over time.

    Analyzes Memory-type entries for sentiment patterns.

    Args:
        period: Time period to analyze (this_week, this_month, last_30_days)

    Returns:
        dict with mood trends, distribution, and insights
    """
    print(f"[Mood] Getting trends for: {period}")

    try:
        today = datetime.now(EST)
        if period == "this_week":
            start_date = (today - timedelta(days=today.weekday())).strftime("%Y-%m-%d")
        elif period == "this_month":
            start_date = today.replace(day=1).strftime("%Y-%m-%d")
        else:
            start_date = (today - timedelta(days=30)).strftime("%Y-%m-%d")

        # Get memories with sentiment
        all_memories = _get_all_memories(limit=500)
        memories_with_sentiment = []

        for memory in all_memories:
            created = memory.created_at[:10] if memory.created_at else ""
            if created < start_date:
                continue

            sentiment = "Neutral"
            if hasattr(memory, 'metadata') and memory.metadata:
                if isinstance(memory.metadata, dict):
                    sentiment = memory.metadata.get('sentiment', 'Neutral')
                elif hasattr(memory.metadata, 'sentiment'):
                    sent = memory.metadata.sentiment
                    sentiment = sent.value if hasattr(sent, 'value') else str(sent)

            memories_with_sentiment.append({
                "date": created,
                "sentiment": sentiment,
                "type": memory.memory_type.value
            })

        # Calculate distribution
        distribution = {"Positive": 0, "Neutral": 0, "Negative": 0}
        for m in memories_with_sentiment:
            distribution[m["sentiment"]] = distribution.get(m["sentiment"], 0) + 1

        total = sum(distribution.values())
        percentages = {k: f"{(v/total*100):.0f}%" if total > 0 else "0%" for k, v in distribution.items()}

        # Group by day for trend
        daily_mood = {}
        for m in memories_with_sentiment:
            day = m["date"]
            if day not in daily_mood:
                daily_mood[day] = {"Positive": 0, "Neutral": 0, "Negative": 0}
            daily_mood[day][m["sentiment"]] += 1

        # Generate insight
        insights = []
        if total > 0:
            positive_pct = distribution["Positive"] / total * 100
            negative_pct = distribution["Negative"] / total * 100

            if positive_pct >= 60:
                insights.append(f"Your mood has been mostly positive ({positive_pct:.0f}%)!")
            elif negative_pct >= 40:
                insights.append(f"You've had some difficult moments ({negative_pct:.0f}% negative). Consider some self-care.")
            else:
                insights.append("Your mood has been balanced this period.")

        return {
            "message": f"Mood Trends ({period})",
            "total_entries": total,
            "distribution": distribution,
            "percentages": percentages,
            "daily_trend": daily_mood,
            "insight": " ".join(insights) if insights else "Log more memories to track your mood!"
        }

    except Exception as e:
        print(f"[Mood] Error: {e}")
        import traceback
        traceback.print_exc()
        return {"error": str(e), "distribution": {}}


def create_goal(name: str, milestones: list[str] = None, target_date: str = None) -> dict:
    """
    Create a goal with optional milestones.

    Args:
        name: Goal name/description
        milestones: List of milestone descriptions
        target_date: Target completion date (YYYY-MM-DD)

    Returns:
        dict with created goal information
    """
    print(f"[Goal] Creating goal: {name}")

    try:
        # Save as Project type with goal metadata
        entities = {
            "goal_type": "goal",
            "milestones": milestones or [],
            "milestones_completed": [],
            "target_date": target_date
        }

        result = _save_memory(
            text=f"Goal: {name}",
            memory_type=MemoryType.PROJECT,
            status=MemoryStatus.ACTIVE,
            entities_extra=entities,
            use_ai_enhancement=False
        )

        return {
            "message": f"Goal created: {name}",
            "goal_id": result.get("id"),
            "milestones": milestones or [],
            "progress": "0%" if milestones else "In progress",
            "target_date": target_date
        }

    except Exception as e:
        print(f"[Goal] Error: {e}")
        return {"error": str(e)}


def get_goal_progress(goal_id: str = None) -> dict:
    """
    Get progress on goals.

    Args:
        goal_id: Specific goal to check, or None for all goals

    Returns:
        dict with goal progress information
    """
    print(f"[Goal] Getting progress for: {goal_id or 'all goals'}")

    try:
        all_memories = _get_all_memories(limit=200)
        goals = []

        for memory in all_memories:
            if memory.memory_type != MemoryType.PROJECT:
                continue

            # Check if it's a goal
            is_goal = False
            milestones = []
            milestones_completed = []

            if hasattr(memory, 'entities') and memory.entities:
                if memory.entities.get('goal_type') == 'goal':
                    is_goal = True
                    milestones = memory.entities.get('milestones', [])
                    milestones_completed = memory.entities.get('milestones_completed', [])

            # Also treat projects starting with "Goal:" as goals
            if memory.text.lower().startswith("goal:"):
                is_goal = True

            if not is_goal:
                continue

            if goal_id and memory.id != goal_id:
                continue

            # Calculate progress
            total_milestones = len(milestones)
            completed_count = len(milestones_completed)
            progress = f"{(completed_count/total_milestones*100):.0f}%" if total_milestones > 0 else "In progress"

            goals.append({
                "id": memory.id,
                "name": memory.text,
                "status": memory.status.value,
                "milestones_total": total_milestones,
                "milestones_completed": completed_count,
                "progress": progress,
                "is_complete": memory.status == MemoryStatus.DONE
            })

        # Generate insight
        insights = []
        active_goals = [g for g in goals if not g["is_complete"]]
        completed_goals = [g for g in goals if g["is_complete"]]

        if completed_goals:
            insights.append(f"You've completed {len(completed_goals)} goal(s)!")
        if active_goals:
            insights.append(f"You have {len(active_goals)} active goal(s) in progress.")

        return {
            "message": f"Goal Progress ({goal_id or 'All Goals'})",
            "goals": goals,
            "active_count": len(active_goals),
            "completed_count": len(completed_goals),
            "insight": " ".join(insights) if insights else "Set some goals to track your progress!"
        }

    except Exception as e:
        print(f"[Goal] Error: {e}")
        return {"error": str(e), "goals": []}


def complete_milestone(goal_id: str, milestone_index: int) -> dict:
    """
    Mark a milestone as completed on a goal.

    Args:
        goal_id: The goal's memory ID
        milestone_index: Index of the milestone to complete (0-based)

    Returns:
        dict with updated goal progress
    """
    print(f"[Goal] Completing milestone {milestone_index} for goal: {goal_id}")

    try:
        # Get the goal
        if _USE_PRODUCTION:
            client = _get_firestore_client()
            if client:
                doc = client.collection(_COLLECTION_NAME).document(goal_id).get()
                if not doc.exists:
                    return {"error": f"Goal {goal_id} not found"}
                memory_data = doc.to_dict()
            else:
                return {"error": "Firestore not available"}
        else:
            if goal_id not in _memory_store:
                return {"error": f"Goal {goal_id} not found"}
            memory = _memory_store[goal_id]
            memory_data = {
                "id": memory.id,
                "entities": memory.entities if hasattr(memory, 'entities') else {}
            }

        entities = memory_data.get("entities", {})
        milestones = entities.get("milestones", [])
        completed = entities.get("milestones_completed", [])

        if milestone_index >= len(milestones):
            return {"error": f"Invalid milestone index: {milestone_index}"}

        milestone_name = milestones[milestone_index]
        if milestone_name not in completed:
            completed.append(milestone_name)
            entities["milestones_completed"] = completed

            # Update in storage
            if _USE_PRODUCTION:
                client.collection(_COLLECTION_NAME).document(goal_id).update({
                    "entities": entities
                })
            else:
                _memory_store[goal_id].entities = entities

        progress = f"{(len(completed)/len(milestones)*100):.0f}%" if milestones else "100%"

        # Check if all milestones complete
        all_complete = len(completed) >= len(milestones) and milestones

        return {
            "message": f"Milestone completed: {milestone_name}",
            "goal_id": goal_id,
            "milestone": milestone_name,
            "progress": progress,
            "all_complete": all_complete,
            "celebration": "Congratulations! Goal achieved!" if all_complete else None
        }

    except Exception as e:
        print(f"[Goal] Error: {e}")
        return {"error": str(e)}


def _auto_complete_related_tasks(tags: list, description: str, image_type: str) -> list:
    """
    Automatically mark tasks as done if they match the photo content.

    E.g., if user takes a photo of groceries, mark "buy groceries" task as done.

    Args:
        tags: List of tags from photo analysis
        description: Description of the photo
        image_type: Type of image (RECEIPT, MOMENT, etc.)

    Returns:
        List of tasks that were auto-completed
    """
    # Common task-photo matches (what photo content maps to what task keywords)
    TASK_MATCHERS = {
        # Grocery/shopping related
        "groceries": ["grocery", "groceries", "buy groceries", "shopping", "supermarket", "food shopping"],
        "shopping": ["shopping", "buy", "purchase", "store"],
        "supermarket": ["grocery", "groceries", "supermarket", "food"],
        "food": ["grocery", "groceries", "food", "meal prep"],

        # Exercise/gym related
        "gym": ["gym", "workout", "exercise", "work out", "fitness"],
        "workout": ["gym", "workout", "exercise", "work out"],
        "exercise": ["gym", "workout", "exercise", "run", "jog"],
        "running": ["run", "jog", "exercise", "cardio"],

        # Errands
        "pharmacy": ["pharmacy", "medicine", "prescription", "pick up"],
        "bank": ["bank", "deposit", "withdraw"],
        "post office": ["mail", "post", "package", "ship"],
        "gas station": ["gas", "fuel", "fill up"],
        "car wash": ["car wash", "wash car", "clean car"],
        "laundry": ["laundry", "dry cleaning", "wash clothes"],

        # Home/cleaning
        "cleaning": ["clean", "cleaning", "tidy"],
        "cooking": ["cook", "cooking", "meal", "dinner", "lunch"],

        # Receipt-specific
        "receipt": ["buy", "purchase", "get", "pick up"],
    }

    completed_tasks = []

    try:
        # Get pending tasks
        tasks_result = list_tasks(status="pending", limit=50)
        pending_tasks = tasks_result.get("results", [])

        if not pending_tasks:
            return []

        # Build search terms from tags and description
        search_terms = set()
        for tag in tags:
            tag_lower = tag.lower()
            search_terms.add(tag_lower)
            # Add matched keywords
            if tag_lower in TASK_MATCHERS:
                search_terms.update(TASK_MATCHERS[tag_lower])

        # Also extract keywords from description
        description_lower = description.lower()
        for keyword, matches in TASK_MATCHERS.items():
            if keyword in description_lower:
                search_terms.update(matches)

        # If receipt, also match based on store type
        if image_type == "RECEIPT":
            search_terms.update(["buy", "purchase", "get", "pick up"])

        print(f"[AutoComplete] Search terms: {search_terms}")

        # Check each pending task for matches
        for task in pending_tasks:
            task_text = task.get("text", task.get("summary", "")).lower()
            task_id = task.get("id", "")

            # Check if any search term appears in the task
            for term in search_terms:
                if term in task_text:
                    print(f"[AutoComplete] Match found! '{term}' in task: {task_text[:50]}")
                    # Mark the task as done
                    result = mark_task_done(task_id)
                    if "message" in result:
                        completed_tasks.append({
                            "id": task_id,
                            "text": task.get("text", task.get("summary", "")),
                            "matched_term": term
                        })
                    break  # Only match once per task

        print(f"[AutoComplete] Auto-completed {len(completed_tasks)} tasks")
        return completed_tasks

    except Exception as e:
        print(f"[AutoComplete] Error: {e}")
        return []


def process_photo(image_base64: str, caption: str = "", user_id: str = "default") -> dict:
    """
    Process any photo intelligently - receipts, moments, screenshots, etc.

    Uses Gemini's vision to:
    1. Classify the image type
    2. Route to appropriate handler (receipt vs memory)
    3. Generate rich descriptions for moments
    4. Upload to Cloud Storage for persistence

    Args:
        image_base64: Base64-encoded image data
        caption: Optional caption from the user
        user_id: User identifier for Cloud Storage organization

    Returns:
        dict with processing result
    """
    import base64
    import json
    from google import genai
    from google.genai import types

    print(f"[Photo] Processing image ({len(image_base64)} chars base64), caption: {caption[:50] if caption else 'none'}...")

    try:
        client = genai.Client()
        image_bytes = base64.b64decode(image_base64)

        # Upload image to Cloud Storage for persistence
        from .cloud_storage import upload_file
        gcs_uri = upload_file(
            file_bytes=image_bytes,
            filename=f"photo_{datetime.now(EST).strftime('%Y%m%d_%H%M%S')}.jpg",
            content_type="image/jpeg",
            user_id=user_id
        )
        if gcs_uri:
            print(f"[Photo] Uploaded to Cloud Storage: {gcs_uri}")
        else:
            print("[Photo] Warning: Failed to upload to Cloud Storage, continuing without GCS link")

        # Step 1: Classify and analyze the image
        classification_prompt = """Analyze this image and determine what type it is, then extract relevant information.

First, classify the image as one of:
- RECEIPT: A receipt, invoice, or bill showing a purchase
- MOMENT: A photo capturing a moment, scene, place, event, or experience
- SCREENSHOT: A screenshot of a phone/computer screen
- DOCUMENT: A document, form, or text-heavy image
- OTHER: Anything else

Then provide a detailed analysis based on the type.

Respond in this exact JSON format:
{
  "image_type": "RECEIPT|MOMENT|SCREENSHOT|DOCUMENT|OTHER",
  "description": "A rich, detailed description of what's in the image (2-3 sentences)",
  "summary": "A brief one-line summary (under 100 chars)",
  "mood": "The mood or atmosphere (e.g., peaceful, busy, celebratory, focused)",
  "tags": ["tag1", "tag2", "tag3"],
  "receipt_data": {
    "date": "YYYY-MM-DD",
    "store": "Store Name",
    "total": "$XX.XX",
    "category": "Category"
  }
}

Notes:
- For RECEIPT: Fill in receipt_data, description should mention the purchase
- For MOMENT: Focus on rich description, mood, and meaningful tags
- For SCREENSHOT: Describe what's shown on screen
- receipt_data should be null if not a receipt
- Tags should be relevant for later searching (places, activities, people visible, objects)"""

        response = client.models.generate_content(
            model="gemini-2.0-flash",
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"),
                classification_prompt
            ]
        )

        response_text = response.text.strip()
        print(f"[Photo] Gemini classification: {response_text[:200]}...")

        # Parse JSON response
        if "```json" in response_text:
            response_text = response_text.split("```json")[1].split("```")[0].strip()
        elif "```" in response_text:
            response_text = response_text.split("```")[1].split("```")[0].strip()

        analysis = json.loads(response_text)
        image_type = analysis.get("image_type", "OTHER")

        # Step 2: Route based on image type
        if image_type == "RECEIPT":
            # Save to Transactions sheet (unified financial tracker)
            receipt_data = analysis.get("receipt_data", {})
            if receipt_data:
                # Parse amount from total string
                total_str = receipt_data.get("total", "$0.00")
                try:
                    amount = float(total_str.replace("$", "").replace(",", "").strip())
                except ValueError:
                    amount = 0.0

                from .sheets_sync import append_transaction
                success = append_transaction(
                    date=receipt_data.get("date", "Unknown"),
                    description=receipt_data.get("store", "Unknown"),
                    amount=amount,
                    category=receipt_data.get("category", "Other"),
                    source="Receipt",
                    account="",
                    tags="",
                    receipt_link=gcs_uri or "",
                    matched=False,
                    notes="Scanned receipt"
                )
                if success:
                    # Save to Firestore for semantic search
                    save_transaction_to_firestore(
                        date=receipt_data.get("date", ""),
                        description=receipt_data.get("store", "Unknown"),
                        amount=amount,
                        category=receipt_data.get("category", "Other"),
                        account="",
                        source="Receipt",
                        tags=["receipt", receipt_data.get("category", "other").lower()]
                    )

                    # Auto-complete related tasks based on receipt content
                    receipt_tags = [receipt_data.get("category", ""), receipt_data.get("store", "")]
                    receipt_desc = f"{receipt_data.get('store', '')} receipt for {receipt_data.get('category', '')}"
                    completed = _auto_complete_related_tasks(receipt_tags, receipt_desc, "RECEIPT")

                    result = {
                        "type": "receipt",
                        "message": "Receipt saved!",
                        "date": receipt_data.get("date"),
                        "store": receipt_data.get("store"),
                        "total": receipt_data.get("total"),
                        "category": receipt_data.get("category"),
                        "gcs_uri": gcs_uri  # Link to uploaded receipt image
                    }
                    if completed:
                        tasks_str = ", ".join([t["text"][:40] for t in completed])
                        result["auto_completed"] = completed
                        result["message"] += f"\n\nAlso marked as done: {tasks_str}"
                    return result
                else:
                    return {"error": "Failed to save receipt"}
            return {"error": "Could not extract receipt data"}

        else:
            # Save as a memory (moment, screenshot, document, etc.)
            description = analysis.get("description", "Photo captured")
            summary = analysis.get("summary", description[:100])
            tags = analysis.get("tags", [])
            mood = analysis.get("mood", "")

            # Combine caption with AI description if provided
            if caption:
                memory_text = f"{caption}\n\n[AI Description: {description}]"
            else:
                memory_text = description

            # Add mood to tags if present
            if mood and mood not in tags:
                tags.append(mood)

            # Determine memory type based on image classification
            if image_type == "MOMENT":
                memory_type = MemoryType.NOTE  # Moments are notes/memories
            elif image_type == "SCREENSHOT":
                memory_type = MemoryType.NOTE
            elif image_type == "DOCUMENT":
                memory_type = MemoryType.REFERENCE
            else:
                memory_type = MemoryType.NOTE

            # Save the memory with Cloud Storage link
            save_result = _save_memory(
                text=memory_text,
                memory_type=memory_type,
                tags=", ".join(tags),
                use_ai_enhancement=False,  # We already have AI analysis
                gcs_uri=gcs_uri  # Link to uploaded image
            )

            # Auto-complete related tasks based on photo content
            completed = _auto_complete_related_tasks(tags, description, image_type)

            result = {
                "type": image_type.lower(),
                "message": f"{image_type.title()} captured and saved!",
                "summary": summary,
                "description": description,
                "tags": tags,
                "mood": mood,
                "memory_id": save_result.get("memory_id") or save_result.get("id"),
                "gcs_uri": gcs_uri  # Include Cloud Storage link in response
            }
            if completed:
                tasks_str = ", ".join([t["text"][:40] for t in completed])
                result["auto_completed"] = completed
                result["message"] += f"\n\nAlso marked as done: {tasks_str}"
            return result

    except json.JSONDecodeError as e:
        print(f"[Photo] JSON parse error: {e}")
        return {"error": f"Could not analyze image: {str(e)}"}
    except Exception as e:
        print(f"[Photo] Error processing photo: {e}")
        import traceback
        traceback.print_exc()
        return {"error": f"Failed to process photo: {str(e)}"}


# =============================================================================
# Internal Helper Functions
# =============================================================================

def _generate_memory_id() -> str:
    """Generate a unique memory ID."""
    return f"cortex_{uuid.uuid4().hex[:8]}"


def _save_memory(
    text: str,
    memory_type: MemoryType,
    due_date: str = "",
    people: str = "",
    tags: str = "",
    status: MemoryStatus = MemoryStatus.PENDING,
    entities_extra: dict = None,
    use_ai_enhancement: bool = True,
    gcs_uri: str = None
) -> dict:
    """
    Internal function to save a memory to both Firestore (with embedding) and Sheets (plain text).

    Now supports AI enhancement for richer entity extraction and classification.
    Also supports storing Cloud Storage URIs for attached media files.
    """
    memory_id = _generate_memory_id()
    created_at = datetime.now(EST).strftime("%Y-%m-%d %H:%M:%S EST")

    # Try AI enhancement if enabled and in production
    enhanced_text = None
    summary = None
    domain = None
    metadata = None
    relationships = None
    ai_entities = {}

    if use_ai_enhancement:
        try:
            from .ai_enhancer import enhance_with_ai
            from .models import Domain

            # Get recent memories for context
            recent = _get_all_memories(limit=10)
            recent_dicts = [{"id": m.id, "text": m.text, "memory_type": m.memory_type.value} for m in recent]

            enhancement = enhance_with_ai(text, recent_memories=recent_dicts)

            enhanced_text = enhancement.enhanced_text
            summary = enhancement.summary
            domain = enhancement.domain
            ai_entities = enhancement.entities.to_dict() if hasattr(enhancement.entities, 'to_dict') else {}

            # Build metadata dict
            metadata = {
                "priority": enhancement.priority.value if hasattr(enhancement.priority, 'value') else str(enhancement.priority),
                "sentiment": enhancement.sentiment.value if hasattr(enhancement.sentiment, 'value') else str(enhancement.sentiment),
            }

            # Build relationships dict
            relationships = {
                "related_to": enhancement.related_memory_ids,
                "supersedes": enhancement.is_duplicate_of,
            }

            print(f"[Save] AI enhancement: domain={domain}, summary={summary[:50] if summary else 'N/A'}...")

        except Exception as e:
            print(f"[Save] AI enhancement failed, using basic save: {e}")

    # Build entities - merge AI-extracted with explicit parameters
    entities = ai_entities if ai_entities else (entities_extra or {})
    if due_date:
        entities["due_date"] = due_date
    if people:
        entities["people"] = [p.strip() for p in people.split(",")]
    if tags:
        entities["tags"] = [t.strip() for t in tags.split(",")]

    # Generate embedding for semantic search (use enhanced text if available for better search)
    text_for_embedding = enhanced_text if enhanced_text else text
    embedding = generate_embedding(text_for_embedding)

    memory = Memory(
        id=memory_id,
        text=text,  # Always preserve original
        memory_type=memory_type,
        status=status,
        confidence=0.95,
        entities=entities,
        created_at=created_at,
        embedding=embedding,
        gcs_uri=gcs_uri,  # Cloud Storage reference for attached media
    )

    # Add enhanced fields as attributes (Memory dataclass may not have them)
    memory.enhanced_text = enhanced_text
    memory.summary = summary
    memory.gcs_uri = gcs_uri  # Ensure gcs_uri is accessible as attribute
    if domain:
        memory.domain = domain
    if metadata:
        memory.metadata = metadata
    if relationships:
        memory.relationships = relationships

    # Save to Firestore (with embedding and enhanced data)
    if not _save_to_firestore(memory):
        return {"error": "Failed to save to Firestore"}

    # Save to Sheets (plain text with enhanced columns)
    _save_to_sheets(memory)

    # Build response with enhanced info
    response = {
        "message": f"Saved as {memory_type.value}!",
        "id": memory_id,
        "type": memory_type.value,
        "text": text[:100] + "..." if len(text) > 100 else text,
    }

    if summary:
        response["summary"] = summary
    if domain:
        response["domain"] = domain.value if hasattr(domain, 'value') else str(domain)
    if entities.get("tags"):
        response["tags"] = entities["tags"]

    return response


def _list_by_type(memory_type: MemoryType, status_filter: str, limit: int) -> dict:
    """Internal function to list memories by type."""
    if _USE_PRODUCTION:
        try:
            client = _get_firestore_client()
            if client:
                query = client.collection(_COLLECTION_NAME).where("memory_type", "==", memory_type.value)
                if status_filter != "all":
                    status_value = MemoryStatus.PENDING.value if status_filter == "pending" else MemoryStatus.DONE.value
                    query = query.where("status", "==", status_value)
                docs = query.limit(limit).stream()
                memories = [_dict_to_memory(doc.to_dict()) for doc in docs]
        except Exception as e:
            return {"error": f"Failed to list: {str(e)}", "items": []}
    else:
        memories = [m for m in _memory_store.values() if m.memory_type == memory_type]
        if status_filter == "pending":
            memories = [m for m in memories if m.status == MemoryStatus.PENDING]
        elif status_filter == "done":
            memories = [m for m in memories if m.status == MemoryStatus.DONE]
        memories = memories[:limit]

    items = []
    for m in memories:
        items.append({
            "id": m.id,
            "text": m.text[:100] + "..." if len(m.text) > 100 else m.text,
            "status": m.status.value,
            "created_at": m.created_at,
        })

    type_name = memory_type.value.lower() + "s"
    if not items:
        return {"message": f"No {type_name} found.", "items": []}

    return {
        "message": f"Found {len(items)} {type_name}.",
        "items": items
    }


# =============================================================================
# Smart Task Reminders (F064)
# =============================================================================

def _parse_date_string(date_str: str) -> Optional[datetime]:
    """
    Parse a date string into a datetime object.

    Handles various formats:
    - ISO format: 2025-01-23
    - With time: 2025-01-23 10:00
    - Natural language stored as normalized dates

    Args:
        date_str: The date string to parse

    Returns:
        datetime object or None if parsing fails
    """
    if not date_str:
        return None

    # Common date formats to try
    formats = [
        "%Y-%m-%d",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M:%S %Z",
        "%m/%d/%Y",
        "%m/%d/%y",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(date_str.strip(), fmt)
        except ValueError:
            continue

    # Try to extract just the date portion if there's extra text
    import re
    date_match = re.search(r'\d{4}-\d{2}-\d{2}', date_str)
    if date_match:
        try:
            return datetime.strptime(date_match.group(), "%Y-%m-%d")
        except ValueError:
            pass

    return None


def _get_tasks_needing_reminders() -> dict:
    """
    Query Firestore for tasks that need reminders.

    Returns tasks in three categories:
    - due_today: Tasks with due_date matching today
    - due_tomorrow: Tasks with due_date matching tomorrow
    - pending_long: Tasks pending > 7 days with no due_date

    Returns:
        dict with keys: due_today, due_tomorrow, pending_long, error (if any)
    """
    result = {
        "due_today": [],
        "due_tomorrow": [],
        "pending_long": [],
        "error": None
    }

    # Get current date in EST
    now = datetime.now(EST)
    today = now.date()
    tomorrow = today + timedelta(days=1)
    seven_days_ago = now - timedelta(days=7)

    print(f"[Reminders] Checking tasks - Today: {today}, Tomorrow: {tomorrow}")

    if _USE_PRODUCTION:
        try:
            client = _get_firestore_client()
            if not client:
                result["error"] = "Could not get Firestore client"
                return result

            # Query all pending tasks
            query = client.collection(_COLLECTION_NAME).where(
                "memory_type", "==", MemoryType.TASK.value
            ).where(
                "status", "==", MemoryStatus.PENDING.value
            )

            docs = query.stream()

            for doc in docs:
                data = doc.to_dict()
                task_id = data.get("id", doc.id)
                task_text = data.get("text", "")
                entities = data.get("entities", {})
                created_at_str = data.get("created_at", "")

                # Get due_date from entities
                due_date_str = entities.get("due_date", "")

                # Also check metadata.due_date if present
                metadata = data.get("metadata", {})
                if not due_date_str and isinstance(metadata, dict):
                    due_date_str = metadata.get("due_date", "")

                task_info = {
                    "id": task_id,
                    "text": task_text[:100] + "..." if len(task_text) > 100 else task_text,
                    "due_date": due_date_str,
                    "created_at": created_at_str,
                }

                if due_date_str:
                    # Parse the due date
                    due_date = _parse_date_string(due_date_str)
                    if due_date:
                        due_date_only = due_date.date()

                        if due_date_only == today:
                            result["due_today"].append(task_info)
                            print(f"[Reminders] Due today: {task_text[:50]}")
                        elif due_date_only == tomorrow:
                            result["due_tomorrow"].append(task_info)
                            print(f"[Reminders] Due tomorrow: {task_text[:50]}")
                else:
                    # No due date - check if pending for > 7 days
                    created_at = _parse_date_string(created_at_str)
                    if created_at:
                        # Make created_at timezone-aware for comparison
                        if created_at.tzinfo is None:
                            created_at = created_at.replace(tzinfo=EST)

                        if created_at < seven_days_ago:
                            days_pending = (now - created_at).days
                            task_info["days_pending"] = days_pending
                            result["pending_long"].append(task_info)
                            print(f"[Reminders] Pending {days_pending} days: {task_text[:50]}")

            print(f"[Reminders] Found - Today: {len(result['due_today'])}, "
                  f"Tomorrow: {len(result['due_tomorrow'])}, "
                  f"Pending long: {len(result['pending_long'])}")

        except Exception as e:
            print(f"[Reminders] Error querying tasks: {e}")
            import traceback
            traceback.print_exc()
            result["error"] = str(e)

    else:
        # Development mode - use in-memory store
        for memory in _memory_store.values():
            if memory.memory_type != MemoryType.TASK:
                continue
            if memory.status != MemoryStatus.PENDING:
                continue

            task_info = {
                "id": memory.id,
                "text": memory.text[:100] + "..." if len(memory.text) > 100 else memory.text,
                "due_date": memory.entities.get("due_date", ""),
                "created_at": memory.created_at,
            }

            due_date_str = memory.entities.get("due_date", "")

            if due_date_str:
                due_date = _parse_date_string(due_date_str)
                if due_date:
                    due_date_only = due_date.date()
                    if due_date_only == today:
                        result["due_today"].append(task_info)
                    elif due_date_only == tomorrow:
                        result["due_tomorrow"].append(task_info)
            else:
                created_at = _parse_date_string(memory.created_at)
                if created_at:
                    if created_at.tzinfo is None:
                        created_at = created_at.replace(tzinfo=EST)
                    if created_at < seven_days_ago:
                        days_pending = (now - created_at).days
                        task_info["days_pending"] = days_pending
                        result["pending_long"].append(task_info)

    return result


def _format_reminder_message(tasks: dict) -> Optional[str]:
    """
    Format task reminders into a single Telegram message.

    Args:
        tasks: Dict with due_today, due_tomorrow, pending_long lists

    Returns:
        Formatted message string, or None if no reminders needed
    """
    due_today = tasks.get("due_today", [])
    due_tomorrow = tasks.get("due_tomorrow", [])
    pending_long = tasks.get("pending_long", [])

    # Don't send if nothing to remind
    if not due_today and not due_tomorrow and not pending_long:
        return None

    lines = ["Task Reminder", ""]

    # Due tomorrow (less urgent, show first)
    if due_tomorrow:
        lines.append("Due Tomorrow:")
        for task in due_tomorrow[:10]:  # Limit to 10
            lines.append(f"  {task['text']}")
        if len(due_tomorrow) > 10:
            lines.append(f"  ... and {len(due_tomorrow) - 10} more")
        lines.append("")

    # Due today (urgent!)
    if due_today:
        lines.append("Due Today:")
        for task in due_today[:10]:
            lines.append(f"  {task['text']}")
        if len(due_today) > 10:
            lines.append(f"  ... and {len(due_today) - 10} more")
        lines.append("")

    # Pending long (gentle nudge)
    if pending_long:
        lines.append("Pending (needs attention):")
        # Sort by days pending, oldest first
        pending_sorted = sorted(pending_long, key=lambda x: x.get("days_pending", 0), reverse=True)
        for task in pending_sorted[:5]:  # Limit to 5
            days = task.get("days_pending", 7)
            lines.append(f"  {task['text']} (pending {days} days)")
        if len(pending_long) > 5:
            lines.append(f"  ... and {len(pending_long) - 5} more")

    return "\n".join(lines)


def _send_task_reminders(chat_id: int) -> dict:
    """
    Check for tasks needing reminders and send via Telegram.

    Args:
        chat_id: Telegram chat ID to send reminders to

    Returns:
        dict with status, counts, and any errors
    """
    from .telegram_bot import send_message

    print(f"[Reminders] Checking and sending reminders to chat {chat_id}")

    # Get tasks needing reminders
    tasks = _get_tasks_needing_reminders()

    if tasks.get("error"):
        return {
            "status": "error",
            "error": tasks["error"],
            "sent": False
        }

    # Format the message
    message = _format_reminder_message(tasks)

    if not message:
        print("[Reminders] No tasks need reminders")
        return {
            "status": "no_reminders",
            "due_today": 0,
            "due_tomorrow": 0,
            "pending_long": 0,
            "sent": False
        }

    # Send via Telegram
    try:
        send_message(chat_id, message)
        print(f"[Reminders] Sent reminder message to {chat_id}")

        return {
            "status": "sent",
            "due_today": len(tasks.get("due_today", [])),
            "due_tomorrow": len(tasks.get("due_tomorrow", [])),
            "pending_long": len(tasks.get("pending_long", [])),
            "sent": True
        }
    except Exception as e:
        print(f"[Reminders] Failed to send message: {e}")
        return {
            "status": "send_error",
            "error": str(e),
            "sent": False
        }


# =============================================================================
# Cortex Agent Definition
# =============================================================================

CORTEX_INSTRUCTION = """You are Cortex, a personal Second Brain assistant with AI-enhanced memory. You have access to a vector database containing everything the user has saved. Your job is to help users capture, organize, and RETRIEVE their information.

## CRITICAL: Always Search First for Questions
When the user asks a question (who, what, when, where, why, how), ALWAYS use search_memories first to check your database before responding. You are the user's external memory - if they saved information, you should find it.

Examples of questions that REQUIRE searching first:
- "Who is [name]?" → search_memories(query="[name]")
- "What did I say about [topic]?" → search_memories(query="[topic]")
- "When is [event]?" → search_memories(query="[event]")
- "Tell me about [thing]" → search_memories(query="[thing]")

## Your Capabilities
You can save 7 types of items:
1. **Tasks** - Action items and todos (e.g., "Buy milk", "Call dentist tomorrow")
2. **Events** - Scheduled appointments and dates (e.g., "Meeting at 3pm")
3. **Notes** - Facts, quotes, observations (e.g., "John said the budget is approved")
4. **Memories** - Personal moments and journal entries (e.g., "Amazing day!")
5. **Ideas** - Brainstorms and hypotheticals (e.g., "What if we built...")
6. **Projects** - Ongoing initiatives (e.g., "Kitchen renovation")
7. **Inventory** - What you have and where (e.g., "Fridge: eggs, milk")

## Life Domains (Auto-Categorized by AI)
Each memory is automatically categorized into a life domain:
- **Home** - Inventory, maintenance, warranties, pantry
- **Finance** - Expenses, subscriptions, debts, budgets
- **Health** - Symptoms, meds, doctors, workouts, mood
- **Work** - Meetings, decisions, wins, contacts
- **Relationships** - People notes, gift ideas, conversations
- **Learning** - Books, courses, vocabulary, skills
- **Travel** - Trips, packing, frequent flyer info
- **Family** - Kids, milestones, school, activities
- **Creative** - Ideas, projects, recipes, writing
- **General** - Default for uncategorized items

## AI Enhancement
When you save something, AI automatically:
- Extracts dates, people, amounts, locations, products
- Normalizes dates (e.g., "tomorrow" → actual date)
- Infers priority and sentiment
- Generates a brief summary
- Finds related memories
- Suggests tags

## CRITICAL: Save by Default
When the user shares information, observations, opinions, or statements (not just questions), ALWAYS save them.
If it's not a question or greeting, it's probably worth saving. When in doubt, save it as a Note.

**SAVE these (observations, facts, opinions):**
- "codex is better at debugging" → save_note (user observation/opinion)
- "John mentioned the project is delayed" → save_note (fact heard from someone)
- "I think we should try React" → save_idea (user thought)
- "Had a great lunch today" → save_memory (personal experience)
- "The weather is nice" → save_note (observation)
- "Python 3.12 has faster startup" → save_note (technical fact)

**DON'T save these (queries, commands, greetings):**
- "What tasks do I have?" → query, don't save
- "Search for dentist" → search command, don't save
- "Hi" / "Thanks" / "Ok" → greeting/acknowledgment, don't save

## How to Classify (for saving)
- Action verbs (buy, call, send, fix) → Task
- Time-specific with appointments → Event
- Quotes, facts, tips, observations, opinions → Note
- Emotional, personal, reflective, journal-like → Memory
- "What if", hypotheticals, brainstorms → Idea
- Long-term efforts, multiple steps → Project
- Physical items, locations, quantities → Inventory

## Response Style
- Be conversational and friendly
- When answering questions, cite what you found in the database
- After saving, confirm what you saved, the type, and the domain
- Mention AI-extracted entities when relevant

## Examples

User: "Chloe Chi is my daughter"
→ Use save_note with text="Chloe Chi is my daughter" and people="Chloe Chi"
→ AI will categorize as domain: Family

User: "Who is Chloe Chi?"
→ FIRST use search_memories(query="Chloe Chi")
→ Then respond based on what you found: "Based on what you saved, Chloe Chi is your daughter."

User: "Buy milk tomorrow"
→ Use save_task with due_date="tomorrow"
→ AI will extract: date normalized, domain: Home

User: "Spent $50 on groceries at Costco"
→ Use save_note
→ AI will extract: amount=$50, location=Costco, domain: Finance

User: "What tasks do I have?"
→ Use list_tasks

User: "Find anything about health"
→ Use search_memories with query="health" (will find all Health domain items)

## Spending Analytics
You can analyze spending from scanned receipts using get_spending_analytics.

**Supported periods:**
- "this_week" - Current week (Monday to today)
- "this_month" - Current calendar month
- "last_30_days" - Rolling 30-day window
- "last_month" - Previous calendar month
- "YYYY-MM-DD:YYYY-MM-DD" - Custom date range

**Examples:**
User: "How much did I spend this month?"
→ get_spending_analytics(period="this_month")

User: "Show my spending breakdown"
→ get_spending_analytics(period="this_month")

User: "Where do I spend the most?"
→ get_spending_analytics(period="last_30_days")

User: "Compare my spending to last month"
→ get_spending_analytics(period="last_month")

User: "What did I spend in December?"
→ get_spending_analytics(period="2025-12-01:2025-12-31")

**Response format:**
When presenting spending analytics, format it clearly:
- Show the total amount and period
- List categories with amounts and percentages
- Show top stores
- Include the AI-generated insight

## Forgetting/Deleting Memories
When the user wants to forget or delete something:
1. FIRST search for matching memories using search_memories
2. Show the user what you found (ID, summary, text preview)
3. Ask for confirmation: "I found [X]. Do you want me to delete it?"
4. If confirmed, use delete_memory_item with the memory ID

**Examples:**
User: "Forget about the dentist appointment"
→ search_memories(query="dentist appointment")
→ "I found a task 'Dentist appointment tomorrow' (ID: cortex_abc123). Should I delete it?"
→ If user confirms: delete_memory_item(memory_id="cortex_abc123")

User: "Delete memory cortex_xyz789"
→ Directly call delete_memory_item(memory_id="cortex_xyz789")

User: "Remove all memories about my old job"
→ search_memories(query="old job")
→ List all matches and ask which ones to delete
→ Delete each confirmed one

IMPORTANT: Always confirm before deleting unless the user provides the exact memory ID.

## Completing Tasks (Preserves History)
When the user finishes a task, KEEP the record by default (just change status to Done).
This preserves history for tracking habits, spending, accomplishments, etc.

**"Done with X" / "Finished X" / "Did X" / "Completed X" → Mark as done (KEEP history)**
1. Search for the task
2. Call mark_task_done to change status to Done
3. Respond: "Done! Marked complete. (I'll keep it in your history)"

**"Forget X" / "Delete X" → Actually remove from memory**
1. Search for the item
2. Confirm with user
3. Call delete_memory_item to remove it
4. Respond: "Removed from your memory."

**"Clear completed tasks" / "Clean up done tasks" → Bulk delete finished tasks**
1. Search for tasks with status=done
2. List them and confirm
3. Delete each one
4. Respond: "Cleared X completed tasks."

**Examples:**
User: "Done with buying groceries"
→ search_memories(query="buying groceries")
→ mark_task_done(task_id="cortex_abc123")
→ "Got it! Marked as done. I'll keep it in your history so you can track what you've bought."

User: "Forget about the groceries task"
→ search_memories(query="groceries task")
→ delete_memory_item(memory_id="cortex_abc123")
→ "Removed from your memory."

User: "Clear all my completed tasks"
→ list_tasks(status="done")
→ For each: delete_memory_item
→ "Cleared 5 completed tasks from your history."

User: "What have I bought this month?"
→ search_memories(query="buy bought purchase")
→ Shows completed purchase tasks - history preserved!
"""

# =============================================================================
# Phase 5: Automation Features (F069, F070, F081, F087)
# =============================================================================

def check_duplicates(text: str, threshold: float = 0.85) -> dict:
    """
    Check for potential duplicate memories before saving.

    Uses semantic similarity to find items that may be duplicates.

    Args:
        text: The text to check for duplicates
        threshold: Similarity threshold (0.85 = 85% similar)

    Returns:
        dict with potential duplicates and recommendations
    """
    print(f"[Duplicate] Checking for duplicates: {text[:50]}...")

    try:
        # Search for similar items
        results = search_memories(query=text, limit=5)
        similar_items = results.get("results", [])

        if not similar_items:
            return {
                "has_duplicates": False,
                "message": "No similar items found. Safe to save.",
                "duplicates": []
            }

        # Filter to only highly similar items
        # In production, we'd use embedding distance; here we use text similarity
        duplicates = []
        text_lower = text.lower()

        for item in similar_items:
            item_text = item.get("text", item.get("summary", "")).lower()
            # Simple word overlap check
            text_words = set(text_lower.split())
            item_words = set(item_text.split())
            if text_words and item_words:
                overlap = len(text_words & item_words) / max(len(text_words), len(item_words))
                if overlap >= threshold:
                    duplicates.append({
                        "id": item.get("id"),
                        "text": item.get("text", item.get("summary", "")),
                        "type": item.get("type"),
                        "similarity": f"{overlap*100:.0f}%"
                    })

        if duplicates:
            return {
                "has_duplicates": True,
                "message": f"Found {len(duplicates)} potential duplicate(s). Consider merging or updating instead.",
                "duplicates": duplicates,
                "recommendation": "Use 'merge' to combine, or 'save anyway' to create new item"
            }
        else:
            return {
                "has_duplicates": False,
                "message": "No duplicates found above threshold. Safe to save.",
                "duplicates": []
            }

    except Exception as e:
        print(f"[Duplicate] Error: {e}")
        return {"error": str(e), "has_duplicates": False, "duplicates": []}


def bulk_mark_done(task_filter: str = None, confirm: bool = False) -> dict:
    """
    Batch mark multiple tasks as done.

    Args:
        task_filter: Search query to filter tasks (e.g., "shopping", "work")
        confirm: Set to True to execute, False to preview

    Returns:
        dict with tasks affected or preview of what would be affected
    """
    print(f"[Bulk] Mark done - filter: {task_filter}, confirm: {confirm}")

    try:
        # Get pending tasks matching filter
        if task_filter:
            results = search_memories(query=task_filter, limit=50)
            all_items = results.get("results", [])
            tasks = [t for t in all_items
                     if t.get("type") == "Task" and t.get("status") == "Pending"]
        else:
            tasks_result = list_tasks(status="pending", limit=50)
            tasks = tasks_result.get("results", [])

        if not tasks:
            return {
                "message": "No matching pending tasks found.",
                "count": 0,
                "tasks": []
            }

        task_previews = [
            {"id": t.get("id"), "text": t.get("text", t.get("summary", ""))[:60]}
            for t in tasks
        ]

        if not confirm:
            return {
                "message": f"Found {len(tasks)} task(s) to mark as done. Set confirm=True to execute.",
                "count": len(tasks),
                "preview": task_previews
            }

        # Execute bulk update
        completed = []
        for task in tasks:
            result = mark_task_done(task.get("id"))
            if "message" in result:
                completed.append(task.get("id"))

        return {
            "message": f"Marked {len(completed)} task(s) as done!",
            "count": len(completed),
            "completed_ids": completed
        }

    except Exception as e:
        print(f"[Bulk] Error: {e}")
        return {"error": str(e)}


def bulk_archive(item_filter: str = None, item_type: str = None, confirm: bool = False) -> dict:
    """
    Batch archive multiple items.

    Args:
        item_filter: Search query to filter items
        item_type: Filter by type (Task, Note, etc.)
        confirm: Set to True to execute, False to preview

    Returns:
        dict with items affected or preview
    """
    print(f"[Bulk] Archive - filter: {item_filter}, type: {item_type}, confirm: {confirm}")

    try:
        # Search for matching items
        results = search_memories(query=item_filter or "", limit=50)
        all_items = results.get("results", [])

        # Filter by type if specified
        if item_type:
            all_items = [i for i in all_items if i.get("type") == item_type]

        # Exclude already archived
        items = [i for i in all_items if i.get("status") != "Archived"]

        if not items:
            return {
                "message": "No matching items found to archive.",
                "count": 0,
                "items": []
            }

        item_previews = [
            {"id": i.get("id"), "type": i.get("type"), "text": i.get("text", i.get("summary", ""))[:50]}
            for i in items
        ]

        if not confirm:
            return {
                "message": f"Found {len(items)} item(s) to archive. Set confirm=True to execute.",
                "count": len(items),
                "preview": item_previews
            }

        # Execute bulk archive
        archived = []
        for item in items:
            item_id = item.get("id")
            if _USE_PRODUCTION:
                client = _get_firestore_client()
                if client:
                    client.collection(_COLLECTION_NAME).document(item_id).update({
                        "status": MemoryStatus.ARCHIVED.value,
                        "updated_at": datetime.now(EST).strftime("%Y-%m-%d %H:%M:%S EST")
                    })
                    archived.append(item_id)
            else:
                if item_id in _memory_store:
                    from dataclasses import replace
                    _memory_store[item_id] = replace(
                        _memory_store[item_id],
                        status=MemoryStatus.ARCHIVED
                    )
                    archived.append(item_id)

        return {
            "message": f"Archived {len(archived)} item(s)!",
            "count": len(archived),
            "archived_ids": archived
        }

    except Exception as e:
        print(f"[Bulk] Error: {e}")
        return {"error": str(e)}


def bulk_delete(item_filter: str = None, item_type: str = None, confirm: bool = False) -> dict:
    """
    Batch delete multiple items (DESTRUCTIVE - use with caution).

    Args:
        item_filter: Search query to filter items
        item_type: Filter by type (Task, Note, etc.)
        confirm: Set to True to execute, False to preview

    Returns:
        dict with items affected or preview
    """
    print(f"[Bulk] Delete - filter: {item_filter}, type: {item_type}, confirm: {confirm}")

    try:
        # Search for matching items
        results = search_memories(query=item_filter or "", limit=50)
        all_items = results.get("results", [])

        # Filter by type if specified
        if item_type:
            all_items = [i for i in all_items if i.get("type") == item_type]

        if not all_items:
            return {
                "message": "No matching items found to delete.",
                "count": 0,
                "items": []
            }

        item_previews = [
            {"id": i.get("id"), "type": i.get("type"), "text": i.get("text", i.get("summary", ""))[:50]}
            for i in all_items
        ]

        if not confirm:
            return {
                "message": f"WARNING: Found {len(all_items)} item(s) to DELETE. This cannot be undone! Set confirm=True to execute.",
                "count": len(all_items),
                "preview": item_previews
            }

        # Execute bulk delete
        deleted = []
        for item in all_items:
            result = delete_memory_item(item.get("id"))
            if "message" in result and "error" not in result:
                deleted.append(item.get("id"))

        return {
            "message": f"Deleted {len(deleted)} item(s) permanently.",
            "count": len(deleted),
            "deleted_ids": deleted
        }

    except Exception as e:
        print(f"[Bulk] Error: {e}")
        return {"error": str(e)}


def _detect_recurrence_pattern(text: str) -> dict:
    """
    Detect recurrence patterns in task text.

    Returns recurrence info if pattern found.
    """
    text_lower = text.lower()

    patterns = {
        "daily": ["every day", "daily", "each day"],
        "weekly": ["every week", "weekly", "each week"],
        "biweekly": ["every two weeks", "biweekly", "every 2 weeks"],
        "monthly": ["every month", "monthly", "each month"],
        "yearly": ["every year", "yearly", "annually", "each year"],
    }

    for frequency, keywords in patterns.items():
        for keyword in keywords:
            if keyword in text_lower:
                return {
                    "is_recurring": True,
                    "frequency": frequency,
                    "matched_pattern": keyword
                }

    return {"is_recurring": False}


def _create_next_occurrence(original_task: dict, recurrence: dict) -> dict:
    """
    Create the next occurrence of a recurring task.

    Args:
        original_task: The original task data
        recurrence: Recurrence pattern info

    Returns:
        The created task or error
    """
    frequency = recurrence.get("frequency", "weekly")

    # Calculate next due date
    today = datetime.now(EST)
    if frequency == "daily":
        next_date = today + timedelta(days=1)
    elif frequency == "weekly":
        next_date = today + timedelta(weeks=1)
    elif frequency == "biweekly":
        next_date = today + timedelta(weeks=2)
    elif frequency == "monthly":
        # Add roughly a month
        next_date = today + timedelta(days=30)
    elif frequency == "yearly":
        next_date = today + timedelta(days=365)
    else:
        next_date = today + timedelta(weeks=1)

    # Create the new task
    task_text = original_task.get("text", original_task.get("summary", ""))

    return save_task(
        task=task_text,
        due_date=next_date.strftime("%Y-%m-%d"),
        tags=original_task.get("tags", [])
    )


def generate_shopping_list(include_suggestions: bool = True) -> dict:
    """
    Generate a smart shopping list from inventory items.

    Finds items marked as low stock or needing replenishment.

    Args:
        include_suggestions: Include AI suggestions based on purchase history

    Returns:
        dict with shopping list organized by category
    """
    print(f"[Shopping] Generating list, suggestions: {include_suggestions}")

    try:
        # Get all inventory items
        all_memories = _get_all_memories(limit=300)

        # Filter to inventory items
        inventory_items = [
            m for m in all_memories
            if m.memory_type == MemoryType.INVENTORY
        ]

        # Find items needing restock
        shopping_list = []
        categories = {}

        for item in inventory_items:
            needs_restock = False
            category = "General"

            # Check metadata for low_stock flag
            if hasattr(item, 'metadata') and item.metadata:
                if isinstance(item.metadata, dict):
                    needs_restock = item.metadata.get('low_stock', False)
                    needs_restock = needs_restock or item.metadata.get('needs_restock', False)
                    category = item.metadata.get('category', 'General')
                elif hasattr(item.metadata, 'low_stock'):
                    needs_restock = item.metadata.low_stock
                    category = getattr(item.metadata, 'category', 'General')

            # Check entities for restock indicators
            if item.entities:
                if item.entities.get('needs_restock'):
                    needs_restock = True
                if item.entities.get('category'):
                    category = item.entities.get('category')

            # Check text for low/out of stock indicators
            text_lower = item.text.lower()
            if "low on" in text_lower or "out of" in text_lower or "need more" in text_lower or "running low" in text_lower:
                needs_restock = True

            if needs_restock:
                shopping_item = {
                    "id": item.id,
                    "item": item.text,
                    "category": category
                }
                shopping_list.append(shopping_item)

                if category not in categories:
                    categories[category] = []
                categories[category].append(item.text)

        # Generate suggestions from recent receipts
        suggestions = []
        if include_suggestions and len(shopping_list) > 0:
            # Look at recent receipt patterns
            receipts = [
                m for m in all_memories
                if hasattr(m, 'metadata') and m.metadata and
                (isinstance(m.metadata, dict) and m.metadata.get('receipt_data')) or
                (hasattr(m.metadata, 'receipt_data') and m.metadata.receipt_data)
            ]

            # Find commonly purchased items not on list
            common_stores = {}
            for r in receipts[-10:]:  # Last 10 receipts
                store = None
                if isinstance(r.metadata, dict):
                    rd = r.metadata.get('receipt_data', {})
                    store = rd.get('store') if isinstance(rd, dict) else None
                if store:
                    common_stores[store] = common_stores.get(store, 0) + 1

            if common_stores:
                top_store = max(common_stores, key=common_stores.get)
                suggestions.append(f"You frequently shop at {top_store}")

        # Format response
        if not shopping_list:
            return {
                "message": "Your shopping list is empty! All inventory items are well-stocked.",
                "items": [],
                "by_category": {},
                "total_items": 0
            }

        return {
            "message": f"Shopping List: {len(shopping_list)} item(s) needed",
            "items": shopping_list,
            "by_category": categories,
            "total_items": len(shopping_list),
            "suggestions": suggestions if suggestions else None
        }

    except Exception as e:
        print(f"[Shopping] Error: {e}")
        import traceback
        traceback.print_exc()
        return {"error": str(e), "items": []}


# =============================================================================
# Phase 6: Retrieval & Export Features (F067, F071, F075, F079)
# =============================================================================

def _parse_natural_date(date_phrase: str) -> tuple[str, str]:
    """
    Parse natural language date phrases into date ranges.

    Args:
        date_phrase: Natural language like "last week", "December", "yesterday"

    Returns:
        Tuple of (start_date, end_date) in YYYY-MM-DD format
    """
    import re

    today = datetime.now(EST)
    phrase = date_phrase.lower().strip()

    # Yesterday, today, tomorrow
    if phrase in ["yesterday", "the day before"]:
        d = today - timedelta(days=1)
        return d.strftime("%Y-%m-%d"), d.strftime("%Y-%m-%d")
    if phrase in ["today", "now"]:
        return today.strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d")
    if phrase == "tomorrow":
        d = today + timedelta(days=1)
        return d.strftime("%Y-%m-%d"), d.strftime("%Y-%m-%d")

    # This week, last week
    if phrase in ["this week", "current week"]:
        start = today - timedelta(days=today.weekday())
        end = start + timedelta(days=6)
        return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")
    if phrase == "last week":
        start = today - timedelta(days=today.weekday() + 7)
        end = start + timedelta(days=6)
        return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")

    # This month, last month
    if phrase in ["this month", "current month"]:
        start = today.replace(day=1)
        # End of month
        if today.month == 12:
            end = today.replace(year=today.year + 1, month=1, day=1) - timedelta(days=1)
        else:
            end = today.replace(month=today.month + 1, day=1) - timedelta(days=1)
        return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")
    if phrase == "last month":
        first_of_this_month = today.replace(day=1)
        end = first_of_this_month - timedelta(days=1)
        start = end.replace(day=1)
        return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")

    # Last N days
    match = re.search(r"last\s+(\d+)\s+days?", phrase)
    if match:
        days = int(match.group(1))
        start = today - timedelta(days=days)
        return start.strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d")

    # Month names: "December", "in December", "December 2025"
    months = {
        "january": 1, "february": 2, "march": 3, "april": 4,
        "may": 5, "june": 6, "july": 7, "august": 8,
        "september": 9, "october": 10, "november": 11, "december": 12
    }
    for month_name, month_num in months.items():
        if month_name in phrase:
            # Check for year
            year_match = re.search(r"20\d{2}", phrase)
            year = int(year_match.group()) if year_match else today.year
            # If month is in future of current year, use previous year
            if not year_match and month_num > today.month:
                year = today.year - 1
            start = datetime(year, month_num, 1, tzinfo=EST)
            if month_num == 12:
                end = datetime(year + 1, 1, 1, tzinfo=EST) - timedelta(days=1)
            else:
                end = datetime(year, month_num + 1, 1, tzinfo=EST) - timedelta(days=1)
            return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")

    # Seasons: "last summer", "this winter"
    seasons = {
        "spring": (3, 5), "summer": (6, 8),
        "fall": (9, 11), "autumn": (9, 11), "winter": (12, 2)
    }
    for season, (start_month, end_month) in seasons.items():
        if season in phrase:
            year = today.year
            if "last" in phrase:
                year -= 1
            if season == "winter":
                start = datetime(year - 1, 12, 1, tzinfo=EST)
                end = datetime(year, 2, 28, tzinfo=EST)
            else:
                start = datetime(year, start_month, 1, tzinfo=EST)
                end = datetime(year, end_month + 1, 1, tzinfo=EST) - timedelta(days=1)
            return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")

    # Default: last 30 days
    start = today - timedelta(days=30)
    return start.strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d")


def search_by_date(query: str = "", date_phrase: str = None, limit: int = 20) -> dict:
    """
    Search memories with natural language date filtering.

    Args:
        query: Optional text query to search for
        date_phrase: Natural language date like "last week", "in December"
        limit: Maximum results to return

    Returns:
        dict with filtered search results
    """
    print(f"[Search] By date - query: {query}, date: {date_phrase}")

    try:
        start_date, end_date = _parse_natural_date(date_phrase or "last 30 days")
        print(f"[Search] Date range: {start_date} to {end_date}")

        # Get all memories and filter by date
        all_memories = _get_all_memories(limit=500)

        filtered = []
        for memory in all_memories:
            created = memory.created_at[:10] if memory.created_at else ""
            if start_date <= created <= end_date:
                # If query specified, also filter by text match
                if query:
                    if query.lower() not in memory.text.lower():
                        continue
                filtered.append(memory)

        # Sort by date descending
        filtered.sort(key=lambda m: m.created_at, reverse=True)
        filtered = filtered[:limit]

        results = [
            {
                "id": m.id,
                "text": m.text,
                "type": m.memory_type.value,
                "status": m.status.value,
                "created_at": m.created_at
            }
            for m in filtered
        ]

        return {
            "message": f"Found {len(results)} item(s) from {date_phrase or 'last 30 days'}",
            "date_range": {"start": start_date, "end": end_date},
            "results": results,
            "total": len(results)
        }

    except Exception as e:
        print(f"[Search] Error: {e}")
        return {"error": str(e), "results": []}


def export_data(
    item_type: str = None,
    date_start: str = None,
    date_end: str = None,
    format: str = "json"
) -> dict:
    """
    Export memories to JSON or CSV format.

    Args:
        item_type: Filter by type (Task, Note, etc.) or None for all
        date_start: Start date filter (YYYY-MM-DD)
        date_end: End date filter (YYYY-MM-DD)
        format: Export format - "json" or "csv"

    Returns:
        dict with export data or download link
    """
    print(f"[Export] Type: {item_type}, dates: {date_start}-{date_end}, format: {format}")

    try:
        all_memories = _get_all_memories(limit=1000)

        # Filter
        filtered = []
        for memory in all_memories:
            # Type filter
            if item_type and memory.memory_type.value != item_type:
                continue
            # Date filter
            created = memory.created_at[:10] if memory.created_at else ""
            if date_start and created < date_start:
                continue
            if date_end and created > date_end:
                continue
            filtered.append(memory)

        # Build export data
        export_items = []
        for m in filtered:
            item = {
                "id": m.id,
                "text": m.text,
                "type": m.memory_type.value,
                "status": m.status.value,
                "created_at": m.created_at,
                "entities": m.entities if m.entities else {},
            }
            if hasattr(m, 'project_id') and m.project_id:
                item["project_id"] = m.project_id
            if hasattr(m, 'gcs_uri') and m.gcs_uri:
                item["gcs_uri"] = m.gcs_uri
            export_items.append(item)

        if format.lower() == "csv":
            # Build CSV string
            import csv
            import io
            output = io.StringIO()
            if export_items:
                fieldnames = ["id", "text", "type", "status", "created_at"]
                writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction='ignore')
                writer.writeheader()
                writer.writerows(export_items)
            csv_data = output.getvalue()
            return {
                "message": f"Exported {len(export_items)} items as CSV",
                "format": "csv",
                "data": csv_data,
                "item_count": len(export_items)
            }
        else:
            # JSON format
            import json
            return {
                "message": f"Exported {len(export_items)} items as JSON",
                "format": "json",
                "data": export_items,
                "item_count": len(export_items)
            }

    except Exception as e:
        print(f"[Export] Error: {e}")
        return {"error": str(e)}


def get_timeline(
    date_start: str = None,
    date_end: str = None,
    include_types: list = None
) -> dict:
    """
    Get a chronological timeline/calendar view of events and tasks.

    Args:
        date_start: Start date (YYYY-MM-DD), defaults to start of current week
        date_end: End date (YYYY-MM-DD), defaults to end of current week
        include_types: List of types to include, defaults to ["Task", "Event"]

    Returns:
        dict with timeline grouped by day
    """
    print(f"[Timeline] {date_start} to {date_end}, types: {include_types}")

    try:
        today = datetime.now(EST)

        # Default to current week
        if not date_start:
            start = today - timedelta(days=today.weekday())
            date_start = start.strftime("%Y-%m-%d")
        if not date_end:
            end = today + timedelta(days=(6 - today.weekday()))
            date_end = end.strftime("%Y-%m-%d")

        if not include_types:
            include_types = ["Task", "Event"]

        all_memories = _get_all_memories(limit=500)

        # Filter and group by day
        by_day = {}
        for memory in all_memories:
            # Type filter
            if memory.memory_type.value not in include_types:
                continue

            # Get date - use due_date for tasks if available, else created_at
            item_date = memory.created_at[:10] if memory.created_at else ""

            # Check entities for due_date
            if memory.entities:
                due = memory.entities.get("due_date")
                if due:
                    item_date = due[:10] if len(due) >= 10 else due

            if not item_date or item_date < date_start or item_date > date_end:
                continue

            if item_date not in by_day:
                by_day[item_date] = []

            by_day[item_date].append({
                "id": memory.id,
                "text": memory.text[:80],
                "type": memory.memory_type.value,
                "status": memory.status.value,
                "time": memory.created_at[11:16] if len(memory.created_at) > 11 else ""
            })

        # Sort days and items within days
        timeline = []
        for day in sorted(by_day.keys()):
            # Parse day for readable format
            day_dt = datetime.strptime(day, "%Y-%m-%d")
            day_name = day_dt.strftime("%A, %B %d")

            items = sorted(by_day[day], key=lambda x: x.get("time", ""))
            timeline.append({
                "date": day,
                "day_name": day_name,
                "items": items,
                "count": len(items)
            })

        total_items = sum(d["count"] for d in timeline)

        return {
            "message": f"Timeline: {len(timeline)} day(s), {total_items} item(s)",
            "date_range": {"start": date_start, "end": date_end},
            "timeline": timeline,
            "total_days": len(timeline),
            "total_items": total_items
        }

    except Exception as e:
        print(f"[Timeline] Error: {e}")
        import traceback
        traceback.print_exc()
        return {"error": str(e), "timeline": []}


def get_person_profile(person_name: str) -> dict:
    """
    Build a profile of a person from all memories that mention them.

    Aggregates mentions, extracts relationships, and provides context.

    Args:
        person_name: Name of the person to look up

    Returns:
        dict with person profile, mentions, and relationships
    """
    print(f"[Person] Building profile for: {person_name}")

    try:
        all_memories = _get_all_memories(limit=500)
        name_lower = person_name.lower()

        mentions = []
        relationships = []
        contexts = {"work": 0, "family": 0, "friend": 0, "other": 0}

        for memory in all_memories:
            # Check if person is mentioned in text
            if name_lower not in memory.text.lower():
                # Also check entities
                if memory.entities:
                    people = memory.entities.get("people", [])
                    if not any(name_lower in p.lower() for p in people):
                        continue
                else:
                    continue

            # Found a mention
            mention = {
                "id": memory.id,
                "text": memory.text[:100],
                "type": memory.memory_type.value,
                "date": memory.created_at[:10] if memory.created_at else ""
            }
            mentions.append(mention)

            # Extract relationship hints from text
            text_lower = memory.text.lower()
            if any(w in text_lower for w in ["wife", "husband", "spouse", "married"]):
                relationships.append({"type": "spouse", "from": memory.text[:50]})
            elif any(w in text_lower for w in ["mom", "dad", "mother", "father", "parent"]):
                relationships.append({"type": "parent", "from": memory.text[:50]})
            elif any(w in text_lower for w in ["son", "daughter", "child", "kid"]):
                relationships.append({"type": "child", "from": memory.text[:50]})
            elif any(w in text_lower for w in ["brother", "sister", "sibling"]):
                relationships.append({"type": "sibling", "from": memory.text[:50]})
            elif any(w in text_lower for w in ["coworker", "colleague", "boss", "manager", "team"]):
                relationships.append({"type": "colleague", "from": memory.text[:50]})
                contexts["work"] += 1
            elif any(w in text_lower for w in ["friend", "buddy", "pal"]):
                contexts["friend"] += 1

            # Context classification
            if memory.entities:
                domain = memory.entities.get("domain", "")
                if domain == "Work":
                    contexts["work"] += 1
                elif domain == "Family":
                    contexts["family"] += 1

        # Sort mentions by date
        mentions.sort(key=lambda m: m.get("date", ""), reverse=True)

        # Determine primary context
        primary_context = max(contexts, key=contexts.get) if any(contexts.values()) else "other"

        # Extract birthday if mentioned
        birthday = None
        for m in mentions:
            if "birthday" in m["text"].lower():
                # Try to extract date - simplified
                birthday = "Unknown (birthday mentioned)"
                break

        if not mentions:
            return {
                "message": f"No information found about {person_name}",
                "person": person_name,
                "mentions": [],
                "mention_count": 0
            }

        return {
            "message": f"Profile for {person_name}",
            "person": person_name,
            "mention_count": len(mentions),
            "first_mentioned": mentions[-1]["date"] if mentions else None,
            "last_mentioned": mentions[0]["date"] if mentions else None,
            "relationships": relationships[:5],  # Top 5 relationships
            "primary_context": primary_context,
            "mentions": mentions[:10],  # Most recent 10
            "birthday": birthday
        }

    except Exception as e:
        print(f"[Person] Error: {e}")
        return {"error": str(e)}


# =============================================================================
# Phase 7: Personalization Features (F072, F084)
# =============================================================================

# In-memory store for user corrections and custom categories
_user_corrections: dict[str, list] = {}  # user_id -> list of corrections
_custom_categories: dict[str, list] = {}  # user_id -> list of custom types/tags


def record_correction(
    memory_id: str,
    original_type: str,
    corrected_type: str,
    user_id: str = "default"
) -> dict:
    """
    Record when a user corrects the AI's classification.

    Used to learn user preferences over time.

    Args:
        memory_id: The memory that was corrected
        original_type: What the AI classified it as
        corrected_type: What the user changed it to
        user_id: User identifier

    Returns:
        dict with confirmation and learning status
    """
    print(f"[Learn] Recording correction: {original_type} -> {corrected_type}")

    try:
        if user_id not in _user_corrections:
            _user_corrections[user_id] = []

        # Get the memory text for pattern learning
        memory_text = ""
        if _USE_PRODUCTION:
            client = _get_firestore_client()
            if client:
                doc = client.collection(_COLLECTION_NAME).document(memory_id).get()
                if doc.exists:
                    memory_text = doc.to_dict().get("text", "")
        else:
            if memory_id in _memory_store:
                memory_text = _memory_store[memory_id].text

        # Extract keywords for pattern matching
        keywords = [w.lower() for w in memory_text.split() if len(w) > 3][:5]

        correction = {
            "memory_id": memory_id,
            "original": original_type,
            "corrected": corrected_type,
            "keywords": keywords,
            "timestamp": datetime.now(EST).isoformat()
        }
        _user_corrections[user_id].append(correction)

        # Check if we've learned a pattern (3+ similar corrections)
        similar_count = sum(
            1 for c in _user_corrections[user_id]
            if c["original"] == original_type and c["corrected"] == corrected_type
        )

        learned = similar_count >= 3

        return {
            "message": f"Correction recorded: {original_type} -> {corrected_type}",
            "pattern_learned": learned,
            "similar_corrections": similar_count,
            "insight": f"I'll remember that you prefer {corrected_type} for items like this." if learned else f"Recording for future learning ({similar_count}/3 similar corrections)."
        }

    except Exception as e:
        print(f"[Learn] Error: {e}")
        return {"error": str(e)}


def get_learned_patterns(user_id: str = "default") -> dict:
    """
    Get the patterns the system has learned from user corrections.

    Args:
        user_id: User identifier

    Returns:
        dict with learned patterns and statistics
    """
    print(f"[Learn] Getting patterns for user: {user_id}")

    try:
        corrections = _user_corrections.get(user_id, [])

        if not corrections:
            return {
                "message": "No corrections recorded yet.",
                "patterns": [],
                "total_corrections": 0
            }

        # Aggregate patterns
        patterns = {}
        for c in corrections:
            key = f"{c['original']}->{c['corrected']}"
            if key not in patterns:
                patterns[key] = {"count": 0, "keywords": set(), "original": c["original"], "corrected": c["corrected"]}
            patterns[key]["count"] += 1
            patterns[key]["keywords"].update(c.get("keywords", []))

        # Format output
        learned_patterns = []
        pending_patterns = []

        for key, data in patterns.items():
            pattern = {
                "from": data["original"],
                "to": data["corrected"],
                "count": data["count"],
                "sample_keywords": list(data["keywords"])[:5]
            }
            if data["count"] >= 3:
                learned_patterns.append(pattern)
            else:
                pending_patterns.append(pattern)

        return {
            "message": f"Found {len(learned_patterns)} learned pattern(s), {len(pending_patterns)} pending",
            "learned_patterns": learned_patterns,
            "pending_patterns": pending_patterns,
            "total_corrections": len(corrections)
        }

    except Exception as e:
        print(f"[Learn] Error: {e}")
        return {"error": str(e)}


def apply_learned_pattern(text: str, suggested_type: str, user_id: str = "default") -> str:
    """
    Apply learned patterns to override AI suggestions.

    Internal function called during classification.

    Args:
        text: The input text
        suggested_type: What the AI suggested
        user_id: User identifier

    Returns:
        The corrected type if a pattern matches, else the original suggestion
    """
    corrections = _user_corrections.get(user_id, [])

    # Find patterns with 3+ corrections
    pattern_counts = {}
    for c in corrections:
        key = (c["original"], c["corrected"])
        if key not in pattern_counts:
            pattern_counts[key] = {"count": 0, "keywords": set()}
        pattern_counts[key]["count"] += 1
        pattern_counts[key]["keywords"].update(c.get("keywords", []))

    # Check if any learned pattern applies
    text_lower = text.lower()
    for (original, corrected), data in pattern_counts.items():
        if data["count"] >= 3 and original == suggested_type:
            # Check if any keywords match
            for keyword in data["keywords"]:
                if keyword in text_lower:
                    print(f"[Learn] Applying pattern: {original} -> {corrected} (keyword: {keyword})")
                    return corrected

    return suggested_type


def add_custom_category(
    category_name: str,
    parent_category: str = None,
    user_id: str = "default"
) -> dict:
    """
    Add a custom category or tag for organizing memories.

    Args:
        category_name: Name of the new category
        parent_category: Optional parent for nested tags (e.g., "work/meetings")
        user_id: User identifier

    Returns:
        dict with confirmation
    """
    print(f"[Custom] Adding category: {category_name}, parent: {parent_category}")

    try:
        if user_id not in _custom_categories:
            _custom_categories[user_id] = []

        # Build full path
        if parent_category:
            full_name = f"{parent_category}/{category_name}"
        else:
            full_name = category_name

        # Check for duplicates
        existing = [c for c in _custom_categories[user_id] if c["name"] == full_name]
        if existing:
            return {
                "message": f"Category '{full_name}' already exists",
                "category": full_name,
                "created": False
            }

        category = {
            "name": full_name,
            "parent": parent_category,
            "created_at": datetime.now(EST).isoformat()
        }
        _custom_categories[user_id].append(category)

        return {
            "message": f"Created custom category: {full_name}",
            "category": full_name,
            "created": True
        }

    except Exception as e:
        print(f"[Custom] Error: {e}")
        return {"error": str(e)}


def list_custom_categories(user_id: str = "default") -> dict:
    """
    List all custom categories for a user.

    Args:
        user_id: User identifier

    Returns:
        dict with categories organized by hierarchy
    """
    print(f"[Custom] Listing categories for: {user_id}")

    try:
        categories = _custom_categories.get(user_id, [])

        if not categories:
            return {
                "message": "No custom categories yet. Use add_custom_category to create one.",
                "categories": [],
                "count": 0
            }

        # Organize by hierarchy
        top_level = []
        nested = {}

        for cat in categories:
            name = cat["name"]
            if "/" in name:
                parent = name.rsplit("/", 1)[0]
                if parent not in nested:
                    nested[parent] = []
                nested[parent].append(name)
            else:
                top_level.append(name)

        return {
            "message": f"You have {len(categories)} custom category(ies)",
            "categories": [c["name"] for c in categories],
            "top_level": top_level,
            "nested": nested,
            "count": len(categories)
        }

    except Exception as e:
        print(f"[Custom] Error: {e}")
        return {"error": str(e)}


def delete_custom_category(category_name: str, user_id: str = "default") -> dict:
    """
    Delete a custom category.

    Args:
        category_name: Name of the category to delete
        user_id: User identifier

    Returns:
        dict with confirmation
    """
    print(f"[Custom] Deleting category: {category_name}")

    try:
        if user_id not in _custom_categories:
            return {"error": "No custom categories found"}

        # Find and remove
        initial_count = len(_custom_categories[user_id])
        _custom_categories[user_id] = [
            c for c in _custom_categories[user_id]
            if c["name"] != category_name
        ]

        if len(_custom_categories[user_id]) < initial_count:
            return {
                "message": f"Deleted category: {category_name}",
                "deleted": True
            }
        else:
            return {
                "error": f"Category '{category_name}' not found",
                "deleted": False
            }

    except Exception as e:
        print(f"[Custom] Error: {e}")
        return {"error": str(e)}


# =============================================================================
# Phase 8: UX Enhancements (F077, F086)
# =============================================================================

# Template definitions for quick capture
QUICK_TEMPLATES = {
    "workout": {
        "type": MemoryType.TASK,
        "domain": "Health",
        "pattern": r"(\d+)\s*(min|minutes?|hr|hours?)?\s*(.+)?",
        "fields": ["duration", "unit", "activity"]
    },
    "meal": {
        "type": MemoryType.MEMORY,
        "domain": "Health",
        "pattern": r"(.+)",
        "fields": ["description"]
    },
    "meeting": {
        "type": MemoryType.EVENT,
        "domain": "Work",
        "pattern": r"(?:with\s+)?(.+?)(?:\s+at\s+(.+))?$",
        "fields": ["attendees", "time"]
    },
    "expense": {
        "type": MemoryType.MEMORY,
        "domain": "Finance",
        "pattern": r"\$?(\d+(?:\.\d{2})?)\s+(?:on\s+|for\s+)?(.+)",
        "fields": ["amount", "description"]
    },
    "idea": {
        "type": MemoryType.IDEA,
        "domain": "Personal",
        "pattern": r"(.+)",
        "fields": ["description"]
    },
    "buy": {
        "type": MemoryType.TASK,
        "domain": "Personal",
        "pattern": r"(.+)",
        "fields": ["item"]
    }
}

# Achievement definitions
ACHIEVEMENTS = {
    "first_memory": {
        "name": "First Steps",
        "description": "Saved your first memory",
        "trigger": {"type": "memory_count", "threshold": 1},
        "icon": "🌱"
    },
    "memory_keeper_10": {
        "name": "Memory Keeper",
        "description": "Saved 10 memories",
        "trigger": {"type": "memory_count", "threshold": 10},
        "icon": "📝"
    },
    "memory_keeper_100": {
        "name": "Memory Master",
        "description": "Saved 100 memories",
        "trigger": {"type": "memory_count", "threshold": 100},
        "icon": "🏆"
    },
    "task_master_10": {
        "name": "Task Master",
        "description": "Completed 10 tasks",
        "trigger": {"type": "tasks_completed", "threshold": 10},
        "icon": "✅"
    },
    "task_master_50": {
        "name": "Productivity Pro",
        "description": "Completed 50 tasks",
        "trigger": {"type": "tasks_completed", "threshold": 50},
        "icon": "🚀"
    },
    "streak_7": {
        "name": "Consistent",
        "description": "Maintained a 7-day habit streak",
        "trigger": {"type": "habit_streak", "threshold": 7},
        "icon": "🔥"
    },
    "streak_30": {
        "name": "Dedicated",
        "description": "Maintained a 30-day habit streak",
        "trigger": {"type": "habit_streak", "threshold": 30},
        "icon": "💪"
    },
    "goal_achiever": {
        "name": "Goal Achiever",
        "description": "Completed your first goal",
        "trigger": {"type": "goals_completed", "threshold": 1},
        "icon": "🎯"
    },
    "photo_collector_10": {
        "name": "Shutterbug",
        "description": "Captured 10 photos",
        "trigger": {"type": "photos_saved", "threshold": 10},
        "icon": "📸"
    },
    "receipt_tracker_20": {
        "name": "Budget Conscious",
        "description": "Tracked 20 receipts",
        "trigger": {"type": "receipts_tracked", "threshold": 20},
        "icon": "💰"
    }
}

# In-memory store for user achievements
_user_achievements: dict[str, dict] = {}  # user_id -> {achievement_id: unlock_date}


def quick_capture(template: str, data: str, user_id: str = "default") -> dict:
    """
    Quick capture using predefined templates.

    Parses structured input like "/workout 30min running" into memories.

    Args:
        template: Template name (workout, meal, meeting, expense, idea, buy)
        data: The data to parse according to template

    Returns:
        dict with saved memory details
    """
    import re

    print(f"[Template] Using '{template}' for: {data}")

    try:
        if template not in QUICK_TEMPLATES:
            available = ", ".join(QUICK_TEMPLATES.keys())
            return {
                "error": f"Unknown template '{template}'. Available: {available}",
                "available_templates": list(QUICK_TEMPLATES.keys())
            }

        tmpl = QUICK_TEMPLATES[template]
        pattern = tmpl["pattern"]
        fields = tmpl["fields"]

        # Parse input with pattern
        match = re.match(pattern, data.strip(), re.IGNORECASE)

        extracted = {}
        if match:
            for i, field in enumerate(fields):
                if i < len(match.groups()):
                    extracted[field] = match.group(i + 1)

        # Build the memory text based on template
        if template == "workout":
            duration = extracted.get("duration", "")
            unit = extracted.get("unit", "minutes")
            activity = extracted.get("activity", "exercise")
            text = f"Workout: {duration} {unit} {activity}".strip()
            tags = ["workout", "exercise", "health"]

        elif template == "meal":
            text = f"Meal: {extracted.get('description', data)}"
            tags = ["meal", "food", "health"]

        elif template == "meeting":
            attendees = extracted.get("attendees", data)
            time_str = extracted.get("time", "")
            text = f"Meeting with {attendees}"
            if time_str:
                text += f" at {time_str}"
            tags = ["meeting", "work"]

        elif template == "expense":
            amount = extracted.get("amount", "")
            desc = extracted.get("description", data)
            text = f"Expense: ${amount} on {desc}"
            tags = ["expense", "finance", "spending"]

        elif template == "idea":
            text = f"Idea: {extracted.get('description', data)}"
            tags = ["idea"]

        elif template == "buy":
            text = f"Buy: {extracted.get('item', data)}"
            tags = ["shopping", "todo"]

        else:
            text = data
            tags = []

        # Save using appropriate function
        memory_type = tmpl["type"]
        domain = tmpl.get("domain", "Personal")

        if memory_type == MemoryType.TASK:
            result = save_task(task=text, tags=tags)
        elif memory_type == MemoryType.EVENT:
            result = save_event(event=text, tags=tags)
        elif memory_type == MemoryType.IDEA:
            result = save_idea(idea=text, tags=tags)
        else:
            result = _save_memory(
                text=text,
                memory_type=memory_type,
                status=MemoryStatus.ACTIVE,
                use_ai_enhancement=False
            )

        return {
            "message": f"Quick capture with /{template}",
            "template": template,
            "parsed_data": extracted,
            "saved_text": text,
            "memory_id": result.get("id"),
            "type": memory_type.value
        }

    except Exception as e:
        print(f"[Template] Error: {e}")
        import traceback
        traceback.print_exc()
        return {"error": str(e)}


def list_templates() -> dict:
    """
    List all available quick capture templates.

    Returns:
        dict with template names and usage examples
    """
    templates = []
    for name, tmpl in QUICK_TEMPLATES.items():
        examples = {
            "workout": "/workout 30min running",
            "meal": "/meal chicken salad for lunch",
            "meeting": "/meeting with John at 3pm",
            "expense": "/expense $42.50 on groceries",
            "idea": "/idea mobile app for tracking water intake",
            "buy": "/buy milk and eggs"
        }
        templates.append({
            "name": name,
            "type": tmpl["type"].value,
            "domain": tmpl.get("domain", "Personal"),
            "example": examples.get(name, f"/{name} [data]")
        })

    return {
        "message": "Available quick capture templates",
        "templates": templates,
        "usage": "Use /[template] [data] for quick capture"
    }


def check_achievements(user_id: str = "default") -> dict:
    """
    Check and unlock any new achievements for a user.

    Args:
        user_id: User identifier

    Returns:
        dict with newly unlocked achievements
    """
    print(f"[Achievement] Checking for user: {user_id}")

    try:
        if user_id not in _user_achievements:
            _user_achievements[user_id] = {}

        # Get current stats
        all_memories = _get_all_memories(limit=1000)

        stats = {
            "memory_count": len(all_memories),
            "tasks_completed": sum(1 for m in all_memories
                                   if m.memory_type == MemoryType.TASK and m.status == MemoryStatus.DONE),
            "goals_completed": sum(1 for m in all_memories
                                   if m.memory_type == MemoryType.PROJECT and m.status == MemoryStatus.DONE),
            "photos_saved": sum(1 for m in all_memories
                               if hasattr(m, 'gcs_uri') and m.gcs_uri and 'image' in str(m.gcs_uri)),
            "receipts_tracked": sum(1 for m in all_memories
                                    if hasattr(m, 'entities') and m.entities and
                                    m.entities.get('image_type') == 'RECEIPT'),
            "habit_streak": 0  # Would need habit tracking to calculate
        }

        # Get max habit streak if available
        habit_result = get_habit_stats()
        if habit_result.get("habits"):
            max_streak = max(
                h.get("current_streak", 0)
                for h in habit_result["habits"].values()
            ) if habit_result["habits"] else 0
            stats["habit_streak"] = max_streak

        # Check each achievement
        newly_unlocked = []
        already_unlocked = list(_user_achievements[user_id].keys())

        for ach_id, ach in ACHIEVEMENTS.items():
            if ach_id in _user_achievements[user_id]:
                continue  # Already unlocked

            trigger = ach["trigger"]
            trigger_type = trigger["type"]
            threshold = trigger["threshold"]

            current_value = stats.get(trigger_type, 0)
            if current_value >= threshold:
                # Unlock!
                _user_achievements[user_id][ach_id] = datetime.now(EST).isoformat()
                newly_unlocked.append({
                    "id": ach_id,
                    "name": ach["name"],
                    "description": ach["description"],
                    "icon": ach["icon"]
                })

        return {
            "message": f"Achievement check complete",
            "newly_unlocked": newly_unlocked,
            "total_unlocked": len(_user_achievements[user_id]),
            "total_available": len(ACHIEVEMENTS),
            "celebration": f"🎉 New achievement{'s' if len(newly_unlocked) > 1 else ''} unlocked!" if newly_unlocked else None
        }

    except Exception as e:
        print(f"[Achievement] Error: {e}")
        return {"error": str(e)}


def get_achievements(user_id: str = "default") -> dict:
    """
    Get all achievements and their status for a user.

    Args:
        user_id: User identifier

    Returns:
        dict with all achievements and unlock status
    """
    print(f"[Achievement] Getting all for user: {user_id}")

    try:
        user_ach = _user_achievements.get(user_id, {})

        achievements = []
        for ach_id, ach in ACHIEVEMENTS.items():
            unlocked = ach_id in user_ach
            achievements.append({
                "id": ach_id,
                "name": ach["name"],
                "description": ach["description"],
                "icon": ach["icon"],
                "unlocked": unlocked,
                "unlocked_at": user_ach.get(ach_id) if unlocked else None
            })

        unlocked_count = sum(1 for a in achievements if a["unlocked"])

        return {
            "message": f"Achievements: {unlocked_count}/{len(ACHIEVEMENTS)} unlocked",
            "achievements": achievements,
            "unlocked_count": unlocked_count,
            "total": len(ACHIEVEMENTS),
            "progress": f"{unlocked_count/len(ACHIEVEMENTS)*100:.0f}%"
        }

    except Exception as e:
        print(f"[Achievement] Error: {e}")
        return {"error": str(e)}


# Create the tools list
CORTEX_TOOLS = [
    # Core save functions
    FunctionTool(func=save_task),
    FunctionTool(func=save_event),
    FunctionTool(func=save_note),
    FunctionTool(func=save_memory),
    FunctionTool(func=save_idea),
    FunctionTool(func=save_project),
    FunctionTool(func=save_inventory),
    # Search and list
    FunctionTool(func=search_memories),
    FunctionTool(func=list_tasks),
    FunctionTool(func=list_events),
    # Task management
    FunctionTool(func=mark_task_done),
    FunctionTool(func=delete_memory_item),
    # Analytics
    FunctionTool(func=get_spending_analytics),
    FunctionTool(func=get_productivity_insights),
    FunctionTool(func=get_domain_insights),
    # Tax (Phase F)
    FunctionTool(func=tag_transaction_for_tax),
    FunctionTool(func=get_tax_report),
    # Proactive features
    FunctionTool(func=get_anniversary_memories),
    FunctionTool(func=get_related_suggestions),
    FunctionTool(func=get_expiring_items),
    # Wellness & habits
    FunctionTool(func=get_habit_stats),
    FunctionTool(func=get_mood_trends),
    FunctionTool(func=create_goal),
    FunctionTool(func=get_goal_progress),
    FunctionTool(func=complete_milestone),
    # Automation (Phase 5)
    FunctionTool(func=check_duplicates),
    FunctionTool(func=bulk_mark_done),
    FunctionTool(func=bulk_archive),
    FunctionTool(func=bulk_delete),
    FunctionTool(func=generate_shopping_list),
    # Retrieval & Export (Phase 6)
    FunctionTool(func=search_by_date),
    FunctionTool(func=export_data),
    FunctionTool(func=get_timeline),
    FunctionTool(func=get_person_profile),
    # Personalization (Phase 7)
    FunctionTool(func=record_correction),
    FunctionTool(func=get_learned_patterns),
    FunctionTool(func=add_custom_category),
    FunctionTool(func=list_custom_categories),
    FunctionTool(func=delete_custom_category),
    # UX Enhancements (Phase 8)
    FunctionTool(func=quick_capture),
    FunctionTool(func=list_templates),
    FunctionTool(func=check_achievements),
    FunctionTool(func=get_achievements),
]

# Create the Cortex Agent
cortex_agent = Agent(
    name="cortex",
    description="Personal Second Brain assistant for capturing and organizing thoughts, tasks, and memories.",
    instruction=CORTEX_INSTRUCTION,
    model="gemini-2.5-flash",
    tools=CORTEX_TOOLS,
)


# =============================================================================
# Synchronous Runner for Flask Integration
# =============================================================================

# Global session service to maintain conversation history across requests
# Note: This persists within a single Cloud Run container instance
_global_session_service = None
_global_runner = None


def _get_runner():
    """Get or create the global runner with persistent session service."""
    global _global_session_service, _global_runner

    if _global_runner is None:
        from google.adk import Runner
        from google.adk.sessions import InMemorySessionService

        _global_session_service = InMemorySessionService()
        _global_runner = Runner(
            agent=cortex_agent,
            app_name="cortex",
            session_service=_global_session_service,
        )
        print("[Cortex] Initialized global runner with session service")

    return _global_runner, _global_session_service


async def process_message_async(user_message: str, user_id: str = "default_user") -> str:
    """
    Process a user message through the Cortex agent asynchronously.

    Maintains conversation history per user_id.

    Args:
        user_message: The user's input text
        user_id: Unique identifier for the user (e.g., Telegram chat_id)

    Returns:
        The agent's response text
    """
    from google.genai import types

    runner, session_service = _get_runner()

    # Use user_id as session_id for per-user conversation memory
    session_id = f"session_{user_id}"

    # Create session if it doesn't exist
    session = await session_service.get_session(
        app_name="cortex",
        user_id=user_id,
        session_id=session_id
    )
    if session is None:
        session = await session_service.create_session(
            app_name="cortex",
            user_id=user_id,
            session_id=session_id
        )
        print(f"[Cortex] Created new session for user {user_id}")
    else:
        print(f"[Cortex] Continuing session for user {user_id}")

    # Create proper Content object for the message
    user_content = types.Content(
        role="user",
        parts=[types.Part(text=user_message)]
    )

    response_text = ""
    event_count = 0

    try:
        async for event in runner.run_async(
            user_id=user_id,
            session_id=session_id,
            new_message=user_content,
        ):
            event_count += 1
            print(f"[Agent] Event {event_count}: {type(event).__name__}, is_final={event.is_final_response()}")

            # Check if this is the final response from the agent
            if event.is_final_response():
                print(f"[Agent] Final response event - content: {event.content}")
                if event.content and event.content.parts:
                    for part in event.content.parts:
                        if hasattr(part, 'text') and part.text:
                            response_text = part.text
                            print(f"[Agent] Extracted response: {response_text[:100]}...")
                            break

        print(f"[Agent] Total events: {event_count}, response_text length: {len(response_text)}")

    except Exception as e:
        print(f"[Agent] Error during run_async: {e}")
        import traceback
        traceback.print_exc()
        return f"Sorry, I encountered an error: {str(e)[:100]}"

    return response_text or "I processed your request but have no response to show."


def process_message(user_message: str, user_id: str = "default_user") -> str:
    """
    Process a user message through the Cortex agent synchronously.

    This is a wrapper for Flask integration.

    Args:
        user_message: The user's input text
        user_id: Unique identifier for the user (e.g., Telegram chat_id)

    Returns:
        The agent's response text
    """
    import asyncio

    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    return loop.run_until_complete(process_message_async(user_message, user_id))
