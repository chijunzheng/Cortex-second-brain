"""
Cortex Main Entry Point

Flask application serving as the webhook endpoint for Cortex Second Brain.
Now powered by Google's Agent Development Kit (ADK) with Gemini 2.5 Flash.
"""

# Enable faulthandler FIRST to get stack traces on SIGSEGV crashes
import faulthandler
import sys
faulthandler.enable(file=sys.stderr, all_threads=True)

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
    Handles text messages, photo messages, and document uploads (PDFs).
    """
    from .cortex_agent import process_message, process_photo, process_pdf, process_credit_card_statement, process_bank_statement, detect_pdf_type
    from .sheets_sync import is_file_processed, record_processed_file, get_file_hash, mark_file_completed
    from .telegram_bot import send_message, download_photo, download_document, is_pdf_document, is_image_document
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

    # Check if this is a document message (PDF, etc.)
    document = message.get("document")
    if document:
        caption = message.get("caption", "")
        print(f"[Cortex] Received document from {chat_id}: {document.get('file_name', 'unknown')}")

        # Handle PDF documents
        if is_pdf_document(document):
            try:
                # Download the PDF
                pdf_bytes, filename, mime_type = download_document(document)
                if not pdf_bytes:
                    send_message(chat_id, "Sorry, I couldn't download the PDF. Please try again.")
                    return jsonify({"ok": True}), 200

                # Check for duplicate file to avoid processing same PDF twice
                file_hash = get_file_hash(pdf_bytes)
                if is_file_processed(file_hash):
                    print(f"[Cortex] Duplicate PDF detected: {filename} (hash: {file_hash[:16]}...)")
                    send_message(chat_id, "This file has already been processed. Skipping to avoid duplicates.")
                    return jsonify({"ok": True}), 200

                # Record hash with status="processing" to prevent Telegram retry race condition
                # If processing crashes, status stays "processing" and allows retry
                # After success, we call mark_file_completed() to set status="completed"
                record_processed_file(file_hash, filename, account="", status="processing")
                print(f"[Cortex] Recorded file hash (status=processing): {file_hash[:16]}...")

                # Check if this is a financial statement based on caption or filename
                text_to_check = (caption + " " + filename).lower()

                # Credit card keywords (US + Canadian + generic)
                cc_keywords = [
                    "credit card", "cc statement", "card statement", "statement",
                    # US cards
                    "chase", "amex", "american express", "citi", "capital one",
                    "discover", "visa statement", "mastercard statement",
                    # Canadian cards
                    "cathay", "rogers", "td", "rbc", "scotiabank", "bmo", "cibc",
                    "tangerine", "simplii", "pc financial", "mbna"
                ]
                is_cc_statement = any(kw in text_to_check for kw in cc_keywords)

                # Bank statement keywords
                bank_keywords = [
                    "bank statement", "checking", "savings", "bank account", "chequing",
                    # US banks
                    "wells fargo", "boa", "bank of america",
                    # Canadian banks
                    "td bank", "rbc bank", "scotiabank", "bmo bank", "cibc bank"
                ]
                is_bank_statement = any(kw in text_to_check for kw in bank_keywords)

                # Extract account name from caption or filename
                account_name = "Credit Card" if is_cc_statement else "Bank Account"
                account_keywords = [
                    "chase", "amex", "american express", "citi", "capital one", "discover",
                    "wells fargo", "bank of america", "boa",
                    "cathay", "rogers", "td", "rbc", "scotiabank", "bmo", "cibc", "tangerine"
                ]
                for keyword in account_keywords:
                    if keyword in text_to_check:
                        account_name = keyword.title().replace("Boa", "Bank of America")
                        break

                # Route to appropriate processor
                if is_cc_statement:
                    send_message(chat_id, f"Processing {account_name} credit card statement...")
                    result = process_credit_card_statement(pdf_bytes, account_name=account_name, filename=filename)
                elif is_bank_statement:
                    send_message(chat_id, f"Processing {account_name} bank statement...")
                    result = process_bank_statement(pdf_bytes, account_name=account_name, filename=filename)
                else:
                    # No keywords found - use auto-detection
                    send_message(chat_id, "Analyzing PDF document...")
                    detected = detect_pdf_type(pdf_bytes)
                    detected_type = detected.get("type", "other")
                    detected_account = detected.get("account_name") or "Credit Card"

                    if detected_type == "credit_card_statement":
                        send_message(chat_id, f"Detected {detected_account} credit card statement. Extracting transactions...")
                        result = process_credit_card_statement(pdf_bytes, account_name=detected_account, filename=filename)
                    elif detected_type == "bank_statement":
                        send_message(chat_id, f"Detected {detected_account} bank statement. Extracting transactions...")
                        result = process_bank_statement(pdf_bytes, account_name=detected_account, filename=filename)
                    else:
                        # General PDF processing
                        result = process_pdf(pdf_bytes, filename=filename, user_id=str(chat_id))

                latency_ms = int((time.time() - start_time) * 1000)

                if "error" in result:
                    send_message(chat_id, f"Could not process PDF: {result['error']}")
                    log_action(f"PDF: {filename}", f"Error: {result['error'][:50]}", 0.0, latency_ms)
                else:
                    result_type = result.get("type", "")

                    if result_type == "credit_card_statement":
                        # Format category breakdown
                        categories = result.get("categories", [])
                        cat_lines = []
                        for cat, amount in categories[:5]:  # Top 5 categories
                            cat_lines.append(f"  {cat}: ${amount:.2f}")

                        response = (
                            f"Credit Card Statement Processed!\n\n"
                            f"Account: {result.get('account', 'Unknown')}\n"
                            f"Transactions: {result.get('transactions_saved', 0)} saved"
                        )
                        if result.get('duplicates_skipped', 0) > 0:
                            response += f" ({result['duplicates_skipped']} duplicates skipped)"
                        if result.get('receipts_matched', 0) > 0:
                            response += f"\nReceipts Matched: {result['receipts_matched']}"
                        response += (
                            f"\n\nTotal Charges: ${result.get('total_charges', 0):.2f}\n"
                            f"Total Credits: ${result.get('total_credits', 0):.2f}\n"
                            f"Net: ${result.get('net_total', 0):.2f}"
                        )
                        if cat_lines:
                            response += f"\n\nTop Categories:\n" + "\n".join(cat_lines)

                        log_action(f"CC Statement: {result.get('account')}", f"{result.get('transactions_saved')} transactions", 1.0, latency_ms)

                    elif result_type == "bank_statement":
                        # Format category breakdown
                        categories = result.get("categories", [])
                        cat_lines = []
                        for cat, amount in categories[:5]:
                            cat_lines.append(f"  {cat}: ${amount:.2f}")

                        response = (
                            f"Bank Statement Processed!\n\n"
                            f"Account: {result.get('account', 'Unknown')}\n"
                            f"Transactions: {result.get('transactions_saved', 0)} saved"
                        )
                        if result.get('duplicates_skipped', 0) > 0:
                            response += f" ({result['duplicates_skipped']} duplicates skipped)"
                        if result.get('receipts_matched', 0) > 0:
                            response += f"\nReceipts Matched: {result['receipts_matched']}"
                        response += (
                            f"\n\nIncome: ${result.get('total_income', 0):.2f}\n"
                            f"Expenses: ${result.get('total_expenses', 0):.2f}\n"
                            f"Net Cash Flow: ${result.get('net_cashflow', 0):.2f}"
                        )
                        if result.get('total_transfers', 0) > 0:
                            response += f"\nTransfers: ${result.get('total_transfers', 0):.2f}"
                        if cat_lines:
                            response += f"\n\nTop Categories:\n" + "\n".join(cat_lines)

                        log_action(f"Bank Statement: {result.get('account')}", f"{result.get('transactions_saved')} transactions", 1.0, latency_ms)

                    elif result_type == "receipt_pdf":
                        response = (
                            f"PDF Receipt processed!\n\n"
                            f"Store: {result.get('store', 'Unknown')}\n"
                            f"Date: {result.get('date', 'Unknown')}\n"
                            f"Total: {result.get('total', '$0.00')}"
                        )
                        log_action(f"PDF: {filename}", f"Saved: {result.get('title', '')[:50]}", 1.0, latency_ms)

                    else:
                        doc_type = result.get("document_type", "document")
                        key_info = result.get("key_info", {})
                        people = ", ".join(key_info.get("people", []))[:50] if key_info.get("people") else ""
                        dates = ", ".join(key_info.get("dates", []))[:30] if key_info.get("dates") else ""

                        response = (
                            f"PDF Document saved!\n\n"
                            f"Title: {result.get('title', filename)}\n"
                            f"Type: {doc_type.title()}\n"
                            f"Summary: {result.get('summary', '')[:200]}"
                        )
                        if people:
                            response += f"\nPeople: {people}"
                        if dates:
                            response += f"\nDates: {dates}"

                        log_action(f"PDF: {filename}", f"Saved: {result.get('title', '')[:50]}", 1.0, latency_ms)

                    send_message(chat_id, response)

                    # Mark file as completed AFTER successful processing
                    mark_file_completed(file_hash)

                print(f"[Cortex] PDF processed in {latency_ms}ms")

            except Exception as e:
                print(f"[Cortex] PDF error: {e}")
                import traceback
                traceback.print_exc()
                send_message(chat_id, f"Sorry, I encountered an error processing the PDF: {str(e)[:100]}")
                latency_ms = int((time.time() - start_time) * 1000)
                log_action(f"PDF", f"Error: {str(e)[:50]}", 0.0, latency_ms)

            return jsonify({"ok": True}), 200

        # Handle image documents (images sent as files)
        elif is_image_document(document):
            send_message(chat_id, "Processing your image...")
            try:
                img_bytes, filename, mime_type = download_document(document)
                if img_bytes:
                    image_base64 = base64.b64encode(img_bytes).decode('utf-8')
                    result = process_photo(image_base64, caption=caption, user_id=str(chat_id))
                    # Use same response handling as photo messages
                    latency_ms = int((time.time() - start_time) * 1000)
                    if "error" in result:
                        send_message(chat_id, f"Could not process image: {result['error']}")
                    else:
                        send_message(chat_id, f"{result.get('message', 'Image saved!')}\n\n{result.get('description', '')[:200]}")
                    log_action(f"Image: {filename}", f"Saved", 1.0, latency_ms)
            except Exception as e:
                send_message(chat_id, f"Sorry, I couldn't process the image: {str(e)[:100]}")
            return jsonify({"ok": True}), 200

        else:
            # Unsupported document type
            send_message(chat_id, f"Sorry, I can only process PDF documents and images. File type: {document.get('mime_type', 'unknown')}")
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

            # Convert to base64 and process with unified handler (includes Cloud Storage upload)
            image_base64 = base64.b64encode(photo_bytes).decode('utf-8')
            result = process_photo(image_base64, caption=caption, user_id=str(chat_id))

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
    Send smart daily digest with prioritized tasks and AI focus suggestion.

    Features (F080):
    - Smart task priority ordering (overdue, due today, due tomorrow, others)
    - Events grouped by time of day (morning/afternoon/evening)
    - AI-generated focus suggestion based on today's agenda
    - Encouraging empty state messages

    Triggered by Cloud Scheduler at 8am daily.
    """
    from .cortex_agent import list_tasks, list_events
    from .telegram_bot import send_message
    from datetime import datetime, timezone, timedelta

    print("[Digest] Generating smart daily digest...")

    # EST timezone
    est = timezone(timedelta(hours=-5))
    now = datetime.now(est)
    today_str = now.strftime("%Y-%m-%d")
    tomorrow_str = (now + timedelta(days=1)).strftime("%Y-%m-%d")
    today_display = now.strftime("%A, %B %d")

    # Get pending tasks (increased limit for better categorization)
    tasks_result = list_tasks(status="pending", limit=50)
    all_tasks = tasks_result.get("results", tasks_result.get("items", []))

    # Get upcoming events
    events_result = list_events(limit=15)
    all_events = events_result.get("results", events_result.get("items", []))

    # Categorize tasks by due date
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

    # Sort other tasks by priority (High > Medium > Low)
    other_tasks = _sort_tasks_by_priority(other_tasks)

    # Categorize events by time of day
    morning_events = []
    afternoon_events = []
    evening_events = []
    all_day_events = []

    for event in all_events:
        event_time = _extract_event_time(event)
        event_date = _extract_due_date(event, now)

        # Only include today's events in the time-grouped section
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

    # Build digest message
    lines = [f"☀️ Good morning! Here's your day ({today_display})", ""]

    # Check for completely empty state
    has_tasks = overdue_tasks or due_today_tasks or due_tomorrow_tasks or other_tasks
    has_events = morning_events or afternoon_events or evening_events or all_day_events

    if not has_tasks and not has_events:
        # Empty state - encouraging message
        lines.append("✨ Your day is clear!")
        lines.append("")
        lines.append("Great time to:")
        lines.append("  - Start that project you've been thinking about")
        lines.append("  - Learn something new")
        lines.append("  - Reach out to someone you haven't talked to in a while")
        lines.append("")
        lines.append("Enjoy your open day!")
    else:
        # Overdue tasks (highest priority)
        if overdue_tasks:
            lines.append("❗ OVERDUE")
            for task in overdue_tasks[:5]:
                text = task.get("text", task.get("summary", ""))[:55]
                due = _extract_due_date(task, now) or ""
                lines.append(f"  - {text} (was due: {due})")
            if len(overdue_tasks) > 5:
                lines.append(f"  ... and {len(overdue_tasks) - 5} more overdue")
            lines.append("")

        # Due today
        if due_today_tasks:
            lines.append("🚨 DUE TODAY")
            for task in due_today_tasks[:5]:
                text = task.get("text", task.get("summary", ""))[:60]
                lines.append(f"  - {text}")
            if len(due_today_tasks) > 5:
                lines.append(f"  ... and {len(due_today_tasks) - 5} more due today")
            lines.append("")

        # Due tomorrow
        if due_tomorrow_tasks:
            lines.append("⏰ DUE TOMORROW")
            for task in due_tomorrow_tasks[:3]:
                text = task.get("text", task.get("summary", ""))[:60]
                lines.append(f"  - {text}")
            if len(due_tomorrow_tasks) > 3:
                lines.append(f"  ... and {len(due_tomorrow_tasks) - 3} more")
            lines.append("")

        # Other pending tasks
        if other_tasks:
            lines.append(f"📋 OTHER TASKS ({len(other_tasks)} pending)")
            for task in other_tasks[:5]:
                text = task.get("text", task.get("summary", ""))[:55]
                priority = _get_task_priority(task)
                priority_str = f"[{priority}] " if priority != "Medium" else ""
                lines.append(f"  - {priority_str}{text}")
            if len(other_tasks) > 5:
                lines.append(f"  ... and {len(other_tasks) - 5} more")
            lines.append("")

        # Today's events by time of day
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
                for event in all_day_events[:3]:
                    text = event.get("text", event.get("summary", ""))[:55]
                    lines.append(f"  - {text}")

            lines.append("")

        # AI Focus Suggestion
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
    print(f"[Digest] Sending smart daily digest to {DIGEST_CHAT_ID}")

    send_message(int(DIGEST_CHAT_ID), message)

    return jsonify({
        "status": "sent",
        "overdue": len(overdue_tasks),
        "due_today": len(due_today_tasks),
        "due_tomorrow": len(due_tomorrow_tasks),
        "other_tasks": len(other_tasks),
        "events": len(morning_events) + len(afternoon_events) + len(evening_events) + len(all_day_events)
    }), 200


# =============================================================================
# Daily Digest Helper Functions (F080)
# =============================================================================

def _extract_due_date(item: dict, now) -> str:
    """
    Extract and normalize due date from a task or event.

    Handles various date formats and relative dates stored in entities.

    Args:
        item: Task or event dictionary
        now: Current datetime for relative date resolution

    Returns:
        Date string in YYYY-MM-DD format, or empty string if not found
    """
    from datetime import timedelta
    import re

    # Check direct due_date field
    due_date = item.get("due_date", "")
    if due_date and re.match(r"\d{4}-\d{2}-\d{2}", due_date):
        return due_date[:10]  # Return just the date part

    # Check entities for normalized dates
    entities = item.get("entities", {})
    if isinstance(entities, dict):
        dates = entities.get("dates", [])
        if dates and isinstance(dates, list):
            for date_entry in dates:
                if isinstance(date_entry, dict):
                    normalized = date_entry.get("normalized", "")
                    if normalized and re.match(r"\d{4}-\d{2}-\d{2}", normalized):
                        return normalized[:10]
                    # Try to parse raw date
                    raw = date_entry.get("raw", "").lower()
                    if "today" in raw:
                        return now.strftime("%Y-%m-%d")
                    elif "tomorrow" in raw:
                        return (now + timedelta(days=1)).strftime("%Y-%m-%d")

        # Check for due_date in entities (legacy format)
        entity_due = entities.get("due_date", "")
        if entity_due:
            if entity_due.lower() == "today":
                return now.strftime("%Y-%m-%d")
            elif entity_due.lower() == "tomorrow":
                return (now + timedelta(days=1)).strftime("%Y-%m-%d")
            elif re.match(r"\d{4}-\d{2}-\d{2}", entity_due):
                return entity_due[:10]

    # Check created_at for events (if no due date, use creation date as fallback)
    # This helps sort events that don't have explicit due dates
    created_at = item.get("created_at", "")
    if item.get("type") == "Event" or item.get("memory_type") == "Event":
        if created_at and re.match(r"\d{4}-\d{2}-\d{2}", created_at):
            return created_at[:10]

    return ""


def _extract_event_time(event: dict) -> dict:
    """
    Extract time information from an event.

    Args:
        event: Event dictionary

    Returns:
        Dict with 'hour' and 'minute' keys, or None if no time found
    """
    import re

    text = event.get("text", "") + " " + event.get("summary", "")

    # Look for time patterns: "3pm", "3:30pm", "15:00", "at 3"
    time_patterns = [
        r'(\d{1,2}):(\d{2})\s*(am|pm)',  # 3:30pm
        r'(\d{1,2})\s*(am|pm)',           # 3pm
        r'(\d{1,2}):(\d{2})',              # 15:00 (24-hour)
        r'at\s+(\d{1,2})\b',              # at 3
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

            # Convert to 24-hour format
            if am_pm == 'pm' and hour < 12:
                hour += 12
            elif am_pm == 'am' and hour == 12:
                hour = 0

            return {"hour": hour, "minute": minute}

    # Check entities for time info
    entities = event.get("entities", {})
    if isinstance(entities, dict):
        dates = entities.get("dates", [])
        for date_entry in dates:
            if isinstance(date_entry, dict):
                normalized = date_entry.get("normalized", "")
                # Look for time in ISO format: 2024-01-23T14:30:00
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
    """
    Format time info dict to human-readable string.

    Args:
        time_info: Dict with 'hour' and 'minute' keys

    Returns:
        Formatted time string like "9:00 AM" or "2:30 PM"
    """
    hour = time_info.get("hour", 12)
    minute = time_info.get("minute", 0)

    am_pm = "AM" if hour < 12 else "PM"
    display_hour = hour if hour <= 12 else hour - 12
    if display_hour == 0:
        display_hour = 12

    if minute > 0:
        return f"{display_hour}:{minute:02d} {am_pm}"
    else:
        return f"{display_hour}:00 {am_pm}"


def _get_task_priority(task: dict) -> str:
    """
    Get the priority level of a task.

    Args:
        task: Task dictionary

    Returns:
        Priority string: "Urgent", "High", "Medium", or "Low"
    """
    # Check metadata for priority
    metadata = task.get("metadata", {})
    if isinstance(metadata, dict):
        priority = metadata.get("priority", "")
        if priority in ("Urgent", "High", "Medium", "Low"):
            return priority

    # Check entities for priority
    entities = task.get("entities", {})
    if isinstance(entities, dict):
        priority = entities.get("priority", "")
        if priority in ("Urgent", "High", "Medium", "Low"):
            return priority

    # Infer from text
    text = task.get("text", "").lower()
    if any(word in text for word in ["urgent", "asap", "emergency", "critical"]):
        return "Urgent"
    elif any(word in text for word in ["important", "priority", "deadline"]):
        return "High"
    elif any(word in text for word in ["whenever", "no rush", "eventually"]):
        return "Low"

    return "Medium"


def _sort_tasks_by_priority(tasks: list) -> list:
    """
    Sort tasks by priority (Urgent > High > Medium > Low).

    Args:
        tasks: List of task dictionaries

    Returns:
        Sorted list of tasks
    """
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
    """
    Generate an AI-powered focus suggestion for the day.

    Uses Gemini to analyze the day's tasks and events and provide
    a brief, actionable focus suggestion.

    Falls back to rule-based suggestions if AI is unavailable.

    Args:
        overdue_tasks: List of overdue tasks
        due_today_tasks: List of tasks due today
        morning_events: List of morning events (tuples of event, time_info)
        afternoon_events: List of afternoon events
        evening_events: List of evening events
        other_tasks: List of other pending tasks

    Returns:
        Focus suggestion string
    """
    # Build context for AI
    total_events = len(morning_events) + len(afternoon_events) + len(evening_events)

    # Try AI-powered suggestion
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

    # Fallback to rule-based suggestions
    if overdue_tasks:
        overdue_text = overdue_tasks[0].get("text", "overdue item")[:40]
        return f"Clear that overdue backlog first - start with '{overdue_text}'."

    if total_events >= 3:
        if due_today_tasks:
            task_text = due_today_tasks[0].get("text", "your task")[:30]
            return f"Busy day with {total_events} meetings. Tackle '{task_text}' in between."
        else:
            return f"You have {total_events} meetings today. Block some focus time if you can."

    if due_today_tasks:
        if len(due_today_tasks) == 1:
            task_text = due_today_tasks[0].get("text", "your task")[:40]
            return f"One thing due today: '{task_text}'. Get it done early!"
        else:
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
        else:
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
    """
    Generate focus suggestion using Gemini AI.

    Args:
        (same as _generate_focus_suggestion)

    Returns:
        AI-generated focus suggestion, or None if unavailable
    """
    # Check if we're in production mode
    use_production = os.environ.get("ENVIRONMENT", "development").lower() == "production"
    if not use_production:
        return None

    try:
        from google import genai

        # Build a concise context for the AI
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

        # Clean up the response
        suggestion = suggestion.replace("Focus suggestion:", "").strip()
        suggestion = suggestion.strip('"\'')

        # Ensure reasonable length
        if len(suggestion) > 150:
            # Truncate at last sentence boundary
            sentences = suggestion.split(". ")
            suggestion = sentences[0]
            if not suggestion.endswith("."):
                suggestion += "."

        return suggestion if suggestion else None

    except Exception as e:
        print(f"[Digest] Gemini focus suggestion error: {e}")
        return None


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


# =============================================================================
# Smart Task Reminders (F064)
# =============================================================================

@app.route("/reminders/check", methods=["POST", "GET"])
def check_reminders():
    """
    Check for tasks needing reminders and send notifications.

    Triggered by Cloud Scheduler (suggested: 8am and 6pm daily).

    Sends reminders for:
    - Tasks due today
    - Tasks due tomorrow
    - Tasks pending > 7 days without a due date

    Returns:
        JSON with status and counts of reminders sent
    """
    from .cortex_agent import _send_task_reminders

    print("[Reminders] Check endpoint called")

    # Use the configured chat ID for reminders
    chat_id = int(DIGEST_CHAT_ID)

    result = _send_task_reminders(chat_id)

    print(f"[Reminders] Result: {result}")

    return jsonify(result), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    debug = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
