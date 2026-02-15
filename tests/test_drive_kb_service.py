"""Tests for Drive KB sync/search pipeline."""

from src.services.cortex.drive_kb_service import (
    clear_drive_kb_stores,
    get_drive_file_excerpt,
    get_drive_sync_state,
    search_drive_knowledge,
    set_mock_drive_files,
    sync_drive_knowledge,
)


def test_sync_filters_unsupported_and_indexes_chunks():
    clear_drive_kb_stores()

    set_mock_drive_files(
        "u1",
        [
            {
                "id": "doc1",
                "name": "Project Notes",
                "mimeType": "application/vnd.google-apps.document",
                "modifiedTime": "2026-02-15T00:00:00Z",
                "webViewLink": "https://drive.google.com/file/d/doc1/view",
                "text": "alpha beta gamma",
            },
            {
                "id": "bin1",
                "name": "archive.zip",
                "mimeType": "application/zip",
                "modifiedTime": "2026-02-15T00:00:01Z",
                "webViewLink": "https://drive.google.com/file/d/bin1/view",
                "text": "should be ignored",
            },
            {
                "id": "txt1",
                "name": "todo.md",
                "mimeType": "application/octet-stream",
                "modifiedTime": "2026-02-15T00:00:02Z",
                "webViewLink": "https://drive.google.com/file/d/txt1/view",
                "text": "roadmap milestone beta",
            },
            {
                "id": "doc2",
                "name": "Trashed Doc",
                "mimeType": "application/vnd.google-apps.document",
                "modifiedTime": "2026-02-15T00:00:03Z",
                "webViewLink": "https://drive.google.com/file/d/doc2/view",
                "trashed": True,
                "text": "should not sync when include_trashed is false",
            },
        ],
    )

    result = sync_drive_knowledge("u1", include_trashed=False)

    assert result["ok"] is True
    assert result["synced_files"] == 2
    assert result["synced_chunks"] >= 2

    sync_state = get_drive_sync_state("u1")
    assert sync_state["last_sync_count_files"] == 2
    assert sync_state["last_sync_at"]


def test_search_returns_citations_and_excerpts():
    clear_drive_kb_stores()

    set_mock_drive_files(
        "u2",
        [
            {
                "id": "doc1",
                "name": "Knowledge",
                "mimeType": "application/vnd.google-apps.document",
                "modifiedTime": "2026-02-15T00:00:00Z",
                "webViewLink": "https://drive.google.com/file/d/doc1/view",
                "text": "machine learning notes and project roadmap",
            }
        ],
    )
    sync_drive_knowledge("u2")

    search = search_drive_knowledge("u2", "roadmap")

    assert search["ok"] is True
    assert search["count"] >= 1
    top = search["results"][0]
    assert top["file_name"] == "Knowledge"
    assert "drive.google.com" in top["webViewLink"]
    assert "roadmap" in top["excerpt"].lower()

    excerpt = get_drive_file_excerpt("u2", "doc1")
    assert excerpt["ok"] is True
    assert "machine learning" in excerpt["excerpt"].lower()
