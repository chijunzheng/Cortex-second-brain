"""
Cortex Main Entry Point

This module provides the Flask application that serves as the
Google Chat webhook endpoint for the Cortex Second Brain system.

Also serves a simple web UI for local testing.
"""

import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from .agent import (
    Memory,
    MemoryStatus,
    classify,
    detect_injection_attempt,
    extract_hashtags,
    format_search_results,
    generate_response,
    parse_force_type_command,
    sanitize_input,
    search,
    strip_hashtags,
)
from .firestore_client import save_memory
from .sheets_sync import append_to_master_index, log_action

app = Flask(__name__)

# Configuration constants
MAX_TEXT_LENGTH = 10000  # Maximum characters for captured text

# Static files directory (for local web UI)
STATIC_DIR = Path(__file__).parent.parent / "static"


def generate_memory_id() -> str:
    """
    Generate a unique memory ID with the cortex_ prefix.

    Returns:
        A unique ID in the format cortex_<8-char-hex>
    """
    return f"cortex_{uuid.uuid4().hex[:8]}"


@app.route("/", methods=["GET"])
def health():
    """Health check endpoint."""
    return jsonify({"status": "healthy", "service": "cortex"})


@app.route("/chat", methods=["POST"])
def chat_webhook():
    """
    Google Chat webhook endpoint.

    Receives messages from Google Chat and processes them through
    the Cortex agent for capture, classification, and retrieval.

    Expected request format:
    {
        "message": {
            "text": "The user's message text"
        }
    }

    Returns:
        Google Chat card response with confirmation
    """
    # F015: Record start time for latency tracking
    start_time = time.time()

    # Parse the incoming request
    data = request.get_json()

    if not data:
        return jsonify({"text": "Error: No data received"}), 400

    # Extract the message text from the Google Chat format
    message = data.get("message", {})
    text = message.get("text", "").strip()

    if not text:
        return jsonify({"text": "Please send a message to capture."}), 200

    # C001 Fix: Validate input length to prevent resource exhaustion
    if len(text) > MAX_TEXT_LENGTH:
        return (
            jsonify(
                {
                    "text": f"Message too long. Please keep it under {MAX_TEXT_LENGTH} characters."
                }
            ),
            400,
        )

    # =========================================================================
    # F051: Sanitize input for safe storage
    # =========================================================================
    # Remove null bytes and control characters before any processing
    text = sanitize_input(text)

    # =========================================================================
    # F050: Detect prompt injection attempts (informational)
    # =========================================================================
    # Since we use rule-based classification (not LLM), injections don't
    # affect system behavior. We detect them for security monitoring only.
    # The system continues normal operation - input is saved normally but
    # could be flagged in metadata for review.
    is_injection_attempt = detect_injection_attempt(text)
    # Note: is_injection_attempt can be used for logging or flagging in metadata
    # Currently we continue normal processing as the rule-based classifier
    # is immune to prompt injection manipulation

    # =========================================================================
    # F059: Check for !find search command
    # =========================================================================
    # If text starts with "!find", execute search and return results without saving
    # We check for both "!find " (with space) and "!find" (exact match) to handle
    # the edge case where someone types "!find " with trailing whitespace
    text_lower = text.lower()
    if text_lower.startswith("!find ") or text_lower == "!find":
        # Remove "!find" prefix (handles both "!find query" and "!find ")
        query = text[5:].strip() if len(text) > 5 else ""
        if not query:
            return jsonify({"text": "Please provide a search query after !find"}), 200

        results = search(query)
        response = format_search_results(results)

        # Log the search action
        latency_ms = int((time.time() - start_time) * 1000)
        log_action(text, "Search executed", 1.0, latency_ms)

        return jsonify(response), 200

    # =========================================================================
    # F060: Extract hashtags from input
    # =========================================================================
    # Extract tags before any other processing so they're available for metadata
    tags = extract_hashtags(text)

    # =========================================================================
    # F058: Check for force type commands (!task, !event, etc.)
    # =========================================================================
    forced_type_result = parse_force_type_command(text)

    if forced_type_result:
        # User explicitly specified the type - use it with high confidence
        forced_type, remaining_text = forced_type_result
        memory_type = forced_type
        confidence = 1.0  # Force type commands have 100% confidence
        # Use the remaining text (with command stripped) for the memory
        text_for_memory = remaining_text
        # Extract entities from the remaining text
        from .agent import extract_entities

        entities = extract_entities(remaining_text)
        reasoning = f"Forced type via !{forced_type.value.lower()} command"
    else:
        # Normal classification flow (F002-F012)
        classification = classify(text)
        memory_type = classification.memory_type
        confidence = classification.confidence
        entities = classification.entities
        reasoning = classification.reasoning
        # Keep the original text (optionally strip hashtags from stored text)
        text_for_memory = strip_hashtags(text) if tags else text

    # Add extracted tags to entities (F060)
    if tags:
        entities["tags"] = tags

    # F050: Flag injection attempts in metadata for security review
    if is_injection_attempt:
        entities["flags"] = entities.get("flags", []) + ["potential_injection"]

    # Generate a unique ID for this memory
    memory_id = generate_memory_id()

    # Get current timestamp in ISO format
    created_at = datetime.now(timezone.utc).isoformat()

    # Create the Memory object with classification results
    memory = Memory(
        id=memory_id,
        text=text_for_memory,
        memory_type=memory_type,
        status=MemoryStatus.PENDING,
        confidence=confidence,
        entities=entities,
        created_at=created_at,
    )

    # Save to Firestore (currently mocked with in-memory store)
    save_memory(memory)

    # Sync to Google Sheets (currently mocked with in-memory store)
    append_to_master_index(memory)

    # Generate and return the confirmation response
    response = generate_response(memory, "saved")

    # F015: Calculate latency and log the action
    latency_ms = int((time.time() - start_time) * 1000)
    action = f"Saved to {memory.memory_type.value}s"
    log_action(text, action, memory.confidence, latency_ms)

    return jsonify(response), 200


# =============================================================================
# Telegram Webhook Endpoint
# =============================================================================


@app.route("/telegram", methods=["POST"])
def telegram_webhook():
    """
    Telegram webhook endpoint.

    Receives messages from Telegram and processes them through
    the Cortex agent for capture, classification, and retrieval.
    """
    from .telegram_bot import format_card_as_telegram, send_message

    # F015: Record start time for latency tracking
    start_time = time.time()

    # Parse the incoming Telegram update
    data = request.get_json()

    if not data or "message" not in data:
        return jsonify({"ok": True}), 200

    message = data.get("message", {})
    chat_id = message.get("chat", {}).get("id")
    text = message.get("text", "").strip()

    if not text or not chat_id:
        return jsonify({"ok": True}), 200

    # C001 Fix: Validate input length
    if len(text) > MAX_TEXT_LENGTH:
        send_message(chat_id, f"Message too long. Please keep it under {MAX_TEXT_LENGTH} characters.")
        return jsonify({"ok": True}), 200

    # Sanitize input
    text = sanitize_input(text)

    # Check for injection attempts
    is_injection_attempt = detect_injection_attempt(text)

    # Check for !find search command
    text_lower = text.lower()
    if text_lower.startswith("!find ") or text_lower == "!find":
        query = text[5:].strip() if len(text) > 5 else ""
        if not query:
            send_message(chat_id, "Please provide a search query after !find")
            return jsonify({"ok": True}), 200

        results = search(query)
        from .telegram_bot import format_search_results_telegram
        response_text = format_search_results_telegram(results)
        send_message(chat_id, response_text)

        latency_ms = int((time.time() - start_time) * 1000)
        log_action(text, "Search executed", 1.0, latency_ms)
        return jsonify({"ok": True}), 200

    # Extract hashtags
    tags = extract_hashtags(text)

    # Check for force type commands
    forced_type_result = parse_force_type_command(text)

    if forced_type_result:
        forced_type, remaining_text = forced_type_result
        memory_type = forced_type
        confidence = 1.0
        text_for_memory = remaining_text
        from .agent import extract_entities
        entities = extract_entities(remaining_text)
        reasoning = f"Forced type via !{forced_type.value.lower()} command"
    else:
        classification = classify(text)
        memory_type = classification.memory_type
        confidence = classification.confidence
        entities = classification.entities
        reasoning = classification.reasoning
        text_for_memory = strip_hashtags(text) if tags else text

    if tags:
        entities["tags"] = tags

    if is_injection_attempt:
        entities["flags"] = entities.get("flags", []) + ["potential_injection"]

    memory_id = generate_memory_id()
    created_at = datetime.now(timezone.utc).isoformat()

    memory = Memory(
        id=memory_id,
        text=text_for_memory,
        memory_type=memory_type,
        status=MemoryStatus.PENDING,
        confidence=confidence,
        entities=entities,
        created_at=created_at,
    )

    # Save to Firestore
    try:
        save_memory(memory)
    except Exception as e:
        send_message(chat_id, f"❌ Error saving memory: {str(e)[:100]}")
        return jsonify({"ok": True}), 200

    # Sync to Google Sheets (ignore errors)
    try:
        append_to_master_index(memory)
    except Exception:
        pass  # Sheets sync is optional

    # Generate response and send to Telegram
    response = generate_response(memory, "saved")
    telegram_text = format_card_as_telegram(response)
    send_message(chat_id, telegram_text)

    # Log the action
    latency_ms = int((time.time() - start_time) * 1000)
    action = f"Saved to {memory.memory_type.value}s"
    log_action(text, action, memory.confidence, latency_ms)

    return jsonify({"ok": True}), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    debug = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
