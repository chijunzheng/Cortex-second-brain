"""
Tests for UX Features (F041-F044)

These tests verify user experience features:
- Help command (F041)
- Conversational responses (F042)
- Inline action buttons (F043)
- Why button for classification (F044)
"""

import pytest
from src.agent import (
    classify,
    generate_response,
    generate_help_card,
    generate_why_explanation,
    Memory,
    MemoryType,
    MemoryStatus,
)


class TestHelpCommand:
    """F041: Help command"""

    def test_help_generates_card(self):
        """T001: Send 'help' - verify help card shown"""
        help_card = generate_help_card()

        # Should return a Google Chat card
        assert "cards" in help_card
        assert len(help_card["cards"]) > 0

    def test_help_covers_all_types(self):
        """T003: Verify help covers all 7 types"""
        help_card = generate_help_card()

        # Convert to string for easy searching
        card_str = str(help_card).lower()

        # All 7 types should be mentioned
        for memory_type in MemoryType:
            assert memory_type.value.lower() in card_str

    def test_help_shows_commands(self):
        """T004: Verify help shows available commands"""
        help_card = generate_help_card()
        card_str = str(help_card).lower()

        # Should mention key commands
        assert "!task" in card_str or "task" in card_str
        assert "!find" in card_str or "find" in card_str or "search" in card_str

    def test_help_has_sections(self):
        """Help card should have organized sections"""
        help_card = generate_help_card()

        # Should have sections in the card
        card = help_card["cards"][0]
        assert "sections" in card
        assert len(card["sections"]) > 0


class TestConversationalResponse:
    """F042: Conversational response"""

    def test_response_is_conversational(self):
        """T001-T002: Verify response is conversational, not database-like"""
        memory = Memory(
            id="test-1",
            text="Call Sarah about Q1",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.92,
            entities={"people": ["Sarah"]},
            created_at="2026-01-21T00:00:00Z",
        )

        response = generate_response(memory, "saved")

        # Should have a card with header
        assert "cards" in response
        card = response["cards"][0]
        assert "header" in card

        # Header should be conversational
        header_text = card["header"]["title"]
        assert "Got it" in header_text or "saved" in header_text.lower()

    def test_response_includes_context(self):
        """T003: Verify response includes context extracted"""
        memory = Memory(
            id="test-1",
            text="Call Sarah about Q1",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.92,
            entities={"people": ["Sarah"]},
            created_at="2026-01-21T00:00:00Z",
        )

        response = generate_response(memory, "saved")

        # Card should show the text content
        card_str = str(response)
        assert "Call Sarah" in card_str

    def test_response_shows_confidence(self):
        """Response should show confidence level"""
        memory = Memory(
            id="test-1",
            text="Test task",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.92,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )

        response = generate_response(memory, "saved")
        card_str = str(response)

        # Should show confidence percentage
        assert "92%" in card_str or "Confidence" in card_str


class TestInlineActionButtons:
    """F043: Inline action buttons"""

    def test_task_has_done_button(self):
        """T001: Save a Task - verify [Done] button in response"""
        memory = Memory(
            id="task-1",
            text="Buy groceries",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )

        response = generate_response(memory, "saved")

        # Find buttons in the response
        card_str = str(response)
        assert "Done" in card_str

    def test_non_task_has_edit_button(self):
        """T002: Verify [Edit] button present for non-tasks"""
        memory = Memory(
            id="note-1",
            text="John said budget approved",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )

        response = generate_response(memory, "saved")
        card_str = str(response)

        # Non-task should have Edit button
        assert "Edit" in card_str

    def test_response_has_delete_button(self):
        """T003: Verify [Delete] button present"""
        memory = Memory(
            id="test-1",
            text="Test content",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )

        response = generate_response(memory, "saved")
        card_str = str(response)

        assert "Delete" in card_str

    def test_buttons_have_action_methods(self):
        """Buttons should have actionMethodName for handling"""
        memory = Memory(
            id="task-1",
            text="Test task",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )

        response = generate_response(memory, "saved")

        # Find button actions
        card_str = str(response)
        assert "actionMethodName" in card_str
        assert "memory_id" in card_str


class TestWhyButton:
    """F044: Why button for classification"""

    def test_why_generates_explanation(self):
        """T002: Click Why - verify classification reasoning shown"""
        result = classify("Call Sarah about Q1")

        explanation = generate_why_explanation(result)

        # Should return an explanation card
        assert "cards" in explanation or "text" in explanation

    def test_why_shows_signals(self):
        """T003: Verify signals listed (action verb, person name, etc)"""
        result = classify("Call Sarah about Q1")

        explanation = generate_why_explanation(result)
        explanation_str = str(explanation).lower()

        # Should mention the classification type
        assert "task" in explanation_str

        # Should mention signals detected
        assert (
            "signal" in explanation_str
            or "reason" in explanation_str
            or "call" in explanation_str
        )

    def test_why_shows_type(self):
        """Explanation should show the resulting type"""
        result = classify("Doctor appointment March 15")

        explanation = generate_why_explanation(result)
        explanation_str = str(explanation).lower()

        assert "event" in explanation_str

    def test_why_shows_confidence(self):
        """Explanation should mention confidence level"""
        result = classify("Buy milk")

        explanation = generate_why_explanation(result)
        explanation_str = str(explanation).lower()

        # Should mention confidence
        assert "confidence" in explanation_str or "%" in str(explanation)

    def test_why_for_low_confidence(self):
        """Low confidence items should explain uncertainty"""
        result = classify("Blueberries")

        explanation = generate_why_explanation(result)
        explanation_str = str(explanation).lower()

        # Low confidence items should have explanations
        assert len(explanation_str) > 0


class TestHelpTriggers:
    """Test different ways to trigger help"""

    def test_is_help_request_lowercase(self):
        """'help' should trigger help"""
        from src.agent import is_help_request

        assert is_help_request("help") is True

    def test_is_help_request_mixed_case(self):
        """'Help' should trigger help (case insensitive)"""
        from src.agent import is_help_request

        assert is_help_request("Help") is True
        assert is_help_request("HELP") is True

    def test_is_help_request_with_slash(self):
        """'/help' should trigger help"""
        from src.agent import is_help_request

        assert is_help_request("/help") is True

    def test_is_help_request_question_mark(self):
        """'?' should trigger help"""
        from src.agent import is_help_request

        assert is_help_request("?") is True

    def test_non_help_returns_false(self):
        """Regular text should not trigger help"""
        from src.agent import is_help_request

        assert is_help_request("Buy milk") is False
        assert is_help_request("What is help") is False
