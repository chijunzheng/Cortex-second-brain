"""
Cloud Tasks helpers for async processing.
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Optional


def build_pdf_task_id(update_identity: str | None) -> Optional[str]:
    """Build a stable task id per Telegram PDF update event."""
    if not update_identity:
        return None

    digest = hashlib.sha256(update_identity.encode("utf-8")).hexdigest()[:32]
    return f"tgpdf-{digest}"


def enqueue_telegram_pdf_task(
    payload: dict,
    service_url: str,
    task_id: Optional[str] = None
) -> bool:
    """Enqueue a PDF processing task to Cloud Tasks."""
    queue = os.environ.get("CLOUD_TASKS_QUEUE", "")
    location = os.environ.get("CLOUD_TASKS_LOCATION", "")
    project = os.environ.get("PROJECT_ID", "")

    if not queue or not location or not project:
        print("[Tasks] Missing Cloud Tasks configuration, falling back to sync")
        return False

    if not service_url:
        print("[Tasks] Missing service URL for task target, falling back to sync")
        return False

    try:
        from google.cloud import tasks_v2
        from google.api_core.exceptions import AlreadyExists
    except Exception as e:
        print(f"[Tasks] Cloud Tasks client unavailable: {e}")
        return False

    client = tasks_v2.CloudTasksClient()
    parent = client.queue_path(project, location, queue)
    url = f"{service_url}/telegram/process_pdf"

    task = {
        "http_request": {
            "http_method": tasks_v2.HttpMethod.POST,
            "url": url,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps(payload).encode("utf-8"),
        }
    }

    service_account = os.environ.get("CLOUD_TASKS_SERVICE_ACCOUNT", "")
    if service_account:
        task["http_request"]["oidc_token"] = {"service_account_email": service_account}

    if task_id:
        task["name"] = client.task_path(project, location, queue, task_id)

    try:
        client.create_task(parent=parent, task=task)
        print(f"[Tasks] Enqueued PDF task: {url}")
        return True
    except AlreadyExists:
        print(f"[Tasks] Duplicate task ignored: {task_id}")
        return True
    except Exception as e:
        print(f"[Tasks] Error enqueuing task: {e}")
        return False
