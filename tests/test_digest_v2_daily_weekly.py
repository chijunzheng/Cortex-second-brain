"""Tests for Digest v2 daily and weekly builders."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from src.cortex_agent import Memory, MemoryStatus, MemoryType, _memory_store
from src.services.cortex.digest_service import build_daily_digest, build_weekly_summary


_EST = timezone(timedelta(hours=-5))


def _save_memory(
    memory_id: str,
    text: str,
    memory_type: MemoryType,
    status: MemoryStatus,
    created_at: str,
    entities: dict | None = None,
    metadata: dict | None = None,
) -> None:
    memory = Memory(
        id=memory_id,
        text=text,
        memory_type=memory_type,
        status=status,
        confidence=0.95,
        entities=entities or {},
        created_at=created_at,
    )
    if metadata:
        memory.metadata = metadata
    _memory_store[memory_id] = memory


def test_daily_digest_v2_includes_required_sections_and_counts():
    now = datetime(2026, 2, 14, 8, 30, tzinfo=_EST)
    today = now.strftime("%Y-%m-%d")
    yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")

    _save_memory(
        "task-overdue",
        "Urgent: send quarter-end report",
        MemoryType.TASK,
        MemoryStatus.PENDING,
        now.isoformat(),
        entities={"due_date": yesterday},
        metadata={"priority": "Urgent"},
    )
    _save_memory(
        "task-today",
        "Prepare standup notes",
        MemoryType.TASK,
        MemoryStatus.PENDING,
        now.isoformat(),
        entities={"due_date": today},
        metadata={"priority": "High"},
    )
    _save_memory(
        "task-other",
        "Review design doc",
        MemoryType.TASK,
        MemoryStatus.PENDING,
        now.isoformat(),
        metadata={"priority": "Medium"},
    )
    _save_memory(
        "event-1",
        "Team sync at 10am",
        MemoryType.EVENT,
        MemoryStatus.PENDING,
        now.isoformat(),
        entities={"due_date": today},
    )

    with patch(
        "src.sheets_sync.get_upcoming_bills",
        return_value=[
            {
                "account": "CIBC Visa",
                "due_date": today,
                "amount_owing": "$120.00",
                "urgency": "DUE TODAY",
            }
        ],
    ):
        message, meta = build_daily_digest(chat_id=5240954069, now=now)

    assert "Daily Command Center" in message
    assert "Top Priorities" in message
    assert "Time Blocks" in message
    assert "Bills Due (7 days)" in message
    assert "Next Actions" in message
    assert "Strategic Prompts" in message
    assert "Quick Actions" in message
    assert "/tick T1 B1" in message
    assert len(message) <= 4096

    assert meta["overdue"] == 1
    assert meta["due_today"] == 1
    assert meta["bills_due"] == 1


def test_weekly_summary_v2_includes_required_sections():
    now = datetime(2026, 2, 14, 9, 0, tzinfo=_EST)

    _save_memory(
        "task-done-1",
        "Shipped sprint milestone",
        MemoryType.TASK,
        MemoryStatus.DONE,
        now.isoformat(),
        metadata={"domain": "Work"},
    )
    _save_memory(
        "task-pending-1",
        "Draft architecture memo",
        MemoryType.TASK,
        MemoryStatus.PENDING,
        now.isoformat(),
        entities={"due_date": (now + timedelta(days=3)).strftime("%Y-%m-%d")},
    )

    with (
        patch("src.sheets_sync.get_upcoming_bills", return_value=[]),
        patch("src.cortex_agent.get_productivity_insights", return_value={"insight": "Strong execution this week."}),
        patch("src.cortex_agent.get_budget_alerts", return_value=[]),
        patch("src.cortex_agent.get_habit_stats", return_value={"habits": {"workout": {"current_streak": 4}}}),
    ):
        message, meta = build_weekly_summary(chat_id=5240954069, now=now)

    assert "Weekly Summary" in message
    assert "Wins This Week" in message
    assert "Carry-Over Risk" in message
    assert "Scoreboard" in message
    assert "Think Forward" in message
    assert "Next Week Starter List" in message
    assert len(message) <= 4096

    assert meta["completed"] == 1
    assert meta["pending"] == 1


def test_daily_and_weekly_messages_are_telegram_safe_under_heavy_load():
    now = datetime(2026, 2, 14, 8, 30, tzinfo=_EST)
    today = now.strftime("%Y-%m-%d")

    for i in range(200):
        _save_memory(
            f"task-heavy-{i}",
            f"Task {i} - " + ("very long content " * 20),
            MemoryType.TASK,
            MemoryStatus.PENDING,
            now.isoformat(),
            entities={"due_date": today},
            metadata={"priority": "High" if i % 2 == 0 else "Medium"},
        )

    with patch(
        "src.sheets_sync.get_upcoming_bills",
        return_value=[
            {
                "account": f"Card {i}",
                "due_date": today,
                "amount_owing": "$250.00",
                "urgency": "DUE SOON",
            }
            for i in range(30)
        ],
    ):
        daily_message, _ = build_daily_digest(chat_id=5240954069, now=now)

    with (
        patch("src.sheets_sync.get_upcoming_bills", return_value=[]),
        patch("src.cortex_agent.get_productivity_insights", return_value={"insight": "Keep going."}),
        patch("src.cortex_agent.get_budget_alerts", return_value=[]),
        patch("src.cortex_agent.get_habit_stats", return_value={"habits": {}}),
    ):
        weekly_message, _ = build_weekly_summary(chat_id=5240954069, now=now)

    assert len(daily_message) <= 4096
    assert len(weekly_message) <= 4096


def test_daily_priorities_order_prefers_urgent_before_high_when_due_same_day():
    now = datetime(2026, 2, 14, 8, 30, tzinfo=_EST)
    today = now.strftime("%Y-%m-%d")

    _save_memory(
        "task-high",
        "Important roadmap writeup",
        MemoryType.TASK,
        MemoryStatus.PENDING,
        now.isoformat(),
        entities={"due_date": today},
        metadata={"priority": "High"},
    )
    _save_memory(
        "task-urgent",
        "Urgent production rollback",
        MemoryType.TASK,
        MemoryStatus.PENDING,
        now.isoformat(),
        entities={"due_date": today},
        metadata={"priority": "Urgent"},
    )

    with patch("src.sheets_sync.get_upcoming_bills", return_value=[]):
        message, _ = build_daily_digest(chat_id=5240954069, now=now)

    assert message.index("Urgent production rollback") < message.index("Important roadmap writeup")
