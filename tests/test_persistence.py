"""
Tests for Persistence Features (F048-F049)

These tests verify that data persists correctly and stays in sync.
"""

import pytest
import time
from src.agent import Memory, MemoryType, MemoryStatus
from src.firestore_client import (
    save_memory,
    get_memory,
    count_memories,
    get_all_memory_ids,
)
from src.sheets_sync import (
    append_to_master_index,
    count_sheets_rows,
    get_all_sheet_ids,
)


class TestDataPersistence:
    """F048: Data persists after refresh"""

    def test_create_unique_memory(self):
        """T001: Create unique memory 'TEST_PERSIST_12345'"""
        memory = Memory(
            id="persist-test-12345",
            text="TEST_PERSIST_12345",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        memory_id = save_memory(memory)
        assert memory_id == "persist-test-12345"

    def test_find_after_delay(self):
        """T002: Wait, search for it - verify found"""
        # Create memory first (tests are isolated)
        memory = Memory(
            id="persist-test-12345",
            text="TEST_PERSIST_12345",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        time.sleep(0.1)  # Brief delay to simulate async
        result = get_memory("persist-test-12345")
        assert result is not None
        assert result.text == "TEST_PERSIST_12345"

    def test_data_matches_firestore(self):
        """T004: Verify data in Firestore matches"""
        # Create memory first
        memory = Memory(
            id="persist-test-12345",
            text="TEST_PERSIST_12345",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        result = get_memory("persist-test-12345")
        assert result.text == "TEST_PERSIST_12345"
        assert result.memory_type == MemoryType.NOTE


class TestDataSync:
    """F049: Firestore and Sheets stay in sync"""

    def test_create_multiple_rapidly(self):
        """T001: Create 10 memories rapidly"""
        for i in range(10):
            memory = Memory(
                id=f"sync-test-{i}",
                text=f"Test memory {i}",
                memory_type=MemoryType.NOTE,
                status=MemoryStatus.PENDING,
                confidence=0.95,
                entities={},
                created_at="2026-01-21T00:00:00Z",
            )
            save_memory(memory)
            append_to_master_index(memory)

        # Verify all created
        assert count_memories("sync-test-") == 10

    def test_verify_firestore_count(self):
        """T003: Verify Firestore has 10 documents"""
        # Create 10 memories
        for i in range(10):
            memory = Memory(
                id=f"sync-test-{i}",
                text=f"Test memory {i}",
                memory_type=MemoryType.NOTE,
                status=MemoryStatus.PENDING,
                confidence=0.95,
                entities={},
                created_at="2026-01-21T00:00:00Z",
            )
            save_memory(memory)

        # Verify count
        count = count_memories("sync-test-")
        assert count == 10

    def test_verify_sheets_count(self):
        """T004: Verify Sheets has 10 rows"""
        # Create 10 memories and add to sheets
        for i in range(10):
            memory = Memory(
                id=f"sync-test-{i}",
                text=f"Test memory {i}",
                memory_type=MemoryType.NOTE,
                status=MemoryStatus.PENDING,
                confidence=0.95,
                entities={},
                created_at="2026-01-21T00:00:00Z",
            )
            save_memory(memory)
            append_to_master_index(memory)

        # Verify count
        count = count_sheets_rows("sync-test-")
        assert count == 10

    def test_ids_match(self):
        """T005: Verify IDs match between systems"""
        # Create 10 memories in both systems
        for i in range(10):
            memory = Memory(
                id=f"sync-test-{i}",
                text=f"Test memory {i}",
                memory_type=MemoryType.NOTE,
                status=MemoryStatus.PENDING,
                confidence=0.95,
                entities={},
                created_at="2026-01-21T00:00:00Z",
            )
            save_memory(memory)
            append_to_master_index(memory)

        # Get IDs from both systems
        firestore_ids = set(get_all_memory_ids("sync-test-"))
        sheets_ids = set(get_all_sheet_ids("sync-test-"))

        # Verify they match
        assert firestore_ids == sheets_ids
        assert len(firestore_ids) == 10
