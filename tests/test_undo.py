"""
Tests for Undo Feature (F024)

These tests verify the undo functionality:
- Soft delete with 30 second window
- Undo restores deleted memory
- Undo fails after 30 seconds
"""

import time
import pytest
from src.agent import Memory, MemoryType, MemoryStatus
from src.firestore_client import (
    save_memory,
    get_memory,
    soft_delete_memory,
    undo_delete,
    get_deleted_memory,
    clear_deleted_store,
    is_undo_available,
)


class TestSoftDelete:
    """Test soft delete functionality"""

    def test_soft_delete_moves_to_trash(self):
        """Soft delete should move memory to deleted store"""
        # Create and save a memory
        memory = Memory(
            id="undo-test-1",
            text="Test memory for undo",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        # Verify it exists
        assert get_memory("undo-test-1") is not None

        # Soft delete
        result = soft_delete_memory("undo-test-1")
        assert result is True

        # Should no longer be in main store
        assert get_memory("undo-test-1") is None

        # Should be in deleted store
        deleted = get_deleted_memory("undo-test-1")
        assert deleted is not None
        assert deleted["memory"].id == "undo-test-1"

    def test_soft_delete_records_timestamp(self):
        """Soft delete should record deletion timestamp"""
        memory = Memory(
            id="undo-test-2",
            text="Test memory",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        soft_delete_memory("undo-test-2")

        deleted = get_deleted_memory("undo-test-2")
        assert "deleted_at" in deleted
        assert deleted["deleted_at"] > 0  # Unix timestamp

    def test_soft_delete_nonexistent_returns_false(self):
        """Soft deleting nonexistent memory returns False"""
        result = soft_delete_memory("nonexistent-id")
        assert result is False


class TestUndo:
    """F024: Undo last action"""

    def test_undo_restores_memory(self):
        """T002-T003: Click Undo within 30 seconds - verify memory restored"""
        # Create and delete
        memory = Memory(
            id="undo-restore-1",
            text="Memory to restore",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)
        soft_delete_memory("undo-restore-1")

        # Undo immediately
        result = undo_delete("undo-restore-1")
        assert result is True

        # Memory should be restored
        restored = get_memory("undo-restore-1")
        assert restored is not None
        assert restored.text == "Memory to restore"

    def test_undo_removes_from_deleted_store(self):
        """After undo, memory should not be in deleted store"""
        memory = Memory(
            id="undo-remove-1",
            text="Test memory",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)
        soft_delete_memory("undo-remove-1")

        undo_delete("undo-remove-1")

        # Should no longer be in deleted store
        deleted = get_deleted_memory("undo-remove-1")
        assert deleted is None

    def test_undo_nonexistent_returns_false(self):
        """Undo on nonexistent deleted memory returns False"""
        result = undo_delete("never-deleted")
        assert result is False


class TestUndoTimeout:
    """Test the 30-second undo window"""

    def test_is_undo_available_within_window(self):
        """Undo should be available within 30 seconds"""
        memory = Memory(
            id="undo-window-1",
            text="Test memory",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)
        soft_delete_memory("undo-window-1")

        # Should be available immediately
        assert is_undo_available("undo-window-1") is True

    def test_undo_fails_after_timeout(self):
        """T005: Try Undo after 30 seconds - verify it fails gracefully"""
        from src.firestore_client import _deleted_store

        memory = Memory(
            id="undo-timeout-1",
            text="Test memory",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)
        soft_delete_memory("undo-timeout-1")

        # Manually backdate the deletion timestamp to simulate 31 seconds ago
        if "undo-timeout-1" in _deleted_store:
            _deleted_store["undo-timeout-1"]["deleted_at"] = time.time() - 31

        # Undo should fail
        result = undo_delete("undo-timeout-1")
        assert result is False

        # Memory should still be gone
        assert get_memory("undo-timeout-1") is None

    def test_is_undo_available_after_timeout(self):
        """is_undo_available returns False after 30 seconds"""
        from src.firestore_client import _deleted_store

        memory = Memory(
            id="undo-avail-1",
            text="Test memory",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)
        soft_delete_memory("undo-avail-1")

        # Backdate deletion
        if "undo-avail-1" in _deleted_store:
            _deleted_store["undo-avail-1"]["deleted_at"] = time.time() - 31

        assert is_undo_available("undo-avail-1") is False


class TestUndoIntegration:
    """Integration tests for undo workflow"""

    def test_delete_and_undo_workflow(self):
        """Complete delete → undo workflow"""
        # 1. Create memory
        memory = Memory(
            id="workflow-1",
            text="Important task",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={"people": ["John"]},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)
        assert get_memory("workflow-1") is not None

        # 2. Soft delete
        soft_delete_memory("workflow-1")
        assert get_memory("workflow-1") is None
        assert is_undo_available("workflow-1") is True

        # 3. Undo
        undo_delete("workflow-1")
        restored = get_memory("workflow-1")
        assert restored is not None
        assert restored.text == "Important task"
        assert restored.entities.get("people") == ["John"]

    def test_multiple_deletes_undo_individually(self):
        """Multiple deletions can be undone individually"""
        # Create two memories
        for i in range(2):
            memory = Memory(
                id=f"multi-{i}",
                text=f"Memory {i}",
                memory_type=MemoryType.NOTE,
                status=MemoryStatus.PENDING,
                confidence=0.90,
                entities={},
                created_at=f"2026-01-21T0{i}:00:00Z",
            )
            save_memory(memory)

        # Delete both
        soft_delete_memory("multi-0")
        soft_delete_memory("multi-1")

        # Undo only the second one
        undo_delete("multi-1")

        # First should still be deleted
        assert get_memory("multi-0") is None
        # Second should be restored
        assert get_memory("multi-1") is not None
