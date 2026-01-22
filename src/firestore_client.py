"""
Firestore Client

Handles all interactions with Google Cloud Firestore for storing
and retrieving memories with vector embeddings.

For TDD testing, this module uses an in-memory store that can be
swapped out for actual Firestore when GCP credentials are available.
"""

from typing import Optional

from .agent import Memory, MemoryStatus, MemoryType

# WARNING: In-memory store for TDD testing only. NOT thread-safe.
# Production must use actual Firestore with proper concurrency handling.
# This allows tests to run without GCP credentials.
_memory_store: dict[str, Memory] = {}


def clear_memory_store() -> None:
    """
    Clear the in-memory store. Used for test isolation.
    """
    global _memory_store
    _memory_store = {}


def get_memory_store() -> dict[str, Memory]:
    """
    Get the current in-memory store. Used for test verification.

    Returns:
        The current memory store dictionary
    """
    return _memory_store


def save_memory(memory: Memory) -> str:
    """
    Save a memory to Firestore with vector embedding.

    For TDD testing, this saves to an in-memory store.
    In production, this will save to Firestore with an embedding.

    Args:
        memory: The memory to save

    Returns:
        The document ID
    """
    # Store the memory using its ID as the key
    _memory_store[memory.id] = memory
    return memory.id


def get_memory(memory_id: str) -> Optional[Memory]:
    """
    Retrieve a memory by ID.

    For TDD testing, this retrieves from an in-memory store.
    In production, this will retrieve from Firestore.

    Args:
        memory_id: The document ID

    Returns:
        The memory if found, None otherwise
    """
    return _memory_store.get(memory_id)


def update_memory(memory_id: str, updates: dict) -> bool:
    """
    Update a memory in Firestore.

    Args:
        memory_id: The document ID
        updates: Dictionary of fields to update

    Returns:
        True if successful
    """
    # TODO: Implement Firestore update
    # F021: Edit memory
    raise NotImplementedError("Firestore update not yet implemented")


def delete_memory(memory_id: str) -> bool:
    """
    Delete a memory from Firestore.

    Args:
        memory_id: The document ID

    Returns:
        True if successful
    """
    # TODO: Implement Firestore delete
    # F022: Delete memory
    raise NotImplementedError("Firestore delete not yet implemented")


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

    Args:
        memory_type: The type to filter by
        limit: Maximum results

    Returns:
        List of memories of that type
    """
    # TODO: Implement type filtering
    # F017: Browse by type
    raise NotImplementedError("List by type not yet implemented")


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
