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
    """
    from .cortex_agent import process_message
    from .telegram_bot import send_message
    from .sheets_sync import log_action

    start_time = time.time()

    data = request.get_json()
    if not data or "message" not in data:
        return jsonify({"ok": True}), 200

    message = data.get("message", {})
    chat_id = message.get("chat", {}).get("id")
    text = message.get("text", "").strip()

    if not text or not chat_id:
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


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    debug = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
