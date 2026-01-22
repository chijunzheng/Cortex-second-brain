"""
Tests for Digest Features (F045-F047)

These tests verify digest and summary features:
- Weekly digest (F045)
- Upcoming events view (F046)
- Pending tasks view (F047)
"""

import pytest
from src.agent import (
    Memory,
    MemoryType,
    MemoryStatus,
    generate_weekly_digest,
    get_upcoming_events,
    get_pending_tasks,
)
from src.firestore_client import save_memory, clear_memory_store


class TestWeeklyDigest:
    """F045: Weekly digest"""

    def test_digest_counts_by_type(self):
        """T003: Verify summary includes count by type"""
        # Create various items
        items = [
            ("task-1", "Buy milk", MemoryType.TASK),
            ("task-2", "Call dentist", MemoryType.TASK),
            ("task-3", "Pay bills", MemoryType.TASK),
            ("event-1", "Meeting at 3pm", MemoryType.EVENT),
            ("event-2", "Birthday party", MemoryType.EVENT),
            ("note-1", "John said yes", MemoryType.NOTE),
            ("idea-1", "App idea", MemoryType.IDEA),
        ]

        for mem_id, text, mem_type in items:
            memory = Memory(
                id=mem_id,
                text=text,
                memory_type=mem_type,
                status=MemoryStatus.PENDING,
                confidence=0.90,
                entities={},
                created_at="2026-01-21T00:00:00Z",
            )
            save_memory(memory)

        digest = generate_weekly_digest()

        # Should return a card with counts
        assert "cards" in digest
        digest_str = str(digest).lower()

        # Should mention counts
        assert "task" in digest_str
        assert "event" in digest_str
        assert "3" in str(digest) or "three" in digest_str  # 3 tasks

    def test_digest_with_no_items(self):
        """Digest should handle empty state gracefully"""
        digest = generate_weekly_digest()

        # Should still return a valid card
        assert "cards" in digest or "text" in digest

    def test_digest_shows_highlights(self):
        """T004: Verify highlights of key items"""
        # Create some items
        memory = Memory(
            id="task-1",
            text="Important meeting preparation",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        digest = generate_weekly_digest()

        # Should be a valid card
        assert "cards" in digest


class TestUpcomingEvents:
    """F046: Upcoming events view"""

    def test_get_upcoming_events(self):
        """Get events and sort them"""
        # Create events
        events = [
            ("event-1", "Meeting tomorrow", {"due_date": "tomorrow"}),
            ("event-2", "Party next week", {"due_date": "next week"}),
            ("event-3", "Doctor today", {"due_date": "today"}),
        ]

        for mem_id, text, entities in events:
            memory = Memory(
                id=mem_id,
                text=text,
                memory_type=MemoryType.EVENT,
                status=MemoryStatus.PENDING,
                confidence=0.90,
                entities=entities,
                created_at="2026-01-21T00:00:00Z",
            )
            save_memory(memory)

        upcoming = get_upcoming_events()

        # Should return list of events
        assert isinstance(upcoming, list)
        assert len(upcoming) == 3
        assert all(e.memory_type == MemoryType.EVENT for e in upcoming)

    def test_get_upcoming_events_empty(self):
        """Should handle no events gracefully"""
        upcoming = get_upcoming_events()
        assert isinstance(upcoming, list)
        assert len(upcoming) == 0

    def test_upcoming_events_only_events(self):
        """Should only return Events, not Tasks or other types"""
        # Create an event and a task
        event = Memory(
            id="event-1",
            text="Meeting at 3pm",
            memory_type=MemoryType.EVENT,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={"due_date": "tomorrow"},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(event)

        task = Memory(
            id="task-1",
            text="Buy milk tomorrow",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={"due_date": "tomorrow"},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(task)

        upcoming = get_upcoming_events()

        # Should only return the event
        assert len(upcoming) == 1
        assert upcoming[0].memory_type == MemoryType.EVENT


class TestPendingTasks:
    """F047: Pending tasks view"""

    def test_get_pending_tasks_filters_done(self):
        """T001-T003: Create 5 Tasks, mark 2 as done, verify only 3 shown"""
        # Create 5 tasks
        for i in range(5):
            status = MemoryStatus.DONE if i < 2 else MemoryStatus.PENDING
            memory = Memory(
                id=f"task-{i}",
                text=f"Task {i}",
                memory_type=MemoryType.TASK,
                status=status,
                confidence=0.90,
                entities={},
                created_at=f"2026-01-21T0{i}:00:00Z",
            )
            save_memory(memory)

        pending = get_pending_tasks()

        # Should return only 3 pending tasks
        assert len(pending) == 3
        assert all(t.status == MemoryStatus.PENDING for t in pending)

    def test_get_pending_tasks_empty(self):
        """Should handle no pending tasks gracefully"""
        # Create only done tasks
        memory = Memory(
            id="task-1",
            text="Done task",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.DONE,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        pending = get_pending_tasks()
        assert len(pending) == 0

    def test_get_pending_tasks_only_tasks(self):
        """Should only return Tasks, not Events or other types"""
        # Create a pending task and a pending event
        task = Memory(
            id="task-1",
            text="Buy milk",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(task)

        event = Memory(
            id="event-1",
            text="Meeting at 3pm",
            memory_type=MemoryType.EVENT,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(event)

        pending = get_pending_tasks()

        # Should only return the task
        assert len(pending) == 1
        assert pending[0].memory_type == MemoryType.TASK

    def test_pending_tasks_sorted_by_date(self):
        """Pending tasks should be sorted (newest first)"""
        # Create tasks with different dates
        for i in range(3):
            memory = Memory(
                id=f"task-{i}",
                text=f"Task {i}",
                memory_type=MemoryType.TASK,
                status=MemoryStatus.PENDING,
                confidence=0.90,
                entities={},
                created_at=f"2026-01-2{i}T00:00:00Z",
            )
            save_memory(memory)

        pending = get_pending_tasks()

        # Should be sorted newest first
        assert len(pending) == 3
        # Newest (22) should come first
        assert pending[0].id == "task-2"


class TestDigestFormatting:
    """Test digest card formatting"""

    def test_weekly_digest_has_header(self):
        """Digest should have a descriptive header"""
        # Create some data
        memory = Memory(
            id="task-1",
            text="Test task",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        digest = generate_weekly_digest()

        assert "cards" in digest
        card = digest["cards"][0]
        assert "header" in card
        assert "title" in card["header"]

    def test_digest_has_sections(self):
        """Digest should have organized sections"""
        memory = Memory(
            id="task-1",
            text="Test task",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        digest = generate_weekly_digest()

        card = digest["cards"][0]
        assert "sections" in card
