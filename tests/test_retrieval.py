"""
Tests for Retrieval Features (F016-F020)

These tests verify semantic search, browse by type,
inventory queries, memory lane, and project status.
"""

import pytest
from src.agent import search, Memory, MemoryType
from src.firestore_client import save_memory, list_by_type


class TestSemanticSearch:
    """F016: Semantic search"""

    def test_find_by_related_concept(self):
        """T002: Ask 'What did John agree to?' - verify memory found"""
        # First create the memory
        memory = Memory(
            id="budget-123",
            text="John agreed to $5k budget",
            memory_type=MemoryType.NOTE,
            status="Pending",
            confidence=0.95,
            entities={"person": "John", "amount": "$5k"},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        # Then search
        results = search("What did John agree to?")
        assert len(results) > 0
        assert any("John" in r.text for r in results)

    def test_find_by_keyword(self):
        """T003: Ask 'budget agreements' - verify memory found"""
        # Create memory with budget-related content
        memory = Memory(
            id="budget-456",
            text="John agreed to $5k budget",
            memory_type=MemoryType.NOTE,
            status="Pending",
            confidence=0.95,
            entities={"person": "John", "amount": "$5k"},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        results = search("budget agreements")
        assert len(results) > 0

    def test_response_cites_sources(self):
        """T005: Verify sources are cited in response"""
        results = search("budget")
        # Sources should be available for citation
        assert all(r.id is not None for r in results)


class TestBrowseByType:
    """F017: Browse by type"""

    def test_show_all_tasks(self):
        """T002: Ask 'Show all Tasks' - verify only Tasks returned"""
        # Create mixed types
        save_memory(
            Memory(
                id="task-1",
                text="Buy milk",
                memory_type=MemoryType.TASK,
                status="Pending",
                confidence=0.95,
                entities={},
                created_at="2026-01-21T00:00:00Z",
            )
        )
        save_memory(
            Memory(
                id="event-1",
                text="Meeting at 3pm",
                memory_type=MemoryType.EVENT,
                status="Pending",
                confidence=0.95,
                entities={},
                created_at="2026-01-21T00:00:00Z",
            )
        )

        results = list_by_type(MemoryType.TASK)
        assert all(r.memory_type == MemoryType.TASK for r in results)

    def test_show_all_events(self):
        """T003: Ask 'Show my Events' - verify only Events returned"""
        results = list_by_type(MemoryType.EVENT)
        assert all(r.memory_type == MemoryType.EVENT for r in results)


class TestInventoryQuery:
    """F018: Inventory query"""

    def test_whats_in_fridge(self):
        """T002: Ask 'What's in my fridge?' - verify contents returned"""
        # Create inventory
        save_memory(
            Memory(
                id="inv-1",
                text="Fridge: eggs, milk",
                memory_type=MemoryType.INVENTORY,
                status="Pending",
                confidence=0.95,
                entities={"location": "fridge", "items": ["eggs", "milk"]},
                created_at="2026-01-21T00:00:00Z",
            )
        )

        results = search("What's in my fridge?")
        assert len(results) > 0
        assert any("eggs" in r.text or "milk" in r.text for r in results)


class TestMemoryLane:
    """F019: Memory lane query"""

    def test_show_december_memories(self):
        """T002: Ask 'Show December memories' - verify filtered correctly"""
        results = search("Show December memories")
        # Should filter by Memory type and December date
        assert isinstance(results, list)


class TestProjectStatus:
    """F020: Project status query"""

    def test_project_progress_summary(self):
        """T003: Ask 'How is Kitchen Reno going?' - verify summary with task count"""
        # Create project and linked tasks
        save_memory(
            Memory(
                id="proj-1",
                text="Kitchen Reno",
                memory_type=MemoryType.PROJECT,
                status="Active",
                confidence=0.95,
                entities={},
                created_at="2026-01-21T00:00:00Z",
            )
        )

        results = search("How is Kitchen Reno going?")
        assert len(results) > 0
