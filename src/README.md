# src Navigation Guide

Canonical module layout for AI-agent navigation:

- `src/app/`: Flask app bootstrap, routes, handlers, and app-level agent orchestrators.
  - `src/app/agents/cortex_agent.py` is the canonical Cortex orchestrator.
- `src/domain/`: business/domain logic by finance bounded context.
- `src/services/`: cross-flow services and AI/business orchestration helpers.
  - `src/services/agent/agent.py` is the canonical core memory agent.
- `src/infrastructure/`: persistence, storage, integrations, and queues.

Legacy top-level compatibility shims are intentionally kept for stable imports:
- `src/agent.py`
- `src/cortex_agent.py`
- `src/sheets_sync.py`
- `src/firestore_client.py`
- `src/cloud_storage.py`
- `src/telegram_bot.py`
- `src/task_queue.py`
- `src/models.py`
- `src/ai_enhancer.py`
- `src/dashboard_data.py`
- `src/kitchen_digest.py`
- `src/merchant_categories.py`
- `src/spending_digest.py`
- `src/transaction_normalization.py`

When adding new code, prefer canonical package paths, not top-level shim modules.
