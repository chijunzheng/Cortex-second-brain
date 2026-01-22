"""
Cortex Agent

The core AI agent that handles classification, entity extraction,
and orchestration of the Second Brain system.
"""

import html
from dataclasses import dataclass
from enum import Enum
from typing import Optional

# Configuration constants
CARD_PREVIEW_LENGTH = 100  # Max characters for card preview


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

    Creates a Google Chat card with conversational confirmation,
    the saved content preview, and action buttons.

    Args:
        memory: The saved memory
        action: The action taken (saved, updated, deleted, etc.)

    Returns:
        Google Chat card JSON
    """
    # Build a conversational message based on the action and type
    type_name = memory.memory_type.value

    # Action-specific messages to make responses feel conversational
    action_messages = {
        "saved": f"Got it! I've saved this as a {type_name}.",
        "updated": f"Done! I've updated your {type_name}.",
        "deleted": f"Removed. Your {type_name} has been deleted.",
    }

    header_text = action_messages.get(action, f"Done! {action.capitalize()}.")

    # Create preview text (truncate if too long) and escape HTML for security (H001 fix)
    raw_preview = (
        memory.text[:CARD_PREVIEW_LENGTH] + "..."
        if len(memory.text) > CARD_PREVIEW_LENGTH
        else memory.text
    )
    preview_text = html.escape(raw_preview)

    # Build the Google Chat card response
    # Reference: https://developers.google.com/chat/api/guides/message-formats/cards
    card = {
        "cards": [
            {
                "header": {
                    "title": header_text,
                    "subtitle": f"ID: {memory.id}",
                },
                "sections": [
                    {
                        "widgets": [
                            {
                                "textParagraph": {
                                    "text": f"<b>{type_name}</b>: {preview_text}"
                                }
                            },
                            {
                                "textParagraph": {
                                    "text": f"Confidence: {memory.confidence:.0%}"
                                }
                            },
                        ]
                    },
                    {
                        "widgets": [
                            {
                                "buttons": [
                                    {
                                        "textButton": {
                                            "text": (
                                                "Done"
                                                if type_name == "Task"
                                                else "Edit"
                                            ),
                                            "onClick": {
                                                "action": {
                                                    "actionMethodName": (
                                                        "mark_done"
                                                        if type_name == "Task"
                                                        else "edit"
                                                    ),
                                                    "parameters": [
                                                        {
                                                            "key": "memory_id",
                                                            "value": memory.id,
                                                        }
                                                    ],
                                                }
                                            },
                                        }
                                    },
                                    {
                                        "textButton": {
                                            "text": "Delete",
                                            "onClick": {
                                                "action": {
                                                    "actionMethodName": "delete",
                                                    "parameters": [
                                                        {
                                                            "key": "memory_id",
                                                            "value": memory.id,
                                                        }
                                                    ],
                                                }
                                            },
                                        }
                                    },
                                ]
                            }
                        ]
                    },
                ],
            }
        ]
    }

    return card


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
