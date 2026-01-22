"""
Tests for Classification Features (F002-F012)

These tests verify that the AI correctly classifies inputs into
the 7 memory types with appropriate confidence handling.
"""

import pytest
from src.agent import classify, MemoryType


class TestTaskClassification:
    """F002: Classify as Task"""

    def test_buy_milk_is_task(self):
        """T001: Send 'Buy milk' - verify classified as Task"""
        result = classify("Buy milk")
        assert result.memory_type == MemoryType.TASK

    def test_call_dentist_is_task(self):
        """T002: Send 'Call dentist tomorrow' - verify classified as Task"""
        result = classify("Call dentist tomorrow")
        assert result.memory_type == MemoryType.TASK

    def test_pay_bill_is_task(self):
        """T003: Send 'Pay electric bill' - verify classified as Task"""
        result = classify("Pay electric bill")
        assert result.memory_type == MemoryType.TASK


class TestEventClassification:
    """F003: Classify as Event"""

    def test_doctor_appointment_is_event(self):
        """T001: Send 'Doctor appointment March 15' - verify classified as Event"""
        result = classify("Doctor appointment March 15")
        assert result.memory_type == MemoryType.EVENT

    def test_birthday_is_event(self):
        """T002: Send 'Mom birthday next week' - verify classified as Event"""
        result = classify("Mom birthday next week")
        assert result.memory_type == MemoryType.EVENT

    def test_meeting_is_event(self):
        """T003: Send 'Team meeting at 3pm' - verify classified as Event"""
        result = classify("Team meeting at 3pm")
        assert result.memory_type == MemoryType.EVENT


class TestInventoryClassification:
    """F004: Classify as Inventory"""

    def test_fridge_contents_is_inventory(self):
        """T001: Send 'Fridge: eggs, milk, cheese' - verify classified as Inventory"""
        result = classify("Fridge: eggs, milk, cheese")
        assert result.memory_type == MemoryType.INVENTORY

    def test_pantry_is_inventory(self):
        """T002: Send 'Pantry has rice, pasta, beans' - verify classified as Inventory"""
        result = classify("Pantry has rice, pasta, beans")
        assert result.memory_type == MemoryType.INVENTORY

    def test_low_stock_is_inventory(self):
        """T003: Send 'Running low on coffee' - verify classified as Inventory"""
        result = classify("Running low on coffee")
        assert result.memory_type == MemoryType.INVENTORY


class TestNoteClassification:
    """F005: Classify as Note"""

    def test_quote_is_note(self):
        """T001: Send 'John said budget is approved' - verify classified as Note"""
        result = classify("John said budget is approved")
        assert result.memory_type == MemoryType.NOTE

    def test_hint_is_note(self):
        """T002: Send 'Password hint: favorite pet' - verify classified as Note"""
        result = classify("Password hint: favorite pet")
        assert result.memory_type == MemoryType.NOTE


class TestMemoryClassification:
    """F006: Classify as Memory"""

    def test_milestone_is_memory(self):
        """T001: Send 'Emma took her first steps today!' - verify classified as Memory"""
        result = classify("Emma took her first steps today!")
        assert result.memory_type == MemoryType.MEMORY

    def test_experience_is_memory(self):
        """T002: Send 'Amazing sunset at the beach' - verify classified as Memory"""
        result = classify("Amazing sunset at the beach")
        assert result.memory_type == MemoryType.MEMORY


class TestProjectClassification:
    """F007: Classify as Project"""

    def test_renovation_is_project(self):
        """T001: Send 'Starting kitchen renovation project' - verify classified as Project"""
        result = classify("Starting kitchen renovation project")
        assert result.memory_type == MemoryType.PROJECT

    def test_learning_is_project(self):
        """T002: Send 'New project: Learn Spanish' - verify classified as Project"""
        result = classify("New project: Learn Spanish")
        assert result.memory_type == MemoryType.PROJECT


class TestIdeaClassification:
    """F008: Classify as Idea"""

    def test_what_if_is_idea(self):
        """T001: Send 'What if we tried meal prepping?' - verify classified as Idea"""
        result = classify("What if we tried meal prepping?")
        assert result.memory_type == MemoryType.IDEA

    def test_app_idea_is_idea(self):
        """T002: Send 'App idea: grocery list tracker' - verify classified as Idea"""
        result = classify("App idea: grocery list tracker")
        assert result.memory_type == MemoryType.IDEA


class TestTieredConfidence:
    """F009-F012: Tiered confidence thresholds"""

    def test_high_confidence_auto_saves(self):
        """F009: High confidence (0.85+) auto-classifies"""
        result = classify("Buy groceries")
        assert result.confidence >= 0.85
        # Should auto-save without clarification

    def test_medium_confidence_flags_uncertainty(self):
        """F010: Medium confidence (0.70-0.84) flags uncertainty"""
        # Need to find input that scores in this range
        result = classify("Maybe get milk")
        assert 0.70 <= result.confidence < 0.85

    def test_low_confidence_shows_buttons(self):
        """F011: Low confidence (0.50-0.69) shows soft suggestion"""
        result = classify("Blueberries")
        assert 0.50 <= result.confidence < 0.70

    def test_very_low_confidence_asks_clarification(self):
        """F012: Very low confidence (<0.50) asks for clarification"""
        result = classify("X")
        assert result.confidence < 0.50
