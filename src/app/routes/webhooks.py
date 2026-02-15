"""Webhook and command route registration."""

import base64
import os
import time

from flask import jsonify, request

from ..handlers.pdf_handler import process_pdf_document, should_use_async_pdf
from ..handlers.telegram_dedupe import build_pdf_update_identity, claim_update_once


MAX_TEXT_LENGTH_DEFAULT = 10000
_CAPABILITY_TRIGGERS = {
    "what can you do",
    "what can you do?",
    "what can i do",
    "what can i do?",
    "help",
    "/help",
    "commands",
    "/commands",
}

_COMMAND_LIST_SUBSTRINGS = {
    "list commands",
    "list slash commands",
    "slash commands you support",
    "what commands do you support",
    "supported slash commands",
    "show commands",
}

_KB_QUERY_PREFIXES = (
    "search my drive for ",
    "what do my notes say about ",
    "what does my drive say about ",
    "find in my drive ",
)

_DRIVE_STRUCTURE_PHRASES = (
    "google drive folder structure",
    "my drive folder structure",
    "show my drive folders",
    "list my drive folders",
    "what is my drive structure",
)

_TRACKER_NL_PREFIX = "add to tracker "
_DRIVE_SAVE_QUERY_PHRASES = (
    "saved in google drive",
    "save in google drive",
    "is it in google drive",
    "is this in google drive",
)


def _normalize_text(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def _is_capability_request(text: str) -> bool:
    normalized = _normalize_text(text)
    if normalized in _CAPABILITY_TRIGGERS:
        return True
    return any(phrase in normalized for phrase in _COMMAND_LIST_SUBSTRINGS)


def _supported_commands_text() -> str:
    from ...services.cortex.command_catalog import render_commands_text

    return render_commands_text()


def _strip_markdown(text: str) -> str:
    """Fallback renderer when Telegram markdown is noisy or partially escaped."""
    cleaned = text or ""
    cleaned = cleaned.replace("**", "")
    cleaned = cleaned.replace("__", "")
    cleaned = cleaned.replace("`", "")
    cleaned = cleaned.replace("~~", "")
    return cleaned


def _extract_kb_query(text: str) -> str | None:
    command_text = (text or "").strip()
    lower = command_text.lower()
    if lower.startswith("/kb "):
        query = command_text[4:].strip()
        if query and not query.lower().startswith("sync"):
            return query
        return None

    normalized = _normalize_text(command_text)
    for prefix in _KB_QUERY_PREFIXES:
        if normalized.startswith(prefix):
            idx = lower.find(prefix)
            if idx >= 0:
                return command_text[idx + len(prefix) :].strip()
            return normalized[len(prefix) :].strip()
    return None


def _is_drive_structure_request(text: str) -> bool:
    normalized = _normalize_text(text)
    return any(phrase in normalized for phrase in _DRIVE_STRUCTURE_PHRASES)


def _extract_tracker_nl_append(text: str) -> str | None:
    raw = (text or "").strip()
    lower = raw.lower()
    if lower.startswith(_TRACKER_NL_PREFIX):
        return raw[len(_TRACKER_NL_PREFIX) :].strip()
    return None


def _is_drive_save_location_query(text: str) -> bool:
    normalized = _normalize_text(text)
    return any(phrase in normalized for phrase in _DRIVE_SAVE_QUERY_PHRASES)


def _detect_finance_intent(text: str) -> str | None:
    normalized = _normalize_text(text)
    if normalized.startswith("/dashboard"):
        return "dashboard"
    if normalized.startswith("/spending"):
        return "spending"
    if "dashboard" in normalized:
        return "dashboard"
    if "income" in normalized or "earnings" in normalized or "salary" in normalized:
        return "income"
    if "spending" in normalized or "expense" in normalized:
        return "spending"
    return None


def _parse_finance_period_for_intent(intent: str, text: str) -> dict:
    from ...services.cortex.finance_period_parser import parse_finance_period

    normalized = _normalize_text(text)
    default_mode = "this_month" if intent in {"dashboard", "income"} else "this_week"
    if intent == "spending":
        if normalized.endswith(" month") or normalized == "/spending month" or " this month" in normalized:
            default_mode = "this_month"
        if " last month" in normalized:
            default_mode = "last_month"
    return parse_finance_period(text, default_mode=default_mode).__dict__


def _format_drive_status_message(status: dict, sync_state: dict | None = None) -> str:
    lines = ["Drive Status"]
    lines.append(f"Connected: {'yes' if status.get('connected') else 'no'}")
    if status.get("oauth_configured") is False:
        lines.append("OAuth Configured: no (set DRIVE_CLIENT_ID and DRIVE_CLIENT_SECRET)")
    elif status.get("oauth_configured") is True:
        lines.append("OAuth Configured: yes")
    if status.get("message"):
        lines.append(status["message"])
    scopes = status.get("scopes") or []
    if scopes:
        lines.append(f"Scopes: {len(scopes)} granted")
    if status.get("token_expiry"):
        lines.append(f"Token Expiry: {status['token_expiry']}")
    if status.get("redirect_uri"):
        lines.append(f"OAuth Redirect URI: {status['redirect_uri']}")
    last_sync = (sync_state or {}).get("last_sync_at") or status.get("last_sync")
    if last_sync:
        lines.append(f"Last Sync: {last_sync}")
    return "\n".join(lines)


def _mirror_chat_turn_non_blocking(user_id: str, user_message: str, assistant_text: str) -> None:
    if not assistant_text:
        return
    try:
        from ...infrastructure.integrations.drive_docs import mirror_chat_turn_to_google_doc

        result = mirror_chat_turn_to_google_doc(
            user_id=str(user_id),
            user_message=user_message,
            assistant_response=assistant_text,
        )
        if not result.get("ok"):
            print(f"[DriveDocs] Mirror skipped/failed (user={user_id}): {result.get('error')}")
    except Exception as e:
        print(f"[DriveDocs] Mirror error (user={user_id}): {e}")


def _parse_dashboard_months(command_text: str) -> tuple[int | None, str | None]:
    """
    Parse `/dashboard` months argument.

    Supported:
    - /dashboard
    - /dashboard 3
    - /dashboard months=3
    - /dashboard months 3
    - /dashboard last 3 months
    """
    parts = command_text.strip().split()
    if len(parts) <= 1:
        return 1, None

    if parts[1].lower() in {"help", "--help", "-h"}:
        return None, (
            "Usage: /dashboard [months]\n"
            "Examples: /dashboard, /dashboard 3, /dashboard months=6\n"
            "Valid range: 1-12 months."
        )

    candidate = None
    for token in parts[1:]:
        token_lower = token.lower().strip()
        if token_lower.startswith("months=") or token_lower.startswith("m="):
            candidate = token_lower.split("=", 1)[1].strip()
            break
        if token_lower in {"month", "months", "last"}:
            continue
        candidate = token_lower
        break

    if not candidate:
        return None, (
            "Usage: /dashboard [months]\n"
            "Examples: /dashboard, /dashboard 3, /dashboard months=6\n"
            "Valid range: 1-12 months."
        )

    try:
        months = int(candidate)
    except ValueError:
        return None, (
            "Could not read months value.\n"
            "Usage: /dashboard [months]\n"
            "Valid range: 1-12 months."
        )

    if months < 1 or months > 12:
        return None, "Months must be between 1 and 12."

    return months, None


def _flag_enabled(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def _format_checkoff_reason(reason: str) -> str:
    mapping = {
        "unknown_code": "code not found",
        "expired_code": "code expired",
        "already_used": "code already used",
        "wrong_code_type": "wrong code type for this command",
        "no_codes": "no codes provided",
    }
    return mapping.get(reason, reason)


def _format_checkoff_response(command: str, outcome: dict) -> str:
    lines = [f"Check-off result ({command})", ""]

    applied = outcome.get("applied", [])
    failed = outcome.get("failed", [])

    if applied:
        lines.append("Applied:")
        for item in applied:
            code = item.get("code", "")
            target = item.get("target", "")
            item_type = item.get("type", "")
            lines.append(f"  - {code} [{item_type}] {target}")
        lines.append("")

    if failed:
        lines.append("Not applied:")
        for item in failed:
            code = item.get("code", "(missing)")
            reason = _format_checkoff_reason(str(item.get("reason", "unknown_error")))
            lines.append(f"  - {code}: {reason}")
        lines.append("")

    lines.append(f"Next: {outcome.get('suggestion', 'Use fresh digest codes and retry.')}")
    return "\n".join(lines).strip()


def _build_finance_response(intent: str, text: str) -> str:
    period = _parse_finance_period_for_intent(intent, text)

    from ...domain.finance.digests.spending_digest import (
        format_dashboard_telegram,
        format_digest_telegram,
        generate_dashboard_summary,
        generate_spending_digest,
    )

    if intent == "dashboard":
        summary = generate_dashboard_summary(
            months_included=int(period["months_included"]),
            start_date=str(period["start_date"]),
            end_date=str(period["end_date"]),
            period_label=str(period["label"]),
            period_mode=str(period["mode"]),
        )
        return format_dashboard_telegram(summary)

    if intent == "income":
        summary = generate_dashboard_summary(
            months_included=int(period["months_included"]),
            start_date=str(period["start_date"]),
            end_date=str(period["end_date"]),
            period_label=str(period["label"]),
            period_mode=str(period["mode"]),
        )
        income_total = float(summary.get("income_total", 0.0) or 0.0)
        expense_total = float(summary.get("expense_total", 0.0) or 0.0)
        net_cashflow = float(summary.get("net_cashflow", income_total - expense_total) or 0.0)
        savings_rate = float(summary.get("savings_rate", 0.0) or 0.0)
        return (
            f"Income Summary ({summary.get('month_label', period['label'])})\n"
            f"Income: ${income_total:,.2f}\n"
            f"Expenses: ${expense_total:,.2f}\n"
            f"Net Cashflow: ${net_cashflow:,.2f}\n"
            f"Savings Rate: {savings_rate:.1f}%"
        )

    digest = generate_spending_digest(
        period="month" if str(period.get("period")) == "month" else "week",
        start_date=str(period["start_date"]),
        end_date=str(period["end_date"]),
        period_label=str(period["label"]),
        months_included=int(period["months_included"]),
    )
    return format_digest_telegram(digest)


def _build_kb_search_response(user_id: str, query: str) -> str:
    from ...services.cortex.drive_kb_service import format_kb_results_for_telegram, search_drive_knowledge

    result = search_drive_knowledge(user_id=str(user_id), query=query, limit=5)
    if not result.get("ok"):
        return result.get("error", "Drive KB search failed.")
    return format_kb_results_for_telegram(result)


def _build_drive_ls_response(user_id: str, query: str = "", folders_only: bool = False) -> str:
    from ...services.cortex.drive_kb_service import format_drive_items_for_telegram, list_drive_items

    result = list_drive_items(user_id=str(user_id), query=query, folders_only=folders_only, limit=25)
    return format_drive_items_for_telegram(result)


def _format_tracker_rows_response(result: dict) -> str:
    if not result.get("ok"):
        return result.get("error", "Tracker read failed.")
    rows = result.get("rows", []) or []
    if not rows:
        return "Tracker is empty."

    lines = [f"Tracker Rows ({len(rows)})", ""]
    for idx, row in enumerate(rows[:20], 1):
        row_text = " | ".join(str(v) for v in row)
        lines.append(f"{idx}. {row_text}")
    return "\n".join(lines)


def register_webhook_routes(app, max_text_length: int = MAX_TEXT_LENGTH_DEFAULT) -> None:
    """Register health, chat, telegram, and migration routes."""

    @app.route("/", methods=["GET"])
    def health():
        return jsonify({
            "status": "healthy",
            "service": "cortex",
            "engine": "gemini-2.5-flash"
        })

    @app.route("/chat", methods=["POST"])
    def chat_webhook():
        from ...cortex_agent import process_message, get_inventory_location_summary
        from ...sheets_sync import log_action

        start_time = time.time()

        data = request.get_json()
        if not data:
            return jsonify({"text": "Error: No data received"}), 400

        message = data.get("message", {})
        text = message.get("text", "").strip()
        sender = message.get("sender", {})
        user_id = sender.get("name", "gchat_default")

        if not text:
            return jsonify({"text": "Please send a message."}), 200

        if len(text) > max_text_length:
            return jsonify({"text": f"Message too long. Max {max_text_length} characters."}), 400

        try:
            if _is_capability_request(text):
                return jsonify({"text": _supported_commands_text()}), 200

            if text.lower().startswith("/commands") or text.lower().startswith("/help"):
                return jsonify({"text": _supported_commands_text()}), 200

            finance_intent = _detect_finance_intent(text)
            if finance_intent:
                try:
                    response_text = _build_finance_response(finance_intent, text)
                    _mirror_chat_turn_non_blocking(user_id, text, response_text)
                    return jsonify({"text": response_text}), 200
                except Exception as e:
                    return jsonify({"text": f"Could not build finance summary: {str(e)[:120]}"}), 200

            kb_query = _extract_kb_query(text)
            if kb_query:
                response_text = _build_kb_search_response(str(user_id), kb_query)
                _mirror_chat_turn_non_blocking(user_id, text, response_text)
                return jsonify({"text": response_text}), 200

            if _is_drive_structure_request(text):
                response_text = _build_drive_ls_response(str(user_id), folders_only=True)
                _mirror_chat_turn_non_blocking(user_id, text, response_text)
                return jsonify({"text": response_text}), 200

            if _is_drive_save_location_query(text):
                from ...infrastructure.integrations.drive_auth import get_drive_status

                status = get_drive_status(str(user_id))
                if status.get("connected"):
                    response_text = (
                        "Memories are saved in Cortex memory first. "
                        "Drive mirror is connected, so chat turns can also be written to Google Docs."
                    )
                else:
                    response_text = (
                        "Memories are saved in Cortex memory first. "
                        "Drive mirror is currently not connected. Run /drive connect."
                    )
                _mirror_chat_turn_non_blocking(user_id, text, response_text)
                return jsonify({"text": response_text}), 200

            tracker_append = _extract_tracker_nl_append(text)
            if tracker_append:
                from ...services.cortex.task_tracker_service import append_tracker_row

                values = [v.strip() for v in tracker_append.split("|")]
                outcome = append_tracker_row(user_id=str(user_id), values=values)
                response_text = outcome.get("message", outcome.get("error", "Tracker update failed."))
                _mirror_chat_turn_non_blocking(user_id, text, response_text)
                return jsonify({"text": response_text}), 200

            lower_text = text.lower()
            if ("what do we have in the " in lower_text or "what's in the " in lower_text or "whats in the " in lower_text):
                for location in ("fridge", "pantry", "freezer"):
                    if location in lower_text:
                        summary = get_inventory_location_summary(location)
                        return jsonify({"text": summary.get("message", summary.get("error", "Could not fetch inventory."))}), 200

            response_text = process_message(text, user_id=user_id)

            latency_ms = int((time.time() - start_time) * 1000)
            print(f"[Cortex] Processed in {latency_ms}ms: {text[:50]}...")
            log_action(text, f"GChat: {response_text[:50]}...", 1.0, latency_ms)
            _mirror_chat_turn_non_blocking(user_id, text, response_text)

            return jsonify({"text": response_text}), 200

        except Exception as e:
            print(f"[Cortex] Error: {e}")
            latency_ms = int((time.time() - start_time) * 1000)
            log_action(text, f"Error: {str(e)[:50]}", 0.0, latency_ms)
            return jsonify({"text": f"Sorry, I encountered an error: {str(e)[:100]}"}), 200

    @app.route("/telegram", methods=["POST"])
    def telegram_webhook():
        from ...cortex_agent import (
            process_message,
            process_photo,
            apply_inventory_updates_from_receipt,
            skip_inventory_updates_from_receipt,
            set_inventory_location_snapshot,
            set_inventory_item_low,
            set_inventory_item_out,
            get_inventory_location_summary,
        )
        from ...telegram_bot import send_message, download_photo, download_document, is_pdf_document, is_image_document
        from ...sheets_sync import log_action

        start_time = time.time()

        data = request.get_json()
        if not data or "message" not in data:
            return jsonify({"ok": True}), 200

        message = data.get("message", {})
        chat_id = message.get("chat", {}).get("id")

        if not chat_id:
            return jsonify({"ok": True}), 200

        document = message.get("document")
        if document:
            caption = message.get("caption", "")
            print(f"[Cortex] Received document from {chat_id}: {document.get('file_name', 'unknown')}")

            if is_pdf_document(document):
                update_identity = build_pdf_update_identity(
                    update_id=data.get("update_id"),
                    message_id=message.get("message_id"),
                    chat_id=chat_id,
                    file_id=document.get("file_id"),
                )
                if not claim_update_once(update_identity, stage="webhook_pdf"):
                    print(
                        f"[Telegram] Duplicate PDF update ignored "
                        f"(identity={update_identity})"
                    )
                    return jsonify({"ok": True}), 200

                caption_lower = caption.lower() if caption else ""
                force_reprocess = any(
                    marker in caption_lower for marker in ("#reprocess", "/reprocess", "!reprocess")
                )

                if should_use_async_pdf():
                    from ...task_queue import enqueue_telegram_pdf_task, build_pdf_task_id

                    payload = {
                        "chat_id": chat_id,
                        "document": document,
                        "caption": caption,
                        "update_identity": update_identity,
                    }
                    task_id = build_pdf_task_id(update_identity)
                    service_url = request.url_root.rstrip("/")

                    if enqueue_telegram_pdf_task(payload, service_url, task_id=task_id):
                        return jsonify({"ok": True}), 200

                process_pdf_document(chat_id, document, caption)
                return jsonify({"ok": True}), 200

            if is_image_document(document):
                send_message(chat_id, "Processing your image...")
                try:
                    img_bytes, filename, mime_type = download_document(document)
                    if img_bytes:
                        image_base64 = base64.b64encode(img_bytes).decode('utf-8')
                        result = process_photo(image_base64, caption=caption, user_id=str(chat_id))
                        latency_ms = int((time.time() - start_time) * 1000)
                        if "error" in result:
                            send_message(chat_id, f"Could not process image: {result['error']}")
                        else:
                            send_message(chat_id, f"{result.get('message', 'Image saved!')}\n\n{result.get('description', '')[:200]}")
                        log_action(f"Image: {filename}", f"Saved", 1.0, latency_ms)
                except Exception as e:
                    send_message(chat_id, f"Sorry, I couldn't process the image: {str(e)[:100]}")
                return jsonify({"ok": True}), 200

            send_message(chat_id, f"Sorry, I can only process PDF documents and images. File type: {document.get('mime_type', 'unknown')}")
            return jsonify({"ok": True}), 200

        photo = message.get("photo")
        if photo:
            caption = message.get("caption", "")
            print(f"[Cortex] Received photo from {chat_id}, caption: {caption[:50] if caption else 'none'}...")
            send_message(chat_id, "Analyzing your photo...")

            try:
                photo_bytes = download_photo(photo)
                if not photo_bytes:
                    send_message(chat_id, "Sorry, I couldn't download the image. Please try again.")
                    return jsonify({"ok": True}), 200

                image_base64 = base64.b64encode(photo_bytes).decode('utf-8')
                result = process_photo(image_base64, caption=caption, user_id=str(chat_id))

                latency_ms = int((time.time() - start_time) * 1000)

                if "error" in result:
                    send_message(chat_id, f"Could not process photo: {result['error']}")
                    log_action("Photo", f"Error: {result['error'][:50]}", 0.0, latency_ms)
                else:
                    photo_type = result.get("type", "unknown")

                    if photo_type == "receipt":
                        response = (
                            f"Receipt saved!\n\n"
                            f"Store: {result.get('store', 'Unknown')}\n"
                            f"Date: {result.get('date', 'Unknown')}\n"
                            f"Total: {result.get('total', '$0.00')}\n"
                            f"Category: {result.get('category', 'Other')}"
                        )
                        pending_count = int(result.get("inventory_pending_count", 0) or 0)
                        receipt_id = result.get("receipt_id", "")
                        if pending_count > 0 and receipt_id:
                            response += (
                                f"\n\nInventory pending: {pending_count} item(s).\n"
                                f"Confirm: /inv ok {receipt_id}\n"
                                f"Skip: /inv skip {receipt_id}"
                            )
                    else:
                        tags = result.get("tags", [])
                        tags_str = ", ".join(tags[:5]) if tags else "none"
                        mood = result.get("mood", "")

                        response = (
                            f"{result.get('message', 'Photo saved!')}\n\n"
                            f"{result.get('description', '')}\n\n"
                            f"Mood: {mood}\n"
                            f"Tags: {tags_str}"
                        )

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

        text = message.get("text", "").strip()

        if not text:
            return jsonify({"ok": True}), 200

        if len(text) > max_text_length:
            send_message(chat_id, f"Message too long. Max {max_text_length} characters.")
            return jsonify({"ok": True}), 200

        if _is_capability_request(text):
            commands_text = _supported_commands_text()
            send_message(chat_id, commands_text)
            _mirror_chat_turn_non_blocking(str(chat_id), text, commands_text)
            return jsonify({"ok": True}), 200

        if text.lower().startswith("/tick") or text.lower().startswith("/done") or text.lower().startswith("/paid"):
            if not _flag_enabled("DIGEST_CHECKOFF_ENABLED", default=True):
                send_message(chat_id, "Digest check-off is currently disabled.")
                return jsonify({"ok": True}), 200

            parts = text.strip().split()
            command = parts[0].lower()
            codes = parts[1:]

            mode = "mixed"
            if command == "/done":
                mode = "task"
            elif command == "/paid":
                mode = "bill"

            try:
                from ...services.cortex.digest_action_service import apply_digest_codes

                outcome = apply_digest_codes(chat_id=int(chat_id), codes=codes, mode=mode)
                response_text = _format_checkoff_response(command, outcome)
                send_message(chat_id, response_text)
                _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
            except Exception as e:
                print(f"[Cortex] Check-off command error: {e}")
                send_message(chat_id, f"Check-off failed: {str(e)[:100]}")
            return jsonify({"ok": True}), 200

        if text.lower().startswith("/drive"):
            parts = text.strip().split(maxsplit=2)
            subcmd = parts[1].lower() if len(parts) > 1 else "status"

            if subcmd == "connect":
                try:
                    from ...infrastructure.integrations.drive_auth import build_oauth_authorization_url

                    redirect_uri = os.environ.get("DRIVE_OAUTH_REDIRECT_URI") or (
                        request.url_root.rstrip("/") + "/drive/oauth/callback"
                    )
                    result = build_oauth_authorization_url(user_id=str(chat_id), redirect_uri=redirect_uri)
                    if result.get("ok"):
                        response_text = (
                            "Google Drive connect URL:\n"
                            f"{result.get('authorization_url')}\n\n"
                            "Open this link to authorize Cortex."
                        )
                        send_message(chat_id, response_text)
                    else:
                        response_text = f"Drive connect failed: {result.get('error', 'Unknown error')}"
                        send_message(chat_id, response_text)
                    _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
                except Exception as e:
                    response_text = f"Drive connect failed: {str(e)[:100]}"
                    send_message(chat_id, response_text)
                    _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
                return jsonify({"ok": True}), 200

            if subcmd == "ls":
                query = parts[2].strip() if len(parts) > 2 else ""
                response_text = _build_drive_ls_response(str(chat_id), query=query, folders_only=not bool(query))
                send_message(chat_id, response_text)
                _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
                return jsonify({"ok": True}), 200

            if subcmd == "status":
                try:
                    from ...infrastructure.integrations.drive_auth import get_drive_status
                    from ...services.cortex.drive_kb_service import get_drive_sync_state

                    status = get_drive_status(str(chat_id))
                    sync_state = get_drive_sync_state(str(chat_id))
                    response_text = _format_drive_status_message(status, sync_state)
                    send_message(chat_id, response_text)
                    _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
                except Exception as e:
                    response_text = f"Could not load drive status: {str(e)[:100]}"
                    send_message(chat_id, response_text)
                    _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
                return jsonify({"ok": True}), 200

            response_text = "Usage: /drive connect, /drive status, or /drive ls [query]"
            send_message(chat_id, response_text)
            _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
            return jsonify({"ok": True}), 200

        if text.lower().startswith("/kb"):
            try:
                lower = text.lower().strip()
                if lower == "/kb sync":
                    from ...services.cortex.drive_kb_service import sync_drive_knowledge

                    send_message(chat_id, "Syncing Drive knowledge base...")
                    result = sync_drive_knowledge(user_id=str(chat_id))
                    if result.get("ok"):
                        response_text = result.get("message", "Drive KB sync complete.")
                        send_message(chat_id, response_text)
                    else:
                        response_text = result.get("error", "Drive KB sync failed.")
                        send_message(chat_id, response_text)
                    _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
                    return jsonify({"ok": True}), 200

                kb_query = _extract_kb_query(text)
                if not kb_query:
                    response_text = "Usage: /kb <query> or /kb sync"
                    send_message(chat_id, response_text)
                    _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
                    return jsonify({"ok": True}), 200

                response_text = _build_kb_search_response(str(chat_id), kb_query)
                send_message(chat_id, response_text)
                _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
            except Exception as e:
                send_message(chat_id, f"KB query failed: {str(e)[:100]}")
            return jsonify({"ok": True}), 200

        if text.lower().startswith("/tracker"):
            from ...services.cortex.task_tracker_service import (
                append_tracker_row,
                get_tracker_status,
                read_tracker_rows,
                set_tracker_sheet,
                update_tracker_cell,
            )

            parts = text.strip().split(maxsplit=2)
            subcmd = parts[1].lower() if len(parts) > 1 else "status"

            if subcmd == "set":
                if len(parts) < 3:
                    response_text = "Usage: /tracker set <sheet-url-or-id>"
                else:
                    outcome = set_tracker_sheet(user_id=str(chat_id), spreadsheet_input=parts[2].strip())
                    response_text = outcome.get("message", outcome.get("error", "Tracker setup failed."))
                send_message(chat_id, response_text)
                _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
                return jsonify({"ok": True}), 200

            if subcmd == "status":
                outcome = get_tracker_status(user_id=str(chat_id))
                if outcome.get("ok"):
                    response_text = (
                        "Tracker Status\n"
                        f"Connected: yes\n"
                        f"Title: {outcome.get('title', 'Unknown')}\n"
                        f"Sheet: {outcome.get('active_sheet', '')}\n"
                        f"Rows: {outcome.get('row_count', 0)}\n"
                        f"ID: {outcome.get('spreadsheet_id', '')}"
                    )
                else:
                    response_text = outcome.get("message", outcome.get("error", "Tracker status unavailable."))
                send_message(chat_id, response_text)
                _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
                return jsonify({"ok": True}), 200

            if subcmd == "read":
                range_name = parts[2].strip() if len(parts) > 2 else ""
                outcome = read_tracker_rows(user_id=str(chat_id), range_name=range_name, limit=20)
                response_text = _format_tracker_rows_response(outcome)
                send_message(chat_id, response_text)
                _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
                return jsonify({"ok": True}), 200

            if subcmd == "append":
                if len(parts) < 3:
                    response_text = "Usage: /tracker append <value1|value2|...>"
                else:
                    values = [v.strip() for v in parts[2].split("|")]
                    outcome = append_tracker_row(user_id=str(chat_id), values=values)
                    response_text = outcome.get("message", outcome.get("error", "Tracker append failed."))
                send_message(chat_id, response_text)
                _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
                return jsonify({"ok": True}), 200

            if subcmd == "update":
                if len(parts) < 3 or " " not in parts[2].strip():
                    response_text = "Usage: /tracker update <A1> <value>"
                else:
                    tail = parts[2].strip()
                    cell, value = tail.split(" ", 1)
                    outcome = update_tracker_cell(user_id=str(chat_id), cell=cell, value=value)
                    response_text = outcome.get("message", outcome.get("error", "Tracker update failed."))
                send_message(chat_id, response_text)
                _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
                return jsonify({"ok": True}), 200

            response_text = (
                "Tracker commands:\n"
                "/tracker set <sheet-url-or-id>\n"
                "/tracker status\n"
                "/tracker read [range]\n"
                "/tracker append <value1|value2|...>\n"
                "/tracker update <A1> <value>"
            )
            send_message(chat_id, response_text)
            _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
            return jsonify({"ok": True}), 200

        if text.lower().startswith("/inv"):
            try:
                command_text = text.strip()
                lower = command_text.lower()

                if lower.startswith("/inv ok "):
                    receipt_id = command_text.split(maxsplit=2)[2].strip()
                    result = apply_inventory_updates_from_receipt(receipt_id)
                    send_message(chat_id, result.get("message", f"Applied updates for {receipt_id}."))
                    return jsonify({"ok": True}), 200

                if lower.startswith("/inv skip "):
                    receipt_id = command_text.split(maxsplit=2)[2].strip()
                    result = skip_inventory_updates_from_receipt(receipt_id)
                    send_message(chat_id, result.get("message", f"Skipped updates for {receipt_id}."))
                    return jsonify({"ok": True}), 200

                if lower.startswith("/inv have "):
                    payload = command_text[10:].strip()
                    if ":" not in payload:
                        send_message(chat_id, "Usage: /inv have <location>: item1, item2")
                        return jsonify({"ok": True}), 200
                    location, items_csv = payload.split(":", 1)
                    result = set_inventory_location_snapshot(location.strip(), items_csv.strip())
                    send_message(chat_id, result.get("message", "Inventory snapshot updated."))
                    return jsonify({"ok": True}), 200

                if lower.startswith("/inv low "):
                    item = command_text[9:].strip()
                    result = set_inventory_item_low(item)
                    send_message(chat_id, result.get("message", result.get("error", "Could not update item.")))
                    return jsonify({"ok": True}), 200

                if lower.startswith("/inv out "):
                    item = command_text[9:].strip()
                    result = set_inventory_item_out(item)
                    send_message(chat_id, result.get("message", result.get("error", "Could not update item.")))
                    return jsonify({"ok": True}), 200

                if lower.strip() == "/inv":
                    send_message(
                        chat_id,
                        "Inventory commands:\n"
                        "/inv <location>\n"
                        "/inv have <location>: item1, item2\n"
                        "/inv low <item>\n"
                        "/inv out <item>\n"
                        "/inv ok <receipt_id>\n"
                        "/inv skip <receipt_id>"
                    )
                    return jsonify({"ok": True}), 200

                location = command_text[5:].strip()
                result = get_inventory_location_summary(location)
                send_message(chat_id, result.get("message", result.get("error", "Could not fetch inventory.")))
                return jsonify({"ok": True}), 200
            except Exception as e:
                print(f"[Cortex] /inv command error: {e}")
                send_message(chat_id, f"Inventory command failed: {str(e)[:100]}")
                return jsonify({"ok": True}), 200

        lower_text = text.lower()
        if ("what do we have in the " in lower_text or "what's in the " in lower_text or "whats in the " in lower_text):
            try:
                for location in ("fridge", "pantry", "freezer"):
                    if location in lower_text:
                        result = get_inventory_location_summary(location)
                        send_message(chat_id, result.get("message", result.get("error", "Could not fetch inventory.")))
                        return jsonify({"ok": True}), 200
            except Exception as e:
                print(f"[Cortex] inventory query shortcut error: {e}")

        if text.lower().startswith("/kitchen"):
            try:
                from ...domain.finance.digests.kitchen_digest import generate_kitchen_digest, format_kitchen_digest_telegram
                digest = generate_kitchen_digest()
                send_message(chat_id, format_kitchen_digest_telegram(digest))
            except Exception as e:
                print(f"[Cortex] Kitchen digest command error: {e}")
                send_message(chat_id, f"Error generating kitchen digest: {str(e)[:100]}")
            return jsonify({"ok": True}), 200

        if text.lower().startswith("/spending"):
            try:
                send_message(chat_id, "Building your spending digest...")
                response_text = _build_finance_response("spending", text)
                send_message(chat_id, response_text)
                _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
            except Exception as e:
                print(f"[Cortex] Spending command error: {e}")
                send_message(chat_id, f"Error generating digest: {str(e)[:100]}")
            return jsonify({"ok": True}), 200

        if text.lower().startswith("/dashboard"):
            try:
                send_message(chat_id, "Building your dashboard...")
                response_text = _build_finance_response("dashboard", text)
                send_message(chat_id, response_text)
                _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
            except Exception as e:
                print(f"[Cortex] Dashboard command error: {e}")
                send_message(chat_id, f"Error generating dashboard: {str(e)[:100]}")
            return jsonify({"ok": True}), 200

        # Natural-language shortcuts before generic agent fallback.
        nl_finance_intent = _detect_finance_intent(text)
        if nl_finance_intent:
            try:
                response_text = _build_finance_response(nl_finance_intent, text)
                send_message(chat_id, response_text)
                _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
                return jsonify({"ok": True}), 200
            except Exception as e:
                send_message(chat_id, f"Could not build finance summary: {str(e)[:100]}")
                return jsonify({"ok": True}), 200

        kb_query = _extract_kb_query(text)
        if kb_query:
            try:
                response_text = _build_kb_search_response(str(chat_id), kb_query)
                send_message(chat_id, response_text)
                _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
                return jsonify({"ok": True}), 200
            except Exception as e:
                send_message(chat_id, f"KB query failed: {str(e)[:100]}")
                return jsonify({"ok": True}), 200

        if _is_drive_structure_request(text):
            response_text = _build_drive_ls_response(str(chat_id), folders_only=True)
            send_message(chat_id, response_text)
            _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
            return jsonify({"ok": True}), 200

        tracker_append = _extract_tracker_nl_append(text)
        if tracker_append:
            from ...services.cortex.task_tracker_service import append_tracker_row

            values = [v.strip() for v in tracker_append.split("|")]
            outcome = append_tracker_row(user_id=str(chat_id), values=values)
            response_text = outcome.get("message", outcome.get("error", "Tracker append failed."))
            send_message(chat_id, response_text)
            _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
            return jsonify({"ok": True}), 200

        if _is_drive_save_location_query(text):
            from ...infrastructure.integrations.drive_auth import get_drive_status

            status = get_drive_status(str(chat_id))
            if status.get("connected"):
                response_text = (
                    "Memories are saved in Cortex memory first. "
                    "Drive mirror is connected, so chat turns can also be written to Google Docs."
                )
            else:
                response_text = (
                    "Memories are saved in Cortex memory first. "
                    "Drive mirror is currently not connected. Run /drive connect."
                )
            send_message(chat_id, response_text)
            _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
            return jsonify({"ok": True}), 200

        try:
            response_text = process_message(text, user_id=str(chat_id))

            latency_ms = int((time.time() - start_time) * 1000)
            print(f"[Cortex] Telegram processed in {latency_ms}ms (user={chat_id}): {text[:50]}...")
            print(f"[Cortex] Response text ({len(response_text) if response_text else 0} chars): {response_text[:200] if response_text else 'EMPTY'}...")

            log_action(text, f"Telegram: {response_text[:50] if response_text else 'Empty'}...", 1.0, latency_ms)

            if response_text:
                # Agent responses are frequently Markdown; request Telegram markdown rendering.
                send_message(chat_id, _strip_markdown(response_text), parse_mode="Markdown")
                _mirror_chat_turn_non_blocking(str(chat_id), text, response_text)
            else:
                print("[Cortex] Warning: Empty response from agent")
                send_message(chat_id, "I processed your request but couldn't generate a response.")

        except Exception as e:
            print(f"[Cortex] Telegram error: {e}")
            latency_ms = int((time.time() - start_time) * 1000)
            log_action(text, f"Error: {str(e)[:50]}", 0.0, latency_ms)
            send_message(chat_id, f"Sorry, I encountered an error: {str(e)[:100]}")

        return jsonify({"ok": True}), 200

    @app.route("/telegram/process_pdf", methods=["POST"])
    def telegram_process_pdf():
        from ...telegram_bot import is_pdf_document

        data = request.get_json() or {}
        chat_id = data.get("chat_id")
        document = data.get("document")
        caption = data.get("caption", "")

        if not chat_id or not document:
            return jsonify({"ok": False, "error": "Missing chat_id or document"}), 400
        if not is_pdf_document(document):
            return jsonify({"ok": False, "error": "Document is not a PDF"}), 400

        process_pdf_document(chat_id, document, caption)
        return jsonify({"ok": True}), 200

    @app.route("/drive/connect", methods=["GET"])
    def drive_connect():
        from ...infrastructure.integrations.drive_auth import build_oauth_authorization_url

        user_id = request.args.get("user_id", "").strip()
        if not user_id:
            return jsonify({"ok": False, "error": "Missing required user_id query parameter."}), 400

        redirect_uri = request.args.get("redirect_uri", "").strip() or (
            request.url_root.rstrip("/") + "/drive/oauth/callback"
        )
        result = build_oauth_authorization_url(user_id=user_id, redirect_uri=redirect_uri)
        status_code = 200 if result.get("ok") else 400
        return jsonify(result), status_code

    @app.route("/drive/oauth/callback", methods=["GET"])
    def drive_oauth_callback():
        from ...infrastructure.integrations.drive_auth import exchange_oauth_code

        code = request.args.get("code", "").strip()
        state = request.args.get("state", "").strip()
        if not code or not state:
            return "Missing code or state.", 400

        result = exchange_oauth_code(code=code, state=state)
        if result.get("ok"):
            return "Google Drive connected successfully. You can return to Telegram.", 200
        return f"Drive OAuth failed: {result.get('error', 'Unknown error')}", 400

    @app.route("/drive/status", methods=["GET"])
    def drive_status():
        from ...infrastructure.integrations.drive_auth import get_drive_status
        from ...services.cortex.drive_kb_service import get_drive_sync_state

        user_id = request.args.get("user_id", "").strip()
        if not user_id:
            return jsonify({"ok": False, "error": "Missing required user_id query parameter."}), 400

        status = get_drive_status(user_id)
        sync_state = get_drive_sync_state(user_id)
        return jsonify({"ok": True, "drive": status, "sync": sync_state}), 200

    @app.route("/migrate", methods=["POST"])
    def run_migration():
        from ...cortex_agent import migrate_embeddings_to_vector_type

        print("[Migration] Starting embedding migration...")
        result = migrate_embeddings_to_vector_type()
        print(f"[Migration] Complete: {result}")

        return jsonify(result), 200
