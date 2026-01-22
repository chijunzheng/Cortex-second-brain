"""
Tests for Performance Features (F053-F055)

These tests verify that the system meets performance requirements:
- F053: Capture latency under 3 seconds
- F054: Search latency under 8 seconds
- F055: Cold start under 10 seconds
"""

import time
import pytest
from src.agent import (
    Memory,
    MemoryType,
    MemoryStatus,
    classify,
    search,
    generate_response,
)
from src.firestore_client import save_memory, get_memory
from src.sheets_sync import append_to_master_index, log_action, get_logs_store


class TestCaptureLatency:
    """F053: Capture latency under 3 seconds"""

    def test_simple_text_capture_timing(self):
        """T001: Send simple text, measure response time"""
        start_time = time.time()

        # Perform classification (main work)
        result = classify("Buy groceries at the store")

        elapsed = time.time() - start_time
        assert elapsed < 3.0, f"Classification took {elapsed:.2f}s, should be < 3s"
        assert result is not None

    def test_capture_with_save(self):
        """T002: Verify full capture flow completes in < 3 seconds"""
        start_time = time.time()

        # Full capture flow: classify, create memory, save
        classification = classify("Buy groceries")
        memory = Memory(
            id="perf-test-capture",
            text="Buy groceries",
            memory_type=classification.memory_type,
            status=MemoryStatus.PENDING,
            confidence=classification.confidence,
            entities=classification.entities,
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)
        append_to_master_index(memory)
        response = generate_response(memory, action="Saved")

        elapsed = time.time() - start_time
        assert elapsed < 3.0, f"Full capture took {elapsed:.2f}s, should be < 3s"
        assert response is not None

    def test_latency_logged(self):
        """T003: Verify latency logged in _System_Logs"""
        start_time = time.time()

        # Perform action and log it
        classification = classify("Test logging")
        elapsed_ms = int((time.time() - start_time) * 1000)
        log_action(
            input_text="Test logging",
            action="Saved to Tasks",
            confidence=classification.confidence,
            latency_ms=elapsed_ms,
        )

        # Verify log entry
        logs = get_logs_store()
        assert len(logs) >= 1
        assert "Latency" in logs[-1]
        assert isinstance(logs[-1]["Latency"], int)


class TestSearchLatency:
    """F054: Search latency under 8 seconds"""

    def test_create_100_memories(self):
        """T001: Create 100 memories for search testing"""
        topics = [
            "groceries shopping",
            "dentist appointment",
            "car maintenance",
            "work meeting",
            "family dinner",
            "gym workout",
            "book reading",
            "garden project",
            "cooking recipe",
            "vacation planning",
        ]

        for i in range(100):
            topic = topics[i % len(topics)]
            memory = Memory(
                id=f"search-perf-{i}",
                text=f"Test memory {i} about {topic} and related activities",
                memory_type=MemoryType.NOTE,
                status=MemoryStatus.PENDING,
                confidence=0.95,
                entities={},
                created_at="2026-01-21T00:00:00Z",
            )
            save_memory(memory)

        # Verify all created
        from src.firestore_client import count_memories

        count = count_memories("search-perf-")
        assert count == 100

    def test_search_timing(self):
        """T002: Search for one, measure response time"""
        # Create test memories first
        topics = ["groceries", "dentist", "meeting"]
        for i in range(50):
            topic = topics[i % len(topics)]
            memory = Memory(
                id=f"search-time-{i}",
                text=f"Test memory {i} about {topic}",
                memory_type=MemoryType.NOTE,
                status=MemoryStatus.PENDING,
                confidence=0.95,
                entities={},
                created_at="2026-01-21T00:00:00Z",
            )
            save_memory(memory)

        start_time = time.time()

        # Perform search
        results = search("groceries shopping list", limit=10)

        elapsed = time.time() - start_time
        assert elapsed < 8.0, f"Search took {elapsed:.2f}s, should be < 8s"

    def test_search_under_8_seconds(self):
        """T003: Verify response received in < 8 seconds"""
        # Create 100 memories
        for i in range(100):
            memory = Memory(
                id=f"search-8s-{i}",
                text=f"Memory {i}: Various content about tasks and events",
                memory_type=MemoryType.NOTE,
                status=MemoryStatus.PENDING,
                confidence=0.95,
                entities={},
                created_at="2026-01-21T00:00:00Z",
            )
            save_memory(memory)

        # Time multiple searches
        search_queries = ["tasks", "events", "memory", "content", "various"]

        for query in search_queries:
            start_time = time.time()
            results = search(query, limit=10)
            elapsed = time.time() - start_time
            assert elapsed < 8.0, f"Search '{query}' took {elapsed:.2f}s"


class TestColdStart:
    """F055: Cold start optimization"""

    def test_first_operation_fast(self):
        """T001/T002: First request completes reasonably (simulated cold start)"""
        # In testing, we can't truly simulate Cloud Run cold start
        # but we can verify the code path executes quickly
        start_time = time.time()

        # Simulate first request after "cold start"
        classification = classify("Hello world")
        memory = Memory(
            id="cold-start-test",
            text="Hello world",
            memory_type=classification.memory_type,
            status=MemoryStatus.PENDING,
            confidence=classification.confidence,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)
        response = generate_response(memory, action="Saved")

        elapsed = time.time() - start_time
        # For mock store, this should be very fast
        # Real cold start test would need deployment to Cloud Run
        assert elapsed < 10.0, f"Cold start took {elapsed:.2f}s, should be < 10s"
        assert response is not None

    def test_cold_start_with_imports(self):
        """T003: Verify response in < 10 seconds even with imports"""
        # This tests that all imports are fast enough
        start_time = time.time()

        # Re-import modules to simulate cold start
        import importlib
        import src.agent
        import src.firestore_client
        import src.sheets_sync

        importlib.reload(src.sheets_sync)
        importlib.reload(src.firestore_client)
        # Note: Can't easily reload agent without circular import issues

        elapsed = time.time() - start_time
        assert elapsed < 5.0, f"Module reload took {elapsed:.2f}s"


class TestPerformanceBenchmarks:
    """Additional performance benchmarks"""

    def test_classification_batch(self):
        """Classify many items and verify average latency"""
        inputs = [
            "Buy milk",
            "Doctor appointment March 15",
            "Fridge has eggs",
            "John said budget approved",
            "Emma took first steps",
            "Kitchen renovation project",
            "What if we tried this?",
        ]

        total_time = 0.0
        for text in inputs:
            start = time.time()
            classify(text)
            total_time += time.time() - start

        avg_time = total_time / len(inputs)
        assert avg_time < 0.5, f"Average classification time {avg_time:.3f}s too high"

    def test_concurrent_saves(self):
        """Save many memories rapidly and verify consistency"""
        start_time = time.time()

        memories_to_save = 50
        for i in range(memories_to_save):
            memory = Memory(
                id=f"concurrent-{i}",
                text=f"Concurrent test {i}",
                memory_type=MemoryType.NOTE,
                status=MemoryStatus.PENDING,
                confidence=0.95,
                entities={},
                created_at="2026-01-21T00:00:00Z",
            )
            save_memory(memory)
            append_to_master_index(memory)

        elapsed = time.time() - start_time

        # Verify all saved
        from src.firestore_client import count_memories
        from src.sheets_sync import count_sheets_rows

        assert count_memories("concurrent-") == memories_to_save
        assert count_sheets_rows("concurrent-") == memories_to_save

        # Should complete in reasonable time
        assert elapsed < 5.0, f"50 saves took {elapsed:.2f}s"
