"""
Firestore Client

Handles all interactions with Google Cloud Firestore for storing
and retrieving memories with vector embeddings.

Supports two modes:
- Development: In-memory store for TDD testing (no GCP credentials needed)
- Production: Real Firestore database

Set ENVIRONMENT=production to use real Firestore.
"""

import os
import time
from dataclasses import asdict, replace
from datetime import datetime, timezone
from typing import Optional

from ...agent import Memory, MemoryStatus, MemoryType

# =============================================================================
# Environment Detection
# =============================================================================
# Check if we're in production mode (real Firestore) or development (mock)

_USE_REAL_FIRESTORE = os.environ.get("ENVIRONMENT", "development").lower() == "production"

# Real Firestore client (lazy-loaded)
_firestore_client = None
_COLLECTION_NAME = "memories"


def _get_firestore_client():
    """Get or create the Firestore client (lazy initialization)."""
    global _firestore_client
    if _firestore_client is None and _USE_REAL_FIRESTORE:
        from google.cloud import firestore

        project_id = os.environ.get("PROJECT_ID")
        database = os.environ.get("FIRESTORE_DATABASE", "(default)")
        _firestore_client = firestore.Client(project=project_id, database=database)
    return _firestore_client


def _memory_to_dict(memory: Memory) -> dict:
    """Convert a Memory object to a Firestore-compatible dictionary."""
    data = {
        "id": memory.id,
        "text": memory.text,
        "memory_type": memory.memory_type.value,
        "status": memory.status.value,
        "confidence": memory.confidence,
        "entities": memory.entities,
        "created_at": memory.created_at,
        "updated_at": memory.updated_at,
        "project_id": memory.project_id,
        "gcs_uri": memory.gcs_uri,
    }
    return data


def _dict_to_memory(data: dict) -> Memory:
    """Convert a Firestore document to a Memory object."""
    return Memory(
        id=data["id"],
        text=data["text"],
        memory_type=MemoryType(data["memory_type"]),
        status=MemoryStatus(data["status"]),
        confidence=data["confidence"],
        entities=data.get("entities", {}),
        created_at=data["created_at"],
        updated_at=data.get("updated_at"),
        project_id=data.get("project_id"),
        gcs_uri=data.get("gcs_uri"),
    )


# =============================================================================
# In-Memory Store (Development/Testing)
# =============================================================================
# WARNING: In-memory store for TDD testing only. NOT thread-safe.
# Production must use actual Firestore with proper concurrency handling.
_memory_store: dict[str, Memory] = {}

# Error simulation for testing (F037)
_simulate_failure: bool = False
_failure_count: int = 0

# Retry queue for failed operations (F037)
_retry_queue: list[dict] = []


def simulate_firestore_failure(enabled: bool = True) -> None:
    """Enable/disable simulated Firestore failures for testing."""
    global _simulate_failure
    _simulate_failure = enabled


def clear_retry_queue() -> None:
    """Clear the retry queue. Used for test isolation."""
    global _retry_queue
    _retry_queue = []


def get_retry_queue() -> list[dict]:
    """Get the current retry queue. Used for test verification."""
    return _retry_queue

# Soft delete store for undo functionality (F024)
# Stores deleted memories with deletion timestamp for 30-second recovery window
_deleted_store: dict[str, dict] = {}

# Undo timeout in seconds
UNDO_TIMEOUT_SECONDS = 30


def clear_memory_store() -> None:
    """
    Clear the in-memory store. Used for test isolation.
    """
    global _memory_store
    _memory_store = {}


def clear_deleted_store() -> None:
    """
    Clear the deleted memory store. Used for test isolation.
    """
    global _deleted_store
    _deleted_store = {}


def get_memory_store() -> dict[str, Memory]:
    """
    Get the current in-memory store. Used for test verification.

    Returns:
        The current memory store dictionary
    """
    return _memory_store


def count_memories(prefix: Optional[str] = None) -> int:
    """
    Count memories in the store, optionally filtered by ID prefix.

    Args:
        prefix: Optional prefix to filter memory IDs (e.g., "sync-test-")

    Returns:
        Number of memories matching the filter
    """
    if prefix is None:
        return len(_memory_store)
    return sum(1 for mid in _memory_store.keys() if mid.startswith(prefix))


def get_all_memory_ids(prefix: Optional[str] = None) -> list[str]:
    """
    Get all memory IDs, optionally filtered by prefix.

    Args:
        prefix: Optional prefix to filter memory IDs

    Returns:
        List of memory IDs matching the filter
    """
    if prefix is None:
        return list(_memory_store.keys())
    return [mid for mid in _memory_store.keys() if mid.startswith(prefix)]


class FirestoreError(Exception):
    """Exception raised when Firestore operation fails."""

    pass


def save_memory(memory: Memory, allow_retry: bool = True) -> str:
    """
    Save a memory to Firestore with vector embedding.

    In development mode, saves to an in-memory store.
    In production mode, saves to real Firestore.

    Args:
        memory: The memory to save
        allow_retry: If True and save fails, queue for retry

    Returns:
        The document ID

    Raises:
        FirestoreError: If save fails and retry is not allowed
    """
    global _simulate_failure, _retry_queue

    # Check for simulated failure (testing only)
    if _simulate_failure:
        if allow_retry:
            _retry_queue.append(
                {"operation": "save", "memory": memory, "timestamp": time.time()}
            )
        raise FirestoreError("Simulated Firestore timeout")

    # Production mode: use real Firestore
    if _USE_REAL_FIRESTORE:
        try:
            client = _get_firestore_client()
            doc_ref = client.collection(_COLLECTION_NAME).document(memory.id)
            doc_ref.set(_memory_to_dict(memory))
            return memory.id
        except Exception as e:
            if allow_retry:
                _retry_queue.append(
                    {"operation": "save", "memory": memory, "timestamp": time.time()}
                )
            raise FirestoreError(f"Firestore save failed: {e}")

    # Development mode: use in-memory store
    _memory_store[memory.id] = memory
    return memory.id


def get_memory(memory_id: str) -> Optional[Memory]:
    """
    Retrieve a memory by ID.

    In development mode, retrieves from an in-memory store.
    In production mode, retrieves from real Firestore.

    Args:
        memory_id: The document ID

    Returns:
        The memory if found, None otherwise
    """
    # Production mode: use real Firestore
    if _USE_REAL_FIRESTORE:
        try:
            client = _get_firestore_client()
            doc = client.collection(_COLLECTION_NAME).document(memory_id).get()
            if doc.exists:
                return _dict_to_memory(doc.to_dict())
            return None
        except Exception:
            return None

    # Development mode: use in-memory store
    return _memory_store.get(memory_id)


def update_memory(memory_id: str, updates: dict) -> bool:
    """
    Update a memory in Firestore.

    For TDD testing, this updates the in-memory store.
    In production, this will update the Firestore document.

    Uses dataclasses.replace() to create an updated Memory object
    since dataclasses are immutable by default pattern.

    Args:
        memory_id: The document ID
        updates: Dictionary of fields to update (e.g., {"text": "new text", "status": MemoryStatus.DONE})

    Returns:
        True if memory was found and updated, False if not found
    """
    # Check if memory exists
    memory = _memory_store.get(memory_id)
    if memory is None:
        return False

    # Always set updated_at timestamp when updating
    updates_with_timestamp = {
        **updates,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }

    # Create new Memory with updates applied using dataclasses.replace()
    updated_memory = replace(memory, **updates_with_timestamp)

    # Store the updated memory
    _memory_store[memory_id] = updated_memory
    return True


def delete_memory(memory_id: str) -> bool:
    """
    Delete a memory from Firestore.

    For TDD testing, this removes from the in-memory store.
    In production, this will delete the Firestore document.

    Args:
        memory_id: The document ID

    Returns:
        True if memory was found and deleted, False if not found
    """
    # Check if memory exists before attempting to delete
    if memory_id not in _memory_store:
        return False

    # Remove the memory from the store
    del _memory_store[memory_id]
    return True


def vector_search(query_embedding: list[float], limit: int = 5) -> list[Memory]:
    """
    Perform k-NN vector search on memories.

    Args:
        query_embedding: The query vector (768 dimensions)
        limit: Maximum results to return

    Returns:
        List of matching memories sorted by similarity
    """
    # TODO: Implement vector search
    # F016: Semantic search
    raise NotImplementedError("Vector search not yet implemented")


def list_by_type(memory_type: MemoryType, limit: int = 20) -> list[Memory]:
    """
    List memories of a specific type.

    Filters the memory store by type and returns results sorted by
    created_at descending (newest first).

    Args:
        memory_type: The type to filter by
        limit: Maximum results

    Returns:
        List of memories of that type, sorted by created_at descending
    """
    # Handle empty store gracefully
    if not _memory_store:
        return []

    # Filter memories by type
    filtered_memories = [
        memory for memory in _memory_store.values() if memory.memory_type == memory_type
    ]

    # Sort by created_at descending (newest first)
    # ISO format strings sort correctly lexicographically
    filtered_memories.sort(key=lambda m: m.created_at, reverse=True)

    # Return up to limit results
    return filtered_memories[:limit]


def get_memories_by_project(project_id: str) -> list[Memory]:
    """
    Get all memories linked to a specific project.

    Filters memories by project_id and returns all matches. Useful for
    getting all tasks associated with a project.

    Args:
        project_id: The project ID to filter by

    Returns:
        List of memories linked to that project (any type)
    """
    if not _memory_store:
        return []

    return [
        memory for memory in _memory_store.values() if memory.project_id == project_id
    ]


def generate_embedding(text: str) -> list[float]:
    """
    Generate a 768-dimensional embedding for text.

    Uses Vertex AI text-embedding-004 (Gecko).

    Args:
        text: The text to embed

    Returns:
        768-dimensional float vector
    """
    # TODO: Implement embedding generation
    # F013: Vector embedding
    raise NotImplementedError("Embedding generation not yet implemented")


def get_all_memories(limit: int = 100) -> list[Memory]:
    """
    Retrieve all memories from the store.

    In development mode, returns from in-memory store.
    In production mode, queries Firestore for all documents.

    This function is critical for search functionality in production,
    where the in-memory store is always empty (stateless containers).

    Args:
        limit: Maximum number of memories to return

    Returns:
        List of Memory objects
    """
    # Production mode: query real Firestore
    if _USE_REAL_FIRESTORE:
        try:
            client = _get_firestore_client()
            docs = client.collection(_COLLECTION_NAME).limit(limit).stream()
            memories = []
            for doc in docs:
                try:
                    memories.append(_dict_to_memory(doc.to_dict()))
                except Exception:
                    # Skip malformed documents
                    continue
            return memories
        except Exception:
            return []

    # Development mode: use in-memory store
    return list(_memory_store.values())[:limit]


# =============================================================================
# Undo Functionality (F024)
# =============================================================================


def soft_delete_memory(memory_id: str) -> bool:
    """
    Soft delete a memory, allowing undo within 30 seconds.

    Moves the memory to the deleted store with a timestamp.
    The memory can be restored using undo_delete() within
    UNDO_TIMEOUT_SECONDS.

    Args:
        memory_id: The ID of the memory to delete

    Returns:
        True if memory was found and soft deleted, False if not found
    """
    global _memory_store, _deleted_store

    # Check if memory exists
    memory = _memory_store.get(memory_id)
    if memory is None:
        return False

    # Move to deleted store with timestamp
    _deleted_store[memory_id] = {
        "memory": memory,
        "deleted_at": time.time(),
    }

    # Remove from main store
    del _memory_store[memory_id]
    return True


def get_deleted_memory(memory_id: str) -> Optional[dict]:
    """
    Get a soft-deleted memory from the deleted store.

    Args:
        memory_id: The ID of the deleted memory

    Returns:
        Dictionary with 'memory' and 'deleted_at' if found, None otherwise
    """
    return _deleted_store.get(memory_id)


def is_undo_available(memory_id: str) -> bool:
    """
    Check if undo is available for a deleted memory.

    Undo is available if the memory exists in the deleted store
    and was deleted within UNDO_TIMEOUT_SECONDS.

    Args:
        memory_id: The ID of the deleted memory

    Returns:
        True if undo is available, False otherwise
    """
    deleted = _deleted_store.get(memory_id)
    if deleted is None:
        return False

    # Check if within timeout window
    elapsed = time.time() - deleted["deleted_at"]
    return elapsed <= UNDO_TIMEOUT_SECONDS


def undo_delete(memory_id: str) -> bool:
    """
    Undo a soft delete, restoring the memory.

    Restores the memory to the main store if it was deleted
    within UNDO_TIMEOUT_SECONDS.

    Args:
        memory_id: The ID of the memory to restore

    Returns:
        True if memory was restored, False if not found or timeout expired
    """
    global _memory_store, _deleted_store

    # Check if undo is available
    if not is_undo_available(memory_id):
        return False

    # Get the deleted memory
    deleted = _deleted_store.get(memory_id)
    if deleted is None:
        return False

    # Restore to main store
    _memory_store[memory_id] = deleted["memory"]

    # Remove from deleted store
    del _deleted_store[memory_id]
    return True
