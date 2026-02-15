"""PDF and statement processing service extracted from cortex_agent."""

from datetime import datetime

from ... import cortex_agent as _agent

EST = _agent.EST
MemoryType = _agent.MemoryType
_save_memory = _agent._save_memory
save_transaction_to_firestore = _agent.save_transaction_to_firestore
save_transactions_to_firestore_batch = _agent.save_transactions_to_firestore_batch
_transaction_dedupe_key = _agent._transaction_dedupe_key


def detect_pdf_type(pdf_bytes: bytes) -> dict:
    """
    Detect the type of PDF document using Gemini.

    Quickly classifies the PDF to determine routing:
    - credit_card_statement: Credit card statement with transactions
    - bank_statement: Bank account statement with transactions
    - receipt: Receipt or invoice
    - other: Other document types

    Args:
        pdf_bytes: Raw PDF file bytes

    Returns:
        dict with "type" and "account_name" (if detected)
    """
    from google import genai
    from google.genai import types

    print(f"[PDF Detect] Classifying PDF ({len(pdf_bytes)} bytes)...")

    try:
        client = genai.Client()

        classification_prompt = """Quickly classify this PDF document. Look at the first page and determine:

1. Is this a CREDIT CARD STATEMENT? (shows credit card transactions, payments, balances)
2. Is this a BANK STATEMENT? (shows checking/savings account transactions, deposits, withdrawals)
3. Is this a RECEIPT or INVOICE? (single purchase, one merchant, one total)
4. Is this something else? (article, contract, form, etc.)

Also identify the bank/card issuer name if visible (e.g., "Chase", "Amex", "TD", "RBC", "Cathay", "Rogers").

Respond in this exact JSON format:
{
    "type": "credit_card_statement" or "bank_statement" or "receipt" or "other",
    "account_name": "Bank/Card Name" or "Unknown",
    "confidence": "high" or "medium" or "low"
}

Return ONLY the JSON, no other text."""

        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                classification_prompt
            ]
        )

        response_text = response.text.strip()
        print(f"[PDF Detect] Response: {response_text}")

        # Parse JSON
        if "```json" in response_text:
            response_text = response_text.split("```json")[1].split("```")[0].strip()
        elif "```" in response_text:
            response_text = response_text.split("```")[1].split("```")[0].strip()

        import json
        result = json.loads(response_text)

        doc_type = result.get("type", "other")
        account_name = result.get("account_name", "Unknown")

        print(f"[PDF Detect] Detected: {doc_type}, Account: {account_name}")

        return {
            "type": doc_type,
            "account_name": account_name if account_name != "Unknown" else None,
            "confidence": result.get("confidence", "medium")
        }

    except Exception as e:
        print(f"[PDF Detect] Error: {e}")
        return {"type": "other", "account_name": None, "confidence": "low"}

def process_pdf(pdf_bytes: bytes, filename: str = "document.pdf", user_id: str = "default") -> dict:
    """
    Process a PDF document - extract text and save as searchable memory.

    Uses Gemini's native PDF support to extract and understand content.

    Args:
        pdf_bytes: Raw PDF file bytes
        filename: Original filename
        user_id: User identifier for Cloud Storage organization

    Returns:
        dict with extracted content and saved memory info
    """
    import base64
    import json
    from google import genai
    from google.genai import types

    print(f"[PDF] Processing PDF: {filename} ({len(pdf_bytes)} bytes)")

    try:
        # Upload to Cloud Storage first
        from ...cloud_storage import upload_file
        gcs_uri = upload_file(
            file_bytes=pdf_bytes,
            filename=filename,
            content_type="application/pdf",
            user_id=user_id
        )

        if not gcs_uri:
            print("[PDF] Warning: Failed to upload to Cloud Storage, continuing without GCS link")

        # Initialize Gemini client
        client = genai.Client()

        # Create extraction prompt
        extraction_prompt = """Analyze this PDF document and extract the following information:

1. Document Type: What kind of document is this? (invoice, receipt, contract, article, form, letter, manual, report, other)
2. Title/Subject: What is this document about?
3. Key Information: Extract the most important facts, dates, amounts, names, and details
4. Summary: A 2-3 sentence summary of the document content
5. Searchable Text: The main text content that should be searchable

Respond in this exact JSON format:
{
  "document_type": "invoice|receipt|contract|article|form|letter|manual|report|other",
  "title": "Document title or subject",
  "key_info": {
    "dates": ["YYYY-MM-DD"],
    "amounts": ["$XX.XX"],
    "people": ["Name"],
    "organizations": ["Org Name"],
    "other": ["Important detail"]
  },
  "summary": "2-3 sentence summary",
  "full_text": "The complete extracted text content (up to 2000 chars)"
}

If this is a receipt or invoice, include payment details in key_info.
If you cannot read the PDF clearly, provide your best interpretation."""

        # Call Gemini with the PDF
        response = client.models.generate_content(
            model="gemini-2.0-flash",
            contents=[
                types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                extraction_prompt
            ]
        )

        response_text = response.text.strip()
        print(f"[PDF] Gemini response: {response_text[:200]}...")

        # Parse JSON response
        if "```json" in response_text:
            response_text = response_text.split("```json")[1].split("```")[0].strip()
        elif "```" in response_text:
            response_text = response_text.split("```")[1].split("```")[0].strip()

        pdf_data = json.loads(response_text)

        # Determine memory type based on document type
        doc_type = pdf_data.get("document_type", "other").lower()
        if doc_type in ["invoice", "receipt"]:
            # Save as receipt if it's a financial document
            key_info = pdf_data.get("key_info", {})
            amounts = key_info.get("amounts", [])
            total_str = amounts[0] if amounts else "$0.00"
            dates = key_info.get("dates", [])
            date = dates[0] if dates else datetime.now(EST).strftime("%Y-%m-%d")
            orgs = key_info.get("organizations", [])
            store = orgs[0] if orgs else pdf_data.get("title", "Unknown")

            # Parse amount from total string
            try:
                amount = float(total_str.replace("$", "").replace(",", "").strip())
            except ValueError:
                amount = 0.0
            # Receipts represent spending; store as negative.
            if amount > 0:
                amount = -amount

            # Save to Transactions sheet (unified financial tracker)
            from ...sheets_sync import append_transaction
            append_transaction(
                date=date,
                description=store,
                amount=amount,
                category="Other",
                source="Receipt",
                account="",
                tags="",
                receipt_link=gcs_uri or "",
                matched=False,
                notes="PDF receipt"
            )

            # Save to Firestore for semantic search
            save_transaction_to_firestore(
                date=date,
                description=store,
                amount=amount,
                category="Other",
                account="",
                source="Receipt",
                tags=["receipt", "pdf"]
            )

            return {
                "type": "receipt_pdf",
                "message": f"PDF receipt processed and saved!",
                "document_type": doc_type,
                "title": pdf_data.get("title"),
                "date": date,
                "store": store,
                "total": total_str,
                "gcs_uri": gcs_uri
            }

        # For other document types, save as Note
        title = pdf_data.get("title", filename)
        summary = pdf_data.get("summary", "")
        full_text = pdf_data.get("full_text", "")[:2000]  # Limit text length

        # Build memory text
        memory_text = f"[PDF: {title}]\n\n{summary}\n\n{full_text}"

        # Extract entities from key_info
        key_info = pdf_data.get("key_info", {})
        entities_extra = {}
        if key_info.get("dates"):
            entities_extra["dates"] = key_info["dates"]
        if key_info.get("people"):
            entities_extra["people"] = key_info["people"]
        if key_info.get("amounts"):
            entities_extra["amounts"] = key_info["amounts"]

        # Save the memory with gcs_uri
        save_result = _save_memory(
            text=memory_text,
            memory_type=MemoryType.NOTE,
            entities_extra=entities_extra,
            use_ai_enhancement=False,  # We already have AI analysis
            gcs_uri=gcs_uri
        )

        return {
            "type": "document_pdf",
            "message": f"PDF document saved: {title}",
            "document_type": doc_type,
            "title": title,
            "summary": summary,
            "key_info": key_info,
            "memory_id": save_result.get("memory_id") or save_result.get("id"),
            "gcs_uri": gcs_uri
        }

    except json.JSONDecodeError as e:
        print(f"[PDF] JSON parse error: {e}")
        return {"error": f"Could not parse PDF content: {str(e)}"}
    except Exception as e:
        print(f"[PDF] Error processing PDF: {e}")
        import traceback
        traceback.print_exc()
        return {"error": f"Failed to process PDF: {str(e)}"}

def process_credit_card_statement(
    pdf_bytes: bytes,
    account_name: str = "Credit Card",
    filename: str = "statement.pdf"
) -> dict:
    """
    Process a credit card statement PDF and extract all transactions.

    Uses Gemini Vision to parse the statement and extract individual transactions,
    then saves each to the unified Transactions sheet.

    Args:
        pdf_bytes: Raw PDF file content
        account_name: Name of the credit card account (e.g., "Chase", "Amex")
        filename: Original filename for storage

    Returns:
        dict with transaction count, total, category breakdown, and any matches
    """
    import json
    from google import genai
    from google.genai import types
    from ...cloud_storage import upload_file
    from ...sheets_sync import append_transactions_batch, get_transactions
    from ...domain.finance.normalization.transaction_normalization import normalize_credit_card_amount

    print(f"[CC Statement] Processing {account_name} statement ({len(pdf_bytes)} bytes)")

    # Upload to Cloud Storage
    gcs_uri = upload_file(
        file_bytes=pdf_bytes,
        filename=filename,
        content_type="application/pdf",
        user_id="statements"
    )
    print(f"[CC Statement] Uploaded to: {gcs_uri}")

    # Prepare Gemini prompt for transaction extraction
    extraction_prompt = """You are a financial document parser. Extract ALL individual transactions from this credit card statement PDF.

CRITICAL: Look for the transaction list/activity section. Each line item with a date, merchant name, and dollar amount is a transaction. Extract EVERY SINGLE ONE.

Return a JSON object with this exact structure:
{
    "statement_period": {
        "start_date": "YYYY-MM-DD",
        "end_date": "YYYY-MM-DD"
    },
    "account_info": {
        "last_4_digits": "1234",
        "total_balance": 1234.56,
        "minimum_payment": 25.00,
        "due_date": "YYYY-MM-DD"
    },
    "transactions": [
        {
            "date": "YYYY-MM-DD",
            "description": "MERCHANT NAME - cleaned up, no extra codes",
            "amount": 123.45,
            "category": "one of: Food & Dining, Groceries, Transportation, Shopping, Entertainment, Bills & Utilities, Healthcare, Travel, Subscriptions, Gas, Other"
        }
    ]
}

IMPORTANT RULES:
- Extract EVERY transaction line item - there may be 10, 20, 50+ transactions
- Each purchase, payment, fee, or credit should be a separate entry
- Amounts: POSITIVE for charges/purchases, NEGATIVE for payments/credits/refunds
- Clean merchant names: "AMAZON.COM*1A2B3C SEATTLE WA" → "Amazon"
- Dates in YYYY-MM-DD format (convert from MM/DD or other formats)
- DO NOT summarize - list each transaction individually
- Return ONLY valid JSON, no markdown code blocks"""

    try:
        # Initialize Gemini client (use new google.genai API for proper PDF handling)
        client = genai.Client()

        # Call Gemini with the PDF using proper Part.from_bytes
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                extraction_prompt
            ]
        )

        response_text = response.text.strip()
        print(f"[CC Statement] Raw response: {response_text[:500]}...")

        # Clean up markdown code blocks if present
        if "```json" in response_text:
            response_text = response_text.split("```json")[1].split("```")[0].strip()
        elif "```" in response_text:
            response_text = response_text.split("```")[1]
            if response_text.startswith("json"):
                response_text = response_text[4:]
            response_text = response_text.strip()

        result = json.loads(response_text)
        transactions = result.get("transactions", [])
        statement_period = result.get("statement_period", {})
        account_info = result.get("account_info", {})

        print(f"[CC Statement] Extracted {len(transactions)} transactions")

        # Track results
        saved_count = 0
        total_charges = 0.0
        total_credits = 0.0
        categories = {}
        duplicates_found = 0
        payments_skipped = 0

        # Collect transactions for batch saves (Sheets + Firestore)
        # This avoids 2N API calls by doing 2 batch calls instead
        sheets_batch = []
        firestore_batch = []

        # Get existing transactions to check for duplicates
        existing = get_transactions(
            start_date=statement_period.get("start_date"),
            end_date=statement_period.get("end_date")
        )
        existing_set = set()
        for tx in existing:
            # Create a key for duplicate detection: date + amount
            key = _transaction_dedupe_key(
                tx.get("Date") or tx.get("date"),
                tx.get("Amount") or tx.get("amount"),
                description_value=tx.get("Description") or tx.get("description"),
                use_abs_amount=True,
            )
            if key:
                existing_set.add(key)

        # Process each transaction
        for tx in transactions:
            tx_date = tx.get("date", "")
            tx_desc = tx.get("description", "Unknown")
            tx_amount_raw = float(tx.get("amount", 0))
            tx_category = tx.get("category", "Other")

            tx_amount, should_skip = normalize_credit_card_amount(
                tx_amount_raw,
                description=tx_desc,
            )
            if should_skip:
                payments_skipped += 1
                continue

            # Check for duplicates
            dup_key = _transaction_dedupe_key(
                tx_date,
                tx_amount,
                description_value=tx_desc,
                use_abs_amount=True,
            )
            if dup_key in existing_set:
                duplicates_found += 1
                print(f"[CC Statement] Skipping duplicate: {tx_date} ${tx_amount} {tx_desc[:30]}")
                continue

            # Track totals
            if tx_amount < 0:
                total_charges += abs(tx_amount)
            else:
                total_credits += tx_amount

            # Track categories
            categories[tx_category] = categories.get(tx_category, 0) + abs(tx_amount)

            # Collect for batch Sheets save (instead of individual API calls)
            sheets_batch.append({
                "date": tx_date,
                "description": tx_desc,
                "amount": tx_amount,
                "category": tx_category,
                "source": "CC",
                "account": account_name,
                "tags": "",
                "receipt_link": "",
                "matched": False,
                "notes": f"From {account_name} statement"
            })

            # Collect for batch Firestore save
            firestore_batch.append({
                "date": tx_date,
                "description": tx_desc,
                "amount": tx_amount,
                "category": tx_category,
                "account": account_name,
                "source": "CC",
                "tags": ["credit_card", account_name.lower().replace(" ", "_")]
            })

            saved_count += 1
            if dup_key:
                existing_set.add(dup_key)  # Prevent duplicates within same statement

        # Apply learned merchant categories before saving
        try:
            from ...domain.finance.analytics.merchant_categories import (
                get_merchant_category_mapping,
                apply_merchant_categories,
                update_merchant_mapping_batch,
            )
            mapping = get_merchant_category_mapping()
            sheets_batch = apply_merchant_categories(sheets_batch, mapping=mapping)
            firestore_batch = apply_merchant_categories(firestore_batch, mapping=mapping)
        except Exception as e:
            print(f"[CC Statement] Merchant categories unavailable: {e}")
            mapping = None

        # Batch save to Sheets (2 API calls instead of 2N)
        if sheets_batch:
            print(f"[CC Statement] Batch saving {len(sheets_batch)} transactions to Sheets...")
            success_count, fail_count = append_transactions_batch(sheets_batch)
            print(f"[CC Statement] Sheets batch result: {success_count} saved, {fail_count} failed")

        # Batch save to Firestore (1 API call for embeddings)
        if firestore_batch:
            print(f"[CC Statement] Batch saving {len(firestore_batch)} transactions to Firestore...")
            save_transactions_to_firestore_batch(firestore_batch)

        # Update merchant mapping and dashboard data after saving
        try:
            if mapping is not None:
                update_merchant_mapping_batch(sheets_batch, mapping=mapping)
        except Exception as e:
            print(f"[CC Statement] Merchant mapping update failed: {e}")

        try:
            from ...domain.finance.analytics.dashboard_data import update_dashboard_incremental
            update_dashboard_incremental(sheets_batch)
        except Exception as e:
            print(f"[CC Statement] Dashboard update failed: {e}")

        # Save bill info for payment reminders
        due_date = account_info.get("due_date", "")
        total_balance = account_info.get("total_balance", 0)
        minimum_payment = account_info.get("minimum_payment", 0)

        if due_date and total_balance:
            from ...sheets_sync import save_bill
            save_bill(
                account=account_name,
                due_date=due_date,
                amount_owing=float(total_balance) if isinstance(total_balance, (int, float, str)) else 0,
                minimum_payment=float(minimum_payment) if isinstance(minimum_payment, (int, float, str)) else 0,
                statement_date=statement_period.get("end_date", "")
            )
            print(f"[CC Statement] Bill saved: {account_name} - ${total_balance} due {due_date}")

        # Sort categories by amount
        sorted_categories = sorted(
            categories.items(),
            key=lambda x: x[1],
            reverse=True
        )

        return {
            "type": "credit_card_statement",
            "message": f"Processed {account_name} statement: {saved_count} transactions saved",
            "account": account_name,
            "statement_period": statement_period,
            "account_info": account_info,
            "transactions_found": len(transactions),
            "transactions_saved": saved_count,
            "duplicates_skipped": duplicates_found,
            "payments_skipped": payments_skipped,
            "total_charges": round(total_charges, 2),
            "total_credits": round(total_credits, 2),
            "net_total": round(total_charges - total_credits, 2),
            "categories": sorted_categories,
            "gcs_uri": gcs_uri
        }

    except json.JSONDecodeError as e:
        print(f"[CC Statement] JSON parse error: {e}")
        return {"error": f"Could not parse statement: {str(e)}"}
    except Exception as e:
        print(f"[CC Statement] Error: {e}")
        import traceback
        traceback.print_exc()
        return {"error": f"Failed to process statement: {str(e)}"}

def process_bank_statement(
    pdf_bytes: bytes,
    account_name: str = "Bank Account",
    filename: str = "statement.pdf"
) -> dict:
    """
    Process a bank statement PDF and extract all transactions.

    Similar to credit card statements but also handles:
    - Income detection (deposits, direct deposits)
    - Transfer detection (between own accounts)
    - Check deposits and withdrawals
    - ATM transactions

    Args:
        pdf_bytes: Raw PDF file content
        account_name: Name of the bank account (e.g., "Chase Checking")
        filename: Original filename for storage

    Returns:
        dict with transaction count, totals, income vs expenses breakdown
    """
    import json
    from google import genai
    from google.genai import types
    from ...cloud_storage import upload_file
    from ...sheets_sync import append_transactions_batch, get_transactions
    from ...domain.finance.normalization.transaction_normalization import normalize_bank_amount

    print(f"[Bank Statement] Processing {account_name} statement ({len(pdf_bytes)} bytes)")

    # Upload to Cloud Storage
    gcs_uri = upload_file(
        file_bytes=pdf_bytes,
        filename=filename,
        content_type="application/pdf",
        user_id="statements"
    )
    print(f"[Bank Statement] Uploaded to: {gcs_uri}")

    # Prepare Gemini prompt for bank statement extraction
    extraction_prompt = """You are a financial document parser. Extract ALL individual transactions from this bank statement PDF.

CRITICAL: Look for the transaction list/activity section. Each line item showing a date, description, and dollar amount is a transaction. Extract EVERY SINGLE ONE.

Return a JSON object with this exact structure:
{
    "statement_period": {
        "start_date": "YYYY-MM-DD",
        "end_date": "YYYY-MM-DD"
    },
    "account_info": {
        "account_type": "Checking or Savings",
        "last_4_digits": "1234",
        "beginning_balance": 1234.56,
        "ending_balance": 2345.67
    },
    "transactions": [
        {
            "date": "YYYY-MM-DD",
            "description": "Clean description of transaction",
            "amount": 123.45,
            "transaction_type": "one of: deposit, withdrawal, transfer, check, atm, fee, interest, direct_deposit, payment",
            "category": "one of: Income, Transfer, Food & Dining, Groceries, Transportation, Shopping, Entertainment, Bills & Utilities, Healthcare, Travel, Subscriptions, Gas, ATM, Fees, Other"
        }
    ]
}

IMPORTANT RULES:
- Extract EVERY transaction line item - there may be 10, 20, 50+ transactions
- Each deposit, withdrawal, transfer, fee, or payment should be a separate entry
- POSITIVE amounts for deposits/credits (money coming IN)
- NEGATIVE amounts for withdrawals/debits (money going OUT)
- Clean descriptions: Remove extra codes, reference numbers
- Identify direct deposits, payroll as "Income" category
- Identify these as "Transfer" category (to avoid double-counting with CC statements):
  * Credit card payments (e.g., "NEO FINANCIAL", "CIBC", "ROGERS BANK", "BMO MASTERCARD", "BMO MC", "VISA PAYMENT", "MASTERCARD PAYMENT")
  * Interac e-Transfer (sent or received)
  * Transfers between own accounts
- Dates in YYYY-MM-DD format (convert from MM/DD or other formats)
- DO NOT summarize - list each transaction individually
- Return ONLY valid JSON, no markdown code blocks"""

    try:
        # Initialize Gemini client (use new google.genai API for proper PDF handling)
        client = genai.Client()

        # Call Gemini with the PDF using proper Part.from_bytes
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                extraction_prompt
            ]
        )

        response_text = response.text.strip()
        print(f"[Bank Statement] Raw response: {response_text[:500]}...")

        # Clean up markdown code blocks if present
        if "```json" in response_text:
            response_text = response_text.split("```json")[1].split("```")[0].strip()
        elif "```" in response_text:
            response_text = response_text.split("```")[1]
            if response_text.startswith("json"):
                response_text = response_text[4:]
            response_text = response_text.strip()

        result = json.loads(response_text)
        transactions = result.get("transactions", [])
        statement_period = result.get("statement_period", {})
        account_info = result.get("account_info", {})

        print(f"[Bank Statement] Extracted {len(transactions)} transactions")

        # Track results
        saved_count = 0
        total_income = 0.0
        total_expenses = 0.0
        total_transfers = 0.0
        categories = {}
        duplicates_found = 0

        # Collect transactions for batch saves (Sheets + Firestore)
        # This avoids 2N API calls by doing 2 batch calls instead
        sheets_batch = []
        firestore_batch = []

        # Get existing transactions to check for duplicates
        existing = get_transactions(
            start_date=statement_period.get("start_date"),
            end_date=statement_period.get("end_date")
        )
        existing_set = set()
        for tx in existing:
            key = _transaction_dedupe_key(
                tx.get("Date") or tx.get("date"),
                tx.get("Amount") or tx.get("amount"),
                description_value=tx.get("Description") or tx.get("description"),
                use_abs_amount=True,
            )
            if key:
                existing_set.add(key)

        # Process each transaction
        for tx in transactions:
            tx_date = tx.get("date", "")
            tx_desc = tx.get("description", "Unknown")
            tx_amount_raw = float(tx.get("amount", 0))
            tx_type = tx.get("transaction_type", "")
            tx_category = tx.get("category", "Other")

            tx_amount = normalize_bank_amount(
                tx_amount_raw,
                transaction_type=tx_type,
                category=tx_category,
                description=tx_desc,
            )

            # Check for duplicates
            dup_key = _transaction_dedupe_key(
                tx_date,
                tx_amount,
                description_value=tx_desc,
                use_abs_amount=True,
            )
            if dup_key in existing_set:
                duplicates_found += 1
                print(f"[Bank Statement] Skipping duplicate: {tx_date} ${tx_amount} {tx_desc[:30]}")
                continue

            # Track totals by type
            if tx_type == "transfer" or tx_category == "Transfer":
                total_transfers += abs(tx_amount)
            elif tx_amount > 0:
                total_income += tx_amount
            else:
                total_expenses += abs(tx_amount)

            # Track categories (exclude transfers from category totals)
            if tx_category != "Transfer":
                categories[tx_category] = categories.get(tx_category, 0) + abs(tx_amount)

            # Add tags based on transaction type
            tags = []
            if tx_type in ("direct_deposit", "deposit") and tx_amount > 0:
                tags.append("income")
            if tx_type == "transfer":
                tags.append("transfer")

            # Collect for batch Sheets save (instead of individual API calls)
            sheets_batch.append({
                "date": tx_date,
                "description": tx_desc,
                "amount": tx_amount,
                "category": tx_category,
                "source": "Bank",
                "account": account_name,
                "tags": ",".join(tags),
                "receipt_link": "",
                "matched": False,
                "notes": f"From {account_name} statement"
            })

            # Collect for batch Firestore save
            firestore_tags = ["bank", account_name.lower().replace(" ", "_")] + tags
            firestore_batch.append({
                "date": tx_date,
                "description": tx_desc,
                "amount": tx_amount,
                "category": tx_category,
                "account": account_name,
                "source": "Bank",
                "tags": firestore_tags
            })

            saved_count += 1
            if dup_key:
                existing_set.add(dup_key)

        # Apply learned merchant categories before saving
        try:
            from ...domain.finance.analytics.merchant_categories import (
                get_merchant_category_mapping,
                apply_merchant_categories,
                update_merchant_mapping_batch,
            )
            mapping = get_merchant_category_mapping()
            sheets_batch = apply_merchant_categories(sheets_batch, mapping=mapping)
            firestore_batch = apply_merchant_categories(firestore_batch, mapping=mapping)
        except Exception as e:
            print(f"[Bank Statement] Merchant categories unavailable: {e}")
            mapping = None

        # Batch save to Sheets (2 API calls instead of 2N)
        if sheets_batch:
            print(f"[Bank Statement] Batch saving {len(sheets_batch)} transactions to Sheets...")
            success_count, fail_count = append_transactions_batch(sheets_batch)
            print(f"[Bank Statement] Sheets batch result: {success_count} saved, {fail_count} failed")

        # Batch save to Firestore (1 API call for embeddings)
        if firestore_batch:
            print(f"[Bank Statement] Batch saving {len(firestore_batch)} transactions to Firestore...")
            save_transactions_to_firestore_batch(firestore_batch)

        # Update merchant mapping and dashboard data after saving
        try:
            if mapping is not None:
                update_merchant_mapping_batch(sheets_batch, mapping=mapping)
        except Exception as e:
            print(f"[Bank Statement] Merchant mapping update failed: {e}")

        try:
            from ...domain.finance.analytics.dashboard_data import update_dashboard_incremental
            update_dashboard_incremental(sheets_batch)
        except Exception as e:
            print(f"[Bank Statement] Dashboard update failed: {e}")

        # Sort categories by amount
        sorted_categories = sorted(
            categories.items(),
            key=lambda x: x[1],
            reverse=True
        )

        return {
            "type": "bank_statement",
            "message": f"Processed {account_name} statement: {saved_count} transactions saved",
            "account": account_name,
            "statement_period": statement_period,
            "account_info": account_info,
            "transactions_found": len(transactions),
            "transactions_saved": saved_count,
            "duplicates_skipped": duplicates_found,
            "total_income": round(total_income, 2),
            "total_expenses": round(total_expenses, 2),
            "total_transfers": round(total_transfers, 2),
            "net_cashflow": round(total_income - total_expenses, 2),
            "categories": sorted_categories,
            "gcs_uri": gcs_uri
        }

    except json.JSONDecodeError as e:
        print(f"[Bank Statement] JSON parse error: {e}")
        return {"error": f"Could not parse statement: {str(e)}"}
    except Exception as e:
        print(f"[Bank Statement] Error: {e}")
        import traceback
        traceback.print_exc()
        return {"error": f"Failed to process statement: {str(e)}"}
