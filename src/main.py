"""
Cortex Main Entry Point

This module provides the Flask application that serves as the
Google Chat webhook endpoint for the Cortex Second Brain system.
"""

import os
import time
import uuid
from datetime import datetime, timezone

from flask import Flask, jsonify, request

from .agent import Memory, MemoryStatus, classify, generate_response
from .firestore_client import save_memory
from .sheets_sync import append_to_master_index, log_action

app = Flask(__name__)

# Configuration constants
MAX_TEXT_LENGTH = 10000  # Maximum characters for captured text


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

    # Generate a unique ID for this memory
    memory_id = generate_memory_id()

    # Get current timestamp in ISO format
    created_at = datetime.now(timezone.utc).isoformat()

    # Classify the input text using the rule-based classifier (F002-F012)
    classification = classify(text)

    # Create the Memory object with classification results
    memory = Memory(
        id=memory_id,
        text=text,
        memory_type=classification.memory_type,
        status=MemoryStatus.PENDING,
        confidence=classification.confidence,
        entities=classification.entities,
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


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    debug = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
