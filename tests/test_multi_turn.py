"""
Tests for Multi-Turn Context Features (F061-F062)

These tests verify multi-turn conversation features:
- Context in follow-up questions (F061)
- Reference last action (F062)
"""

import pytest
from src.agent import (
    Memory,
    MemoryType,
    MemoryStatus,
    ConversationContext,
    get_conversation_context,
    clear_conversation_context,
    set_last_memory,
    get_last_memory,
    set_last_search_results,
    get_last_search_results,
    resolve_reference,
)
from src.firestore_client import save_memory, get_memory


class TestConversationContext:
    """Test the conversation context manager"""

    def test_context_starts_empty(self):
        """Context should be empty initially"""
        clear_conversation_context()
        ctx = get_conversation_context()

        assert ctx.last_memory_id is None
        assert ctx.last_search_results == []
        assert ctx.last_search_query is None

    def test_set_and_get_last_memory(self):
        """Can set and retrieve last memory"""
        clear_conversation_context()

        # Create a memory
        memory = Memory(
            id="mem-1",
            text="Buy groceries",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        # Set as last memory
        set_last_memory("mem-1")

        # Retrieve
        last = get_last_memory()
        assert last is not None
        assert last.id == "mem-1"

    def test_set_and_get_search_results(self):
        """Can set and retrieve last search results"""
        clear_conversation_context()

        # Create some memories
        memories = []
        for i in range(3):
            mem = Memory(
                id=f"mem-{i}",
                text=f"Item {i}",
                memory_type=MemoryType.NOTE,
                status=MemoryStatus.PENDING,
                confidence=0.90,
                entities={},
                created_at=f"2026-01-21T0{i}:00:00Z",
            )
            save_memory(mem)
            memories.append(mem)

        # Set search results
        set_last_search_results("test query", memories)

        # Retrieve
        results = get_last_search_results()
        assert len(results) == 3

        ctx = get_conversation_context()
        assert ctx.last_search_query == "test query"


class TestReferenceResolution:
    """F062: Reference last action"""

    def test_that_resolves_to_last_memory(self):
        """'that' should resolve to the last saved memory"""
        clear_conversation_context()

        # Save a memory
        memory = Memory(
            id="task-buy",
            text="Buy groceries",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)
        set_last_memory("task-buy")

        # Resolve 'that'
        resolved = resolve_reference("that")
        assert resolved is not None
        assert resolved.id == "task-buy"

    def test_it_resolves_to_last_memory(self):
        """'it' should resolve to the last saved memory"""
        clear_conversation_context()

        memory = Memory(
            id="note-1",
            text="Meeting notes",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)
        set_last_memory("note-1")

        resolved = resolve_reference("it")
        assert resolved is not None
        assert resolved.id == "note-1"

    def test_this_resolves_to_last_memory(self):
        """'this' should resolve to the last saved memory"""
        clear_conversation_context()

        memory = Memory(
            id="idea-1",
            text="Great idea",
            memory_type=MemoryType.IDEA,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)
        set_last_memory("idea-1")

        resolved = resolve_reference("this")
        assert resolved is not None
        assert resolved.id == "idea-1"

    def test_reference_returns_none_when_no_context(self):
        """Reference should return None when no context exists"""
        clear_conversation_context()

        resolved = resolve_reference("that")
        assert resolved is None

    def test_non_reference_returns_none(self):
        """Non-reference words should return None"""
        clear_conversation_context()

        memory = Memory(
            id="task-1",
            text="Task",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)
        set_last_memory("task-1")

        # Non-reference words should not resolve
        assert resolve_reference("groceries") is None
        assert resolve_reference("buy") is None


class TestFollowUpContext:
    """F061: Context in follow-up questions"""

    def test_search_context_preserved(self):
        """Search results should be available for follow-up"""
        clear_conversation_context()

        # Create memories
        memory = Memory(
            id="note-john",
            text="John said budget is approved",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={"people": ["John"], "due_date": "yesterday"},
            created_at="2026-01-20T00:00:00Z",
        )
        save_memory(memory)

        # Simulate search that found this memory
        set_last_search_results("john budget", [memory])

        # Follow-up should be able to access the context
        results = get_last_search_results()
        assert len(results) == 1
        assert "John" in results[0].text

    def test_context_has_entities(self):
        """Context should include entities for follow-up questions"""
        clear_conversation_context()

        memory = Memory(
            id="note-context",
            text="Meeting with Sarah at 3pm",
            memory_type=MemoryType.EVENT,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={"people": ["Sarah"], "due_date": "3pm"},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)
        set_last_search_results("meeting", [memory])

        # Context should have entity info for follow-up
        results = get_last_search_results()
        assert results[0].entities.get("people") == ["Sarah"]


class TestReferenceInCommands:
    """Test reference resolution in commands"""

    def test_detect_reference_in_text(self):
        """Should detect references like 'that', 'it', 'this' in commands"""
        from src.agent import has_reference

        assert has_reference("Add that to project") is True
        assert has_reference("Mark it as done") is True
        assert has_reference("Delete this") is True
        assert has_reference("Buy groceries") is False

    def test_extract_reference_word(self):
        """Should extract the reference word from text"""
        from src.agent import extract_reference_word

        assert extract_reference_word("Add that to project") == "that"
        assert extract_reference_word("Mark it done") == "it"
        assert extract_reference_word("Delete this") == "this"
        assert extract_reference_word("Buy milk") is None
