"""
Cloud Storage Integration for Cortex

Handles uploading images, PDFs, and other media to Google Cloud Storage
for persistent storage and retrieval.

Architecture:
- Cloud Storage: Stores binary files (images, PDFs, voice notes)
- Firestore: References files via gcs_uri field
- Google Sheets: References files via Link column
"""

import os
import uuid
from datetime import datetime, timezone, timedelta
from typing import Optional

# EST timezone (UTC-5)
EST = timezone(timedelta(hours=-5))

# Check environment
_USE_PRODUCTION = os.environ.get("ENVIRONMENT", "development").lower() == "production"
_PROJECT_ID = os.environ.get("PROJECT_ID", "")
_BUCKET_NAME = os.environ.get("CORTEX_BUCKET_NAME", f"{_PROJECT_ID}-cortex-media")

# Lazy-loaded storage client
_storage_client = None

# In-memory store for development/testing
_storage_store: dict[str, dict] = {}


class StorageError(Exception):
    """Exception raised when Cloud Storage operation fails."""
    pass


def _get_storage_client():
    """
    Get or create the Google Cloud Storage client.

    Uses Application Default Credentials (ADC) which work automatically
    on Cloud Run with the compute service account.
    """
    global _storage_client

    if _storage_client is None and _USE_PRODUCTION:
        from google.cloud import storage
        _storage_client = storage.Client(project=_PROJECT_ID)

    return _storage_client


def _ensure_bucket_exists():
    """Ensure the storage bucket exists, create if it doesn't."""
    if not _USE_PRODUCTION:
        return True

    client = _get_storage_client()
    if not client:
        return False

    try:
        bucket = client.bucket(_BUCKET_NAME)
        if not bucket.exists():
            # Create bucket in us-central1 to match Cloud Run
            bucket = client.create_bucket(_BUCKET_NAME, location="us-central1")
            print(f"[Storage] Created bucket: {_BUCKET_NAME}")
        return True
    except Exception as e:
        print(f"[Storage] Bucket check error: {e}")
        return False


def upload_file(
    file_bytes: bytes,
    filename: str,
    content_type: str,
    user_id: str = "default"
) -> Optional[str]:
    """
    Upload a file to Cloud Storage.

    Args:
        file_bytes: The raw file content as bytes
        filename: Original filename (used for extension)
        content_type: MIME type (e.g., 'image/jpeg', 'application/pdf')
        user_id: User identifier for organizing files

    Returns:
        GCS URI (gs://bucket/path) or None if upload failed
    """
    if not file_bytes:
        print("[Storage] Error: Empty file bytes")
        return None

    # Generate unique filename with timestamp
    timestamp = datetime.now(EST).strftime("%Y%m%d_%H%M%S")
    unique_id = str(uuid.uuid4())[:8]

    # Preserve file extension
    ext = ""
    if "." in filename:
        ext = "." + filename.rsplit(".", 1)[-1].lower()
    elif content_type == "image/jpeg":
        ext = ".jpg"
    elif content_type == "image/png":
        ext = ".png"
    elif content_type == "application/pdf":
        ext = ".pdf"

    # Build the storage path: user_id/YYYYMMDD/timestamp_uuid.ext
    date_folder = datetime.now(EST).strftime("%Y%m%d")
    blob_name = f"{user_id}/{date_folder}/{timestamp}_{unique_id}{ext}"

    if not _USE_PRODUCTION:
        # In-memory storage for development
        gcs_uri = f"gs://{_BUCKET_NAME}/{blob_name}"
        _storage_store[gcs_uri] = {
            "bytes": file_bytes,
            "content_type": content_type,
            "filename": filename,
            "created_at": datetime.now(EST).isoformat()
        }
        print(f"[Storage] Dev stored: {gcs_uri}")
        return gcs_uri

    # Production: Upload to GCS
    try:
        _ensure_bucket_exists()
        client = _get_storage_client()
        if not client:
            raise StorageError("Storage client not available")

        bucket = client.bucket(_BUCKET_NAME)
        blob = bucket.blob(blob_name)

        blob.upload_from_string(
            file_bytes,
            content_type=content_type
        )

        gcs_uri = f"gs://{_BUCKET_NAME}/{blob_name}"
        print(f"[Storage] Uploaded: {gcs_uri}")
        return gcs_uri

    except Exception as e:
        print(f"[Storage] Upload error: {e}")
        return None


def download_file(gcs_uri: str) -> Optional[bytes]:
    """
    Download a file from Cloud Storage.

    Args:
        gcs_uri: The GCS URI (gs://bucket/path)

    Returns:
        File bytes or None if download failed
    """
    if not gcs_uri or not gcs_uri.startswith("gs://"):
        print(f"[Storage] Invalid GCS URI: {gcs_uri}")
        return None

    if not _USE_PRODUCTION:
        # Return from in-memory store
        stored = _storage_store.get(gcs_uri)
        if stored:
            return stored["bytes"]
        print(f"[Storage] Dev file not found: {gcs_uri}")
        return None

    # Production: Download from GCS
    try:
        client = _get_storage_client()
        if not client:
            raise StorageError("Storage client not available")

        # Parse URI: gs://bucket/path -> bucket, path
        path = gcs_uri[5:]  # Remove "gs://"
        bucket_name, blob_name = path.split("/", 1)

        bucket = client.bucket(bucket_name)
        blob = bucket.blob(blob_name)

        return blob.download_as_bytes()

    except Exception as e:
        print(f"[Storage] Download error: {e}")
        return None


def delete_file(gcs_uri: str) -> bool:
    """
    Delete a file from Cloud Storage.

    Args:
        gcs_uri: The GCS URI (gs://bucket/path)

    Returns:
        True if deleted, False otherwise
    """
    if not gcs_uri or not gcs_uri.startswith("gs://"):
        return False

    if not _USE_PRODUCTION:
        # Remove from in-memory store
        if gcs_uri in _storage_store:
            del _storage_store[gcs_uri]
            return True
        return False

    # Production: Delete from GCS
    try:
        client = _get_storage_client()
        if not client:
            return False

        path = gcs_uri[5:]  # Remove "gs://"
        bucket_name, blob_name = path.split("/", 1)

        bucket = client.bucket(bucket_name)
        blob = bucket.blob(blob_name)
        blob.delete()

        print(f"[Storage] Deleted: {gcs_uri}")
        return True

    except Exception as e:
        print(f"[Storage] Delete error: {e}")
        return False


def get_public_url(gcs_uri: str) -> Optional[str]:
    """
    Get a public URL for a GCS file (if bucket is public).

    For private buckets, this returns a signed URL valid for 1 hour.

    Args:
        gcs_uri: The GCS URI (gs://bucket/path)

    Returns:
        Public URL or None
    """
    if not gcs_uri or not gcs_uri.startswith("gs://"):
        return None

    if not _USE_PRODUCTION:
        # Return a fake URL for development
        return gcs_uri.replace("gs://", "https://storage.googleapis.com/")

    try:
        client = _get_storage_client()
        if not client:
            return None

        path = gcs_uri[5:]  # Remove "gs://"
        bucket_name, blob_name = path.split("/", 1)

        bucket = client.bucket(bucket_name)
        blob = bucket.blob(blob_name)

        # Generate signed URL valid for 1 hour
        from datetime import timedelta
        url = blob.generate_signed_url(
            version="v4",
            expiration=timedelta(hours=1),
            method="GET"
        )
        return url

    except Exception as e:
        print(f"[Storage] URL generation error: {e}")
        # Fallback to public URL pattern
        return gcs_uri.replace("gs://", "https://storage.googleapis.com/")


def get_file_info(gcs_uri: str) -> Optional[dict]:
    """
    Get metadata about a stored file.

    Args:
        gcs_uri: The GCS URI (gs://bucket/path)

    Returns:
        Dict with size, content_type, created_at, or None
    """
    if not gcs_uri or not gcs_uri.startswith("gs://"):
        return None

    if not _USE_PRODUCTION:
        stored = _storage_store.get(gcs_uri)
        if stored:
            return {
                "size": len(stored["bytes"]),
                "content_type": stored["content_type"],
                "created_at": stored["created_at"]
            }
        return None

    try:
        client = _get_storage_client()
        if not client:
            return None

        path = gcs_uri[5:]
        bucket_name, blob_name = path.split("/", 1)

        bucket = client.bucket(bucket_name)
        blob = bucket.blob(blob_name)
        blob.reload()

        return {
            "size": blob.size,
            "content_type": blob.content_type,
            "created_at": blob.time_created.isoformat() if blob.time_created else None
        }

    except Exception as e:
        print(f"[Storage] Info error: {e}")
        return None


# =============================================================================
# Test Utilities
# =============================================================================

def clear_storage_store() -> None:
    """Clear the in-memory storage store (for testing)."""
    global _storage_store
    _storage_store = {}


def get_storage_store() -> dict:
    """Get the in-memory storage store (for testing)."""
    return _storage_store


def count_stored_files(user_id: str = None) -> int:
    """Count stored files, optionally filtered by user_id."""
    if user_id is None:
        return len(_storage_store)
    return sum(1 for uri in _storage_store if f"/{user_id}/" in uri)
