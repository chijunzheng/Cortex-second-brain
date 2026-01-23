"""
Telegram Bot Integration for Cortex

Handles incoming messages from Telegram and converts responses
to Telegram-compatible format.
"""

import os
import requests
from typing import Optional

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_API_BASE = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"


def send_message(chat_id: int, text: str, parse_mode: str = None) -> dict:
    """Send a message to a Telegram chat."""
    if not text:
        print(f"[Telegram] Warning: Empty message text, skipping send")
        return {"ok": False, "error": "Empty message"}

    url = f"{TELEGRAM_API_BASE}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
    }
    # Only add parse_mode if specified (avoid HTML parsing issues)
    if parse_mode:
        payload["parse_mode"] = parse_mode

    print(f"[Telegram] Sending to {chat_id}: {text[:100]}...")

    try:
        response = requests.post(url, json=payload, timeout=10)
        result = response.json()

        if not result.get("ok"):
            print(f"[Telegram] Send error: {result}")
            # Retry without parse_mode if HTML parsing failed
            if parse_mode and "can't parse" in str(result).lower():
                print("[Telegram] Retrying without parse_mode...")
                payload.pop("parse_mode", None)
                response = requests.post(url, json=payload, timeout=10)
                result = response.json()

        return result
    except Exception as e:
        print(f"[Telegram] Request error: {e}")
        return {"ok": False, "error": str(e)}


def get_file_path(file_id: str) -> Optional[str]:
    """Get the file path for a Telegram file ID."""
    url = f"{TELEGRAM_API_BASE}/getFile"
    payload = {"file_id": file_id}

    try:
        response = requests.get(url, params=payload, timeout=10)
        result = response.json()

        if result.get("ok"):
            return result.get("result", {}).get("file_path")
        else:
            print(f"[Telegram] getFile error: {result}")
            return None
    except Exception as e:
        print(f"[Telegram] getFile request error: {e}")
        return None


def download_file(file_path: str) -> Optional[bytes]:
    """Download a file from Telegram servers."""
    url = f"https://api.telegram.org/file/bot{TELEGRAM_BOT_TOKEN}/{file_path}"

    try:
        response = requests.get(url, timeout=30)
        if response.status_code == 200:
            return response.content
        else:
            print(f"[Telegram] Download error: {response.status_code}")
            return None
    except Exception as e:
        print(f"[Telegram] Download request error: {e}")
        return None


def download_photo(photo_sizes: list) -> Optional[bytes]:
    """
    Download the best quality photo from Telegram.

    Args:
        photo_sizes: List of PhotoSize objects from Telegram

    Returns:
        Photo bytes or None if download failed
    """
    if not photo_sizes:
        return None

    # Get the largest photo (last in the list)
    best_photo = photo_sizes[-1]
    file_id = best_photo.get("file_id")

    if not file_id:
        return None

    print(f"[Telegram] Downloading photo: {file_id}")

    # Get file path
    file_path = get_file_path(file_id)
    if not file_path:
        return None

    # Download the file
    return download_file(file_path)


def format_card_as_telegram(card_response: dict) -> str:
    """
    Convert a Google Chat card response to Telegram HTML format.

    Args:
        card_response: The card response dict from generate_response()

    Returns:
        Formatted HTML string for Telegram
    """
    if "cards" not in card_response:
        return card_response.get("text", "")

    card = card_response["cards"][0]
    header = card.get("header", {})
    sections = card.get("sections", [])

    # Build message
    lines = []

    # Header
    title = header.get("title", "")
    subtitle = header.get("subtitle", "")
    if title:
        lines.append(f"<b>{title}</b>")
    if subtitle:
        lines.append(f"<i>{subtitle}</i>")

    lines.append("")  # Empty line

    # Sections
    for section in sections:
        widgets = section.get("widgets", [])
        for widget in widgets:
            if "textParagraph" in widget:
                text = widget["textParagraph"]["text"]
                # Convert <b> tags (already HTML compatible)
                lines.append(text)
            elif "buttons" in widget:
                # Show available actions
                buttons = widget["buttons"]
                actions = []
                for btn in buttons:
                    if "textButton" in btn:
                        action_name = btn["textButton"]["text"]
                        actions.append(action_name)
                if actions:
                    lines.append(f"\n<i>Actions: {' | '.join(actions)}</i>")

    return "\n".join(lines)


def format_search_results_telegram(results: list) -> str:
    """Format search results for Telegram."""
    if not results:
        return "No results found."

    lines = ["<b>🔍 Search Results</b>", ""]

    for i, memory in enumerate(results, 1):
        type_emoji = {
            "Task": "✅",
            "Event": "📅",
            "Note": "📝",
            "Memory": "💭",
            "Project": "📁",
            "Idea": "💡",
            "Inventory": "📦",
        }.get(memory.memory_type.value, "📄")

        preview = memory.text[:100] + "..." if len(memory.text) > 100 else memory.text
        lines.append(f"{i}. {type_emoji} <b>{memory.memory_type.value}</b>")
        lines.append(f"   {preview}")
        lines.append(f"   <i>ID: {memory.id}</i>")
        lines.append("")

    return "\n".join(lines)


def set_webhook(webhook_url: str) -> dict:
    """Set the Telegram webhook URL."""
    url = f"{TELEGRAM_API_BASE}/setWebhook"
    payload = {"url": webhook_url}
    response = requests.post(url, json=payload)
    return response.json()


def delete_webhook() -> dict:
    """Delete the current webhook."""
    url = f"{TELEGRAM_API_BASE}/deleteWebhook"
    response = requests.post(url)
    return response.json()


def get_webhook_info() -> dict:
    """Get current webhook info."""
    url = f"{TELEGRAM_API_BASE}/getWebhookInfo"
    response = requests.get(url)
    return response.json()
