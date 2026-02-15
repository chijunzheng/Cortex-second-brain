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

from flask import Flask

from .app.handlers.pdf_handler import process_pdf_document as _process_pdf_document
from .app.routes.scheduled import DIGEST_CHAT_ID_DEFAULT, register_scheduled_routes
from .app.routes.webhooks import MAX_TEXT_LENGTH_DEFAULT, register_webhook_routes

app = Flask(__name__)

# Configuration
MAX_TEXT_LENGTH = MAX_TEXT_LENGTH_DEFAULT
DIGEST_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", DIGEST_CHAT_ID_DEFAULT)

register_webhook_routes(app, max_text_length=MAX_TEXT_LENGTH)
register_scheduled_routes(app, digest_chat_id=DIGEST_CHAT_ID)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    debug = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
