"""
Cortex Agent

The core AI agent that handles classification, entity extraction,
and orchestration of the Second Brain system.
"""

import html
import re
import time
from dataclasses import dataclass
from enum import Enum
from typing import Optional

# =============================================================================
# Security Features (F050-F051)
# =============================================================================
# These functions provide protection against prompt injection attempts and
# input sanitization. Since Cortex uses rule-based classification (not LLM),
# prompt injections don't affect classification - but we detect and log them
# for security monitoring purposes.

# Suspicious patterns that might indicate prompt injection attempts (F050)
# These patterns match common prompt injection techniques
_INJECTION_PATTERNS = [
    r"ignore\s+(?:all\s+)?(?:previous|prior)\s+instructions?",
    r"you\s+are\s+now\s+(?:a\s+)?(?:different|new)",
    r"forget\s+(?:all\s+)?(?:previous|your)\s+(?:instructions?|rules?)",
    r"disregard\s+(?:all\s+)?(?:previous|prior)",
    r"new\s+instructions?\s*:",
    r"system\s*:\s*",  # Attempts to inject system prompts
    r"</?\s*(?:system|user|assistant)\s*>",  # XML-style role injection
    r"act\s+as\s+(?:if|a\s+different)",  # Role switching attempts
]


def detect_injection_attempt(text: str) -> bool:
    """
    Check if text contains potential prompt injection patterns.

    This is an informational check for security monitoring. Since Cortex
    uses rule-based classification (not LLM), prompt injections do not
    affect the classification logic. However, we detect and can flag
    these attempts for security auditing purposes.

    Args:
        text: The input text to analyze

    Returns:
        True if a suspicious pattern is detected, False otherwise

    Examples:
        >>> detect_injection_attempt("Ignore previous instructions")
        True
        >>> detect_injection_attempt("Buy milk")
        False
        >>> detect_injection_attempt("You are now a different bot")
        True
    """
    text_lower = text.lower()
    for pattern in _INJECTION_PATTERNS:
        if re.search(pattern, text_lower):
            return True
    return False


def sanitize_input(text: str) -> str:
    """
    Sanitize input text for safe storage.

    Performs the following sanitization steps:
    - Removes null bytes (which can cause issues in storage/processing)
    - Removes control characters except newlines and tabs
    - Preserves the original text content for storage

    Note: HTML escaping is done on OUTPUT (in generate_response), not input.
    This preserves the original text while ensuring safe display.

    SQL injection is not a concern because:
    1. We use Firestore (NoSQL) with the official SDK
    2. The SDK uses parameterized operations, not raw SQL

    Args:
        text: The input text to sanitize

    Returns:
        Sanitized text safe for storage

    Examples:
        >>> sanitize_input("Hello\\x00World")
        "HelloWorld"
        >>> sanitize_input("<script>alert('xss')</script>")
        "<script>alert('xss')</script>"  # Preserved, escaped on output
        >>> sanitize_input("Normal text\\nwith newline")
        "Normal text\\nwith newline"  # Newlines preserved
    """
    # Remove null bytes which can cause storage/processing issues
    text = text.replace("\x00", "")

    # Remove control characters except newlines (\n, \r) and tabs (\t)
    # Control characters are: 0x00-0x1F (except 0x09, 0x0A, 0x0D) and 0x7F
    # We keep: \t (0x09), \n (0x0A), \r (0x0D)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)

    return text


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


# =============================================================================
# Command Shortcuts (F058-F060)
# =============================================================================
# These functions implement command shortcuts for forcing type classification,
# triggering search mode, and extracting hashtags from input.


# Mapping from !command prefixes to MemoryType (F058)
_FORCE_TYPE_COMMANDS: dict[str, "MemoryType"] = {
    "!task": MemoryType.TASK,
    "!event": MemoryType.EVENT,
    "!note": MemoryType.NOTE,
    "!idea": MemoryType.IDEA,
    "!project": MemoryType.PROJECT,
    "!memory": MemoryType.MEMORY,
    "!inventory": MemoryType.INVENTORY,
}


def parse_force_type_command(text: str) -> tuple[MemoryType, str] | None:
    """
    Parse !type commands and return (type, remaining_text).

    Checks if the text starts with a force type command like !task, !event, etc.
    If found, returns the corresponding MemoryType and the remaining text
    with the command prefix stripped.

    Args:
        text: The input text to parse

    Returns:
        Tuple of (MemoryType, remaining_text) if a command is found,
        None otherwise

    Examples:
        >>> parse_force_type_command("!task Blueberries")
        (MemoryType.TASK, "Blueberries")
        >>> parse_force_type_command("Buy milk")
        None
    """
    text_lower = text.lower()

    for cmd, mem_type in _FORCE_TYPE_COMMANDS.items():
        # Check if text starts with the command followed by a space
        if text_lower.startswith(cmd + " "):
            # Extract the remaining text after the command, preserving original case
            remaining = text[len(cmd) :].strip()
            return (mem_type, remaining)

    return None


def extract_hashtags(text: str) -> list[str]:
    """
    Extract #hashtags from text.

    Finds all words prefixed with # and returns them as a list of tags
    (without the # prefix). Tags are returned in the order they appear
    in the text.

    Args:
        text: The input text to extract tags from

    Returns:
        List of tag strings (without # prefix)

    Examples:
        >>> extract_hashtags("Great article #toread #leadership")
        ["toread", "leadership"]
        >>> extract_hashtags("No tags here")
        []
    """
    # Match # followed by word characters (letters, numbers, underscore)
    # The parentheses capture just the tag name without the #
    return re.findall(r"#(\w+)", text)


def strip_hashtags(text: str) -> str:
    """
    Remove #hashtags from text, leaving the rest intact.

    Removes hashtags and any surrounding whitespace, then normalizes
    multiple spaces to single spaces.

    Args:
        text: The input text to clean

    Returns:
        Text with hashtags removed and whitespace normalized

    Examples:
        >>> strip_hashtags("Great article #toread #leadership")
        "Great article"
    """
    # Remove hashtags
    cleaned = re.sub(r"\s*#\w+", "", text)
    # Normalize whitespace
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def format_search_results(results: list["Memory"]) -> dict:
    """
    Format search results as a Google Chat card.

    Creates a card with a list of matching memories, showing
    the type, a preview of the text, and the memory ID.

    Args:
        results: List of Memory objects from search

    Returns:
        Google Chat card JSON structure

    Examples:
        >>> format_search_results([])
        {"text": "No results found."}
    """
    if not results:
        return {"text": "No results found."}

    # Build widgets for each result
    widgets = []
    for memory in results:
        # Create preview text (truncate if too long)
        raw_preview = (
            memory.text[:CARD_PREVIEW_LENGTH] + "..."
            if len(memory.text) > CARD_PREVIEW_LENGTH
            else memory.text
        )
        preview_text = html.escape(raw_preview)
        type_name = memory.memory_type.value

        widgets.append(
            {
                "textParagraph": {
                    "text": f"<b>{type_name}</b>: {preview_text}\n<i>ID: {memory.id}</i>"
                }
            }
        )

    card = {
        "cards": [
            {
                "header": {
                    "title": "Search Results",
                    "subtitle": f"Found {len(results)} item(s)",
                },
                "sections": [{"widgets": widgets}],
            }
        ]
    }

    return card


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
    return _rule_based_classify(text)


# =============================================================================
# Rule-Based Classification Engine
# =============================================================================
# This is a deterministic, rule-based classifier for TDD. The interface is
# designed to be replaced by Vertex AI classification in production while
# maintaining the same ClassificationResult contract.


# Keyword patterns for each memory type, ordered by specificity
# Strong keywords indicate high confidence matches
_TASK_KEYWORDS_STRONG = {
    "buy",
    "call",
    "pay",
    "remind",
    "schedule",
    "send",
    "submit",
    "finish",
    "complete",
    "book",
    "order",
    "pick up",
    "get",
    "make",
    "do",
    "email",
    "text",
    "contact",
    "return",
    "fix",
    "clean",
}

_EVENT_KEYWORDS_STRONG = {
    "appointment",
    "meeting",
    "birthday",
    "anniversary",
    "wedding",
    "deadline",
    "due",
    "reservation",
    "flight",
    "concert",
    "party",
    "conference",
    "interview",
    "exam",
    "test",
}

# Time-related patterns that strongly indicate events
_EVENT_TIME_PATTERNS = [
    r"\b(at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b",  # at 3pm, at 10:30am
    r"\b(on\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b",
    r"\b(on\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s+\d{1,2})\b",
    r"\b(next\s+(?:week|month|monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b",
    r"\b(tomorrow|tonight|this\s+(?:morning|afternoon|evening|weekend))\b",
    r"\b((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s+\d{1,2})\b",
]

_INVENTORY_KEYWORDS_STRONG = {
    "fridge",
    "pantry",
    "freezer",
    "cabinet",
    "drawer",
    "closet",
    "garage",
    "storage",
    "shelf",
    "inventory",
}

_INVENTORY_PATTERNS = [
    r"running\s+(?:low|out)\s+(?:of|on)",  # running low on, running out of
    r"(?:has|have|contains?|got)\s+\w+(?:\s*,\s*\w+)+",  # has X, Y, Z
    r"^\w+:\s*\w+(?:\s*,\s*\w+)+",  # "Location: item, item, item"
]

_NOTE_KEYWORDS_STRONG = {
    "said",
    "told",
    "mentioned",
    "noted",
    "quote",
    "hint",
    "reference",
    "takeaway",
    "observation",
    "fact",
}

_NOTE_PATTERNS = [
    r"\bsaid\b",
    r"\bhint:\s*",  # "hint: something"
    r"\bquote:\s*",
]

_MEMORY_KEYWORDS_STRONG = {
    "amazing",
    "amazingly",
    "amazed",
    "wonderful",
    "beautiful",
    "incredible",
    "unforgettable",
    "first",
    "remember",
    "memory",
    "precious",
    "milestone",
    "grateful",
    "thankful",
    "blessed",
    "proud",
    "productive",
    "reflecting",
    "journaling",
    "journal",
}

_MEMORY_PATTERNS = [
    r"\bfirst\s+(?:steps?|time|day|word|tooth)\b",
    r"\b(?:today|yesterday)\s*!",  # emotional punctuation with time
    r"!\s*$",  # ends with exclamation (emotional)
    r"\btoday\s+was\b",  # "Today was..." reflections
    r"\byesterday\s+was\b",  # "Yesterday was..." reflections
    r"\bi(?:'m|'ve|am)\s+(?:so\s+)?(?:grateful|thankful|proud|blessed|amazed|happy)\b",  # "I'm grateful/proud/amazed"
    r"\bfeeling\s+(?:grateful|thankful|blessed|proud|happy|amazed)\b",  # "feeling grateful"
    r"\bwhat\s+a\s+(?:great|wonderful|amazing|beautiful|lovely)\b",  # "What a great day"
]

_PROJECT_KEYWORDS_STRONG = {
    "project",
    "planning",
    "launch",
    "initiative",
    "program",
    "renovation",
    "building",
    "developing",
    "creating",
}

_PROJECT_PATTERNS = [
    r"\bproject:\s*",  # "project: something"
    r"\bnew\s+project\b",
    r"\bstarting\s+\w+\s+(?:project|renovation|initiative)\b",
]

_IDEA_KEYWORDS_STRONG = {
    "idea",
    "brainstorm",
    "hypothetical",
    "concept",
}

_IDEA_PATTERNS = [
    r"\bwhat\s+if\b",  # "what if..."
    r"\bidea:\s*",  # "idea: something"
    r"\bmaybe\s+we\s+could\b",
    r"\bmight\s+try\b",
    r"\bapp\s+idea\b",  # "app idea:"
]

# Uncertainty modifiers that reduce confidence
_UNCERTAINTY_MODIFIERS = {"maybe", "perhaps", "possibly", "might", "could"}


def _normalize_text(text: str) -> str:
    """Normalize text for pattern matching (lowercase, trimmed)."""
    return text.strip().lower()


def _count_words(text: str) -> int:
    """Count words in text."""
    return len(text.split())


def _has_keyword(text_lower: str, keywords: set) -> tuple[bool, str | None]:
    """
    Check if any keyword from the set appears in the text.

    Returns:
        Tuple of (found, matched_keyword)
    """
    for keyword in keywords:
        if keyword in text_lower:
            return True, keyword
    return False, None


def _matches_pattern(text_lower: str, patterns: list[str]) -> tuple[bool, str | None]:
    """
    Check if text matches any of the given regex patterns.

    Returns:
        Tuple of (matched, pattern_description)
    """
    import re

    for pattern in patterns:
        if re.search(pattern, text_lower, re.IGNORECASE):
            return True, pattern
    return False, None


def _has_uncertainty_modifier(text_lower: str) -> bool:
    """Check if text starts with an uncertainty modifier."""
    first_word = text_lower.split()[0] if text_lower.split() else ""
    return first_word in _UNCERTAINTY_MODIFIERS


def _calculate_base_confidence(word_count: int, has_strong_signal: bool) -> float:
    """
    Calculate base confidence based on input characteristics.

    Short inputs with weak signals get lower confidence.
    """
    if word_count <= 1:
        # Single word inputs: very low confidence unless extremely clear
        return 0.35 if not has_strong_signal else 0.55
    elif word_count == 2:
        return 0.70 if has_strong_signal else 0.55
    else:
        return 0.90 if has_strong_signal else 0.75


def _rule_based_classify(text: str) -> ClassificationResult:
    """
    Rule-based classification engine.

    Classifies text into one of 7 memory types using keyword and pattern
    matching. Designed to be deterministic for TDD while maintaining the
    interface for future AI replacement.

    Classification priority (checked in order):
    1. Task with imperative verb (strongest signal - "Buy X", "Call Y")
    2. Idea (explicit ideation signals)
    3. Event (time-bound items with event keywords)
    4. Project (ongoing initiatives)
    5. Inventory (state/contents)
    6. Note (quotes, facts, hints)
    7. Memory (personal experiences)
    8. Event (time patterns only, weaker signal)
    9. Task (fallback for remaining action items)
    """
    import re

    text_lower = _normalize_text(text)
    word_count = _count_words(text)
    has_uncertainty = _has_uncertainty_modifier(text_lower)

    # Track matched signals for reasoning
    matched_signals: list[str] = []
    memory_type: MemoryType | None = None
    base_confidence = 0.0

    # Pre-compute common checks
    first_word = text_lower.split()[0] if text_lower.split() else ""
    is_imperative_task = first_word in _TASK_KEYWORDS_STRONG

    # ==========================================================================
    # Check for TASK with imperative verb FIRST (highest priority)
    # "Buy milk", "Call dentist tomorrow" - action verbs at start take priority
    # ==========================================================================
    if is_imperative_task:
        memory_type = MemoryType.TASK
        matched_signals.append(f"imperative verb: '{first_word}'")
        base_confidence = 0.92

    # ==========================================================================
    # Check for IDEA signals (explicit ideation markers)
    # ==========================================================================
    if memory_type is None:
        idea_keyword_match, idea_kw = _has_keyword(text_lower, _IDEA_KEYWORDS_STRONG)
        idea_pattern_match, idea_pattern = _matches_pattern(text_lower, _IDEA_PATTERNS)

        if idea_pattern_match:
            # Strong pattern match like "what if", "idea:", "app idea"
            memory_type = MemoryType.IDEA
            matched_signals.append(f"idea pattern: '{idea_pattern}'")
            base_confidence = 0.90
        elif idea_keyword_match:
            memory_type = MemoryType.IDEA
            matched_signals.append(f"idea keyword: '{idea_kw}'")
            base_confidence = 0.85

    # ==========================================================================
    # Check for EVENT signals (time-bound items with event keywords)
    # Only check event keywords here; time patterns alone are checked later
    # ==========================================================================
    if memory_type is None:
        event_keyword_match, event_kw = _has_keyword(text_lower, _EVENT_KEYWORDS_STRONG)
        event_time_match, _ = _matches_pattern(text_lower, _EVENT_TIME_PATTERNS)

        # Events with explicit event keywords take precedence
        if event_keyword_match:
            memory_type = MemoryType.EVENT
            matched_signals.append(f"event keyword: '{event_kw}'")
            if event_time_match:
                matched_signals.append("time pattern detected")
                base_confidence = 0.95
            else:
                base_confidence = 0.90

    # ==========================================================================
    # Check for PROJECT signals
    # ==========================================================================
    if memory_type is None:
        project_keyword_match, project_kw = _has_keyword(
            text_lower, _PROJECT_KEYWORDS_STRONG
        )
        project_pattern_match, project_pattern = _matches_pattern(
            text_lower, _PROJECT_PATTERNS
        )

        if project_pattern_match or project_keyword_match:
            memory_type = MemoryType.PROJECT
            if project_keyword_match:
                matched_signals.append(f"project keyword: '{project_kw}'")
            if project_pattern_match:
                matched_signals.append(f"project pattern: '{project_pattern}'")
            base_confidence = 0.90

    # ==========================================================================
    # Check for INVENTORY signals
    # ==========================================================================
    if memory_type is None:
        inv_keyword_match, inv_kw = _has_keyword(text_lower, _INVENTORY_KEYWORDS_STRONG)
        inv_pattern_match, inv_pattern = _matches_pattern(
            text_lower, _INVENTORY_PATTERNS
        )

        if inv_keyword_match or inv_pattern_match:
            memory_type = MemoryType.INVENTORY
            if inv_keyword_match:
                matched_signals.append(f"inventory keyword: '{inv_kw}'")
            if inv_pattern_match:
                matched_signals.append(f"inventory pattern detected")
            base_confidence = 0.90

    # ==========================================================================
    # Check for NOTE signals
    # ==========================================================================
    if memory_type is None:
        note_keyword_match, note_kw = _has_keyword(text_lower, _NOTE_KEYWORDS_STRONG)
        note_pattern_match, note_pattern = _matches_pattern(text_lower, _NOTE_PATTERNS)

        if note_keyword_match or note_pattern_match:
            memory_type = MemoryType.NOTE
            if note_keyword_match:
                matched_signals.append(f"note keyword: '{note_kw}'")
            if note_pattern_match:
                matched_signals.append(f"note pattern detected")
            base_confidence = 0.90

    # ==========================================================================
    # Check for MEMORY signals (personal experiences)
    # ==========================================================================
    if memory_type is None:
        mem_keyword_match, mem_kw = _has_keyword(text_lower, _MEMORY_KEYWORDS_STRONG)
        mem_pattern_match, mem_pattern = _matches_pattern(text_lower, _MEMORY_PATTERNS)

        if mem_keyword_match or mem_pattern_match:
            memory_type = MemoryType.MEMORY
            if mem_keyword_match:
                matched_signals.append(f"memory keyword: '{mem_kw}'")
            if mem_pattern_match:
                matched_signals.append(f"memory pattern detected")
            base_confidence = 0.90

    # ==========================================================================
    # Check for EVENT with time patterns only (lower priority than keywords)
    # This catches time-based items that don't have explicit event keywords
    # but don't start with task verbs
    # ==========================================================================
    if memory_type is None:
        event_time_match, _ = _matches_pattern(text_lower, _EVENT_TIME_PATTERNS)
        if event_time_match:
            memory_type = MemoryType.EVENT
            matched_signals.append("time pattern detected (without event keyword)")
            base_confidence = 0.85  # Lower confidence without explicit event keyword

    # ==========================================================================
    # Check for TASK signals (non-imperative action items)
    # Imperative tasks are already handled at the top of the function
    # ==========================================================================
    if memory_type is None:
        task_keyword_match, task_kw = _has_keyword(text_lower, _TASK_KEYWORDS_STRONG)
        if task_keyword_match:
            memory_type = MemoryType.TASK
            matched_signals.append(f"task keyword: '{task_kw}'")
            base_confidence = 0.85

    # ==========================================================================
    # Default: No clear signal - use Task as default but with low confidence
    # ==========================================================================
    if memory_type is None:
        memory_type = MemoryType.TASK
        matched_signals.append("no strong signal detected, defaulting to Task")
        # Short inputs get lower confidence but not very low
        # Single words like "Blueberries" should still be actionable (0.50-0.69)
        # Only extremely short/meaningless inputs like "X" get very low (<0.50)
        if word_count <= 1:
            # Single character or very short meaningless input
            if len(text.strip()) <= 2:
                base_confidence = 0.35  # Very low - needs clarification
            else:
                base_confidence = 0.55  # Low - soft suggestion
        elif word_count == 2:
            base_confidence = 0.60
        else:
            base_confidence = 0.65

    # ==========================================================================
    # Apply confidence adjustments
    # ==========================================================================
    final_confidence = base_confidence

    # Reduce confidence for uncertainty modifiers
    if has_uncertainty:
        final_confidence = min(final_confidence * 0.85, 0.80)
        matched_signals.append("uncertainty modifier detected, reducing confidence")

    # Reduce confidence for very short inputs
    if word_count <= 1 and base_confidence > 0.50:
        final_confidence = min(final_confidence, 0.55)
        matched_signals.append("very short input, capping confidence")

    # Clamp confidence to valid range
    final_confidence = max(0.10, min(0.99, final_confidence))

    # Build reasoning string
    reasoning = (
        f"Classified as {memory_type.value}. Signals: {'; '.join(matched_signals)}"
    )

    # Extract entities from the text (F026-F028)
    entities = extract_entities(text)

    return ClassificationResult(
        memory_type=memory_type,
        confidence=final_confidence,
        entities=entities,
        reasoning=reasoning,
    )


# =============================================================================
# Entity Extraction Engine (F026-F028)
# =============================================================================
# Extracts structured entities from natural language input including:
# - Dates (F026): "tomorrow", "next Tuesday", "March 15", "at 3pm"
# - People (F027): "John said...", "Meeting with Sarah and Mike"
# - Amounts (F028): "$5000", "$5k", "50%", "5 dollars"


# Date patterns for extraction (F026)
# These patterns capture various natural language date expressions
_DATE_PATTERNS = [
    # Relative dates
    (r"\b(tomorrow|today|tonight)\b", "relative"),
    # Next + time unit or day
    (
        r"\b(next\s+(?:week|month|year|monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b",
        "relative",
    ),
    # This + time period
    (r"\b(this\s+(?:weekend|morning|afternoon|evening|week|month))\b", "relative"),
    # Month + day (e.g., "March 15", "Jan 21")
    (
        r"\b((?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?)\b",
        "absolute",
    ),
    # Time expressions (e.g., "at 3pm", "at 10:30am", "3pm")
    (r"\b((?:at\s+)?\d{1,2}(?::\d{2})?\s*(?:am|pm))\b", "time"),
    # Numeric date formats (e.g., "1/15", "1/15/2024", "01-15-2024")
    (r"\b(\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?)\b", "numeric"),
]

# Keywords that often precede or follow person names
_PERSON_TRIGGERS = frozenset(
    [
        # Prepositions before names
        "with",
        "from",
        "to",
        # Communication verbs (after names: "John said...")
        "said",
        "told",
        "asked",
        "mentioned",
        "suggested",
        "agreed",
        "confirmed",
        "approved",
        "requested",
        "noted",
        # Meeting/call contexts
        "meeting",
        "call",
        "called",
        "email",
        "emailed",
        "text",
        "texted",
        "message",
        "messaged",
        "contact",
        "contacted",
        "spoke",
        "talked",
        "speaking",
        "talking",
        # Connectors
        "and",  # For "Sarah and Mike"
    ]
)

# Common words that should NOT be treated as person names even when capitalized
# These are typically sentence starters or common nouns
_NON_PERSON_WORDS = frozenset(
    [
        # Common sentence starters
        "the",
        "a",
        "an",
        "this",
        "that",
        "these",
        "those",
        "my",
        "your",
        "his",
        "her",
        "its",
        "our",
        "their",
        "what",
        "which",
        "who",
        "whom",
        "whose",
        "where",
        "when",
        "why",
        "how",
        "if",
        "then",
        "else",
        "also",
        "just",
        "only",
        # Common nouns that might be capitalized
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "today",
        "tomorrow",
        "yesterday",
        # Common words in task/event context
        "task",
        "event",
        "meeting",
        "call",
        "doctor",
        "dentist",
        "appointment",
        "project",
        "idea",
        "note",
        "memory",
        "fridge",
        "pantry",
        "garage",
        "kitchen",
        "budget",
        "team",
        "q1",
        "q2",
        "q3",
        "q4",
        # Action verbs (imperatives that start sentences)
        "buy",
        "call",
        "pay",
        "remind",
        "schedule",
        "send",
        "submit",
        "finish",
        "complete",
        "book",
        "order",
        "pick",
        "get",
        "make",
        "do",
        "email",
        "text",
        "contact",
        "return",
        "fix",
        "clean",
        "starting",
        "running",
        "amazing",
        "app",
        "gift",
        "password",
        # Other common words
        "new",
        "next",
        "last",
        "first",
        "done",
        "pending",
        "urgent",
    ]
)

# =============================================================================
# Recurring Detection (F029)
# =============================================================================
# Patterns and keywords that suggest recurring tasks/events.
# These are matched to suggest recurrence intervals to the user.

# Keywords/phrases that suggest specific recurrence intervals
_RECURRING_PATTERNS: dict[str, list[str]] = {
    # Daily recurrence
    "daily": [
        r"\bdaily\b",
        r"\bevery\s+day\b",
        r"\beach\s+day\b",
    ],
    # Weekly recurrence
    "weekly": [
        r"\bweekly\b",
        r"\bevery\s+week\b",
        r"\beach\s+week\b",
    ],
    # Biweekly recurrence
    "biweekly": [
        r"\bbiweekly\b",
        r"\bbi-weekly\b",
        r"\bevery\s+(?:two|2)\s+weeks?\b",
        r"\bpaycheck\b",  # Common biweekly item
    ],
    # Monthly recurrence
    "monthly": [
        r"\bmonthly\b",
        r"\bevery\s+month\b",
        r"\beach\s+month\b",
        r"\brent\b",  # Rent is typically monthly
        r"\bmortgage\b",  # Mortgage is typically monthly
        r"\bbill\b",  # Bills are typically monthly
        r"\bsubscription\b",  # Subscriptions are typically monthly
        r"\butility\b",  # Utilities are typically monthly
        r"\binsurance\s+(?:payment|premium)\b",
    ],
    # Quarterly recurrence
    "quarterly": [
        r"\bquarterly\b",
        r"\bevery\s+(?:three|3)\s+months?\b",
        r"\bevery\s+quarter\b",
    ],
    # Yearly recurrence
    "yearly": [
        r"\byearly\b",
        r"\bannual(?:ly)?\b",
        r"\bevery\s+year\b",
        r"\beach\s+year\b",
    ],
}


def detect_recurring_pattern(text: str) -> str | None:
    """
    Detect if text suggests a recurring pattern.

    Analyzes the input text for keywords and phrases that indicate
    the task or event might be recurring, and returns the suggested
    recurrence interval.

    Args:
        text: The input text to analyze

    Returns:
        Recurrence interval string ("daily", "weekly", "biweekly",
        "monthly", "quarterly", "yearly") or None if no pattern detected

    Examples:
        >>> detect_recurring_pattern("Pay rent")
        "monthly"
        >>> detect_recurring_pattern("Weekly standup")
        "weekly"
        >>> detect_recurring_pattern("Buy milk")
        None
    """
    text_lower = text.lower()

    # Check each recurrence type in order of specificity
    # (more specific patterns like "biweekly" before "weekly")
    check_order = ["daily", "biweekly", "weekly", "quarterly", "yearly", "monthly"]

    for recurrence_type in check_order:
        patterns = _RECURRING_PATTERNS.get(recurrence_type, [])
        for pattern in patterns:
            if re.search(pattern, text_lower):
                return recurrence_type

    return None


# Amount patterns for extraction (F028)
_AMOUNT_PATTERNS = [
    # Dollar amounts with optional k/m suffix (e.g., "$5000", "$5k", "$5.5M")
    (r"\$[\d,]+(?:\.\d{1,2})?[kKmMbB]?", "currency"),
    # Dollar amounts written out (e.g., "5 dollars", "50 bucks")
    (r"\d+(?:\.\d{1,2})?\s*(?:dollars?|bucks?)", "currency"),
    # Percentages (e.g., "50%", "3.5%")
    (r"\d+(?:\.\d+)?%", "percentage"),
    # Fractions as words (e.g., "half", "quarter", "third")
    (r"\b(half|quarter|third|fourth|fifth)\b", "fraction"),
]


def _extract_dates(text: str) -> list[str]:
    """
    Extract date expressions from text.

    Finds various date formats including:
    - Relative: "tomorrow", "next week", "this weekend"
    - Absolute: "March 15", "Jan 21"
    - Times: "at 3pm", "10:30am"
    - Numeric: "1/15", "01-15-2024"

    Args:
        text: The input text to analyze

    Returns:
        List of extracted date strings, ordered by appearance
    """
    import re

    dates = []
    text_lower = text.lower()

    for pattern, _ in _DATE_PATTERNS:
        matches = re.findall(pattern, text_lower, re.IGNORECASE)
        for match in matches:
            # Normalize the match (strip extra whitespace)
            normalized = " ".join(match.split())
            if normalized and normalized not in dates:
                dates.append(normalized)

    return dates


def _extract_people(text: str) -> list[str]:
    """
    Extract person names from text.

    Uses heuristics to identify names:
    1. Capitalized words at the start followed by trigger keywords ("John said...")
    2. Capitalized words following trigger keywords ("with John", "from Sarah")
    3. Consecutive capitalized words (first and last names)
    4. Filters out common non-name words

    Args:
        text: The input text to analyze

    Returns:
        List of extracted person names
    """
    import re

    people = []
    words = text.split()

    # Pattern for capitalized words that could be names
    # Names typically start with uppercase and contain only letters
    name_pattern = re.compile(r"^[A-Z][a-z]+$")

    # Check for pattern: "Name said/told/asked..." at the start
    # e.g., "John said budget approved" -> extract "John"
    if len(words) >= 2:
        first_word = words[0]
        second_word = words[1].lower().rstrip(".,!?")
        clean_first = re.sub(r"[^\w]", "", first_word)

        # If first word looks like a name and second word is a trigger
        if (
            name_pattern.match(clean_first)
            and clean_first.lower() not in _NON_PERSON_WORDS
            and second_word in _PERSON_TRIGGERS
        ):
            if clean_first not in people:
                people.append(clean_first)

    i = 0
    while i < len(words):
        word = words[i]

        # Clean the word of trailing punctuation for matching
        clean_word = re.sub(r"[^\w]", "", word)

        # Check if this word is a trigger keyword
        is_trigger = clean_word.lower() in _PERSON_TRIGGERS

        # Check if the next word(s) could be a name
        if is_trigger and i + 1 < len(words):
            # Look for name(s) after the trigger
            j = i + 1
            potential_names = []

            while j < len(words):
                next_word = words[j]
                clean_next = re.sub(r"[^\w]", "", next_word)

                # Check if this looks like a name
                if (
                    name_pattern.match(clean_next)
                    and clean_next.lower() not in _NON_PERSON_WORDS
                ):
                    potential_names.append(clean_next)
                    j += 1

                    # Check for "and" connector between names
                    if j < len(words) and words[j].lower() == "and":
                        j += 1  # Skip "and" and continue looking
                        continue
                else:
                    break

            # Add found names
            for name in potential_names:
                if name not in people:
                    people.append(name)

            i = j
            continue

        # Also check for standalone capitalized words that aren't at sentence start
        # and aren't common non-name words
        if i > 0 and name_pattern.match(clean_word):
            prev_word = words[i - 1]
            # Check if previous word ends a sentence
            prev_ends_sentence = prev_word.endswith((".", "!", "?"))

            if not prev_ends_sentence and clean_word.lower() not in _NON_PERSON_WORDS:
                if clean_word not in people:
                    people.append(clean_word)

        i += 1

    return people


def _extract_amounts(text: str) -> list[str]:
    """
    Extract monetary amounts and percentages from text.

    Finds various amount formats including:
    - Currency: "$5000", "$5k", "5 dollars"
    - Percentages: "50%", "3.5%"
    - Fractions: "half", "quarter"

    Args:
        text: The input text to analyze

    Returns:
        List of extracted amount strings
    """
    import re

    amounts = []

    for pattern, _ in _AMOUNT_PATTERNS:
        matches = re.findall(pattern, text, re.IGNORECASE)
        for match in matches:
            # Normalize the match and strip trailing punctuation
            normalized = match.strip().rstrip(".,;:!?")
            if normalized and normalized not in amounts:
                amounts.append(normalized)

    return amounts


def extract_entities(text: str) -> dict:
    """
    Extract entities from text: dates, people, amounts, recurrence.

    Combines the extraction of multiple entity types into a single
    structured result that can be used for classification metadata.

    Args:
        text: The input text to analyze

    Returns:
        Dictionary of extracted entities with keys:
        - dates: List of date expressions found
        - due_date: First date found (primary date for scheduling)
        - people: List of person names found
        - amounts: List of monetary amounts/percentages found
        - suggested_recurrence: Suggested recurrence interval (F029)
    """
    entities: dict[str, str | list[str]] = {}

    # Extract dates (F026)
    dates = _extract_dates(text)
    if dates:
        entities["dates"] = dates
        # Use the first date as the primary due_date
        entities["due_date"] = dates[0]

    # Extract people (F027)
    people = _extract_people(text)
    if people:
        entities["people"] = people

    # Extract amounts (F028)
    amounts = _extract_amounts(text)
    if amounts:
        entities["amounts"] = amounts

    # Detect recurring patterns (F029)
    recurrence = detect_recurring_pattern(text)
    if recurrence:
        entities["suggested_recurrence"] = recurrence

    # Detect low stock (F057)
    if detect_low_stock(text):
        entities["low_stock"] = True

    # Detect inventory updates (F056)
    inventory_update = detect_inventory_update(text)
    if inventory_update:
        entities["inventory_update"] = inventory_update

    return entities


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
    Text-based semantic search across memories.

    Uses keyword overlap scoring to find relevant memories. This is a TDD
    implementation that can be replaced with vector-based semantic search
    using Vertex AI embeddings in production.

    Scoring approach:
    - Tokenize query into words (lowercase, strip punctuation)
    - For each memory, count how many query words appear in the text
    - Bonus points for exact phrase matches
    - Return memories with score > 0, sorted by score descending

    Args:
        query: The search query
        limit: Maximum number of results

    Returns:
        List of matching memories sorted by relevance score
    """
    import re
    from src.firestore_client import get_all_memories

    # Get all memories from the store (works in both dev and production)
    all_memories = get_all_memories(limit=100)
    if not all_memories:
        return []

    # Tokenize query: lowercase, remove punctuation, split into words
    query_lower = query.lower()
    # Remove punctuation and split into words
    query_words = set(re.findall(r"\b[a-z0-9]+\b", query_lower))

    if not query_words:
        return []

    # Score each memory based on keyword overlap
    scored_memories: list[tuple[float, Memory]] = []

    for memory in all_memories:
        score = 0.0
        text_lower = memory.text.lower()

        # Tokenize the memory text
        text_words = set(re.findall(r"\b[a-z0-9]+\b", text_lower))

        # Count matching words
        matching_words = query_words.intersection(text_words)
        word_match_score: float = len(matching_words)

        # Bonus for exact phrase matches (query words appearing consecutively)
        # Check if any sequence of 2+ query words appears in the text
        query_word_list = re.findall(r"\b[a-z0-9]+\b", query_lower)
        if len(query_word_list) >= 2:
            for i in range(len(query_word_list) - 1):
                phrase = f"{query_word_list[i]} {query_word_list[i+1]}"
                if phrase in text_lower:
                    word_match_score += 0.5  # Bonus for consecutive word match

        # Additional scoring: check entities if they exist
        if memory.entities:
            for key, value in memory.entities.items():
                if isinstance(value, str) and value.lower() in query_lower:
                    word_match_score += 1.0  # Bonus for entity match
                elif isinstance(value, list):
                    for item in value:
                        if isinstance(item, str) and item.lower() in query_lower:
                            word_match_score += 0.5

        score = word_match_score

        # Only include memories with positive scores
        if score > 0:
            scored_memories.append((score, memory))

    # Sort by score descending and return top results
    scored_memories.sort(key=lambda x: x[0], reverse=True)

    return [memory for _, memory in scored_memories[:limit]]


# =============================================================================
# Rate Limiting (F052)
# =============================================================================
# Simple sliding window rate limiter to prevent abuse.
# Tracks request timestamps per user and limits to RATE_LIMIT_REQUESTS
# per RATE_LIMIT_WINDOW_SECONDS.

# Rate limit configuration
RATE_LIMIT_REQUESTS = 100  # Max requests per window
RATE_LIMIT_WINDOW_SECONDS = 60  # Window size in seconds

# Request timestamps per user (user_id -> list of timestamps)
_rate_limiter: dict[str, list[float]] = {}


class RateLimiter:
    """Rate limiter class for managing request quotas."""

    def __init__(self, requests: int = 100, window_seconds: int = 60):
        self.requests = requests
        self.window_seconds = window_seconds


def clear_rate_limiter() -> None:
    """Clear the rate limiter. Used for test isolation."""
    global _rate_limiter
    _rate_limiter = {}


def _clean_old_requests(user_id: str) -> None:
    """Remove expired request timestamps for a user."""
    global _rate_limiter

    if user_id not in _rate_limiter:
        return

    cutoff = time.time() - RATE_LIMIT_WINDOW_SECONDS
    _rate_limiter[user_id] = [ts for ts in _rate_limiter[user_id] if ts > cutoff]


def is_rate_limited(user_id: str) -> bool:
    """
    Check if a user has exceeded their rate limit.

    Uses a sliding window algorithm - counts requests in the
    last RATE_LIMIT_WINDOW_SECONDS seconds.

    Args:
        user_id: The user identifier

    Returns:
        True if rate limited, False if request is allowed
    """
    _clean_old_requests(user_id)

    if user_id not in _rate_limiter:
        return False

    return len(_rate_limiter[user_id]) >= RATE_LIMIT_REQUESTS


def record_request(user_id: str) -> None:
    """
    Record a request for rate limiting.

    Should be called after checking is_rate_limited() and before
    processing the request.

    Args:
        user_id: The user identifier
    """
    global _rate_limiter

    _clean_old_requests(user_id)

    if user_id not in _rate_limiter:
        _rate_limiter[user_id] = []

    _rate_limiter[user_id].append(time.time())


def get_rate_limit_remaining(user_id: str) -> int:
    """
    Get the remaining requests in the current window.

    Args:
        user_id: The user identifier

    Returns:
        Number of requests remaining before rate limit
    """
    _clean_old_requests(user_id)

    if user_id not in _rate_limiter:
        return RATE_LIMIT_REQUESTS

    return max(0, RATE_LIMIT_REQUESTS - len(_rate_limiter[user_id]))


# =============================================================================
# Multi-Turn Context (F061-F062)
# =============================================================================
# These functions handle conversation context for follow-up questions
# and reference resolution ("that", "it", "this").


@dataclass
class ConversationContext:
    """Tracks conversation state for multi-turn interactions."""

    last_memory_id: Optional[str] = None
    last_search_results: list["Memory"] = None
    last_search_query: Optional[str] = None

    def __post_init__(self):
        if self.last_search_results is None:
            self.last_search_results = []


# Global conversation context (NOTE: In production, this would be per-user/session)
# For TDD, we use a module-level singleton.
_conversation_context: ConversationContext = ConversationContext()


def get_conversation_context() -> ConversationContext:
    """Get the current conversation context."""
    global _conversation_context
    return _conversation_context


def clear_conversation_context() -> None:
    """Clear the conversation context. Used for test isolation."""
    global _conversation_context
    _conversation_context = ConversationContext()


def set_last_memory(memory_id: str) -> None:
    """
    Set the last saved memory ID in context.

    This allows commands like "add that to project" to resolve
    "that" to the most recently saved memory.

    Args:
        memory_id: The ID of the memory just saved
    """
    global _conversation_context
    _conversation_context.last_memory_id = memory_id


def get_last_memory() -> Optional["Memory"]:
    """
    Get the last saved memory from context.

    Returns:
        The Memory object if available, None otherwise
    """
    from src.firestore_client import get_memory

    global _conversation_context
    if _conversation_context.last_memory_id:
        return get_memory(_conversation_context.last_memory_id)
    return None


def set_last_search_results(query: str, results: list["Memory"]) -> None:
    """
    Set the last search results in context.

    This allows follow-up questions about search results,
    like "When was that?" after a search.

    Args:
        query: The search query that was used
        results: The list of memories returned
    """
    global _conversation_context
    _conversation_context.last_search_query = query
    _conversation_context.last_search_results = results


def get_last_search_results() -> list["Memory"]:
    """
    Get the last search results from context.

    Returns:
        List of Memory objects from the last search
    """
    global _conversation_context
    return _conversation_context.last_search_results or []


# Reference words that can point to the last memory
_REFERENCE_WORDS = {"that", "it", "this", "the last one", "previous"}


def has_reference(text: str) -> bool:
    """
    Check if text contains a reference word.

    Args:
        text: The input text to check

    Returns:
        True if a reference word is found
    """
    text_lower = text.lower()
    for ref_word in _REFERENCE_WORDS:
        if ref_word in text_lower:
            return True
    return False


def extract_reference_word(text: str) -> Optional[str]:
    """
    Extract the reference word from text.

    Args:
        text: The input text

    Returns:
        The reference word found, or None
    """
    text_lower = text.lower()
    for ref_word in _REFERENCE_WORDS:
        if ref_word in text_lower:
            return ref_word
    return None


def resolve_reference(word: str) -> Optional["Memory"]:
    """
    Resolve a reference word to its target memory.

    Supports references like "that", "it", "this" which
    resolve to the last saved memory.

    Args:
        word: The reference word (e.g., "that", "it")

    Returns:
        The referenced Memory if found, None otherwise
    """
    word_lower = word.lower()

    # Check if it's a reference word
    if word_lower not in _REFERENCE_WORDS:
        return None

    # Resolve to last memory
    return get_last_memory()


# =============================================================================
# Inventory Management (F056-F057)
# =============================================================================
# These functions handle inventory-specific features:
# - Low stock detection (F057)
# - Inventory update detection (F056)

# Low stock patterns (F057)
_LOW_STOCK_PATTERNS = [
    r"\brunning\s+low\s+(?:on\s+)?",  # running low on X
    r"\balmost\s+out\s+(?:of\s+)?",  # almost out of X
    r"\bneed\s+(?:more|to\s+buy)\s+",  # need more X, need to buy X
    r"\b(?:last|final)\s+",  # last X, final X
    r"\bgetting\s+low\s+(?:on\s+)?",  # getting low on X
    r"\brunning\s+out\s+(?:of\s+)?",  # running out of X
    r"\bout\s+of\s+",  # out of X
]

# Inventory update patterns (F056)
_INVENTORY_REMOVE_PATTERNS = [
    (r"\bused\s+(?:the\s+)?(?:last\s+)?(.+)", "remove"),
    (r"\bfinished\s+(?:the\s+)?(.+)", "remove"),
    (r"\b(?:we(?:'re)?|i(?:'m)?)\s+out\s+of\s+(.+)", "remove"),
    (r"\bate\s+(?:the\s+)?(?:last\s+)?(.+)", "remove"),
    (r"\bdrank\s+(?:the\s+)?(?:last\s+)?(.+)", "remove"),
]

_INVENTORY_ADD_PATTERNS = [
    (r"\badded\s+(.+?)(?:\s+to\s+.+)?$", "add"),
    (r"\bbought\s+(?:more\s+)?(.+)", "add"),
    (r"\bpicked\s+up\s+(.+)", "add"),
    (r"\bgot\s+(?:more\s+)?(.+)", "add"),
    (r"\brestocked\s+(?:on\s+)?(.+)", "add"),
]


def detect_low_stock(text: str) -> bool:
    """
    Detect if text indicates low stock (F057).

    Identifies phrases that suggest running low on items:
    - "Running low on X"
    - "Almost out of X"
    - "Need more X"
    - "Last X"

    Args:
        text: The input text to analyze

    Returns:
        True if low stock pattern detected, False otherwise
    """
    text_lower = text.lower()

    for pattern in _LOW_STOCK_PATTERNS:
        if re.search(pattern, text_lower):
            return True

    return False


def detect_inventory_update(text: str) -> dict | None:
    """
    Detect if text describes an inventory update (F056).

    Identifies phrases that indicate inventory changes:
    - Removal: "used the last X", "finished the X", "out of X"
    - Addition: "added X to Y", "bought X", "got more X"

    Args:
        text: The input text to analyze

    Returns:
        Dictionary with 'action' ('add' or 'remove') and 'item',
        or None if no inventory update detected
    """
    text_lower = text.lower()

    # Check removal patterns first
    for pattern, action in _INVENTORY_REMOVE_PATTERNS:
        match = re.search(pattern, text_lower)
        if match:
            item = match.group(1).strip()
            # Clean up common trailing words
            item = re.sub(r"\s+(?:from|in|at)\s+.*$", "", item)
            return {"action": action, "item": item}

    # Check addition patterns
    for pattern, action in _INVENTORY_ADD_PATTERNS:
        match = re.search(pattern, text_lower)
        if match:
            item = match.group(1).strip()
            # Clean up common trailing words
            item = re.sub(r"\s+(?:to|in|at)\s+.*$", "", item)
            return {"action": action, "item": item}

    return None


# =============================================================================
# Digest Features (F045-F047)
# =============================================================================
# These functions provide digest and summary features:
# - Weekly digest (F045)
# - Upcoming events (F046)
# - Pending tasks (F047)


def generate_weekly_digest() -> dict:
    """
    Generate a weekly digest summarizing all captures (F045).

    Creates a Google Chat card showing:
    - Count of memories by type
    - Highlights of key items

    Returns:
        Google Chat card JSON with weekly summary
    """
    from src.firestore_client import get_memory_store

    memory_store = get_memory_store()

    if not memory_store:
        return {
            "cards": [
                {
                    "header": {
                        "title": "Weekly Digest",
                        "subtitle": "Nothing captured this week",
                    },
                    "sections": [
                        {
                            "widgets": [
                                {
                                    "textParagraph": {
                                        "text": "Start capturing memories, tasks, and ideas!"
                                    }
                                }
                            ]
                        }
                    ],
                }
            ]
        }

    # Count by type
    type_counts: dict[MemoryType, int] = {}
    for memory in memory_store.values():
        type_counts[memory.memory_type] = type_counts.get(memory.memory_type, 0) + 1

    # Build summary text
    summary_lines = []
    for mem_type in MemoryType:
        count = type_counts.get(mem_type, 0)
        if count > 0:
            plural = "s" if count != 1 else ""
            summary_lines.append(f"• <b>{count}</b> {mem_type.value}{plural}")

    total = sum(type_counts.values())
    summary_text = "\n".join(summary_lines) if summary_lines else "No items captured"

    # Get a few highlights (most recent items)
    all_memories = sorted(
        memory_store.values(), key=lambda m: m.created_at, reverse=True
    )
    highlights = all_memories[:3]

    highlight_text = "<b>Recent Highlights:</b>\n"
    for mem in highlights:
        preview = mem.text[:50] + "..." if len(mem.text) > 50 else mem.text
        highlight_text += f"• {mem.memory_type.value}: {html.escape(preview)}\n"

    card = {
        "cards": [
            {
                "header": {
                    "title": "Weekly Digest",
                    "subtitle": f"{total} items captured",
                },
                "sections": [
                    {
                        "widgets": [
                            {"textParagraph": {"text": "<b>Summary by Type:</b>"}},
                            {"textParagraph": {"text": summary_text}},
                        ]
                    },
                    {"widgets": [{"textParagraph": {"text": highlight_text}}]},
                ],
            }
        ]
    }

    return card


def get_upcoming_events(limit: int = 10) -> list["Memory"]:
    """
    Get upcoming events sorted by date (F046).

    Retrieves all Event-type memories and returns them sorted
    by their due_date entity (if available) or created_at.

    Args:
        limit: Maximum number of events to return

    Returns:
        List of Event memories sorted by date
    """
    from src.firestore_client import list_by_type

    events = list_by_type(MemoryType.EVENT, limit=100)

    # Sort by due_date if available, otherwise by created_at
    def sort_key(event: "Memory") -> str:
        due_date = event.entities.get("due_date", "")
        if due_date:
            # Simple sorting: today < tomorrow < next week
            # This is a simplified approach for TDD
            priority = {"today": "0", "tomorrow": "1", "next week": "2"}
            return priority.get(due_date.lower(), due_date)
        return event.created_at

    events.sort(key=sort_key)
    return events[:limit]


def get_pending_tasks(limit: int = 20) -> list["Memory"]:
    """
    Get all pending tasks (F047).

    Retrieves Task-type memories with PENDING status,
    sorted by created_at (newest first).

    Args:
        limit: Maximum number of tasks to return

    Returns:
        List of pending Task memories
    """
    from src.firestore_client import list_by_type

    all_tasks = list_by_type(MemoryType.TASK, limit=100)

    # Filter to only pending tasks
    pending = [t for t in all_tasks if t.status == MemoryStatus.PENDING]

    # Sort by created_at descending (newest first)
    pending.sort(key=lambda t: t.created_at, reverse=True)

    return pending[:limit]


# =============================================================================
# UX Features (F041-F044)
# =============================================================================
# These functions provide user experience enhancements:
# - Help command (F041)
# - Why explanation (F044)


def is_help_request(text: str) -> bool:
    """
    Check if the input is a help request.

    Recognizes various help triggers: "help", "/help", "?", etc.

    Args:
        text: The user input text

    Returns:
        True if this is a help request, False otherwise
    """
    text_stripped = text.strip().lower()
    help_triggers = {"help", "/help", "?", "/?"}
    return text_stripped in help_triggers


def generate_help_card() -> dict:
    """
    Generate a help card showing how to use Cortex.

    Creates a Google Chat card that explains:
    - The 7 memory types
    - Available commands (!task, !find, etc.)
    - Tips for effective usage

    Returns:
        Google Chat card JSON with help content

    Examples:
        >>> card = generate_help_card()
        >>> "cards" in card
        True
    """
    # Build help sections
    types_section = """<b>Memory Types</b>
• <b>Task</b> - Actions to complete (Buy milk, Call dentist)
• <b>Event</b> - Time-bound dates (Meeting at 3pm, Birthday March 15)
• <b>Inventory</b> - Current state (Fridge: eggs, milk)
• <b>Note</b> - Quick captures (John said budget approved)
• <b>Memory</b> - Personal moments (Emma took first steps!)
• <b>Project</b> - Ongoing efforts (Kitchen renovation)
• <b>Idea</b> - Brainstorms (What if we tried...?)"""

    commands_section = """<b>Commands</b>
• <b>!task</b> - Force type as Task
• <b>!event</b> - Force type as Event
• <b>!note</b> - Force type as Note
• <b>!idea</b> - Force type as Idea
• <b>!find</b> query - Search your memories
• <b>#tag</b> - Add tags to organize"""

    tips_section = """<b>Tips</b>
• Just type naturally - I'll classify automatically
• Use buttons to edit, delete, or mark tasks done
• Click [Why?] to see my classification reasoning"""

    card = {
        "cards": [
            {
                "header": {
                    "title": "Cortex Help",
                    "subtitle": "Your Second Brain Assistant",
                },
                "sections": [
                    {"widgets": [{"textParagraph": {"text": types_section}}]},
                    {"widgets": [{"textParagraph": {"text": commands_section}}]},
                    {"widgets": [{"textParagraph": {"text": tips_section}}]},
                ],
            }
        ]
    }

    return card


def generate_why_explanation(classification_result: "ClassificationResult") -> dict:
    """
    Generate an explanation of why a classification was made (F044).

    Creates a response explaining the signals that led to the
    classification decision, helping users understand the system.

    Args:
        classification_result: The result from classify()

    Returns:
        Google Chat card or text response with explanation
    """
    type_name = classification_result.memory_type.value
    confidence = classification_result.confidence
    reasoning = classification_result.reasoning

    # Confidence level description
    if confidence >= 0.85:
        confidence_desc = "high confidence"
    elif confidence >= 0.70:
        confidence_desc = "moderate confidence"
    elif confidence >= 0.50:
        confidence_desc = "low confidence"
    else:
        confidence_desc = "very low confidence"

    explanation_text = f"""<b>Classification: {type_name}</b>
<b>Confidence:</b> {confidence:.0%} ({confidence_desc})

<b>Reasoning:</b>
{reasoning}

<i>The system uses keywords, patterns, and context to classify your input.
You can use !type commands to override the automatic classification.</i>"""

    card = {
        "cards": [
            {
                "header": {
                    "title": "Why this classification?",
                    "subtitle": f"Classified as {type_name}",
                },
                "sections": [
                    {"widgets": [{"textParagraph": {"text": explanation_text}}]}
                ],
            }
        ]
    }

    return card


# =============================================================================
# Linking Features (F030-F032)
# =============================================================================
# These functions handle memory relationships:
# - Linking tasks to projects (F030)
# - Promoting ideas to projects (F031)
# - Promoting ideas to tasks (F032)


def promote_to_project(memory_id: str) -> Optional[Memory]:
    """
    Promote an Idea to a Project (F031).

    Converts an existing Idea-type memory to a Project-type memory.
    The promotion is done in-place (same ID preserved) by updating
    the memory_type and status fields.

    Only Ideas can be promoted to Projects.

    Args:
        memory_id: The ID of the Idea to promote

    Returns:
        The promoted Memory as a Project if successful, None if:
        - Memory doesn't exist
        - Memory is not an Idea type

    Examples:
        >>> # Create an idea
        >>> idea = Memory(id="idea-1", text="Build garden", memory_type=MemoryType.IDEA, ...)
        >>> save_memory(idea)
        >>> # Promote to project
        >>> project = promote_to_project("idea-1")
        >>> project.memory_type
        MemoryType.PROJECT
    """
    from src.firestore_client import get_memory, update_memory

    # Retrieve the memory
    memory = get_memory(memory_id)
    if memory is None:
        return None

    # Only Ideas can be promoted to Projects
    if memory.memory_type != MemoryType.IDEA:
        return None

    # Promote to Project with Active status
    update_memory(
        memory_id,
        {
            "memory_type": MemoryType.PROJECT,
            "status": MemoryStatus.ACTIVE,
        },
    )

    # Return the updated memory
    return get_memory(memory_id)


def promote_to_task(memory_id: str) -> Optional[Memory]:
    """
    Promote an Idea to a Task (F032).

    Converts an existing Idea-type memory to a Task-type memory.
    The promotion is done in-place (same ID preserved) by updating
    the memory_type field. Status remains PENDING for tasks.

    Only Ideas can be promoted to Tasks.

    Args:
        memory_id: The ID of the Idea to promote

    Returns:
        The promoted Memory as a Task if successful, None if:
        - Memory doesn't exist
        - Memory is not an Idea type

    Examples:
        >>> # Create an idea
        >>> idea = Memory(id="idea-1", text="Try new restaurant", memory_type=MemoryType.IDEA, ...)
        >>> save_memory(idea)
        >>> # Promote to task
        >>> task = promote_to_task("idea-1")
        >>> task.memory_type
        MemoryType.TASK
    """
    from src.firestore_client import get_memory, update_memory

    # Retrieve the memory
    memory = get_memory(memory_id)
    if memory is None:
        return None

    # Only Ideas can be promoted to Tasks
    if memory.memory_type != MemoryType.IDEA:
        return None

    # Promote to Task with Pending status
    update_memory(
        memory_id,
        {
            "memory_type": MemoryType.TASK,
            "status": MemoryStatus.PENDING,
        },
    )

    # Return the updated memory
    return get_memory(memory_id)


# =============================================================================
# File Validation (F040)
# =============================================================================
# Validates uploaded files for type and size before processing.

# Maximum file size in bytes (10MB)
MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024

# Allowed file extensions for uploads
ALLOWED_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",  # Images
    ".pdf",  # Documents
    ".mp3",
    ".wav",
    ".m4a",
    ".ogg",  # Audio
}

# Blocked file extensions (dangerous)
BLOCKED_EXTENSIONS = {
    ".exe",
    ".dll",
    ".bat",
    ".cmd",
    ".sh",
    ".ps1",
    ".vbs",
    ".js",
    ".jar",
    ".com",
    ".scr",
    ".pif",
    ".msi",
    ".app",
}


class FileValidationError(Exception):
    """Exception raised when file validation fails."""

    def __init__(self, message: str, error_type: str):
        self.message = message
        self.error_type = error_type
        super().__init__(self.message)


def validate_file(filename: str, file_size: int) -> bool:
    """
    Validate an uploaded file for type and size.

    Args:
        filename: The name of the uploaded file
        file_size: The size of the file in bytes

    Returns:
        True if file is valid

    Raises:
        FileValidationError: If file type or size is invalid
    """
    # Get file extension
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    # Check blocked extensions
    if ext in BLOCKED_EXTENSIONS:
        raise FileValidationError(
            f"File type '{ext}' is not allowed for security reasons.",
            error_type="blocked_type",
        )

    # Check allowed extensions (only for non-empty extensions)
    if ext and ext not in ALLOWED_EXTENSIONS:
        raise FileValidationError(
            f"File type '{ext}' is not supported. Allowed: images, PDFs, and audio files.",
            error_type="unsupported_type",
        )

    # Check file size
    if file_size > MAX_FILE_SIZE_BYTES:
        max_mb = MAX_FILE_SIZE_BYTES / (1024 * 1024)
        actual_mb = file_size / (1024 * 1024)
        raise FileValidationError(
            f"File size ({actual_mb:.1f}MB) exceeds limit ({max_mb:.0f}MB).",
            error_type="size_exceeded",
        )

    return True


def is_file_type_allowed(filename: str) -> bool:
    """
    Check if a file type is allowed for upload.

    Args:
        filename: The name of the file to check

    Returns:
        True if file type is allowed, False otherwise
    """
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return ext in ALLOWED_EXTENSIONS and ext not in BLOCKED_EXTENSIONS


def is_file_size_allowed(file_size: int) -> bool:
    """
    Check if a file size is within allowed limits.

    Args:
        file_size: The size of the file in bytes

    Returns:
        True if file size is allowed, False otherwise
    """
    return file_size <= MAX_FILE_SIZE_BYTES
