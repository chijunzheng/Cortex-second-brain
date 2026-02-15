"""Canonical command catalog and renderer."""

from __future__ import annotations


def _quick_template_commands() -> list[dict]:
    defaults = ["workout", "meal", "meeting", "expense", "idea", "buy"]
    templates: list[str] = []
    try:
        from ...app.agents.cortex_agent import QUICK_TEMPLATES  # type: ignore

        templates = sorted(str(k).strip().lower() for k in QUICK_TEMPLATES.keys())
    except Exception:
        templates = defaults

    commands = []
    for name in templates:
        commands.append(
            {
                "command": f"/{name} <data>",
                "description": f"Quick capture using `{name}` template.",
                "group": "quick-capture",
            }
        )
    return commands


def get_command_catalog() -> list[dict]:
    base = [
        {"command": "/help", "description": "Show supported command list.", "group": "core"},
        {"command": "/commands", "description": "Show supported command list.", "group": "core"},
        {
            "command": "/dashboard [period]",
            "description": "Financial dashboard (income + expenses + net + savings + budgets).",
            "group": "finance",
        },
        {
            "command": "/spending [period]",
            "description": "Expense-focused spending digest.",
            "group": "finance",
        },
        {"command": "/kitchen", "description": "Kitchen inventory digest.", "group": "inventory"},
        {"command": "/inv", "description": "Inventory command help.", "group": "inventory"},
        {"command": "/inv <location>", "description": "Show inventory by location.", "group": "inventory"},
        {
            "command": "/inv have <location>: item1, item2",
            "description": "Set inventory snapshot for a location.",
            "group": "inventory",
        },
        {"command": "/inv low <item>", "description": "Mark an item low stock.", "group": "inventory"},
        {"command": "/inv out <item>", "description": "Mark an item out of stock.", "group": "inventory"},
        {
            "command": "/inv ok <receipt_id>",
            "description": "Apply pending receipt-based inventory updates.",
            "group": "inventory",
        },
        {
            "command": "/inv skip <receipt_id>",
            "description": "Skip pending receipt-based inventory updates.",
            "group": "inventory",
        },
        {
            "command": "/tick <codes...>",
            "description": "Apply mixed digest check-off codes.",
            "group": "digest-actions",
        },
        {"command": "/done <task_codes...>", "description": "Mark task digest codes done.", "group": "digest-actions"},
        {"command": "/paid <bill_codes...>", "description": "Mark bill digest codes paid.", "group": "digest-actions"},
        {"command": "/kb <query>", "description": "Search your Google Drive knowledge base.", "group": "knowledge-base"},
        {"command": "/kb sync", "description": "Run incremental sync for Drive KB index.", "group": "knowledge-base"},
        {"command": "/drive connect", "description": "Start Google Drive OAuth connect flow.", "group": "knowledge-base"},
        {"command": "/drive status", "description": "Show Drive connection and sync status.", "group": "knowledge-base"},
        {"command": "/drive ls [query]", "description": "List Drive folders/files (connected account).", "group": "knowledge-base"},
        {
            "command": "/tracker set <sheet-url-or-id>",
            "description": "Connect your task tracker Google Sheet.",
            "group": "tracker",
        },
        {"command": "/tracker status", "description": "Show tracker sheet status and access.", "group": "tracker"},
        {"command": "/tracker read [range]", "description": "Read rows from tracker sheet.", "group": "tracker"},
        {
            "command": "/tracker append <v1|v2|...>",
            "description": "Append a row to tracker sheet.",
            "group": "tracker",
        },
        {
            "command": "/tracker update <A1> <value>",
            "description": "Update one tracker cell.",
            "group": "tracker",
        },
    ]
    return base + _quick_template_commands()


def render_commands_text() -> str:
    lines = ["Supported / commands:"]
    for item in get_command_catalog():
        lines.append(f"{item['command']} - {item['description']}")
    return "\n".join(lines)
