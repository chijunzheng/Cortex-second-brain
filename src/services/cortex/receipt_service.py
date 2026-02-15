"""Receipt processing service extracted from cortex_agent."""

from .inventory_service import queue_inventory_updates_from_receipt


def process_receipt(image_base64: str) -> dict:
    """
    Process a receipt image and extract structured data.

    Uses Gemini's vision capabilities to extract:
    - Date: The receipt date
    - Store: Merchant/store name
    - Total: Total amount paid
    - Category: Auto-detected expense category

    Args:
        image_base64: Base64-encoded image data

    Returns:
        dict with extracted receipt data or error
    """
    import base64
    from google import genai
    from google.genai import types

    print(f"[Receipt] Processing receipt image ({len(image_base64)} chars base64)...")

    try:
        # Initialize Gemini client
        client = genai.Client()

        # Decode base64 to bytes
        image_bytes = base64.b64decode(image_base64)

        # Create the prompt for receipt extraction with itemization
        extraction_prompt = """You are a receipt OCR expert. Extract ALL information from this receipt image.

CRITICAL: You MUST extract EVERY individual line item from the receipt. The "items" array must NEVER be empty if there are products/services shown on the receipt.

Extract these fields:
1. date: Receipt date in YYYY-MM-DD format
2. store: Store or merchant name
3. total: Total amount paid (e.g., "$45.67")
4. subtotal: Amount before tax, or "" if not shown
5. tax: Tax amount, or "" if not shown
6. category: One of: Food & Dining, Groceries, Shopping, Entertainment, Bills & Utilities, Healthcare, Travel, Transportation, Other
7. items: EVERY SINGLE LINE ITEM on the receipt

Return ONLY valid JSON in this exact format:
{
  "date": "YYYY-MM-DD",
  "store": "Store Name",
  "total": "$XX.XX",
  "subtotal": "$XX.XX",
  "tax": "$X.XX",
  "category": "Groceries",
  "items": [
    {"name": "MILK 2L", "quantity": 1, "unit_price": "$4.99", "line_total": "$4.99"},
    {"name": "BREAD", "quantity": 2, "unit_price": "$2.50", "line_total": "$5.00"}
  ]
}

RULES FOR ITEMS:
- Extract EVERY product/service line you can see
- Use the exact item name/description from the receipt
- If quantity not shown, use 1
- If unit_price not shown separately, use line_total as unit_price
- Include discounts as negative amounts
- Include taxes per item if shown separately
- For grocery receipts, there are usually 5-50 items - extract ALL of them

DO NOT return an empty items array unless the receipt truly shows no itemized products.

If image is not a receipt, respond: {"error": "This doesn't appear to be a receipt"}"""

        # Call Gemini with the image
        response = client.models.generate_content(
            model="gemini-2.0-flash",
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"),
                extraction_prompt
            ]
        )

        # Parse the response
        response_text = response.text.strip()
        print(f"[Receipt] Gemini response: {response_text}")

        # Extract JSON from response (handle markdown code blocks)
        if "```json" in response_text:
            response_text = response_text.split("```json")[1].split("```")[0].strip()
        elif "```" in response_text:
            response_text = response_text.split("```")[1].split("```")[0].strip()

        import json
        from datetime import datetime
        receipt_data = json.loads(response_text)

        # Debug: Log parsed receipt data structure
        print(f"[Receipt] Parsed data keys: {list(receipt_data.keys())}")
        print(f"[Receipt] Items in response: {len(receipt_data.get('items', []))}")

        if "error" in receipt_data:
            return receipt_data

        # Parse amount from total string (e.g., "$45.67" -> 45.67)
        total_str = receipt_data.get("total", "$0.00")
        try:
            amount = float(total_str.replace("$", "").replace(",", "").strip())
        except ValueError:
            amount = 0.0

        # Generate unique receipt ID for traceability
        receipt_id = f"RCP_{datetime.now().strftime('%Y%m%d%H%M%S')}"
        receipt_date = receipt_data.get("date", "Unknown")
        store_name = receipt_data.get("store", "Unknown")
        overall_category = receipt_data.get("category", "Other")
        items = receipt_data.get("items", [])

        # Debug: Log item extraction details
        print(f"[Receipt] Store: {store_name}, Date: {receipt_date}, Total: {total_str}")
        print(f"[Receipt] Items count: {len(items)}")
        if items:
            print(f"[Receipt] First item: {items[0]}")
            print(f"[Receipt] Last item: {items[-1] if len(items) > 1 else 'same as first'}")

        from ...sheets_sync import append_transactions_batch

        items_saved = 0

        if items:
            # Save each item as its own transaction row in Transactions sheet
            transactions_batch = []
            for item in items:
                # Parse item amount from line_total (e.g., "$4.99" -> 4.99)
                line_total_str = item.get("line_total", "$0.00")
                try:
                    item_amount = float(line_total_str.replace("$", "").replace(",", "").strip())
                except ValueError:
                    item_amount = 0.0

                # Make amount negative (spending/expense)
                # Note: discounts on receipts are already negative, so they become positive (refund)
                if item_amount > 0:
                    item_amount = -item_amount

                # Use item-specific category if provided, otherwise use overall category
                item_category = item.get("category") or overall_category

                transactions_batch.append({
                    "date": receipt_date,
                    "description": f"{store_name} - {item.get('name', 'Item')}",
                    "amount": item_amount,
                    "category": item_category,
                    "source": "Receipt",
                    "account": "",
                    "tags": "",
                    "receipt_link": "",
                    "matched": False,
                    "notes": f"{receipt_id} | Qty: {item.get('quantity', 1)}"
                })

            # Batch save all items to Transactions sheet
            if transactions_batch:
                saved_count, failed_count = append_transactions_batch(transactions_batch)
                items_saved = saved_count
                print(f"[Receipt] Saved {saved_count} item transactions, {failed_count} failed")

            # Try to find and mark matching CC transaction to prevent double-counting
            matched_cc = None
            try:
                from ...sheets_sync import find_matching_cc_transaction, mark_transaction_as_matched

                # Use positive amount for matching (CC charges are negative)
                match_amount = abs(amount)
                matched_tx = find_matching_cc_transaction(
                    store_name=store_name,
                    amount=match_amount,
                    receipt_date=receipt_date
                )

                if matched_tx:
                    tx_amount = float(str(matched_tx.get("Amount", "0")).replace("$", "").replace(",", "").strip())
                    mark_transaction_as_matched(
                        date=matched_tx.get("Date", ""),
                        description=matched_tx.get("Description", ""),
                        amount=tx_amount,
                        receipt_id=receipt_id
                    )
                    matched_cc = matched_tx.get("Description", "Unknown")
                    print(f"[Receipt] Marked CC transaction as matched: {matched_cc}")
            except Exception as e:
                print(f"[Receipt] Error during CC matching: {e}")

            # Create pending inventory updates (sheet-canonical flow)
            inventory_queue = {"created": 0, "ignored": 0, "preview": []}
            try:
                inventory_queue = queue_inventory_updates_from_receipt(
                    receipt_id=receipt_id,
                    receipt_date=receipt_date,
                    store_name=store_name,
                    overall_category=overall_category,
                    items=items,
                )
            except Exception as e:
                print(f"[Receipt] Inventory queue error: {e}")

            result = {
                "type": "receipt",
                "message": f"Receipt processed! {len(items)} items saved to Transactions.",
                "receipt_id": receipt_id,
                "date": receipt_date,
                "store": store_name,
                "total": receipt_data.get("total"),
                "subtotal": receipt_data.get("subtotal", ""),
                "tax": receipt_data.get("tax", ""),
                "category": overall_category,
                "items_count": len(items),
                "items_saved": items_saved,
                "items": items[:10] if items else [],
                "inventory_pending_count": inventory_queue.get("created", 0),
                "inventory_pending_preview": inventory_queue.get("preview", []),
            }

            if matched_cc:
                result["matched_cc_transaction"] = matched_cc
                result["message"] += f"\n\nMatched to CC charge: {matched_cc} (won't be double-counted)"

            if inventory_queue.get("created", 0) > 0:
                result["message"] += (
                    f"\n\nInventory: {inventory_queue['created']} pending update(s) ready. "
                    f"Confirm with /inv ok {receipt_id} or skip with /inv skip {receipt_id}."
                )

            return result
        else:
            # No items extracted - save as single summary transaction
            # Make amount negative (spending/expense)
            if amount > 0:
                amount = -amount

            from ...sheets_sync import append_transaction
            success = append_transaction(
                date=receipt_date,
                description=store_name,
                amount=amount,
                category=overall_category,
                source="Receipt",
                account="",
                tags="",
                receipt_link="",
                matched=False,
                notes=f"{receipt_id} | No items extracted"
            )

            if success:
                # Try to find and mark matching CC transaction to prevent double-counting
                matched_cc = None
                try:
                    from ...sheets_sync import find_matching_cc_transaction, mark_transaction_as_matched

                    # Use positive amount for matching
                    match_amount = abs(amount)
                    matched_tx = find_matching_cc_transaction(
                        store_name=store_name,
                        amount=match_amount,
                        receipt_date=receipt_date
                    )

                    if matched_tx:
                        tx_amount = float(str(matched_tx.get("Amount", "0")).replace("$", "").replace(",", "").strip())
                        mark_transaction_as_matched(
                            date=matched_tx.get("Date", ""),
                            description=matched_tx.get("Description", ""),
                            amount=tx_amount,
                            receipt_id=receipt_id
                        )
                        matched_cc = matched_tx.get("Description", "Unknown")
                        print(f"[Receipt] Marked CC transaction as matched: {matched_cc}")
                except Exception as e:
                    print(f"[Receipt] Error during CC matching: {e}")

                result = {
                    "type": "receipt",
                    "message": "Receipt processed (no items found, saved as total).",
                    "receipt_id": receipt_id,
                    "date": receipt_date,
                    "store": store_name,
                    "total": receipt_data.get("total"),
                    "category": overall_category,
                    "items_count": 0,
                    "items_saved": 0
                }

                if matched_cc:
                    result["matched_cc_transaction"] = matched_cc
                    result["message"] += f"\n\nMatched to CC charge: {matched_cc} (won't be double-counted)"

                return result
            else:
                return {"error": "Failed to save receipt to spreadsheet"}

    except json.JSONDecodeError as e:
        print(f"[Receipt] JSON parse error: {e}")
        return {"error": f"Could not parse receipt data: {str(e)}"}
    except Exception as e:
        print(f"[Receipt] Error processing receipt: {e}")
        import traceback
        traceback.print_exc()
        return {"error": f"Failed to process receipt: {str(e)}"}
