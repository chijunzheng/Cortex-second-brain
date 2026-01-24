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
    """The 7 types of memories in Cortex."""
    TASK = "Task"
    EVENT = "Event"
    INVENTORY = "Inventory"
    NOTE = "Note"
    MEMORY = "Memory"
    PROJECT = "Project"
    IDEA = "Idea"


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

    Args:
        task_id: The ID of the task to mark as done

    Returns:
        Confirmation of the update
    """
    if _USE_PRODUCTION:
        try:
            client = _get_firestore_client()
            if client:
                doc_ref = client.collection(_COLLECTION_NAME).document(task_id)
                doc = doc_ref.get()
                if not doc.exists:
                    return {"error": f"Task {task_id} not found."}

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

                return {"message": f"Task {task_id} marked as done!"}
        except Exception as e:
            return {"error": f"Failed to update: {str(e)}"}
    else:
        if task_id not in _memory_store:
            return {"error": f"Task {task_id} not found."}
        memory = _memory_store[task_id]
        from dataclasses import replace
        _memory_store[task_id] = replace(
            memory,
            status=MemoryStatus.DONE,
            updated_at=datetime.now(EST).strftime("%Y-%m-%d %H:%M:%S EST")
        )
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

        # Save to Receipts sheet
        from .sheets_sync import append_receipt
        success = append_receipt(
            date=receipt_data.get("date", "Unknown"),
            store=receipt_data.get("store", "Unknown"),
            total=receipt_data.get("total", "$0.00"),
            category=receipt_data.get("category", "Other")
        )

        if success:
            return {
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


def process_photo(image_base64: str, caption: str = "") -> dict:
    """
    Process any photo intelligently - receipts, moments, screenshots, etc.

    Uses Gemini's vision to:
    1. Classify the image type
    2. Route to appropriate handler (receipt vs memory)
    3. Generate rich descriptions for moments

    Args:
        image_base64: Base64-encoded image data
        caption: Optional caption from the user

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
            # Save to Receipts sheet
            receipt_data = analysis.get("receipt_data", {})
            if receipt_data:
                from .sheets_sync import append_receipt
                success = append_receipt(
                    date=receipt_data.get("date", "Unknown"),
                    store=receipt_data.get("store", "Unknown"),
                    total=receipt_data.get("total", "$0.00"),
                    category=receipt_data.get("category", "Other")
                )
                if success:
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
                        "category": receipt_data.get("category")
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

            # Save the memory
            save_result = _save_memory(
                text=memory_text,
                memory_type=memory_type,
                tags=", ".join(tags),
                use_ai_enhancement=False  # We already have AI analysis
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
                "memory_id": save_result.get("memory_id")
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
    use_ai_enhancement: bool = True
) -> dict:
    """
    Internal function to save a memory to both Firestore (with embedding) and Sheets (plain text).

    Now supports AI enhancement for richer entity extraction and classification.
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
    )

    # Add enhanced fields as attributes (Memory dataclass may not have them)
    memory.enhanced_text = enhanced_text
    memory.summary = summary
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

# Create the tools list
CORTEX_TOOLS = [
    FunctionTool(func=save_task),
    FunctionTool(func=save_event),
    FunctionTool(func=save_note),
    FunctionTool(func=save_memory),
    FunctionTool(func=save_idea),
    FunctionTool(func=save_project),
    FunctionTool(func=save_inventory),
    FunctionTool(func=search_memories),
    FunctionTool(func=list_tasks),
    FunctionTool(func=list_events),
    FunctionTool(func=mark_task_done),
    FunctionTool(func=delete_memory_item),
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
