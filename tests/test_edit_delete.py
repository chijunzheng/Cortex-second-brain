"""
Tests for Edit/Delete Features (F021-F025)

These tests verify that users can edit, delete, undo,
and reclassify memories through the chat interface.
"""

import pytest
from src.agent import Memory, MemoryType, MemoryStatus
from src.firestore_client import save_memory, get_memory, update_memory, delete_memory
from src.sheets_sync import update_master_index, delete_from_master_index


class TestEditMemory:
    """F021: Edit memory via chat"""

    def test_edit_updates_firestore(self):
        """T003: Verify Firestore document updated"""
        # Create memory
        memory = Memory(
            id="edit-test-1",
            text="Buy mlk",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        # Edit it
        update_memory("edit-test-1", {"text": "Buy milk"})

        # Verify update
        updated = get_memory("edit-test-1")
        assert updated.text == "Buy milk"

    def test_edit_updates_sheets(self):
        """T004: Verify Sheets row updated"""
        from src.sheets_sync import append_to_master_index, get_sheets_store

        # Create memory and add to sheets
        memory = Memory(
            id="edit-test-1",
            text="Buy mlk",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        append_to_master_index(memory)

        # Update the sheets row
        result = update_master_index("edit-test-1", {"Preview": "Buy milk..."})
        assert result is True

        # Verify the update was applied
        sheets = get_sheets_store()
        assert sheets[0]["Preview"] == "Buy milk..."

    def test_edit_updates_timestamp(self):
        """T005: Verify updated_at timestamp changed"""
        # Create and save memory
        memory = Memory(
            id="edit-test-1",
            text="Buy mlk",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        # Edit it to trigger timestamp update
        update_memory("edit-test-1", {"text": "Buy milk"})

        # Verify timestamp was set
        updated = get_memory("edit-test-1")
        assert updated.updated_at is not None


class TestDeleteMemory:
    """F022: Delete memory via chat"""

    def test_delete_removes_from_firestore(self):
        """T003: Verify Firestore document deleted"""
        # Create memory
        memory = Memory(
            id="delete-test-1",
            text="Test delete",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        # Delete it
        delete_memory("delete-test-1")

        # Verify deleted
        result = get_memory("delete-test-1")
        assert result is None

    def test_delete_removes_from_sheets(self):
        """T004: Verify Sheets row removed"""
        from src.sheets_sync import append_to_master_index, get_sheets_store

        # Create memory and add to sheets
        memory = Memory(
            id="delete-test-1",
            text="Test delete",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        append_to_master_index(memory)

        # Verify row exists
        sheets = get_sheets_store()
        assert len(sheets) == 1

        # Delete it
        result = delete_from_master_index("delete-test-1")
        assert result is True

        # Verify row is gone
        sheets = get_sheets_store()
        assert len(sheets) == 0


class TestMarkAsDone:
    """F023: Mark task as done"""

    def test_status_changes_to_done(self):
        """T003: Verify status changed to 'Done' in Firestore"""
        # Create task
        memory = Memory(
            id="done-test-1",
            text="Buy groceries",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        # Mark as done
        update_memory("done-test-1", {"status": MemoryStatus.DONE})

        # Verify
        updated = get_memory("done-test-1")
        assert updated.status == MemoryStatus.DONE


class TestUndo:
    """F024: Undo last action"""

    def test_undo_restores_deleted_memory(self):
        """T003: Verify memory restored in Firestore"""
        from src.firestore_client import soft_delete_memory, undo_delete

        # Create memory
        memory = Memory(
            id="undo-test-1",
            text="Test undo restore",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        # Soft delete
        soft_delete_memory("undo-test-1")
        assert get_memory("undo-test-1") is None

        # Undo
        result = undo_delete("undo-test-1")
        assert result is True

        # Verify restored
        restored = get_memory("undo-test-1")
        assert restored is not None
        assert restored.text == "Test undo restore"

    def test_undo_fails_after_30_seconds(self):
        """T005: Try Undo after 30 seconds - verify it fails gracefully"""
        import time
        from src.firestore_client import soft_delete_memory, undo_delete, _deleted_store

        # Create memory
        memory = Memory(
            id="undo-timeout-test",
            text="Test timeout",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        # Soft delete
        soft_delete_memory("undo-timeout-test")

        # Simulate 31 seconds passing by backdating the timestamp
        if "undo-timeout-test" in _deleted_store:
            _deleted_store["undo-timeout-test"]["deleted_at"] = time.time() - 31

        # Undo should fail
        result = undo_delete("undo-timeout-test")
        assert result is False

        # Memory should still be gone
        assert get_memory("undo-timeout-test") is None


class TestChangeType:
    """F025: Change memory type"""

    def test_reclassify_updates_firestore(self):
        """T003: Verify type updated in Firestore metadata"""
        # Create as Note
        memory = Memory(
            id="reclassify-test-1",
            text="Something",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        # Reclassify to Task
        update_memory("reclassify-test-1", {"memory_type": MemoryType.TASK})

        # Verify
        updated = get_memory("reclassify-test-1")
        assert updated.memory_type == MemoryType.TASK

    def test_reclassify_updates_sheets(self):
        """T004: Verify Type column updated in Sheets"""
        from src.sheets_sync import append_to_master_index, get_sheets_store

        # Create memory as Note and add to sheets
        memory = Memory(
            id="reclassify-test-1",
            text="Something",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        append_to_master_index(memory)

        # Verify initial type
        sheets = get_sheets_store()
        assert sheets[0]["Type"] == "Note"

        # Update to Task type
        result = update_master_index("reclassify-test-1", {"Type": "Task"})
        assert result is True

        # Verify the update was applied
        sheets = get_sheets_store()
        assert sheets[0]["Type"] == "Task"
