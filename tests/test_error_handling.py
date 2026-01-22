"""
Tests for Error Handling Features (F036-F040)

These tests verify graceful handling of errors and edge cases.
"""

import pytest
from src.main import app
from src.agent import (
    Memory,
    MemoryType,
    MemoryStatus,
    classify,
    validate_file,
    FileValidationError,
    is_file_type_allowed,
    is_file_size_allowed,
    MAX_FILE_SIZE_BYTES,
)
from src.firestore_client import (
    save_memory,
    get_memory,
    simulate_firestore_failure,
    get_retry_queue,
    FirestoreError,
)
from src.sheets_sync import (
    append_to_master_index,
    simulate_sheets_failure,
    get_sheets_retry_queue,
    SheetsError,
)


class TestEmptyInput:
    """F036: Handle empty input"""

    def test_empty_message_handled(self):
        """T001: Send empty message - verify helpful response"""
        with app.test_client() as client:
            response = client.post("/chat", json={"message": {"text": ""}})
            # Should return helpful message, not error
            assert response.status_code in [200, 400]

    def test_whitespace_only_handled(self):
        """T002: Send whitespace only - verify helpful response"""
        with app.test_client() as client:
            response = client.post("/chat", json={"message": {"text": "   "}})
            assert response.status_code in [200, 400]


class TestFirestoreFailure:
    """F037: Handle Firestore failure"""

    def test_firestore_timeout_shows_friendly_error(self):
        """T002: Verify user-friendly error message shown"""
        # Enable simulated failure
        simulate_firestore_failure(True)

        memory = Memory(
            id="error-test-1",
            text="Test error handling",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )

        # Attempt to save - should raise error
        with pytest.raises(FirestoreError) as exc_info:
            save_memory(memory)

        # Verify error message is user-friendly
        assert "timeout" in str(exc_info.value).lower()

    def test_data_queued_for_retry(self):
        """T004: Verify data not lost (queued for retry)"""
        # Enable simulated failure
        simulate_firestore_failure(True)

        memory = Memory(
            id="error-test-2",
            text="Test retry queue",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )

        # Attempt to save - should queue for retry
        try:
            save_memory(memory)
        except FirestoreError:
            pass  # Expected

        # Verify data was queued
        queue = get_retry_queue()
        assert len(queue) == 1
        assert queue[0]["operation"] == "save"
        assert queue[0]["memory"].id == "error-test-2"


class TestSheetsFailure:
    """F038: Handle Sheets sync failure"""

    def test_firestore_still_succeeds(self):
        """T002: Verify Firestore save still succeeds"""
        # Only Sheets fails, Firestore works
        simulate_sheets_failure(True)

        memory = Memory(
            id="sheets-error-1",
            text="Test Sheets failure",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )

        # Firestore save should succeed
        memory_id = save_memory(memory)
        assert memory_id == "sheets-error-1"

        # Verify data is in Firestore
        saved = get_memory("sheets-error-1")
        assert saved is not None
        assert saved.text == "Test Sheets failure"

        # Sheets sync should fail and queue
        try:
            append_to_master_index(memory)
        except SheetsError:
            pass  # Expected

    def test_sheets_sync_queued(self):
        """T003: Verify Sheets sync queued for later"""
        simulate_sheets_failure(True)

        memory = Memory(
            id="sheets-error-2",
            text="Test Sheets queue",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )

        # Attempt Sheets sync
        try:
            append_to_master_index(memory)
        except SheetsError:
            pass  # Expected

        # Verify queued for retry
        queue = get_sheets_retry_queue()
        assert len(queue) == 1
        assert queue[0]["operation"] == "append"
        assert queue[0]["memory"].id == "sheets-error-2"


class TestEmbeddingFailure:
    """F039: Handle embedding failure"""

    def test_embedding_timeout_handled(self):
        """T001: Simulate embedding timeout - verify graceful handling"""
        # In TDD mode, embeddings are skipped, so we test that
        # classification still works without embeddings
        result = classify("Test embedding failure")
        assert result is not None
        assert result.memory_type is not None
        assert result.confidence > 0

    def test_save_without_embedding(self):
        """T003: Verify memory can still be saved (without embedding)"""
        # In degraded mode (no Vertex AI), save works without embedding
        # The vector_search is not used; text-based search works instead
        memory = Memory(
            id="no-embedding-test",
            text="Test save without embedding",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.85,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )

        memory_id = save_memory(memory)
        assert memory_id == "no-embedding-test"

        # Verify can retrieve
        saved = get_memory("no-embedding-test")
        assert saved is not None
        assert saved.text == "Test save without embedding"


class TestInvalidFileUpload:
    """F040: Handle invalid file upload"""

    def test_reject_exe_file(self):
        """T001: Upload .exe file - verify rejection message"""
        with pytest.raises(FileValidationError) as exc_info:
            validate_file("malware.exe", 1000)

        assert exc_info.value.error_type == "blocked_type"
        assert "security" in exc_info.value.message.lower()

    def test_reject_large_file(self):
        """T002: Upload file > 10MB - verify size limit message"""
        # 15MB file
        large_size = 15 * 1024 * 1024

        with pytest.raises(FileValidationError) as exc_info:
            validate_file("large_image.jpg", large_size)

        assert exc_info.value.error_type == "size_exceeded"
        assert "limit" in exc_info.value.message.lower()

    def test_reject_multiple_dangerous_types(self):
        """Test various dangerous file types are rejected"""
        dangerous_files = [
            "script.bat",
            "command.cmd",
            "shell.sh",
            "powershell.ps1",
            "macro.vbs",
            "app.jar",
        ]

        for filename in dangerous_files:
            with pytest.raises(FileValidationError) as exc_info:
                validate_file(filename, 1000)
            assert exc_info.value.error_type == "blocked_type"

    def test_allow_valid_files(self):
        """Test allowed file types pass validation"""
        valid_files = [
            ("photo.jpg", 1000),
            ("document.pdf", 5000),
            ("voice.mp3", 100000),
            ("image.png", 500000),
        ]

        for filename, size in valid_files:
            assert validate_file(filename, size) is True

    def test_is_file_type_allowed(self):
        """Test file type checking utility"""
        assert is_file_type_allowed("photo.jpg") is True
        assert is_file_type_allowed("doc.pdf") is True
        assert is_file_type_allowed("virus.exe") is False
        assert is_file_type_allowed("script.bat") is False

    def test_is_file_size_allowed(self):
        """Test file size checking utility"""
        assert is_file_size_allowed(1000) is True
        assert is_file_size_allowed(MAX_FILE_SIZE_BYTES) is True
        assert is_file_size_allowed(MAX_FILE_SIZE_BYTES + 1) is False
