"""Task reminder service extracted from cortex_agent."""

from datetime import datetime, timedelta
from typing import Optional

from ... import cortex_agent as _agent

EST = _agent.EST
_USE_PRODUCTION = _agent._USE_PRODUCTION
_get_firestore_client = _agent._get_firestore_client
_COLLECTION_NAME = _agent._COLLECTION_NAME
MemoryType = _agent.MemoryType
MemoryStatus = _agent.MemoryStatus
_memory_store = _agent._memory_store


def _parse_date_string(date_str: str) -> Optional[datetime]:
    """
    Parse a date string into a datetime object.

    Handles various formats:
    - ISO format: 2025-01-23
    - With time: 2025-01-23 10:00
    - Natural language stored as normalized dates

    Args:
        date_str: The date string to parse

    Returns:
        datetime object or None if parsing fails
    """
    if not date_str:
        return None

    # Common date formats to try
    formats = [
        "%Y-%m-%d",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M:%S %Z",
        "%m/%d/%Y",
        "%m/%d/%y",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(date_str.strip(), fmt)
        except ValueError:
            continue

    # Try to extract just the date portion if there's extra text
    import re
    date_match = re.search(r'\d{4}-\d{2}-\d{2}', date_str)
    if date_match:
        try:
            return datetime.strptime(date_match.group(), "%Y-%m-%d")
        except ValueError:
            pass

    return None

def _get_tasks_needing_reminders() -> dict:
    """
    Query Firestore for tasks that need reminders.

    Returns tasks in three categories:
    - due_today: Tasks with due_date matching today
    - due_tomorrow: Tasks with due_date matching tomorrow
    - pending_long: Tasks pending > 7 days with no due_date

    Returns:
        dict with keys: due_today, due_tomorrow, pending_long, error (if any)
    """
    result = {
        "due_today": [],
        "due_tomorrow": [],
        "pending_long": [],
        "error": None
    }

    # Get current date in EST
    now = datetime.now(EST)
    today = now.date()
    tomorrow = today + timedelta(days=1)
    seven_days_ago = now - timedelta(days=7)

    print(f"[Reminders] Checking tasks - Today: {today}, Tomorrow: {tomorrow}")

    if _USE_PRODUCTION:
        try:
            client = _get_firestore_client()
            if not client:
                result["error"] = "Could not get Firestore client"
                return result

            # Query all pending tasks
            query = client.collection(_COLLECTION_NAME).where(
                "memory_type", "==", MemoryType.TASK.value
            ).where(
                "status", "==", MemoryStatus.PENDING.value
            )

            docs = query.stream()

            for doc in docs:
                data = doc.to_dict()
                task_id = data.get("id", doc.id)
                task_text = data.get("text", "")
                entities = data.get("entities", {})
                created_at_str = data.get("created_at", "")

                # Get due_date from entities
                due_date_str = entities.get("due_date", "")

                # Also check metadata.due_date if present
                metadata = data.get("metadata", {})
                if not due_date_str and isinstance(metadata, dict):
                    due_date_str = metadata.get("due_date", "")

                task_info = {
                    "id": task_id,
                    "text": task_text[:100] + "..." if len(task_text) > 100 else task_text,
                    "due_date": due_date_str,
                    "created_at": created_at_str,
                }

                if due_date_str:
                    # Parse the due date
                    due_date = _parse_date_string(due_date_str)
                    if due_date:
                        due_date_only = due_date.date()

                        if due_date_only == today:
                            result["due_today"].append(task_info)
                            print(f"[Reminders] Due today: {task_text[:50]}")
                        elif due_date_only == tomorrow:
                            result["due_tomorrow"].append(task_info)
                            print(f"[Reminders] Due tomorrow: {task_text[:50]}")
                else:
                    # No due date - check if pending for > 7 days
                    created_at = _parse_date_string(created_at_str)
                    if created_at:
                        # Make created_at timezone-aware for comparison
                        if created_at.tzinfo is None:
                            created_at = created_at.replace(tzinfo=EST)

                        if created_at < seven_days_ago:
                            days_pending = (now - created_at).days
                            task_info["days_pending"] = days_pending
                            result["pending_long"].append(task_info)
                            print(f"[Reminders] Pending {days_pending} days: {task_text[:50]}")

            print(f"[Reminders] Found - Today: {len(result['due_today'])}, "
                  f"Tomorrow: {len(result['due_tomorrow'])}, "
                  f"Pending long: {len(result['pending_long'])}")

        except Exception as e:
            print(f"[Reminders] Error querying tasks: {e}")
            import traceback
            traceback.print_exc()
            result["error"] = str(e)

    else:
        # Development mode - use in-memory store
        for memory in _memory_store.values():
            if memory.memory_type != MemoryType.TASK:
                continue
            if memory.status != MemoryStatus.PENDING:
                continue

            task_info = {
                "id": memory.id,
                "text": memory.text[:100] + "..." if len(memory.text) > 100 else memory.text,
                "due_date": memory.entities.get("due_date", ""),
                "created_at": memory.created_at,
            }

            due_date_str = memory.entities.get("due_date", "")

            if due_date_str:
                due_date = _parse_date_string(due_date_str)
                if due_date:
                    due_date_only = due_date.date()
                    if due_date_only == today:
                        result["due_today"].append(task_info)
                    elif due_date_only == tomorrow:
                        result["due_tomorrow"].append(task_info)
            else:
                created_at = _parse_date_string(memory.created_at)
                if created_at:
                    if created_at.tzinfo is None:
                        created_at = created_at.replace(tzinfo=EST)
                    if created_at < seven_days_ago:
                        days_pending = (now - created_at).days
                        task_info["days_pending"] = days_pending
                        result["pending_long"].append(task_info)

    return result

def _format_reminder_message(tasks: dict) -> Optional[str]:
    """
    Format task reminders into a single Telegram message.

    Args:
        tasks: Dict with due_today, due_tomorrow, pending_long lists

    Returns:
        Formatted message string, or None if no reminders needed
    """
    due_today = tasks.get("due_today", [])
    due_tomorrow = tasks.get("due_tomorrow", [])
    pending_long = tasks.get("pending_long", [])

    # Don't send if nothing to remind
    if not due_today and not due_tomorrow and not pending_long:
        return None

    lines = ["Task Reminder", ""]

    # Due tomorrow (less urgent, show first)
    if due_tomorrow:
        lines.append("Due Tomorrow:")
        for task in due_tomorrow[:10]:  # Limit to 10
            lines.append(f"  {task['text']}")
        if len(due_tomorrow) > 10:
            lines.append(f"  ... and {len(due_tomorrow) - 10} more")
        lines.append("")

    # Due today (urgent!)
    if due_today:
        lines.append("Due Today:")
        for task in due_today[:10]:
            lines.append(f"  {task['text']}")
        if len(due_today) > 10:
            lines.append(f"  ... and {len(due_today) - 10} more")
        lines.append("")

    # Pending long (gentle nudge)
    if pending_long:
        lines.append("Pending (needs attention):")
        # Sort by days pending, oldest first
        pending_sorted = sorted(pending_long, key=lambda x: x.get("days_pending", 0), reverse=True)
        for task in pending_sorted[:5]:  # Limit to 5
            days = task.get("days_pending", 7)
            lines.append(f"  {task['text']} (pending {days} days)")
        if len(pending_long) > 5:
            lines.append(f"  ... and {len(pending_long) - 5} more")

    return "\n".join(lines)

def _send_task_reminders(chat_id: int) -> dict:
    """
    Check for tasks needing reminders and send via Telegram.

    Args:
        chat_id: Telegram chat ID to send reminders to

    Returns:
        dict with status, counts, and any errors
    """
    from ...telegram_bot import send_message

    print(f"[Reminders] Checking and sending reminders to chat {chat_id}")

    # Get tasks needing reminders
    tasks = _get_tasks_needing_reminders()

    if tasks.get("error"):
        return {
            "status": "error",
            "error": tasks["error"],
            "sent": False
        }

    # Format the message
    message = _format_reminder_message(tasks)

    if not message:
        print("[Reminders] No tasks need reminders")
        return {
            "status": "no_reminders",
            "due_today": 0,
            "due_tomorrow": 0,
            "pending_long": 0,
            "sent": False
        }

    # Send via Telegram
    try:
        send_message(chat_id, message)
        print(f"[Reminders] Sent reminder message to {chat_id}")

        return {
            "status": "sent",
            "due_today": len(tasks.get("due_today", [])),
            "due_tomorrow": len(tasks.get("due_tomorrow", [])),
            "pending_long": len(tasks.get("pending_long", [])),
            "sent": True
        }
    except Exception as e:
        print(f"[Reminders] Failed to send message: {e}")
        return {
            "status": "send_error",
            "error": str(e),
            "sent": False
        }
