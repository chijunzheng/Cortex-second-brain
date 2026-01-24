"""
Cortex Main Entry Point

Flask application serving as the webhook endpoint for Cortex Second Brain.
Now powered by Google's Agent Development Kit (ADK) with Gemini 2.5 Flash.
"""

import os
import time

from flask import Flask, jsonify, request

app = Flask(__name__)

# Configuration
MAX_TEXT_LENGTH = 10000


@app.route("/", methods=["GET"])
def health():
    """Health check endpoint."""
    return jsonify({
        "status": "healthy",
        "service": "cortex",
        "engine": "gemini-2.5-flash"
    })


@app.route("/chat", methods=["POST"])
def chat_webhook():
    """
    Google Chat webhook endpoint.

    Processes messages through the Cortex AI agent.
    """
    from .cortex_agent import process_message
    from .sheets_sync import log_action

    start_time = time.time()

    data = request.get_json()
    if not data:
        return jsonify({"text": "Error: No data received"}), 400

    message = data.get("message", {})
    text = message.get("text", "").strip()
    # Extract user ID from Google Chat sender
    sender = message.get("sender", {})
    user_id = sender.get("name", "gchat_default")

    if not text:
        return jsonify({"text": "Please send a message."}), 200

    if len(text) > MAX_TEXT_LENGTH:
        return jsonify({"text": f"Message too long. Max {MAX_TEXT_LENGTH} characters."}), 400

    try:
        # Process through ADK agent with user_id for conversation memory
        response_text = process_message(text, user_id=user_id)

        latency_ms = int((time.time() - start_time) * 1000)
        print(f"[Cortex] Processed in {latency_ms}ms: {text[:50]}...")

        # Log to _System_Logs sheet for audit trail
        log_action(text, f"GChat: {response_text[:50]}...", 1.0, latency_ms)

        return jsonify({"text": response_text}), 200

    except Exception as e:
        print(f"[Cortex] Error: {e}")
        latency_ms = int((time.time() - start_time) * 1000)
        log_action(text, f"Error: {str(e)[:50]}", 0.0, latency_ms)
        return jsonify({"text": f"Sorry, I encountered an error: {str(e)[:100]}"}), 200


@app.route("/telegram", methods=["POST"])
def telegram_webhook():
    """
    Telegram webhook endpoint.

    Processes messages through the Cortex AI agent.
    Handles both text messages and photo messages (for receipt scanning).
    """
    from .cortex_agent import process_message, process_photo
    from .telegram_bot import send_message, download_photo
    from .sheets_sync import log_action
    import base64

    start_time = time.time()

    data = request.get_json()
    if not data or "message" not in data:
        return jsonify({"ok": True}), 200

    message = data.get("message", {})
    chat_id = message.get("chat", {}).get("id")

    if not chat_id:
        return jsonify({"ok": True}), 200

    # Check if this is a photo message
    photo = message.get("photo")
    if photo:
        # Get optional caption from the photo message
        caption = message.get("caption", "")
        print(f"[Cortex] Received photo from {chat_id}, caption: {caption[:50] if caption else 'none'}...")
        send_message(chat_id, "Analyzing your photo...")

        try:
            # Download the photo
            photo_bytes = download_photo(photo)
            if not photo_bytes:
                send_message(chat_id, "Sorry, I couldn't download the image. Please try again.")
                return jsonify({"ok": True}), 200

            # Convert to base64 and process with unified handler
            image_base64 = base64.b64encode(photo_bytes).decode('utf-8')
            result = process_photo(image_base64, caption=caption)

            latency_ms = int((time.time() - start_time) * 1000)

            if "error" in result:
                send_message(chat_id, f"Could not process photo: {result['error']}")
                log_action("Photo", f"Error: {result['error'][:50]}", 0.0, latency_ms)
            else:
                # Format response based on type
                photo_type = result.get("type", "unknown")

                if photo_type == "receipt":
                    response = (
                        f"Receipt saved!\n\n"
                        f"Store: {result.get('store', 'Unknown')}\n"
                        f"Date: {result.get('date', 'Unknown')}\n"
                        f"Total: {result.get('total', '$0.00')}\n"
                        f"Category: {result.get('category', 'Other')}"
                    )
                else:
                    # Moment, screenshot, document, etc.
                    tags = result.get("tags", [])
                    tags_str = ", ".join(tags[:5]) if tags else "none"
                    mood = result.get("mood", "")

                    response = (
                        f"{result.get('message', 'Photo saved!')}\n\n"
                        f"{result.get('description', '')}\n\n"
                        f"Mood: {mood}\n"
                        f"Tags: {tags_str}"
                    )

                # Add auto-completed tasks info if any
                auto_completed = result.get("auto_completed", [])
                if auto_completed:
                    tasks_list = "\n".join([f"  ✓ {t['text'][:50]}" for t in auto_completed])
                    response += f"\n\n🎯 Auto-completed tasks:\n{tasks_list}"

                send_message(chat_id, response)
                log_action(f"Photo ({photo_type})", f"Saved: {result.get('summary', '')[:50]}", 1.0, latency_ms)

            print(f"[Cortex] Photo processed in {latency_ms}ms")

        except Exception as e:
            print(f"[Cortex] Photo error: {e}")
            import traceback
            traceback.print_exc()
            send_message(chat_id, f"Sorry, I encountered an error processing the photo: {str(e)[:100]}")
            latency_ms = int((time.time() - start_time) * 1000)
            log_action("Photo", f"Error: {str(e)[:50]}", 0.0, latency_ms)

        return jsonify({"ok": True}), 200

    # Handle text messages
    text = message.get("text", "").strip()

    if not text:
        return jsonify({"ok": True}), 200

    if len(text) > MAX_TEXT_LENGTH:
        send_message(chat_id, f"Message too long. Max {MAX_TEXT_LENGTH} characters.")
        return jsonify({"ok": True}), 200

    try:
        # Process through ADK agent with user_id for conversation memory
        response_text = process_message(text, user_id=str(chat_id))

        latency_ms = int((time.time() - start_time) * 1000)
        print(f"[Cortex] Telegram processed in {latency_ms}ms (user={chat_id}): {text[:50]}...")
        print(f"[Cortex] Response text ({len(response_text) if response_text else 0} chars): {response_text[:200] if response_text else 'EMPTY'}...")

        # Log to _System_Logs sheet for audit trail
        log_action(text, f"Telegram: {response_text[:50] if response_text else 'Empty'}...", 1.0, latency_ms)

        # Send response to Telegram
        if response_text:
            send_message(chat_id, response_text)
        else:
            print("[Cortex] Warning: Empty response from agent")
            send_message(chat_id, "I processed your request but couldn't generate a response.")

    except Exception as e:
        print(f"[Cortex] Telegram error: {e}")
        latency_ms = int((time.time() - start_time) * 1000)
        log_action(text, f"Error: {str(e)[:50]}", 0.0, latency_ms)
        send_message(chat_id, f"Sorry, I encountered an error: {str(e)[:100]}")

    return jsonify({"ok": True}), 200


@app.route("/migrate", methods=["POST"])
def run_migration():
    """
    Run embedding migration to convert List[float] to Vector type.

    This is a one-time migration endpoint. Call it once after deploying
    the Vector type fix to convert existing embeddings.
    """
    from .cortex_agent import migrate_embeddings_to_vector_type

    print("[Migration] Starting embedding migration...")
    result = migrate_embeddings_to_vector_type()
    print(f"[Migration] Complete: {result}")

    return jsonify(result), 200


# =============================================================================
# Scheduled Digest Endpoints (triggered by Cloud Scheduler)
# =============================================================================

DIGEST_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "5240954069")


@app.route("/digest/daily", methods=["POST", "GET"])
def daily_digest():
    """
    Send daily digest of pending tasks and upcoming events.
    Triggered by Cloud Scheduler at 8am daily.
    """
    from .cortex_agent import list_tasks, list_events
    from .telegram_bot import send_message
    from datetime import datetime, timezone, timedelta

    print("[Digest] Generating daily digest...")

    # Get pending tasks
    tasks_result = list_tasks(status="pending", limit=20)
    tasks = tasks_result.get("results", [])

    # Get upcoming events
    events_result = list_events(limit=10)
    events = events_result.get("results", [])

    # Build digest message
    est = timezone(timedelta(hours=-5))
    today = datetime.now(est).strftime("%A, %B %d")

    lines = [f"☀️ Good morning! Here's your digest for {today}:", ""]

    # Tasks section
    if tasks:
        lines.append(f"📋 *Pending Tasks ({len(tasks)}):*")
        for i, task in enumerate(tasks[:10], 1):
            text = task.get("text", task.get("summary", ""))[:60]
            due = task.get("due_date", "")
            due_str = f" (due: {due})" if due else ""
            lines.append(f"  {i}. {text}{due_str}")
        if len(tasks) > 10:
            lines.append(f"  ... and {len(tasks) - 10} more")
        lines.append("")
    else:
        lines.append("✅ No pending tasks - you're all caught up!")
        lines.append("")

    # Events section
    if events:
        lines.append(f"📅 *Upcoming Events ({len(events)}):*")
        for event in events[:5]:
            text = event.get("text", event.get("summary", ""))[:60]
            date = event.get("due_date", event.get("date", ""))
            lines.append(f"  • {text} ({date})")
        lines.append("")

    lines.append("Have a productive day! 💪")

    message = "\n".join(lines)
    print(f"[Digest] Sending daily digest to {DIGEST_CHAT_ID}")

    send_message(int(DIGEST_CHAT_ID), message)

    return jsonify({"status": "sent", "tasks": len(tasks), "events": len(events)}), 200


@app.route("/digest/weekly", methods=["POST", "GET"])
def weekly_digest():
    """
    Send weekly summary every Sunday at 10pm.
    Shows accomplishments, pending items, and stats.
    """
    from .cortex_agent import list_tasks, search_memories
    from .telegram_bot import send_message
    from datetime import datetime, timezone, timedelta

    print("[Digest] Generating weekly digest...")

    est = timezone(timedelta(hours=-5))
    now = datetime.now(est)

    # Get completed tasks (accomplishments)
    done_result = list_tasks(status="done", limit=50)
    done_tasks = done_result.get("results", [])

    # Get pending tasks
    pending_result = list_tasks(status="pending", limit=50)
    pending_tasks = pending_result.get("results", [])

    # Get all memories saved this week (approximate)
    all_memories = search_memories("", limit=100)
    total_memories = len(all_memories.get("results", []))

    # Build weekly summary
    lines = [
        f"📊 *Weekly Summary* - Week of {now.strftime('%B %d, %Y')}",
        "",
        "═══════════════════════════",
        ""
    ]

    # Accomplishments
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

    # Still pending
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

    # Stats
    lines.append("📈 *Stats:*")
    lines.append(f"  • Total memories: {total_memories}")
    lines.append(f"  • Tasks completed: {len(done_tasks)}")
    lines.append(f"  • Tasks pending: {len(pending_tasks)}")
    completion_rate = (len(done_tasks) / (len(done_tasks) + len(pending_tasks)) * 100) if (done_tasks or pending_tasks) else 0
    lines.append(f"  • Completion rate: {completion_rate:.0f}%")
    lines.append("")

    lines.append("Have a great week ahead! 🚀")

    message = "\n".join(lines)
    print(f"[Digest] Sending weekly digest to {DIGEST_CHAT_ID}")

    send_message(int(DIGEST_CHAT_ID), message)

    return jsonify({
        "status": "sent",
        "completed": len(done_tasks),
        "pending": len(pending_tasks)
    }), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    debug = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
