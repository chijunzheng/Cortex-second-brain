
import sys
import os
from datetime import datetime, timedelta, timezone

# Add src to path
sys.path.append(os.path.join(os.getcwd(), "src"))

# Mock dependencies
from unittest.mock import MagicMock
import src.main
import src.telegram_bot
import src.cortex_agent
import src.sheets_sync
from src.cortex_agent import Memory, MemoryType, MemoryStatus, _memory_store

# Mock send_message to capture output
captured_message = ""
def mock_send_message(chat_id, text):
    global captured_message
    captured_message = text
    print("--- DIGEST MESSAGE ---")
    print(text)
    print("----------------------")

src.telegram_bot.send_message = mock_send_message

# Mock get_upcoming_bills to return > 5 bills
def mock_get_upcoming_bills(days_ahead=7):
    bills = []
    for i in range(10):
        bills.append({
            "account": f"Bill {i+1}",
            "amount_owing": f"${(i+1)*10}.00",
            "urgency": "DUE SOON",
            "due_date": "2026-02-10"
        })
    return bills

src.sheets_sync.get_upcoming_bills = mock_get_upcoming_bills

# Mock AI suggestion to avoid API calls
src.main._generate_focus_suggestion = MagicMock(return_value="Focus on completing all your tasks!")

# Populate in-memory store with tasks
# EST timezone
est = timezone(timedelta(hours=-5))
now = datetime.now(est)
today_str = now.strftime("%Y-%m-%d")
tomorrow_str = (now + timedelta(days=1)).strftime("%Y-%m-%d")
yesterday_str = (now - timedelta(days=1)).strftime("%Y-%m-%d")

def create_task(id, text, due_date=None):
    entities = {}
    if due_date:
        entities["due_date"] = due_date
    
    return Memory(
        id=f"task_{id}",
        text=text,
        memory_type=MemoryType.TASK,
        status=MemoryStatus.PENDING,
        confidence=1.0,
        entities=entities,
        created_at=now.isoformat()
    )

# 1. Overdue tasks (> 5)
for i in range(7):
    _memory_store[f"overdue_{i}"] = create_task(f"overdue_{i}", f"Overdue Task {i+1}", yesterday_str)

# 2. Due today tasks (> 5)
for i in range(7):
    _memory_store[f"today_{i}"] = create_task(f"today_{i}", f"Today Task {i+1}", today_str)

# 3. Due tomorrow tasks (> 3)
for i in range(5):
    _memory_store[f"tomorrow_{i}"] = create_task(f"tomorrow_{i}", f"Tomorrow Task {i+1}", tomorrow_str)

# 4. Other tasks (> 5)
for i in range(7):
    _memory_store[f"other_{i}"] = create_task(f"other_{i}", f"Other Task {i+1}", None)

# Run daily_digest
print("Running daily_digest()...")
try:
    with src.main.app.app_context():
        src.main.daily_digest()
except Exception as e:
    # app_context might fail if app not fully set up, but daily_digest logic is mostly independent
    # let's try running it directly if context fails, or just ignore context if not needed (it uses jsonify)
    # daily_digest returns a response object, so we might need a request context or just mock jsonify
    pass

# Check output
if "... and" in captured_message:
    print("\n[FAIL] Found truncation text '... and X more' in message.")
else:
    print("\n[PASS] No truncation text found.")

# Check counts
import re
overdue_count = len(re.findall(r"Overdue Task", captured_message))
today_count = len(re.findall(r"Today Task", captured_message))
tomorrow_count = len(re.findall(r"Tomorrow Task", captured_message))
other_count = len(re.findall(r"Other Task", captured_message))
bill_count = len(re.findall(r"Bill \d+", captured_message))

print(f"Overdue found: {overdue_count} (Expected 7)")
print(f"Today found: {today_count} (Expected 7)")
print(f"Tomorrow found: {tomorrow_count} (Expected 5)")
print(f"Other found: {other_count} (Expected 7)")
print(f"Bills found: {bill_count} (Expected 10)")

if overdue_count == 7 and today_count == 7 and tomorrow_count == 5 and other_count == 7 and bill_count == 10:
    print("\n[SUCCESS] All items displayed.")
else:
    print("\n[FAIL] Item counts do not match.")
