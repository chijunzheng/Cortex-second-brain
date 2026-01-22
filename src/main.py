"""
Cortex Main Entry Point

This module provides the Flask application that serves as the
Google Chat webhook endpoint for the Cortex Second Brain system.
"""

import os
from flask import Flask, request, jsonify

app = Flask(__name__)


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
    """
    # TODO: Implement chat webhook handling
    # F001: Text capture via chat
    raise NotImplementedError("Chat webhook not yet implemented")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port, debug=True)
