"""
Enhanced Data Models for Cortex Second Brain

This module defines the core data structures with AI-enhanced fields
for comprehensive life management and semantic search.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, List, Dict, Any
from datetime import datetime


# =============================================================================
# Enumerations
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
    ACTIVE = "Active"      # For projects
    ON_HOLD = "On Hold"    # For projects


class Domain(Enum):
    """Life domains for organizing memories."""
    HOME = "Home"              # Inventory, maintenance, warranties, pantry
    FINANCE = "Finance"        # Expenses, subscriptions, debts, budgets
    HEALTH = "Health"          # Symptoms, meds, doctors, workouts, mood
    WORK = "Work"              # Meetings, decisions, wins, contacts
    RELATIONSHIPS = "Relationships"  # People notes, gift ideas, conversations
    LEARNING = "Learning"      # Books, courses, vocabulary, skills
    TRAVEL = "Travel"          # Trips, packing, frequent flyer
    FAMILY = "Family"          # Kids, milestones, school, activities
    CREATIVE = "Creative"      # Ideas, projects, recipes, writing
    GENERAL = "General"        # Default catch-all


class Priority(Enum):
    """Priority levels for memories."""
    LOW = "Low"
    MEDIUM = "Medium"
    HIGH = "High"
    URGENT = "Urgent"


class Sentiment(Enum):
    """Emotional sentiment of a memory."""
    POSITIVE = "Positive"
    NEUTRAL = "Neutral"
    NEGATIVE = "Negative"


# =============================================================================
# Entity Data Classes
# =============================================================================

@dataclass
class ExtractedDate:
    """A date extracted from text with normalization."""
    raw: str                          # Original text: "next Tuesday"
    normalized: Optional[str] = None  # ISO format: "2026-01-28"
    date_type: str = "general"        # "due", "event", "deadline", "reminder", "expiration"


@dataclass
class ExtractedPerson:
    """A person mentioned in the memory."""
    name: str                         # "John Smith" or "John"
    relationship: Optional[str] = None  # "coworker", "friend", "family", "doctor"
    context: str = "mentioned"        # "mentioned", "source", "about", "with"


@dataclass
class ExtractedAmount:
    """A monetary or numeric amount extracted from text."""
    raw: str                          # "$5k", "50%"
    value: float = 0.0                # 5000.0, 50.0
    currency: Optional[str] = None    # "USD", "EUR", None for percentages
    amount_type: str = "general"      # "spent", "budget", "price", "percentage"


@dataclass
class ExtractedProduct:
    """A product or item mentioned in the memory."""
    name: str                         # "Samsung TV", "Advil"
    category: Optional[str] = None    # "electronics", "medicine", "food"
    quantity: Optional[str] = None    # "2 boxes", "half gallon"


@dataclass
class Entities:
    """All extracted entities from a memory."""
    dates: List[ExtractedDate] = field(default_factory=list)
    people: List[ExtractedPerson] = field(default_factory=list)
    amounts: List[ExtractedAmount] = field(default_factory=list)
    locations: List[str] = field(default_factory=list)    # "kitchen", "garage", "office"
    products: List[ExtractedProduct] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)         # User hashtags + AI-suggested
    recurrence: Optional[str] = None  # "daily", "weekly", "monthly"

    def to_dict(self) -> Dict[str, Any]:
        """Convert entities to dictionary for storage."""
        return {
            "dates": [{"raw": d.raw, "normalized": d.normalized, "type": d.date_type} for d in self.dates],
            "people": [{"name": p.name, "relationship": p.relationship, "context": p.context} for p in self.people],
            "amounts": [{"raw": a.raw, "value": a.value, "currency": a.currency, "type": a.amount_type} for a in self.amounts],
            "locations": self.locations,
            "products": [{"name": p.name, "category": p.category, "quantity": p.quantity} for p in self.products],
            "tags": self.tags,
            "recurrence": self.recurrence,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Entities":
        """Create Entities from dictionary."""
        if not data:
            return cls()

        return cls(
            dates=[ExtractedDate(raw=d.get("raw", ""), normalized=d.get("normalized"), date_type=d.get("type", "general"))
                   for d in data.get("dates", [])],
            people=[ExtractedPerson(name=p.get("name", ""), relationship=p.get("relationship"), context=p.get("context", "mentioned"))
                    for p in data.get("people", [])],
            amounts=[ExtractedAmount(raw=a.get("raw", ""), value=a.get("value", 0.0), currency=a.get("currency"), amount_type=a.get("type", "general"))
                     for a in data.get("amounts", [])],
            locations=data.get("locations", []),
            products=[ExtractedProduct(name=p.get("name", ""), category=p.get("category"), quantity=p.get("quantity"))
                      for p in data.get("products", [])],
            tags=data.get("tags", []),
            recurrence=data.get("recurrence"),
        )

    def to_readable_string(self) -> str:
        """Convert entities to human-readable string for Google Sheets."""
        parts = []

        if self.dates:
            date_strs = [f"{d.raw}" + (f" ({d.normalized})" if d.normalized else "") for d in self.dates]
            parts.append(f"Dates: {', '.join(date_strs)}")

        if self.people:
            people_strs = [p.name + (f" ({p.relationship})" if p.relationship else "") for p in self.people]
            parts.append(f"People: {', '.join(people_strs)}")

        if self.amounts:
            amount_strs = [a.raw for a in self.amounts]
            parts.append(f"Amounts: {', '.join(amount_strs)}")

        if self.locations:
            parts.append(f"Locations: {', '.join(self.locations)}")

        if self.products:
            product_strs = [p.name + (f" ({p.quantity})" if p.quantity else "") for p in self.products]
            parts.append(f"Products: {', '.join(product_strs)}")

        if self.tags:
            parts.append(f"Tags: {', '.join(self.tags)}")

        if self.recurrence:
            parts.append(f"Recurrence: {self.recurrence}")

        return "; ".join(parts) if parts else ""


# =============================================================================
# Metadata Classes
# =============================================================================

@dataclass
class Metadata:
    """Additional metadata for a memory."""
    priority: Priority = Priority.MEDIUM
    sentiment: Sentiment = Sentiment.NEUTRAL
    source: Optional[str] = None      # "book:Atomic Habits", "person:John", "self"
    expires_at: Optional[str] = None  # ISO timestamp for warranties, meds, food
    reminder_at: Optional[str] = None # ISO timestamp for when to surface

    def to_dict(self) -> Dict[str, Any]:
        """Convert metadata to dictionary for storage."""
        return {
            "priority": self.priority.value,
            "sentiment": self.sentiment.value,
            "source": self.source,
            "expires_at": self.expires_at,
            "reminder_at": self.reminder_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Metadata":
        """Create Metadata from dictionary."""
        if not data:
            return cls()

        priority = Priority.MEDIUM
        if data.get("priority"):
            try:
                priority = Priority(data["priority"])
            except ValueError:
                pass

        sentiment = Sentiment.NEUTRAL
        if data.get("sentiment"):
            try:
                sentiment = Sentiment(data["sentiment"])
            except ValueError:
                pass

        return cls(
            priority=priority,
            sentiment=sentiment,
            source=data.get("source"),
            expires_at=data.get("expires_at"),
            reminder_at=data.get("reminder_at"),
        )


@dataclass
class Relationships:
    """Links to other memories."""
    related_to: List[str] = field(default_factory=list)  # IDs of related memories
    parent_id: Optional[str] = None   # For hierarchical notes
    supersedes: Optional[str] = None  # ID of memory this updates/replaces

    def to_dict(self) -> Dict[str, Any]:
        """Convert relationships to dictionary for storage."""
        return {
            "related_to": self.related_to,
            "parent_id": self.parent_id,
            "supersedes": self.supersedes,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Relationships":
        """Create Relationships from dictionary."""
        if not data:
            return cls()

        return cls(
            related_to=data.get("related_to", []),
            parent_id=data.get("parent_id"),
            supersedes=data.get("supersedes"),
        )


# =============================================================================
# Enhanced Memory Class
# =============================================================================

@dataclass
class EnhancedMemory:
    """
    An enhanced memory item in Cortex with AI-powered fields.

    This is the core data structure that supports all daily life use cases:
    - Household & Home Management
    - Personal Finance
    - Relationships & Social
    - Health & Wellness
    - Learning & Growth
    - Work & Productivity
    - Travel & Experiences
    - Parenting & Family
    - Creative Projects
    """
    # Core identifiers
    id: str

    # Text content
    text: str                         # ORIGINAL raw input (never modified)
    enhanced_text: Optional[str] = None  # AI-cleaned/expanded version
    summary: Optional[str] = None     # One-line AI summary (max 100 chars)

    # Classification
    memory_type: MemoryType = MemoryType.NOTE
    domain: Domain = Domain.GENERAL
    status: MemoryStatus = MemoryStatus.PENDING
    confidence: float = 0.0

    # Extracted entities
    entities: Entities = field(default_factory=Entities)

    # Additional metadata
    metadata: Metadata = field(default_factory=Metadata)

    # Relationships to other memories
    relationships: Relationships = field(default_factory=Relationships)

    # Vector embedding for semantic search
    embedding: Optional[List[float]] = None

    # Timestamps
    created_at: str = ""
    updated_at: Optional[str] = None
    accessed_at: Optional[str] = None  # For relevance/memory decay

    # Legacy fields for backward compatibility
    project_id: Optional[str] = None
    gcs_uri: Optional[str] = None

    def to_firestore_dict(self) -> Dict[str, Any]:
        """
        Convert to Firestore-compatible dictionary.

        Stores comprehensive data for rich querying and retrieval.
        """
        return {
            "id": self.id,
            "text": self.text,
            "enhanced_text": self.enhanced_text,
            "summary": self.summary,
            "memory_type": self.memory_type.value,
            "domain": self.domain.value,
            "status": self.status.value,
            "confidence": self.confidence,
            "entities": self.entities.to_dict(),
            "metadata": self.metadata.to_dict(),
            "relationships": self.relationships.to_dict(),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "accessed_at": self.accessed_at,
            "project_id": self.project_id,
            "gcs_uri": self.gcs_uri,
            # Note: embedding handled separately due to Vector type
        }

    @classmethod
    def from_firestore_dict(cls, data: Dict[str, Any]) -> "EnhancedMemory":
        """Create EnhancedMemory from Firestore document."""
        memory_type = MemoryType.NOTE
        if data.get("memory_type"):
            try:
                memory_type = MemoryType(data["memory_type"])
            except ValueError:
                pass

        domain = Domain.GENERAL
        if data.get("domain"):
            try:
                domain = Domain(data["domain"])
            except ValueError:
                pass

        status = MemoryStatus.PENDING
        if data.get("status"):
            try:
                status = MemoryStatus(data["status"])
            except ValueError:
                pass

        # Handle embedding (may be Vector type from Firestore)
        embedding = data.get("embedding")
        if embedding is not None and hasattr(embedding, "to_map_value"):
            embedding = list(embedding.to_map_value().get("value", []))

        return cls(
            id=data.get("id", ""),
            text=data.get("text", ""),
            enhanced_text=data.get("enhanced_text"),
            summary=data.get("summary"),
            memory_type=memory_type,
            domain=domain,
            status=status,
            confidence=data.get("confidence", 0.0),
            entities=Entities.from_dict(data.get("entities", {})),
            metadata=Metadata.from_dict(data.get("metadata", {})),
            relationships=Relationships.from_dict(data.get("relationships", {})),
            embedding=embedding,
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at"),
            accessed_at=data.get("accessed_at"),
            project_id=data.get("project_id"),
            gcs_uri=data.get("gcs_uri"),
        )

    def to_sheets_row(self) -> Dict[str, str]:
        """Convert to Google Sheets row format."""
        return {
            "ID": self.id,
            "Date": self.created_at,
            "Type": self.memory_type.value,
            "Domain": self.domain.value,
            "Summary": self.summary or self.text[:100],
            "Text": self.text[:5000],  # Full text truncated to 5000 chars
            "Status": self.status.value,
            "Priority": self.metadata.priority.value,
            "Entities": self.entities.to_readable_string(),
            "Tags": ", ".join(self.entities.tags) if self.entities.tags else "",
            "Expires": self.metadata.expires_at or "",
        }


# =============================================================================
# AI Enhancement Result
# =============================================================================

@dataclass
class AIEnhancementResult:
    """Result from AI enhancement pipeline."""
    # Cleaned/expanded text
    enhanced_text: str
    summary: str

    # Classification
    memory_type: MemoryType
    domain: Domain
    confidence: float
    suggested_tags: List[str]

    # Extracted entities
    entities: Entities

    # Inferred metadata
    priority: Priority
    sentiment: Sentiment

    # Relationships
    related_memory_ids: List[str]
    is_duplicate_of: Optional[str]  # ID if this updates an existing memory

    # Reasoning (for explainability)
    reasoning: str
