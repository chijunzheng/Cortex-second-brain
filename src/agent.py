"""
Cortex Agent

The core AI agent that handles classification, entity extraction,
and orchestration of the Second Brain system.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional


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
    ACTIVE = "Active"  # For projects
    ON_HOLD = "On Hold"  # For projects


@dataclass
class ClassificationResult:
    """Result of AI classification."""
    memory_type: MemoryType
    confidence: float
    entities: dict
    reasoning: str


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
    updated_at: Optional[str] = None
    project_id: Optional[str] = None
    gcs_uri: Optional[str] = None


def classify(text: str) -> ClassificationResult:
    """
    Classify input text into one of the 7 memory types.

    Uses tiered confidence thresholds:
    - 0.85+: Auto-classify
    - 0.70-0.84: Classify with uncertainty flag
    - 0.50-0.69: Soft suggestion with buttons
    - <0.50: Full clarification request

    Args:
        text: The input text to classify

    Returns:
        ClassificationResult with type, confidence, and extracted entities
    """
    # TODO: Implement classification with Vertex AI
    # F002-F008: Classification for all 7 types
    raise NotImplementedError("Classification not yet implemented")


def extract_entities(text: str) -> dict:
    """
    Extract entities from text: dates, people, amounts, locations.

    Args:
        text: The input text to analyze

    Returns:
        Dictionary of extracted entities
    """
    # TODO: Implement entity extraction
    # F026-F028: Date, person, amount extraction
    raise NotImplementedError("Entity extraction not yet implemented")


def generate_response(memory: Memory, action: str) -> dict:
    """
    Generate a conversational response card for the user.

    Args:
        memory: The saved memory
        action: The action taken (saved, updated, deleted, etc.)

    Returns:
        Google Chat card JSON
    """
    # TODO: Implement response generation
    # F042: Conversational responses
    raise NotImplementedError("Response generation not yet implemented")


def search(query: str, limit: int = 5) -> list[Memory]:
    """
    Semantic search across memories.

    Args:
        query: The search query
        limit: Maximum number of results

    Returns:
        List of matching memories
    """
    # TODO: Implement semantic search
    # F016: Semantic search
    raise NotImplementedError("Search not yet implemented")
