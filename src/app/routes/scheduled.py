"""Scheduled digest and reminder route registration."""

import os
from datetime import datetime, timezone, timedelta

from flask import jsonify, request


DIGEST_CHAT_ID_DEFAULT = os.environ.get("TELEGRAM_CHAT_ID", "5240954069")


def _flag_enabled(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


# =============================================================================
# Daily Digest Helper Functions
# =============================================================================

def _extract_due_date(item: dict, now) -> str:
    from datetime import timedelta as _timedelta
    import re

    due_date = item.get("due_date", "")
    if due_date and re.match(r"\d{4}-\d{2}-\d{2}", due_date):
        return due_date[:10]

    entities = item.get("entities", {})
    if isinstance(entities, dict):
        dates = entities.get("dates", [])
        if dates and isinstance(dates, list):
            for date_entry in dates:
                if isinstance(date_entry, dict):
                    normalized = date_entry.get("normalized", "")
                    if normalized and re.match(r"\d{4}-\d{2}-\d{2}", normalized):
                        return normalized[:10]
                    raw = date_entry.get("raw", "").lower()
                    if "today" in raw:
                        return now.strftime("%Y-%m-%d")
                    if "tomorrow" in raw:
                        return (now + _timedelta(days=1)).strftime("%Y-%m-%d")

        entity_due = entities.get("due_date", "")
        if entity_due:
            if entity_due.lower() == "today":
                return now.strftime("%Y-%m-%d")
            if entity_due.lower() == "tomorrow":
                return (now + _timedelta(days=1)).strftime("%Y-%m-%d")
            if re.match(r"\d{4}-\d{2}-\d{2}", entity_due):
                return entity_due[:10]

    created_at = item.get("created_at", "")
    if item.get("type") == "Event" or item.get("memory_type") == "Event":
        if created_at and __import__("re").match(r"\d{4}-\d{2}-\d{2}", created_at):
            return created_at[:10]

    return ""


def _extract_event_time(event: dict) -> dict:
    import re

    text = event.get("text", "") + " " + event.get("summary", "")

    time_patterns = [
        r'(\d{1,2}):(\d{2})\s*(am|pm)',
        r'(\d{1,2})\s*(am|pm)',
        r'(\d{1,2}):(\d{2})',
        r'at\s+(\d{1,2})\b',
    ]

    for pattern in time_patterns:
        match = re.search(pattern, text.lower())
        if match:
            groups = match.groups()
            hour = int(groups[0])
            minute = 0

            if len(groups) >= 2 and groups[1] and groups[1].isdigit():
                minute = int(groups[1])
                am_pm = groups[2] if len(groups) > 2 else None
            elif len(groups) >= 2 and groups[1] in ('am', 'pm'):
                am_pm = groups[1]
            else:
                am_pm = None

            if am_pm == 'pm' and hour < 12:
                hour += 12
            elif am_pm == 'am' and hour == 12:
                hour = 0

            return {"hour": hour, "minute": minute}

    entities = event.get("entities", {})
    if isinstance(entities, dict):
        dates = entities.get("dates", [])
        for date_entry in dates:
            if isinstance(date_entry, dict):
                normalized = date_entry.get("normalized", "")
                if "T" in normalized:
                    time_part = normalized.split("T")[1]
                    time_match = re.match(r"(\d{2}):(\d{2})", time_part)
                    if time_match:
                        return {
                            "hour": int(time_match.group(1)),
                            "minute": int(time_match.group(2))
                        }

    return None


def _format_time(time_info: dict) -> str:
    hour = time_info.get("hour", 12)
    minute = time_info.get("minute", 0)

    am_pm = "AM" if hour < 12 else "PM"
    display_hour = hour if hour <= 12 else hour - 12
    if display_hour == 0:
        display_hour = 12

    if minute > 0:
        return f"{display_hour}:{minute:02d} {am_pm}"
    return f"{display_hour}:00 {am_pm}"


def _get_task_priority(task: dict) -> str:
    metadata = task.get("metadata", {})
    if isinstance(metadata, dict):
        priority = metadata.get("priority", "")
        if priority in ("Urgent", "High", "Medium", "Low"):
            return priority

    entities = task.get("entities", {})
    if isinstance(entities, dict):
        priority = entities.get("priority", "")
        if priority in ("Urgent", "High", "Medium", "Low"):
            return priority

    text = task.get("text", "").lower()
    if any(word in text for word in ["urgent", "asap", "emergency", "critical"]):
        return "Urgent"
    if any(word in text for word in ["important", "priority", "deadline"]):
        return "High"
    if any(word in text for word in ["whenever", "no rush", "eventually"]):
        return "Low"

    return "Medium"


def _sort_tasks_by_priority(tasks: list) -> list:
    priority_order = {"Urgent": 0, "High": 1, "Medium": 2, "Low": 3}

    def get_priority_rank(task):
        priority = _get_task_priority(task)
        return priority_order.get(priority, 2)

    return sorted(tasks, key=get_priority_rank)


def _generate_focus_suggestion(
    overdue_tasks: list,
    due_today_tasks: list,
    morning_events: list,
    afternoon_events: list,
    evening_events: list,
    other_tasks: list
) -> str:
    total_events = len(morning_events) + len(afternoon_events) + len(evening_events)

    try:
        suggestion = _generate_ai_focus_suggestion(
            overdue_tasks=overdue_tasks,
            due_today_tasks=due_today_tasks,
            morning_events=morning_events,
            afternoon_events=afternoon_events,
            evening_events=evening_events,
            other_tasks=other_tasks
        )
        if suggestion:
            return suggestion
    except Exception as e:
        print(f"[Digest] AI focus suggestion failed: {e}")

    if overdue_tasks:
        overdue_text = overdue_tasks[0].get("text", "overdue item")[:40]
        return f"Clear that overdue backlog first - start with '{overdue_text}'."

    if total_events >= 3:
        if due_today_tasks:
            task_text = due_today_tasks[0].get("text", "your task")[:30]
            return f"Busy day with {total_events} meetings. Tackle '{task_text}' in between."
        return f"You have {total_events} meetings today. Block some focus time if you can."

    if due_today_tasks:
        if len(due_today_tasks) == 1:
            task_text = due_today_tasks[0].get("text", "your task")[:40]
            return f"One thing due today: '{task_text}'. Get it done early!"
        return f"You have {len(due_today_tasks)} things due today. Start with the most important one."

    if morning_events and not afternoon_events:
        return "Morning is busy, afternoon is clear. Perfect for deep work later."

    if afternoon_events and not morning_events:
        return "Morning is free! Great time for focused work before your afternoon commitments."

    if other_tasks:
        priority_task = other_tasks[0]
        task_text = priority_task.get("text", "your top task")[:40]
        priority = _get_task_priority(priority_task)
        if priority in ("Urgent", "High"):
            return f"No deadlines today, but '{task_text}' is high priority. Good day to tackle it."
        return "No deadlines today. Pick one task and give it your full focus."

    return "Your day looks flexible. What's the one thing that would make today great?"


def _generate_ai_focus_suggestion(
    overdue_tasks: list,
    due_today_tasks: list,
    morning_events: list,
    afternoon_events: list,
    evening_events: list,
    other_tasks: list
) -> str:
    use_production = os.environ.get("ENVIRONMENT", "development").lower() == "production"
    if not use_production:
        return None

    try:
        from google import genai

        context_parts = []

        if overdue_tasks:
            overdue_summary = [t.get("text", "")[:50] for t in overdue_tasks[:3]]
            context_parts.append(f"OVERDUE ({len(overdue_tasks)}): {'; '.join(overdue_summary)}")

        if due_today_tasks:
            today_summary = [t.get("text", "")[:50] for t in due_today_tasks[:3]]
            context_parts.append(f"DUE TODAY ({len(due_today_tasks)}): {'; '.join(today_summary)}")

        if morning_events:
            morning_summary = [f"{_format_time(t[1])} {t[0].get('text', '')[:30]}" for t in morning_events[:3]]
            context_parts.append(f"MORNING EVENTS: {'; '.join(morning_summary)}")

        if afternoon_events:
            afternoon_summary = [f"{_format_time(t[1])} {t[0].get('text', '')[:30]}" for t in afternoon_events[:3]]
            context_parts.append(f"AFTERNOON EVENTS: {'; '.join(afternoon_summary)}")

        if evening_events:
            evening_summary = [f"{_format_time(t[1])} {t[0].get('text', '')[:30]}" for t in evening_events[:3]]
            context_parts.append(f"EVENING EVENTS: {'; '.join(evening_summary)}")

        if other_tasks:
            other_summary = [f"[{_get_task_priority(t)}] {t.get('text', '')[:40]}" for t in other_tasks[:5]]
            context_parts.append(f"OTHER TASKS ({len(other_tasks)}): {'; '.join(other_summary)}")

        context = "\n".join(context_parts) if context_parts else "No tasks or events today."

        prompt = f"""Based on this person's day, provide a brief, actionable focus suggestion (1-2 sentences max, under 120 characters preferred).

TODAY'S AGENDA:
{context}

Guidelines:
- Be specific and reference actual items when helpful
- Consider time blocking around meetings
- Prioritize overdue items
- Be encouraging but practical
- Don't use emojis
- Keep it conversational

Focus suggestion:"""

        client = genai.Client()
        response = client.models.generate_content(
            model="gemini-2.0-flash",
            contents=prompt
        )

        suggestion = response.text.strip()
        suggestion = suggestion.replace("Focus suggestion:", "").strip()
        suggestion = suggestion.strip('"\'')

        if len(suggestion) > 150:
            sentences = suggestion.split(". ")
            suggestion = sentences[0]
            if not suggestion.endswith("."):
                suggestion += "."

        return suggestion if suggestion else None

    except Exception as e:
        print(f"[Digest] Gemini focus suggestion error: {e}")
        return None


# =============================================================================
# Route registration
# =============================================================================

def register_scheduled_routes(app, digest_chat_id: str = DIGEST_CHAT_ID_DEFAULT) -> None:
    """Register scheduled digest and reminder routes."""

    @app.route("/digest/spending", methods=["POST", "GET"])
    def spending_digest():
        from ...domain.finance.digests.spending_digest import generate_spending_digest, format_digest_telegram
        from ...telegram_bot import send_message

        period = request.args.get("period", "week")
        if period not in ("week", "month"):
            period = "week"

        print(f"[Digest] Generating {period}ly spending digest...")

        try:
            digest = generate_spending_digest(period=period)
            message = format_digest_telegram(digest)
            send_message(int(digest_chat_id), message)

            return jsonify({
                "status": "sent",
                "period": period,
                "total_spent": digest.get("total_spent", 0),
                "transaction_count": digest.get("transaction_count", 0),
                "categories": len(digest.get("by_category", {})),
                "anomalies": len(digest.get("anomalies", [])),
            }), 200

        except Exception as e:
            print(f"[Digest] Spending digest error: {e}")
            import traceback
            traceback.print_exc()
            return jsonify({"status": "error", "error": str(e)[:200]}), 500

    @app.route("/dashboard/rebuild", methods=["POST"])
    def dashboard_rebuild():
        from ...domain.finance.analytics.dashboard_data import rebuild_dashboard_data

        print("[Dashboard] Manual rebuild requested...")

        try:
            result = rebuild_dashboard_data()
            return jsonify({"status": "rebuilt", **result}), 200
        except Exception as e:
            print(f"[Dashboard] Rebuild error: {e}")
            import traceback
            traceback.print_exc()
            return jsonify({"status": "error", "error": str(e)[:200]}), 500

    @app.route("/digest/daily", methods=["POST", "GET"])
    def daily_digest():
        from ...cortex_agent import list_tasks, list_events
        from ...telegram_bot import send_message

        print("[Digest] Generating smart daily digest...")

        if _flag_enabled("DIGEST_V2_ENABLED", default=True):
            try:
                from ...services.cortex.digest_service import build_daily_digest

                message, meta = build_daily_digest(chat_id=int(digest_chat_id))
                print(f"[Digest] Sending v2 daily digest to {digest_chat_id}")
                send_message(int(digest_chat_id), message)
                return jsonify({"status": "sent", **meta}), 200
            except Exception as e:
                print(f"[Digest] Daily v2 failed, falling back to legacy formatter: {e}")

        est = timezone(timedelta(hours=-5))
        now = datetime.now(est)
        today_str = now.strftime("%Y-%m-%d")
        tomorrow_str = (now + timedelta(days=1)).strftime("%Y-%m-%d")
        today_display = now.strftime("%A, %B %d")

        tasks_result = list_tasks(status="pending", limit=1000)
        all_tasks = tasks_result.get("results", tasks_result.get("items", []))

        events_result = list_events(limit=100)
        all_events = events_result.get("results", events_result.get("items", []))

        overdue_tasks = []
        due_today_tasks = []
        due_tomorrow_tasks = []
        other_tasks = []

        for task in all_tasks:
            due_date = _extract_due_date(task, now)
            if due_date:
                if due_date < today_str:
                    overdue_tasks.append(task)
                elif due_date == today_str:
                    due_today_tasks.append(task)
                elif due_date == tomorrow_str:
                    due_tomorrow_tasks.append(task)
                else:
                    other_tasks.append(task)
            else:
                other_tasks.append(task)

        other_tasks = _sort_tasks_by_priority(other_tasks)

        morning_events = []
        afternoon_events = []
        evening_events = []
        all_day_events = []

        for event in all_events:
            event_time = _extract_event_time(event)
            event_date = _extract_due_date(event, now)

            if event_date and event_date == today_str:
                if event_time:
                    hour = event_time.get("hour", 12)
                    if hour < 12:
                        morning_events.append((event, event_time))
                    elif hour < 17:
                        afternoon_events.append((event, event_time))
                    else:
                        evening_events.append((event, event_time))
                else:
                    all_day_events.append(event)

        lines = [f"☀️ Good morning! Here's your day ({today_display})", ""]

        has_tasks = overdue_tasks or due_today_tasks or due_tomorrow_tasks or other_tasks
        has_events = morning_events or afternoon_events or evening_events or all_day_events

        if not has_tasks and not has_events:
            lines.append("✨ Your day is clear!")
            lines.append("")
            lines.append("Great time to:")
            lines.append("  - Start that project you've been thinking about")
            lines.append("  - Learn something new")
            lines.append("  - Reach out to someone you haven't talked to in a while")
            lines.append("")
            lines.append("Enjoy your open day!")
        else:
            if overdue_tasks:
                lines.append("❗ OVERDUE")
                for task in overdue_tasks:
                    text = task.get("text", task.get("summary", ""))[:55]
                    due = _extract_due_date(task, now) or ""
                    lines.append(f"  - {text} (was due: {due})")
                lines.append("")

            if due_today_tasks:
                lines.append("🚨 DUE TODAY")
                for task in due_today_tasks:
                    text = task.get("text", task.get("summary", ""))[:60]
                    lines.append(f"  - {text}")
                lines.append("")

            if due_tomorrow_tasks:
                lines.append("⏰ DUE TOMORROW")
                for task in due_tomorrow_tasks:
                    text = task.get("text", task.get("summary", ""))[:60]
                    lines.append(f"  - {text}")
                lines.append("")

            if other_tasks:
                lines.append(f"📋 OTHER TASKS ({len(other_tasks)} pending)")
                for task in other_tasks:
                    text = task.get("text", task.get("summary", ""))[:55]
                    priority = _get_task_priority(task)
                    priority_str = f"[{priority}] " if priority != "Medium" else ""
                    lines.append(f"  - {priority_str}{text}")
                lines.append("")

            if has_events:
                lines.append("📅 TODAY'S EVENTS")

                if morning_events:
                    lines.append("🌅 Morning:")
                    for event, time_info in sorted(morning_events, key=lambda x: x[1].get("hour", 0) * 60 + x[1].get("minute", 0)):
                        text = event.get("text", event.get("summary", ""))[:50]
                        time_str = _format_time(time_info)
                        lines.append(f"  - {time_str} - {text}")

                if afternoon_events:
                    lines.append("🌤️ Afternoon:")
                    for event, time_info in sorted(afternoon_events, key=lambda x: x[1].get("hour", 12) * 60 + x[1].get("minute", 0)):
                        text = event.get("text", event.get("summary", ""))[:50]
                        time_str = _format_time(time_info)
                        lines.append(f"  - {time_str} - {text}")

                if evening_events:
                    lines.append("🌙 Evening:")
                    for event, time_info in sorted(evening_events, key=lambda x: x[1].get("hour", 17) * 60 + x[1].get("minute", 0)):
                        text = event.get("text", event.get("summary", ""))[:50]
                        time_str = _format_time(time_info)
                        lines.append(f"  - {time_str} - {text}")

                if all_day_events:
                    lines.append("📌 All day:")
                    for event in all_day_events:
                        text = event.get("text", event.get("summary", ""))[:55]
                        lines.append(f"  - {text}")

                lines.append("")

            try:
                from ...sheets_sync import get_upcoming_bills
                upcoming_bills = get_upcoming_bills(days_ahead=7)

                if upcoming_bills:
                    lines.append("💳 BILLS DUE")
                    for bill in upcoming_bills:
                        account = bill.get("account", "Unknown")
                        amount = bill.get("amount_owing", "$0.00")
                        urgency = bill.get("urgency", "")

                        if "OVERDUE" in urgency or "TODAY" in urgency:
                            emoji = "🔴"
                        elif "TOMORROW" in urgency:
                            emoji = "🟠"
                        elif "SOON" in urgency:
                            emoji = "🟡"
                        else:
                            emoji = "🟢"

                        lines.append(f"  {emoji} {account}: {amount} ({urgency})")

                    lines.append("")
            except Exception as e:
                print(f"[Digest] Error getting bills: {e}")

            focus_suggestion = _generate_focus_suggestion(
                overdue_tasks=overdue_tasks,
                due_today_tasks=due_today_tasks,
                morning_events=morning_events,
                afternoon_events=afternoon_events,
                evening_events=evening_events,
                other_tasks=other_tasks
            )
            lines.append(f"💡 Focus: {focus_suggestion}")

        message = "\n".join(lines)
        print(f"[Digest] Sending smart daily digest to {digest_chat_id}")

        send_message(int(digest_chat_id), message)

        try:
            from ...sheets_sync import get_upcoming_bills
            bills_count = len(get_upcoming_bills(days_ahead=7))
        except Exception:
            bills_count = 0

        return jsonify({
            "status": "sent",
            "overdue": len(overdue_tasks),
            "due_today": len(due_today_tasks),
            "due_tomorrow": len(due_tomorrow_tasks),
            "other_tasks": len(other_tasks),
            "events": len(morning_events) + len(afternoon_events) + len(evening_events) + len(all_day_events),
            "bills_due": bills_count
        }), 200

    @app.route("/digest/weekly", methods=["POST", "GET"])
    def weekly_digest():
        from ...cortex_agent import list_tasks, search_memories
        from ...telegram_bot import send_message

        print("[Digest] Generating weekly digest...")

        if _flag_enabled("DIGEST_V2_ENABLED", default=True):
            try:
                from ...services.cortex.digest_service import build_weekly_summary

                message, meta = build_weekly_summary(chat_id=int(digest_chat_id))
                print(f"[Digest] Sending v2 weekly digest to {digest_chat_id}")
                send_message(int(digest_chat_id), message)
                return jsonify({"status": "sent", **meta}), 200
            except Exception as e:
                print(f"[Digest] Weekly v2 failed, falling back to legacy formatter: {e}")

        est = timezone(timedelta(hours=-5))
        now = datetime.now(est)

        done_result = list_tasks(status="done", limit=50)
        done_tasks = done_result.get("results", [])

        pending_result = list_tasks(status="pending", limit=50)
        pending_tasks = pending_result.get("results", [])

        all_memories = search_memories("", limit=100)
        total_memories = len(all_memories.get("results", []))

        lines = [
            f"📊 *Weekly Summary* - Week of {now.strftime('%B %d, %Y')}",
            "",
            "═══════════════════════════",
            ""
        ]

        lines.append(f"🏆 *Completed This Week: {len(done_tasks)}*")
        if done_tasks:
            for task in done_tasks[:7]:
                text = task.get("text", task.get("summary", ""))[:50]
                lines.append(f"  ✓ {text}")
            if len(done_tasks) > 7:
                lines.append(f"  ... and {len(done_tasks) - 7} more!")
        else:
            lines.append("  No tasks completed yet")
        lines.append("")

        lines.append(f"📋 *Still Pending: {len(pending_tasks)}*")
        if pending_tasks:
            for task in pending_tasks[:5]:
                text = task.get("text", task.get("summary", ""))[:50]
                lines.append(f"  • {text}")
            if len(pending_tasks) > 5:
                lines.append(f"  ... and {len(pending_tasks) - 5} more")
        else:
            lines.append("  All clear! 🎉")
        lines.append("")

        lines.append("📈 *Stats:*")
        lines.append(f"  • Total memories: {total_memories}")
        lines.append(f"  • Tasks completed: {len(done_tasks)}")
        lines.append(f"  • Tasks pending: {len(pending_tasks)}")
        completion_rate = (len(done_tasks) / (len(done_tasks) + len(pending_tasks)) * 100) if (done_tasks or pending_tasks) else 0
        lines.append(f"  • Completion rate: {completion_rate:.0f}%")
        lines.append("")

        lines.append("Have a great week ahead! 🚀")

        message = "\n".join(lines)
        print(f"[Digest] Sending weekly digest to {digest_chat_id}")

        send_message(int(digest_chat_id), message)

        return jsonify({
            "status": "sent",
            "completed": len(done_tasks),
            "pending": len(pending_tasks)
        }), 200

    @app.route("/digest/checkin", methods=["POST", "GET"])
    def digest_checkin():
        from ...telegram_bot import send_message

        if not _flag_enabled("DIGEST_CHECKIN_ENABLED", default=True):
            return jsonify({"status": "disabled", "reason": "feature_flag_off"}), 200

        try:
            from ...services.cortex.digest_service import build_checkin_nudge

            should_send, message, meta = build_checkin_nudge(chat_id=int(digest_chat_id))
            if should_send and message:
                send_message(int(digest_chat_id), message)
                return jsonify({"status": "sent", **meta}), 200
            return jsonify({"status": "skipped", **meta}), 200
        except Exception as e:
            print(f"[Digest] Checkin error: {e}")
            import traceback
            traceback.print_exc()
            return jsonify({"status": "error", "error": str(e)[:200]}), 500

    @app.route("/reminders/check", methods=["POST", "GET"])
    def check_reminders():
        from ...cortex_agent import _send_task_reminders

        print("[Reminders] Check endpoint called")

        chat_id = int(digest_chat_id)
        result = _send_task_reminders(chat_id)

        print(f"[Reminders] Result: {result}")

        return jsonify(result), 200
