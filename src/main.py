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
    from .cortex_agent import process_message, process_receipt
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

    # Check if this is a photo message (receipt scanning)
    photo = message.get("photo")
    if photo:
        print(f"[Cortex] Received photo from {chat_id}, processing as receipt...")
        send_message(chat_id, "Processing your receipt...")

        try:
            # Download the photo
            photo_bytes = download_photo(photo)
            if not photo_bytes:
                send_message(chat_id, "Sorry, I couldn't download the image. Please try again.")
                return jsonify({"ok": True}), 200

            # Convert to base64 and process
            image_base64 = base64.b64encode(photo_bytes).decode('utf-8')
            result = process_receipt(image_base64)

            latency_ms = int((time.time() - start_time) * 1000)

            if "error" in result:
                send_message(chat_id, f"Could not process receipt: {result['error']}")
                log_action("Receipt photo", f"Error: {result['error'][:50]}", 0.0, latency_ms)
            else:
                # Format nice response
                response = (
                    f"Receipt saved!\n\n"
                    f"Store: {result.get('store', 'Unknown')}\n"
                    f"Date: {result.get('date', 'Unknown')}\n"
                    f"Total: {result.get('total', '$0.00')}\n"
                    f"Category: {result.get('category', 'Other')}"
                )
                send_message(chat_id, response)
                log_action("Receipt photo", f"Saved: {result.get('store')} - {result.get('total')}", 1.0, latency_ms)

            print(f"[Cortex] Receipt processed in {latency_ms}ms")

        except Exception as e:
            print(f"[Cortex] Receipt error: {e}")
            import traceback
            traceback.print_exc()
            send_message(chat_id, f"Sorry, I encountered an error processing the receipt: {str(e)[:100]}")
            latency_ms = int((time.time() - start_time) * 1000)
            log_action("Receipt photo", f"Error: {str(e)[:50]}", 0.0, latency_ms)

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


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    debug = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
