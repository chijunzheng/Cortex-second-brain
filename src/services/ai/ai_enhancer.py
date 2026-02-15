"""
AI Enhancement Pipeline for Cortex Second Brain

This module processes raw user input through AI to extract structured
information, normalize dates/amounts, infer context, and enhance
searchability before storage.

Key Principle: Always preserve the original text. Enhance in parallel.
"""

import os
import json
import re
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any

from src.domain.shared.models import (
    EnhancedMemory, AIEnhancementResult, Entities, Metadata, Relationships,
    MemoryType, MemoryStatus, Domain, Priority, Sentiment,
    ExtractedDate, ExtractedPerson, ExtractedAmount, ExtractedProduct
)

# Configuration
_USE_PRODUCTION = os.environ.get("ENVIRONMENT", "development").lower() == "production"
_PROJECT_ID = os.environ.get("PROJECT_ID", "")

# EST timezone
EST = timezone(timedelta(hours=-5))

# Lazy-loaded Gemini model
_gemini_model = None


def _get_gemini_model():
    """Get or create the Gemini model for enhancement."""
    global _gemini_model
    if _gemini_model is None and _USE_PRODUCTION:
        import vertexai
        from vertexai.generative_models import GenerativeModel
        vertexai.init(project=_PROJECT_ID, location="us-central1")
        _gemini_model = GenerativeModel("gemini-2.5-flash")
    return _gemini_model


# =============================================================================
# Enhancement Prompt
# =============================================================================

ENHANCEMENT_PROMPT = '''You are a personal knowledge assistant for a "Second Brain" system. Analyze the user's input and extract structured information.

INPUT: "{text}"

CONTEXT (recent memories for finding relationships):
{context}

TODAY'S DATE: {today}

Analyze the input and return a JSON object with these fields:

{{
  "enhanced_text": "Cleaned version with expanded abbreviations and fixed typos. Keep the meaning identical.",
  "summary": "One-line summary, max 80 characters",
  "memory_type": "One of: Task, Event, Inventory, Note, Memory, Project, Idea",
  "domain": "One of: Home, Finance, Health, Work, Relationships, Learning, Travel, Family, Creative, General",
  "confidence": 0.0 to 1.0,
  "suggested_tags": ["tag1", "tag2"],
  "entities": {{
    "dates": [
      {{"raw": "original text", "normalized": "YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS", "type": "due|event|deadline|reminder|expiration"}}
    ],
    "people": [
      {{"name": "Person Name", "relationship": "coworker|friend|family|doctor|null", "context": "mentioned|source|about|with"}}
    ],
    "amounts": [
      {{"raw": "$5k", "value": 5000.0, "currency": "CAD|USD|null", "type": "spent|budget|price|percentage"}}
    ],
    "locations": ["kitchen", "garage", "office"],
    "products": [
      {{"name": "Product Name", "category": "electronics|medicine|food|null", "quantity": "2 boxes|null"}}
    ],
    "recurrence": "daily|weekly|biweekly|monthly|quarterly|yearly|null"
  }},
  "priority": "Low|Medium|High|Urgent",
  "sentiment": "Positive|Neutral|Negative",
  "related_memory_ids": ["id1", "id2"],
  "is_duplicate_of": "existing_memory_id or null",
  "reasoning": "Brief explanation of classification decisions"
}}

RULES:
1. Normalize dates relative to today's date
2. Extract monetary amounts and convert to numeric (e.g., "$5k" -> 5000)
3. Identify people by context clues (e.g., "John said" means John is a source)
4. Infer domain from content (health symptoms -> Health, expenses -> Finance)
5. Suggest 2-5 relevant tags
6. Set priority based on urgency signals (ASAP, urgent, deadline tomorrow = High/Urgent)
7. Detect sentiment for journal/memory entries
8. Find related memories from context if similar topics exist
9. Mark as duplicate if essentially the same as an existing memory

Return ONLY valid JSON, no markdown or explanation.'''


# =============================================================================
# AI Enhancement Function
# =============================================================================

def enhance_with_ai(
    text: str,
    recent_memories: Optional[List[Dict[str, Any]]] = None,
    known_people: Optional[List[str]] = None,
) -> AIEnhancementResult:
    """
    Enhance user input with AI to extract structured information.

    Args:
        text: The raw user input
        recent_memories: Optional list of recent memory dicts for context
        known_people: Optional list of known person names

    Returns:
        AIEnhancementResult with all extracted/inferred information
    """
    print(f"[AI Enhancer] Processing: {text[:50]}...")

    # Build context string from recent memories
    context_str = "No recent memories available."
    if recent_memories:
        context_parts = []
        for mem in recent_memories[:10]:  # Limit to 10 most recent
            context_parts.append(
                f"- [{mem.get('id', 'unknown')}] ({mem.get('memory_type', 'Note')}) {mem.get('text', '')[:100]}"
            )
        context_str = "\n".join(context_parts)

    # Get today's date
    today = datetime.now(EST).strftime("%Y-%m-%d")

    # Try AI enhancement if in production
    if _USE_PRODUCTION:
        try:
            result = _enhance_with_gemini(text, context_str, today)
            if result:
                print(f"[AI Enhancer] Gemini enhancement successful")
                return result
        except Exception as e:
            print(f"[AI Enhancer] Gemini error, falling back to rules: {e}")

    # Fallback to rule-based enhancement
    print(f"[AI Enhancer] Using rule-based enhancement")
    return _enhance_with_rules(text, today)


def _enhance_with_gemini(text: str, context: str, today: str) -> Optional[AIEnhancementResult]:
    """Use Gemini to enhance the input."""
    model = _get_gemini_model()
    if not model:
        return None

    prompt = ENHANCEMENT_PROMPT.format(
        text=text,
        context=context,
        today=today
    )

    response = model.generate_content(prompt)
    response_text = response.text.strip()

    # Clean up response (remove markdown code blocks if present)
    if response_text.startswith("```"):
        response_text = re.sub(r'^```(?:json)?\n?', '', response_text)
        response_text = re.sub(r'\n?```$', '', response_text)

    # Parse JSON
    data = json.loads(response_text)

    return _parse_enhancement_response(data)


def _parse_enhancement_response(data: Dict[str, Any]) -> AIEnhancementResult:
    """Parse the AI response into an AIEnhancementResult."""
    # Parse memory type
    memory_type = MemoryType.NOTE
    try:
        memory_type = MemoryType(data.get("memory_type", "Note"))
    except ValueError:
        pass

    # Parse domain
    domain = Domain.GENERAL
    try:
        domain = Domain(data.get("domain", "General"))
    except ValueError:
        pass

    # Parse priority
    priority = Priority.MEDIUM
    try:
        priority = Priority(data.get("priority", "Medium"))
    except ValueError:
        pass

    # Parse sentiment
    sentiment = Sentiment.NEUTRAL
    try:
        sentiment = Sentiment(data.get("sentiment", "Neutral"))
    except ValueError:
        pass

    # Parse entities
    entities_data = data.get("entities", {})
    entities = Entities(
        dates=[ExtractedDate(
            raw=d.get("raw", ""),
            normalized=d.get("normalized"),
            date_type=d.get("type", "general")
        ) for d in entities_data.get("dates", [])],
        people=[ExtractedPerson(
            name=p.get("name", ""),
            relationship=p.get("relationship"),
            context=p.get("context", "mentioned")
        ) for p in entities_data.get("people", [])],
        amounts=[ExtractedAmount(
            raw=a.get("raw", ""),
            value=float(a.get("value", 0)),
            currency=a.get("currency"),
            amount_type=a.get("type", "general")
        ) for a in entities_data.get("amounts", [])],
        locations=entities_data.get("locations", []),
        products=[ExtractedProduct(
            name=p.get("name", ""),
            category=p.get("category"),
            quantity=p.get("quantity")
        ) for p in entities_data.get("products", [])],
        tags=data.get("suggested_tags", []),
        recurrence=entities_data.get("recurrence"),
    )

    return AIEnhancementResult(
        enhanced_text=data.get("enhanced_text", ""),
        summary=data.get("summary", "")[:100],  # Ensure max 100 chars
        memory_type=memory_type,
        domain=domain,
        confidence=float(data.get("confidence", 0.5)),
        suggested_tags=data.get("suggested_tags", []),
        entities=entities,
        priority=priority,
        sentiment=sentiment,
        related_memory_ids=data.get("related_memory_ids", []),
        is_duplicate_of=data.get("is_duplicate_of"),
        reasoning=data.get("reasoning", ""),
    )


# =============================================================================
# Rule-Based Fallback Enhancement
# =============================================================================

def _enhance_with_rules(text: str, today: str) -> AIEnhancementResult:
    """
    Rule-based fallback for when AI is unavailable.
    Uses pattern matching to extract entities and classify.
    """
    # Detect memory type
    memory_type, confidence = _detect_memory_type(text)

    # Detect domain
    domain = _detect_domain(text)

    # Extract entities
    dates = _extract_dates(text, today)
    people = _extract_people(text)
    amounts = _extract_amounts(text)
    locations = _extract_locations(text)
    products = _extract_products(text)
    tags = _extract_hashtags(text)
    recurrence = _detect_recurrence(text)

    # Detect priority
    priority = _detect_priority(text)

    # Detect sentiment
    sentiment = _detect_sentiment(text)

    # Create summary (first sentence or first 80 chars)
    summary = _create_summary(text)

    entities = Entities(
        dates=dates,
        people=people,
        amounts=amounts,
        locations=locations,
        products=products,
        tags=tags,
        recurrence=recurrence,
    )

    return AIEnhancementResult(
        enhanced_text=text,  # Rule-based doesn't modify text
        summary=summary,
        memory_type=memory_type,
        domain=domain,
        confidence=confidence,
        suggested_tags=tags,
        entities=entities,
        priority=priority,
        sentiment=sentiment,
        related_memory_ids=[],
        is_duplicate_of=None,
        reasoning="Rule-based classification",
    )


def _detect_memory_type(text: str) -> tuple[MemoryType, float]:
    """Detect memory type from text patterns."""
    text_lower = text.lower()

    # Task indicators
    task_patterns = ["buy", "call", "pay", "remind", "todo", "need to", "have to", "must", "should", "pick up", "schedule"]
    if any(p in text_lower for p in task_patterns):
        return MemoryType.TASK, 0.85

    # Event indicators
    event_patterns = ["meeting", "appointment", "at ", " pm", " am", "o'clock", "birthday", "anniversary", "party", "dinner with"]
    if any(p in text_lower for p in event_patterns):
        return MemoryType.EVENT, 0.85

    # Inventory indicators
    inventory_patterns = ["running low", "out of", "in the fridge", "in the pantry", "have:", "stock:", "inventory"]
    if any(p in text_lower for p in inventory_patterns):
        return MemoryType.INVENTORY, 0.85

    # Project indicators
    project_patterns = ["project:", "initiative", "multi-step", "renovation", "launch", "building"]
    if any(p in text_lower for p in project_patterns):
        return MemoryType.PROJECT, 0.80

    # Idea indicators
    idea_patterns = ["what if", "idea:", "could we", "maybe we should", "brainstorm", "concept"]
    if any(p in text_lower for p in idea_patterns):
        return MemoryType.IDEA, 0.80

    # Memory indicators (personal moments)
    memory_patterns = ["remember when", "today was", "felt ", "amazing", "wonderful", "first time", "milestone"]
    if any(p in text_lower for p in memory_patterns):
        return MemoryType.MEMORY, 0.75

    # Default to Note
    return MemoryType.NOTE, 0.60


def _detect_domain(text: str) -> Domain:
    """Detect life domain from text content."""
    text_lower = text.lower()

    # Health domain
    if any(w in text_lower for w in ["doctor", "medicine", "symptom", "pain", "workout", "exercise", "calories", "sleep", "health"]):
        return Domain.HEALTH

    # Finance domain
    if any(w in text_lower for w in ["$", "dollar", "budget", "expense", "subscription", "payment", "invoice", "salary", "debt"]):
        return Domain.FINANCE

    # Work domain
    if any(w in text_lower for w in ["meeting", "deadline", "project", "boss", "colleague", "office", "presentation", "quarterly"]):
        return Domain.WORK

    # Home domain
    if any(w in text_lower for w in ["fridge", "pantry", "garage", "kitchen", "maintenance", "warranty", "repair", "inventory"]):
        return Domain.HOME

    # Relationships domain
    if any(w in text_lower for w in ["birthday", "gift", "friend", "relationship", "anniversary", "wedding"]):
        return Domain.RELATIONSHIPS

    # Learning domain
    if any(w in text_lower for w in ["book", "course", "learn", "study", "vocabulary", "tutorial", "lesson"]):
        return Domain.LEARNING

    # Travel domain
    if any(w in text_lower for w in ["trip", "flight", "hotel", "vacation", "passport", "booking", "travel"]):
        return Domain.TRAVEL

    # Family domain
    if any(w in text_lower for w in ["kid", "child", "son", "daughter", "school", "parent", "family"]):
        return Domain.FAMILY

    # Creative domain
    if any(w in text_lower for w in ["idea", "create", "design", "write", "recipe", "art", "project"]):
        return Domain.CREATIVE

    return Domain.GENERAL


def _extract_dates(text: str, today: str) -> List[ExtractedDate]:
    """Extract date expressions from text."""
    dates = []
    text_lower = text.lower()

    # Tomorrow
    if "tomorrow" in text_lower:
        from datetime import datetime, timedelta
        tomorrow = (datetime.strptime(today, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        dates.append(ExtractedDate(raw="tomorrow", normalized=tomorrow, date_type="due"))

    # Today
    if "today" in text_lower:
        dates.append(ExtractedDate(raw="today", normalized=today, date_type="due"))

    # Next week
    if "next week" in text_lower:
        from datetime import datetime, timedelta
        next_week = (datetime.strptime(today, "%Y-%m-%d") + timedelta(days=7)).strftime("%Y-%m-%d")
        dates.append(ExtractedDate(raw="next week", normalized=next_week, date_type="due"))

    # Month Day patterns (e.g., "March 15", "Jan 21")
    month_pattern = r'\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2})(?:st|nd|rd|th)?\b'
    for match in re.finditer(month_pattern, text_lower):
        dates.append(ExtractedDate(raw=match.group(0), normalized=None, date_type="event"))

    # Time patterns (e.g., "at 3pm", "10:30am")
    time_pattern = r'\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b'
    for match in re.finditer(time_pattern, text_lower):
        dates.append(ExtractedDate(raw=match.group(0), normalized=None, date_type="event"))

    return dates


def _extract_people(text: str) -> List[ExtractedPerson]:
    """Extract person names from text."""
    people = []

    # Pattern: "Name said/told/mentioned"
    said_pattern = r'\b([A-Z][a-z]+)\s+(?:said|told|mentioned|asked|suggested)'
    for match in re.finditer(said_pattern, text):
        people.append(ExtractedPerson(name=match.group(1), context="source"))

    # Pattern: "with Name", "from Name", "meeting with Name"
    with_pattern = r'\b(?:with|from|meeting|call)\s+([A-Z][a-z]+)\b'
    for match in re.finditer(with_pattern, text):
        name = match.group(1)
        if name not in [p.name for p in people]:
            people.append(ExtractedPerson(name=name, context="with"))

    return people


def _extract_amounts(text: str) -> List[ExtractedAmount]:
    """Extract monetary amounts from text."""
    amounts = []

    # Dollar amounts ($50, $5k, $5,000)
    dollar_pattern = r'\$(\d+(?:,\d{3})*(?:\.\d{2})?)(k)?'
    for match in re.finditer(dollar_pattern, text.lower()):
        raw = match.group(0)
        value = float(match.group(1).replace(",", ""))
        if match.group(2):  # 'k' suffix
            value *= 1000
        amounts.append(ExtractedAmount(raw=raw, value=value, currency="USD", amount_type="general"))

    # Percentages (50%, 3.5%)
    percent_pattern = r'(\d+(?:\.\d+)?)\s*%'
    for match in re.finditer(percent_pattern, text):
        raw = match.group(0)
        value = float(match.group(1))
        amounts.append(ExtractedAmount(raw=raw, value=value, currency=None, amount_type="percentage"))

    return amounts


def _extract_locations(text: str) -> List[str]:
    """Extract location references from text."""
    locations = []
    text_lower = text.lower()

    location_keywords = [
        "kitchen", "garage", "bedroom", "bathroom", "living room", "basement",
        "attic", "office", "pantry", "fridge", "freezer", "closet", "drawer",
        "shelf", "car", "trunk", "shed", "storage unit"
    ]

    for loc in location_keywords:
        if loc in text_lower:
            locations.append(loc)

    return locations


def _extract_products(text: str) -> List[ExtractedProduct]:
    """Extract product mentions from text."""
    products = []

    # Pattern: "Brand Product" (e.g., "Samsung TV", "iPhone 15")
    brand_pattern = r'\b([A-Z][a-z]+(?:\s+[A-Z0-9][a-z0-9]*)?)\s+(TV|phone|laptop|tablet|car|watch)\b'
    for match in re.finditer(brand_pattern, text):
        products.append(ExtractedProduct(name=f"{match.group(1)} {match.group(2)}"))

    return products


def _extract_hashtags(text: str) -> List[str]:
    """Extract hashtags from text."""
    return re.findall(r'#(\w+)', text)


def _detect_recurrence(text: str) -> Optional[str]:
    """Detect recurrence patterns in text."""
    text_lower = text.lower()

    if any(w in text_lower for w in ["daily", "every day", "each day"]):
        return "daily"
    if any(w in text_lower for w in ["weekly", "every week", "each week"]):
        return "weekly"
    if any(w in text_lower for w in ["biweekly", "every 2 weeks", "bi-weekly"]):
        return "biweekly"
    if any(w in text_lower for w in ["monthly", "every month", "each month"]):
        return "monthly"
    if any(w in text_lower for w in ["quarterly", "every quarter", "every 3 months"]):
        return "quarterly"
    if any(w in text_lower for w in ["yearly", "annually", "every year"]):
        return "yearly"

    return None


def _detect_priority(text: str) -> Priority:
    """Detect priority level from text."""
    text_lower = text.lower()

    if any(w in text_lower for w in ["urgent", "asap", "emergency", "critical", "immediately"]):
        return Priority.URGENT
    if any(w in text_lower for w in ["important", "high priority", "deadline"]):
        return Priority.HIGH
    if any(w in text_lower for w in ["low priority", "whenever", "no rush", "eventually"]):
        return Priority.LOW

    return Priority.MEDIUM


def _detect_sentiment(text: str) -> Sentiment:
    """Detect emotional sentiment from text."""
    text_lower = text.lower()

    positive_words = ["amazing", "wonderful", "great", "happy", "excited", "love", "fantastic", "awesome", "grateful", "thankful"]
    negative_words = ["sad", "angry", "frustrated", "annoyed", "terrible", "awful", "stressed", "worried", "anxious", "upset"]

    positive_count = sum(1 for w in positive_words if w in text_lower)
    negative_count = sum(1 for w in negative_words if w in text_lower)

    if positive_count > negative_count:
        return Sentiment.POSITIVE
    if negative_count > positive_count:
        return Sentiment.NEGATIVE

    return Sentiment.NEUTRAL


def _create_summary(text: str) -> str:
    """Create a brief summary of the text."""
    # First sentence or first 80 chars
    sentences = text.split(". ")
    if sentences and len(sentences[0]) <= 80:
        return sentences[0]
    return text[:77] + "..." if len(text) > 80 else text


# =============================================================================
# Main Processing Function
# =============================================================================

def process_and_create_memory(
    raw_text: str,
    user_id: str = "default",
    recent_memories: Optional[List[Dict[str, Any]]] = None,
) -> EnhancedMemory:
    """
    Process raw input and create an EnhancedMemory object.

    This is the main entry point for the enhancement pipeline.

    Args:
        raw_text: The user's raw input (will be preserved exactly)
        user_id: User identifier for context
        recent_memories: Optional recent memories for finding relationships

    Returns:
        EnhancedMemory ready for storage
    """
    import uuid

    # Generate unique ID
    memory_id = f"cortex_{uuid.uuid4().hex[:8]}"

    # Get timestamp
    created_at = datetime.now(EST).strftime("%Y-%m-%dT%H:%M:%S%z")

    # Enhance with AI
    enhancement = enhance_with_ai(
        text=raw_text,
        recent_memories=recent_memories,
    )

    # Determine initial status based on type
    status = MemoryStatus.PENDING
    if enhancement.memory_type == MemoryType.PROJECT:
        status = MemoryStatus.ACTIVE
    elif enhancement.memory_type in [MemoryType.NOTE, MemoryType.MEMORY, MemoryType.IDEA]:
        status = MemoryStatus.ARCHIVED  # Notes/memories don't need "completion"

    # Create enhanced memory
    memory = EnhancedMemory(
        id=memory_id,
        text=raw_text,  # ORIGINAL - never modified
        enhanced_text=enhancement.enhanced_text,
        summary=enhancement.summary,
        memory_type=enhancement.memory_type,
        domain=enhancement.domain,
        status=status,
        confidence=enhancement.confidence,
        entities=enhancement.entities,
        metadata=Metadata(
            priority=enhancement.priority,
            sentiment=enhancement.sentiment,
        ),
        relationships=Relationships(
            related_to=enhancement.related_memory_ids,
            supersedes=enhancement.is_duplicate_of,
        ),
        created_at=created_at,
    )

    print(f"[AI Enhancer] Created memory {memory_id}: {enhancement.memory_type.value} / {enhancement.domain.value}")
    print(f"[AI Enhancer] Summary: {enhancement.summary}")
    print(f"[AI Enhancer] Tags: {enhancement.suggested_tags}")

    return memory
