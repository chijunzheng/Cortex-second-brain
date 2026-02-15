"""Digest v2 message composition and adaptive check-in helpers."""

from __future__ import annotations

import os
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from .digest_action_service import build_bill_target_id, issue_digest_codes


_EST = timezone(timedelta(hours=-5))
_TELEGRAM_MAX_LENGTH = 4096
_CHECKIN_DAILY_WEEKDAY_MAX = 2

# Dev/test in-memory check-in tracking.
# chat_id -> list[dict(sent_at, day_key, idempotency_key)]
_checkin_history: dict[str, list[dict[str, str]]] = {}


def _now_est() -> datetime:
    return datetime.now(_EST)


def _normalize_due_date(value: Any, now: datetime) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""

    lower = text.lower()
    if lower == "today":
        return now.strftime("%Y-%m-%d")
    if lower == "tomorrow":
        return (now + timedelta(days=1)).strftime("%Y-%m-%d")

    m = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
    if m:
        return m.group(1)

    return ""


def _extract_due_date(item: dict[str, Any], now: datetime) -> str:
    due_date = _normalize_due_date(item.get("due_date"), now)
    if due_date:
        return due_date

    entities = item.get("entities", {})
    if not isinstance(entities, dict):
        return ""

    due_date = _normalize_due_date(entities.get("due_date"), now)
    if due_date:
        return due_date

    dates = entities.get("dates", [])
    if isinstance(dates, list):
        for entry in dates:
            if isinstance(entry, dict):
                due_date = _normalize_due_date(entry.get("normalized"), now)
                if due_date:
                    return due_date
                due_date = _normalize_due_date(entry.get("raw"), now)
                if due_date:
                    return due_date
            else:
                due_date = _normalize_due_date(entry, now)
                if due_date:
                    return due_date

    return ""


def _extract_event_time(event: dict[str, Any]) -> Optional[dict[str, int]]:
    text = f"{event.get('text', '')} {event.get('summary', '')}".lower()

    patterns = [
        r"(\d{1,2}):(\d{2})\s*(am|pm)",
        r"(\d{1,2})\s*(am|pm)",
        r"(\d{1,2}):(\d{2})",
        r"at\s+(\d{1,2})\b",
    ]

    for pattern in patterns:
        m = re.search(pattern, text)
        if not m:
            continue

        groups = m.groups()
        hour = int(groups[0])
        minute = 0
        am_pm = None

        if len(groups) >= 2 and groups[1] and groups[1].isdigit():
            minute = int(groups[1])
            am_pm = groups[2] if len(groups) > 2 else None
        elif len(groups) >= 2 and groups[1] in ("am", "pm"):
            am_pm = groups[1]

        if am_pm == "pm" and hour < 12:
            hour += 12
        elif am_pm == "am" and hour == 12:
            hour = 0

        return {"hour": hour, "minute": minute}

    entities = event.get("entities", {})
    if isinstance(entities, dict):
        dates = entities.get("dates", [])
        if isinstance(dates, list):
            for entry in dates:
                if not isinstance(entry, dict):
                    continue
                normalized = str(entry.get("normalized", ""))
                if "T" not in normalized:
                    continue
                time_part = normalized.split("T", 1)[1]
                m = re.match(r"(\d{2}):(\d{2})", time_part)
                if not m:
                    continue
                return {"hour": int(m.group(1)), "minute": int(m.group(2))}

    return None


def _format_time(time_info: dict[str, int]) -> str:
    hour = int(time_info.get("hour", 12))
    minute = int(time_info.get("minute", 0))

    am_pm = "AM" if hour < 12 else "PM"
    display_hour = hour if hour <= 12 else hour - 12
    if display_hour == 0:
        display_hour = 12

    if minute > 0:
        return f"{display_hour}:{minute:02d} {am_pm}"
    return f"{display_hour}:00 {am_pm}"


def _get_task_priority(task: dict[str, Any]) -> str:
    metadata = task.get("metadata", {})
    if isinstance(metadata, dict):
        raw = metadata.get("priority")
        if isinstance(raw, str) and raw in {"Urgent", "High", "Medium", "Low"}:
            return raw

    entities = task.get("entities", {})
    if isinstance(entities, dict):
        raw = entities.get("priority")
        if isinstance(raw, str) and raw in {"Urgent", "High", "Medium", "Low"}:
            return raw

    text = str(task.get("text", "")).lower()
    if any(word in text for word in ["urgent", "asap", "critical", "emergency"]):
        return "Urgent"
    if any(word in text for word in ["important", "priority", "deadline"]):
        return "High"
    if any(word in text for word in ["whenever", "eventually", "no rush"]):
        return "Low"

    return "Medium"


def _sort_tasks_by_priority(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rank = {"Urgent": 0, "High": 1, "Medium": 2, "Low": 3}

    def _key(task: dict[str, Any]) -> tuple[int, str]:
        return (rank.get(_get_task_priority(task), 2), str(task.get("created_at", "")))

    return sorted(tasks, key=_key)


def _trim_message(message: str) -> str:
    if len(message) <= _TELEGRAM_MAX_LENGTH:
        return message

    lines = message.split("\n")
    while len("\n".join(lines)) > (_TELEGRAM_MAX_LENGTH - 20) and len(lines) > 5:
        lines.pop()

    trimmed = "\n".join(lines).rstrip()
    if len(trimmed) > (_TELEGRAM_MAX_LENGTH - 20):
        trimmed = trimmed[: _TELEGRAM_MAX_LENGTH - 20].rstrip()

    return f"{trimmed}\n\n... (truncated)"


def _collect_today_events(events: list[dict[str, Any]], now: datetime) -> tuple[list[tuple[dict[str, Any], dict[str, int]]], list[tuple[dict[str, Any], dict[str, int]]], list[tuple[dict[str, Any], dict[str, int]]], list[dict[str, Any]]]:
    today = now.strftime("%Y-%m-%d")
    morning: list[tuple[dict[str, Any], dict[str, int]]] = []
    afternoon: list[tuple[dict[str, Any], dict[str, int]]] = []
    evening: list[tuple[dict[str, Any], dict[str, int]]] = []
    all_day: list[dict[str, Any]] = []

    for event in events:
        due_date = _extract_due_date(event, now)
        if due_date != today:
            continue

        event_time = _extract_event_time(event)
        if not event_time:
            all_day.append(event)
            continue

        hour = event_time.get("hour", 12)
        if hour < 12:
            morning.append((event, event_time))
        elif hour < 17:
            afternoon.append((event, event_time))
        else:
            evening.append((event, event_time))

    sort_key = lambda item: item[1].get("hour", 0) * 60 + item[1].get("minute", 0)
    return sorted(morning, key=sort_key), sorted(afternoon, key=sort_key), sorted(evening, key=sort_key), all_day


def _to_bool_env(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def _quiet_hours_range() -> tuple[int, int]:
    spec = os.environ.get("DIGEST_QUIET_HOURS", "21:00-08:00")
    try:
        start_raw, end_raw = spec.split("-", 1)
        start_hour = int(start_raw.split(":", 1)[0])
        end_hour = int(end_raw.split(":", 1)[0])
        start_hour = max(0, min(23, start_hour))
        end_hour = max(0, min(23, end_hour))
        return start_hour, end_hour
    except Exception:
        return 21, 8


def _is_quiet_hours(now: datetime) -> bool:
    start_hour, end_hour = _quiet_hours_range()
    hour = now.hour

    if start_hour == end_hour:
        return False

    if start_hour < end_hour:
        return start_hour <= hour < end_hour

    # Wrap-around window, e.g. 21 -> 8.
    return hour >= start_hour or hour < end_hour


def _build_daily_prompts() -> tuple[str, str]:
    return (
        "Execution prompt: What one outcome must be completed before noon?",
        "Prioritization prompt: If you can only finish one priority today, which one is it?",
    )


def build_daily_digest(chat_id: int, now: datetime | None = None) -> tuple[str, dict[str, Any]]:
    """Build digest v2 daily command-center message and metadata."""
    from ...cortex_agent import list_events, list_tasks
    from ...sheets_sync import get_upcoming_bills

    now_dt = now or _now_est()
    today = now_dt.strftime("%Y-%m-%d")
    tomorrow = (now_dt + timedelta(days=1)).strftime("%Y-%m-%d")

    pending_result = list_tasks(status="pending", limit=1000, detail="full")
    tasks = pending_result.get("results", pending_result.get("items", []))

    event_result = list_events(limit=200, detail="full")
    events = event_result.get("results", event_result.get("items", []))

    overdue: list[dict[str, Any]] = []
    due_today: list[dict[str, Any]] = []
    due_tomorrow: list[dict[str, Any]] = []
    other: list[dict[str, Any]] = []

    for task in tasks:
        due_date = _extract_due_date(task, now_dt)
        task["resolved_due_date"] = due_date
        if due_date and due_date < today:
            overdue.append(task)
        elif due_date == today:
            due_today.append(task)
        elif due_date == tomorrow:
            due_tomorrow.append(task)
        else:
            other.append(task)

    overdue = _sort_tasks_by_priority(overdue)
    due_today = _sort_tasks_by_priority(due_today)
    due_tomorrow = _sort_tasks_by_priority(due_tomorrow)
    other = _sort_tasks_by_priority(other)

    top_priorities = (overdue + due_today)[:7]

    excluded_ids = {str(task.get("id", "")) for task in top_priorities}
    next_actions: list[dict[str, Any]] = []
    for task in overdue + due_today + due_tomorrow + other:
        task_id = str(task.get("id", ""))
        if not task_id or task_id in excluded_ids:
            continue
        next_actions.append(task)
        excluded_ids.add(task_id)
        if len(next_actions) >= 8:
            break

    try:
        bills_due = get_upcoming_bills(days_ahead=7)
    except Exception as exc:
        print(f"[DigestV2] Failed loading upcoming bills: {exc}")
        bills_due = []

    action_tasks = top_priorities + next_actions
    code_payload = issue_digest_codes(chat_id=chat_id, tasks=action_tasks, bills=bills_due, now=now_dt)

    task_codes = code_payload.get("task_codes", {})
    bill_codes = code_payload.get("bill_codes", {})

    morning_events, afternoon_events, evening_events, all_day_events = _collect_today_events(events, now_dt)
    prompts = _build_daily_prompts()

    lines: list[str] = []
    lines.append(f"Daily Command Center ({now_dt.strftime('%A, %B %d')})")
    lines.append(
        f"Quick counts: {len(top_priorities)} priorities | "
        f"{len(morning_events) + len(afternoon_events) + len(evening_events) + len(all_day_events)} events | "
        f"{len(bills_due)} bills | {len(tasks)} pending"
    )
    lines.append("")

    lines.append("Top Priorities")
    if top_priorities:
        for task in top_priorities:
            task_id = str(task.get("id", ""))
            code = task_codes.get(task_id, "-")
            text = str(task.get("text", task.get("summary", "")))[:80]
            due = str(task.get("resolved_due_date", ""))
            due_suffix = f" (due {due})" if due else ""
            lines.append(f"  [{code}] [{_get_task_priority(task)}] {text}{due_suffix}")
    else:
        lines.append("  No urgent priorities right now.")
    lines.append("")

    lines.append("Time Blocks")
    if morning_events:
        lines.append("  Morning")
        for event, time_info in morning_events:
            lines.append(f"    - {_format_time(time_info)} {str(event.get('text', ''))[:70]}")
    if afternoon_events:
        lines.append("  Afternoon")
        for event, time_info in afternoon_events:
            lines.append(f"    - {_format_time(time_info)} {str(event.get('text', ''))[:70]}")
    if evening_events:
        lines.append("  Evening")
        for event, time_info in evening_events:
            lines.append(f"    - {_format_time(time_info)} {str(event.get('text', ''))[:70]}")
    if all_day_events:
        lines.append("  All day")
        for event in all_day_events:
            lines.append(f"    - {str(event.get('text', ''))[:70]}")
    if not (morning_events or afternoon_events or evening_events or all_day_events):
        lines.append("  No timed events found for today.")
    lines.append("")

    lines.append("Bills Due (7 days)")
    if bills_due:
        for bill in bills_due[:8]:
            bill_key = build_bill_target_id(bill.get("account", ""), bill.get("due_date", ""))
            code = bill_codes.get(bill_key, "-")
            account = str(bill.get("account", "Unknown"))
            amount = str(bill.get("amount_owing", "$0.00"))
            urgency = str(bill.get("urgency", ""))
            lines.append(f"  [{code}] {account}: {amount} ({urgency})")
    else:
        lines.append("  No unpaid bills due in the next 7 days.")
    lines.append("")

    lines.append("Next Actions")
    if next_actions:
        for task in next_actions[:8]:
            task_id = str(task.get("id", ""))
            code = task_codes.get(task_id, "-")
            text = str(task.get("text", task.get("summary", "")))[:80]
            lines.append(f"  [{code}] [{_get_task_priority(task)}] {text}")
    else:
        lines.append("  Backlog is clear beyond your top priorities.")
    lines.append("")

    lines.append("Strategic Prompts")
    lines.append(f"  - {prompts[0]}")
    lines.append(f"  - {prompts[1]}")
    lines.append("")

    lines.append("Quick Actions")
    lines.append("  /tick T1 B1")
    lines.append("  /done T2")
    lines.append("  /paid B1")
    lines.append("  Codes expire in 48h.")

    message = _trim_message("\n".join(lines).strip())

    meta = {
        "mode": "v2",
        "digest_id": code_payload.get("digest_id", ""),
        "overdue": len(overdue),
        "due_today": len(due_today),
        "due_tomorrow": len(due_tomorrow),
        "other_tasks": len(other),
        "events": len(morning_events) + len(afternoon_events) + len(evening_events) + len(all_day_events),
        "bills_due": len(bills_due),
        "message_length": len(message),
    }

    return message, meta


def _group_task_label(task: dict[str, Any]) -> str:
    project_id = str(task.get("project_id", "")).strip()
    if project_id:
        return f"Project {project_id[:14]}"

    metadata = task.get("metadata", {})
    if isinstance(metadata, dict):
        domain = metadata.get("domain")
        if isinstance(domain, str) and domain.strip():
            return domain.title()

    entities = task.get("entities", {})
    if isinstance(entities, dict):
        domain = entities.get("domain")
        if isinstance(domain, str) and domain.strip():
            return domain.title()

    return "General"


def build_weekly_summary(chat_id: int, now: datetime | None = None) -> tuple[str, dict[str, Any]]:
    """Build weekly summary v2 message and metadata."""
    from ...cortex_agent import get_budget_alerts, get_habit_stats, get_productivity_insights, list_tasks
    from ...sheets_sync import get_upcoming_bills

    now_dt = now or _now_est()
    today = now_dt.strftime("%Y-%m-%d")
    week_cutoff = (now_dt + timedelta(days=7)).strftime("%Y-%m-%d")

    done_result = list_tasks(status="done", limit=500, detail="full")
    done_tasks = done_result.get("results", done_result.get("items", []))

    pending_result = list_tasks(status="pending", limit=500, detail="full")
    pending_tasks = pending_result.get("results", pending_result.get("items", []))

    overdue: list[dict[str, Any]] = []
    due_next_week: list[dict[str, Any]] = []

    for task in pending_tasks:
        due = _extract_due_date(task, now_dt)
        task["resolved_due_date"] = due
        if due and due < today:
            overdue.append(task)
        elif due and due <= week_cutoff:
            due_next_week.append(task)

    try:
        bills_due = get_upcoming_bills(days_ahead=7)
    except Exception as exc:
        print(f"[DigestV2] Failed loading bills for weekly summary: {exc}")
        bills_due = []

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for task in done_tasks:
        groups[_group_task_label(task)].append(task)

    completion_den = len(done_tasks) + len(pending_tasks)
    completion_pct = (len(done_tasks) / completion_den * 100) if completion_den else 0.0

    try:
        productivity = get_productivity_insights(period="this_week")
    except Exception:
        productivity = {}

    try:
        budget_alerts = get_budget_alerts()
    except Exception:
        budget_alerts = []

    try:
        habit_stats = get_habit_stats()
    except Exception:
        habit_stats = {}

    best_habit = "No streak data yet"
    habits = habit_stats.get("habits", {}) if isinstance(habit_stats, dict) else {}
    if isinstance(habits, dict) and habits:
        ranked = sorted(
            habits.items(),
            key=lambda item: int(item[1].get("current_streak", 0)),
            reverse=True,
        )
        habit_name, habit_data = ranked[0]
        best_habit = f"{habit_name}: {habit_data.get('current_streak', 0)}-day streak"

    starter_candidates = _sort_tasks_by_priority(overdue + due_next_week + pending_tasks)
    starter: list[dict[str, Any]] = []
    seen: set[str] = set()
    for task in starter_candidates:
        task_id = str(task.get("id", "")).strip()
        if not task_id or task_id in seen:
            continue
        starter.append(task)
        seen.add(task_id)
        if len(starter) >= 5:
            break

    lines: list[str] = []
    lines.append(f"Weekly Summary ({now_dt.strftime('%B %d, %Y')})")
    lines.append("")

    lines.append("Wins This Week")
    if groups:
        for label, tasks in sorted(groups.items(), key=lambda item: len(item[1]), reverse=True):
            lines.append(f"  {label}: {len(tasks)} completed")
            for task in tasks[:2]:
                lines.append(f"    - {str(task.get('text', ''))[:70]}")
    else:
        lines.append("  No completed tasks logged this week yet.")
    lines.append("")

    lines.append("Carry-Over Risk")
    lines.append(f"  Overdue tasks: {len(overdue)}")
    if overdue:
        for task in overdue[:3]:
            lines.append(f"    - {str(task.get('text', ''))[:70]}")
    lines.append(f"  Due next 7 days: {len(due_next_week)}")
    if due_next_week:
        for task in due_next_week[:3]:
            due = str(task.get("resolved_due_date", ""))
            lines.append(f"    - {str(task.get('text', ''))[:60]} (due {due})")
    lines.append(f"  Unpaid bills due: {len(bills_due)}")
    if bills_due:
        for bill in bills_due[:3]:
            lines.append(f"    - {bill.get('account', 'Unknown')}: {bill.get('amount_owing', '$0.00')} ({bill.get('urgency', '')})")
    lines.append("")

    lines.append("Scoreboard")
    lines.append(f"  Completion: {completion_pct:.0f}% ({len(done_tasks)} done / {len(pending_tasks)} pending)")
    lines.append(f"  Productivity: {str(productivity.get('insight', 'No insight available.'))[:130]}")
    if budget_alerts:
        lines.append(f"  Spending risk: {len(budget_alerts)} active budget alert(s)")
    else:
        lines.append("  Spending risk: no active budget alerts")
    lines.append(f"  Habit signal: {best_habit}")
    lines.append("")

    lines.append("Think Forward")
    lines.append("  - What must be true by Friday for this week to feel successful?")
    lines.append("  - Which carry-over item creates the highest downstream risk if delayed?")
    lines.append("  - What can you delegate, defer, or delete this week?")
    lines.append("")

    lines.append("Next Week Starter List")
    if starter:
        for task in starter:
            lines.append(f"  - [{_get_task_priority(task)}] {str(task.get('text', ''))[:80]}")
    else:
        lines.append("  No starter tasks identified.")

    message = _trim_message("\n".join(lines).strip())

    meta = {
        "mode": "v2",
        "completed": len(done_tasks),
        "pending": len(pending_tasks),
        "overdue": len(overdue),
        "due_next_week": len(due_next_week),
        "bills_due": len(bills_due),
        "message_length": len(message),
    }

    return message, meta


def _checkin_day_key(now: datetime) -> str:
    return now.strftime("%Y-%m-%d")


def _get_day_checkins(chat_id: int, now: datetime) -> list[dict[str, str]]:
    key = str(chat_id)
    day = _checkin_day_key(now)
    history = _checkin_history.get(key, [])
    return [entry for entry in history if entry.get("day_key") == day]


def _record_checkin(chat_id: int, now: datetime, idempotency_key: str) -> None:
    key = str(chat_id)
    _checkin_history.setdefault(key, []).append(
        {
            "sent_at": now.isoformat(),
            "day_key": _checkin_day_key(now),
            "idempotency_key": idempotency_key,
        }
    )


def build_checkin_nudge(chat_id: int, now: datetime | None = None) -> tuple[bool, str, dict[str, Any]]:
    """Build adaptive check-in message if a nudge should be sent."""
    from ...cortex_agent import list_events, list_tasks
    from ...sheets_sync import get_upcoming_bills

    now_dt = now or _now_est()

    if not _to_bool_env("DIGEST_CHECKIN_ENABLED", default=True):
        return False, "", {"reason": "disabled"}

    if _is_quiet_hours(now_dt):
        return False, "", {"reason": "quiet_hours"}

    today_checkins = _get_day_checkins(chat_id=chat_id, now=now_dt)
    if now_dt.weekday() < 5 and len(today_checkins) >= _CHECKIN_DAILY_WEEKDAY_MAX:
        return False, "", {"reason": "daily_limit", "sent_today": len(today_checkins)}

    pending_result = list_tasks(status="pending", limit=200, detail="full")
    pending = pending_result.get("results", pending_result.get("items", []))

    overdue: list[dict[str, Any]] = []
    due_today: list[dict[str, Any]] = []
    today = now_dt.strftime("%Y-%m-%d")
    for task in pending:
        due = _extract_due_date(task, now_dt)
        if due and due < today:
            overdue.append(task)
        elif due == today:
            due_today.append(task)

    bills = []
    try:
        bills = get_upcoming_bills(days_ahead=2)
    except Exception:
        bills = []

    urgent_bills = [bill for bill in bills if "TODAY" in str(bill.get("urgency", "")) or "TOMORROW" in str(bill.get("urgency", "")) or "OVERDUE" in str(bill.get("urgency", ""))]

    event_result = list_events(limit=80, detail="full")
    events = event_result.get("results", event_result.get("items", []))
    morning, afternoon, evening, _all_day = _collect_today_events(events, now_dt)

    trigger = ""
    bullets: list[str] = []

    if overdue:
        trigger = "overdue_tasks"
        bullets = [str(task.get("text", ""))[:90] for task in overdue[:2]]
    elif due_today:
        trigger = "due_today"
        bullets = [str(task.get("text", ""))[:90] for task in due_today[:2]]
    elif urgent_bills:
        trigger = "urgent_bills"
        bullets = [f"{bill.get('account', 'Unknown')} {bill.get('urgency', '')}" for bill in urgent_bills[:2]]
    else:
        # Event prep gap: near-term event but no due-today task prepared.
        upcoming_slots = morning + afternoon + evening
        if upcoming_slots:
            first_event_time = upcoming_slots[0][1]
            event_minutes = first_event_time.get("hour", 12) * 60 + first_event_time.get("minute", 0)
            now_minutes = now_dt.hour * 60 + now_dt.minute
            if 0 <= (event_minutes - now_minutes) <= 120 and not due_today:
                trigger = "event_prep_gap"
                bullets = [str(upcoming_slots[0][0].get("text", ""))[:90]]

    if not trigger:
        return False, "", {"reason": "no_trigger"}

    idempotency_key = f"{_checkin_day_key(now_dt)}:{now_dt.strftime('%H')}:{trigger}"
    if any(item.get("idempotency_key") == idempotency_key for item in today_checkins):
        return False, "", {"reason": "duplicate_window", "idempotency_key": idempotency_key}

    lines = ["Check-in", ""]
    if trigger == "overdue_tasks":
        lines.append("You still have overdue tasks. Clear one now to reduce drag.")
    elif trigger == "due_today":
        lines.append("You have due-today items. Lock one before your next context switch.")
    elif trigger == "urgent_bills":
        lines.append("A bill is urgent. Handle payment now to avoid rollover risk.")
    else:
        lines.append("Upcoming event detected. Capture one prep task before it starts.")

    for bullet in bullets:
        lines.append(f"  - {bullet}")

    lines.append("")
    lines.append("Next action: open your latest daily digest and run /tick <code>.")

    message = _trim_message("\n".join(lines).strip())
    _record_checkin(chat_id=chat_id, now=now_dt, idempotency_key=idempotency_key)

    return True, message, {
        "reason": "sent",
        "trigger": trigger,
        "idempotency_key": idempotency_key,
        "sent_today": len(today_checkins) + 1,
        "message_length": len(message),
    }


def clear_checkin_history() -> None:
    """Clear in-memory check-in state for tests."""
    _checkin_history.clear()
