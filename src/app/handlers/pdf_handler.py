"""Telegram PDF processing helpers."""

import os
import time


def should_use_async_pdf() -> bool:
    """Check if PDF processing should be offloaded to a task queue."""
    return os.environ.get("TELEGRAM_PDF_ASYNC", "").lower() in {"1", "true", "yes"}


def process_pdf_document(chat_id: int, document: dict, caption: str) -> None:
    """
    Download and process a PDF document from Telegram.

    Handles duplicate detection, routing, and response messaging.
    """
    from ...cortex_agent import (
        process_pdf,
        process_credit_card_statement,
        process_bank_statement,
        detect_pdf_type,
    )
    from ...sheets_sync import (
        is_file_processed,
        is_file_processing,
        record_processed_file,
        get_file_hash,
        mark_file_completed,
        log_action,
    )
    from ...telegram_bot import send_message, download_document, is_pdf_document

    start_time = time.time()

    if not is_pdf_document(document):
        send_message(chat_id, "Sorry, I can only process PDF documents.")
        return

    try:
        # Download the PDF
        pdf_bytes, filename, mime_type = download_document(document)
        if not pdf_bytes:
            send_message(chat_id, "Sorry, I couldn't download the PDF. Please try again.")
            return

        caption_lower = caption.lower() if caption else ""
        force_reprocess = any(
            marker in caption_lower for marker in ("#reprocess", "/reprocess", "!reprocess")
        )

        # Check for duplicate file to avoid processing same PDF twice
        file_hash = get_file_hash(pdf_bytes)
        if is_file_processing(file_hash):
            print(f"[Cortex] File already in-flight, skipping duplicate trigger: {filename} ({file_hash[:16]}...)")
            send_message(
                chat_id,
                "This file is already being processed. Please wait for the current run to finish."
            )
            return

        if is_file_processed(file_hash) and not force_reprocess:
            print(f"[Cortex] Duplicate PDF detected: {filename} (hash: {file_hash[:16]}...)")
            send_message(
                chat_id,
                "This file has already been processed. "
                "Add #reprocess to the caption to force a re-run."
            )
            return

        if force_reprocess:
            print(f"[Cortex] Reprocess requested for: {filename} ({file_hash[:16]}...)")

        # Record hash with status="processing" to prevent Telegram retry race condition
        record_processed_file(file_hash, filename, account="", status="processing")
        print(f"[Cortex] Recorded file hash (status=processing): {file_hash[:16]}...")

        # Check if this is a financial statement based on caption or filename
        text_to_check = (caption + " " + filename).lower()

        # Credit card keywords (US + Canadian + generic)
        cc_keywords = [
            "credit card", "cc statement", "card statement", "statement",
            "chase", "amex", "american express", "citi", "capital one",
            "discover", "visa statement", "mastercard statement",
            "cathay", "rogers", "td", "rbc", "scotiabank", "bmo", "cibc",
            "tangerine", "simplii", "pc financial", "mbna"
        ]
        is_cc_statement = any(kw in text_to_check for kw in cc_keywords)

        # Bank statement keywords
        bank_keywords = [
            "bank statement", "checking", "savings", "bank account", "chequing",
            "wells fargo", "boa", "bank of america",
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
                response += (
                    f"\n\nTotal Charges: ${result.get('total_charges', 0):.2f}\n"
                    f"Total Credits: ${result.get('total_credits', 0):.2f}\n"
                    f"Net: ${result.get('net_total', 0):.2f}"
                )
                if cat_lines:
                    response += f"\n\nTop Categories:\n" + "\n".join(cat_lines)

                log_action(f"CC Statement: {result.get('account')}", f"{result.get('transactions_saved')} transactions", 1.0, latency_ms)

            elif result_type == "bank_statement":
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

            # Mark file as completed BEFORE sending response
            mark_file_completed(file_hash)
            send_message(chat_id, response)

        print(f"[Cortex] PDF processed in {latency_ms}ms")

    except Exception as e:
        print(f"[Cortex] PDF error: {e}")
        import traceback
        traceback.print_exc()
        send_message(chat_id, f"Sorry, I encountered an error processing the PDF: {str(e)[:100]}")
        latency_ms = int((time.time() - start_time) * 1000)
        log_action("PDF", f"Error: {str(e)[:50]}", 0.0, latency_ms)
