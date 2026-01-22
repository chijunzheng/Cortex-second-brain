"""
Tests for Entity Extraction Features (F026-F028)

These tests verify that the system correctly extracts:
- F026: Dates from natural language
- F027: Person names from content
- F028: Monetary amounts and percentages
"""

import pytest
from src.agent import (
    classify,
    extract_entities,
    _extract_dates,
    _extract_people,
    _extract_amounts,
)


class TestDateExtraction:
    """F026: Date extraction tests"""

    def test_extract_tomorrow(self):
        """T001: Send 'Doctor next Tuesday' - verify date extracted"""
        # Testing with "tomorrow" variant
        entities = extract_entities("Call mom tomorrow")
        assert "dates" in entities
        assert "tomorrow" in entities["dates"]
        assert entities["due_date"] == "tomorrow"

    def test_extract_next_tuesday(self):
        """T001: Send 'Doctor next Tuesday' - verify date extracted"""
        entities = extract_entities("Doctor next Tuesday")
        assert "dates" in entities
        assert "next tuesday" in entities["dates"]
        assert entities["due_date"] == "next tuesday"

    def test_extract_month_day(self):
        """T002: Send 'Meeting on March 15' - verify date extracted"""
        entities = extract_entities("Meeting on March 15")
        assert "dates" in entities
        assert "march 15" in entities["dates"]

    def test_extract_abbreviated_month(self):
        """Extract abbreviated month format like 'Jan 21'"""
        entities = extract_entities("Appointment Jan 21")
        assert "dates" in entities
        assert "jan 21" in entities["dates"]

    def test_extract_time_with_at(self):
        """Extract time expressions like 'at 3pm'"""
        entities = extract_entities("Team meeting at 3pm")
        assert "dates" in entities
        assert "at 3pm" in entities["dates"]

    def test_extract_time_with_minutes(self):
        """Extract time with minutes like '10:30am'"""
        entities = extract_entities("Call at 10:30am")
        assert "dates" in entities
        assert "at 10:30am" in entities["dates"]

    def test_extract_this_weekend(self):
        """Extract 'this weekend' expression"""
        entities = extract_entities("Going hiking this weekend")
        assert "dates" in entities
        assert "this weekend" in entities["dates"]

    def test_extract_next_week(self):
        """Extract 'next week' expression"""
        entities = extract_entities("Mom birthday next week")
        assert "dates" in entities
        assert "next week" in entities["dates"]

    def test_extract_next_month(self):
        """Extract 'next month' expression"""
        entities = extract_entities("Project deadline next month")
        assert "dates" in entities
        assert "next month" in entities["dates"]

    def test_extract_today_tonight(self):
        """Extract 'today' and 'tonight'"""
        entities = extract_entities("Party tonight")
        assert "dates" in entities
        assert "tonight" in entities["dates"]

    def test_extract_numeric_date(self):
        """Extract numeric date format like '1/15'"""
        entities = extract_entities("Deadline is 1/15")
        assert "dates" in entities
        assert "1/15" in entities["dates"]

    def test_due_date_is_first_date(self):
        """T004: Verify extracted date stored in metadata.due_date"""
        entities = extract_entities("Meeting tomorrow at 3pm")
        assert entities["due_date"] == "tomorrow"
        assert len(entities["dates"]) == 2

    def test_classify_includes_date_entities(self):
        """Verify classify() returns extracted dates"""
        result = classify("Call dentist tomorrow")
        assert "dates" in result.entities
        assert "tomorrow" in result.entities["dates"]


class TestPersonExtraction:
    """F027: Person extraction tests"""

    def test_extract_person_after_said(self):
        """T001: Send 'John said budget approved' - verify 'John' extracted"""
        entities = extract_entities("John said budget approved")
        assert "people" in entities
        assert "John" in entities["people"]

    def test_extract_multiple_people_with_and(self):
        """T002: Send 'Meeting with Sarah and Mike' - verify both names extracted"""
        entities = extract_entities("Meeting with Sarah and Mike")
        assert "people" in entities
        assert "Sarah" in entities["people"]
        assert "Mike" in entities["people"]

    def test_extract_person_after_with(self):
        """Extract person name after 'with'"""
        entities = extract_entities("Lunch with Jennifer")
        assert "people" in entities
        assert "Jennifer" in entities["people"]

    def test_extract_person_after_from(self):
        """Extract person name after 'from'"""
        entities = extract_entities("Email from David about project")
        assert "people" in entities
        assert "David" in entities["people"]

    def test_extract_person_after_told(self):
        """Extract person name after 'told'"""
        entities = extract_entities("Alice told me the news")
        assert "people" in entities
        assert "Alice" in entities["people"]

    def test_extract_person_after_call(self):
        """Extract person name after 'call'"""
        entities = extract_entities("Call Robert about the meeting")
        assert "people" in entities
        assert "Robert" in entities["people"]

    def test_no_false_positive_common_words(self):
        """Don't extract common words as names"""
        entities = extract_entities("The meeting is next Monday")
        # Should not have "The" or "Monday" as people
        if "people" in entities:
            assert "The" not in entities["people"]
            assert "Monday" not in entities["people"]

    def test_no_false_positive_action_verbs(self):
        """Don't extract action verbs as names"""
        entities = extract_entities("Buy milk from the store")
        # Should not have "Buy" as a person
        if "people" in entities:
            assert "Buy" not in entities["people"]

    def test_classify_includes_people_entities(self):
        """T003: Verify extracted names in metadata.entities"""
        result = classify("John said budget is approved")
        assert "people" in result.entities
        assert "John" in result.entities["people"]


class TestAmountExtraction:
    """F028: Amount extraction tests"""

    def test_extract_dollar_amount(self):
        """T001: Send 'Budget is $5000' - verify amount extracted"""
        entities = extract_entities("Budget is $5000")
        assert "amounts" in entities
        assert "$5000" in entities["amounts"]

    def test_extract_dollar_with_cents(self):
        """T002: Send 'Paid $50 for groceries' - verify amount extracted"""
        entities = extract_entities("Paid $50 for groceries")
        assert "amounts" in entities
        assert "$50" in entities["amounts"]

    def test_extract_dollar_with_k_suffix(self):
        """Extract amounts with k suffix like '$5k'"""
        entities = extract_entities("John agreed to $5k budget")
        assert "amounts" in entities
        assert "$5k" in entities["amounts"]

    def test_extract_dollar_with_m_suffix(self):
        """Extract amounts with M suffix like '$2.5M'"""
        entities = extract_entities("Deal worth $2.5M")
        assert "amounts" in entities
        assert "$2.5M" in entities["amounts"]

    def test_extract_percentage(self):
        """Extract percentages like '50%'"""
        entities = extract_entities("Sales up 50%")
        assert "amounts" in entities
        assert "50%" in entities["amounts"]

    def test_extract_decimal_percentage(self):
        """Extract decimal percentages like '3.5%'"""
        entities = extract_entities("Interest rate is 3.5%")
        assert "amounts" in entities
        assert "3.5%" in entities["amounts"]

    def test_extract_dollars_written_out(self):
        """Extract amounts written out like '5 dollars'"""
        entities = extract_entities("Cost 5 dollars")
        assert "amounts" in entities
        assert "5 dollars" in entities["amounts"]

    def test_extract_fraction_half(self):
        """Extract fraction words like 'half'"""
        entities = extract_entities("About half of the budget")
        assert "amounts" in entities
        assert "half" in entities["amounts"]

    def test_extract_multiple_amounts(self):
        """Extract multiple amounts from same text"""
        entities = extract_entities("Budget $5000, already spent $2000")
        assert "amounts" in entities
        assert "$5000" in entities["amounts"]
        assert "$2000" in entities["amounts"]

    def test_classify_includes_amount_entities(self):
        """T003: Verify amount in metadata.entities"""
        result = classify("Budget is $5000 for Q1")
        assert "amounts" in result.entities
        assert "$5000" in result.entities["amounts"]


class TestCombinedEntityExtraction:
    """Test extraction of multiple entity types from same text"""

    def test_extract_all_entity_types(self):
        """Extract dates, people, and amounts from same text"""
        text = "Meeting with John tomorrow about the $5000 budget"
        entities = extract_entities(text)

        # Should have dates
        assert "dates" in entities
        assert "tomorrow" in entities["dates"]

        # Should have people
        assert "people" in entities
        assert "John" in entities["people"]

        # Should have amounts
        assert "amounts" in entities
        assert "$5000" in entities["amounts"]

    def test_complex_sentence_extraction(self):
        """Extract from complex sentence with multiple entities"""
        text = "Sarah said the project budget is $10k, deadline next Friday"
        entities = extract_entities(text)

        assert "people" in entities
        assert "Sarah" in entities["people"]

        assert "amounts" in entities
        assert "$10k" in entities["amounts"]

        assert "dates" in entities
        assert "next friday" in entities["dates"]

    def test_empty_text_returns_empty_entities(self):
        """Empty text should return empty entities dict"""
        entities = extract_entities("")
        assert entities == {}

    def test_text_without_entities(self):
        """Text without recognizable entities returns empty dict"""
        entities = extract_entities("The quick brown fox")
        # May have empty dict or partial entities
        assert isinstance(entities, dict)


class TestEntityExtractionIntegration:
    """Integration tests for entity extraction with classification"""

    def test_event_with_date_extraction(self):
        """Event classification should include date entities"""
        result = classify("Doctor appointment March 15")
        assert result.memory_type.value == "Event"
        assert "dates" in result.entities
        assert "march 15" in result.entities["dates"]

    def test_task_with_person_extraction(self):
        """Task classification should include person entities"""
        result = classify("Call Sarah about the proposal")
        assert result.memory_type.value == "Task"
        assert "people" in result.entities
        assert "Sarah" in result.entities["people"]

    def test_note_with_amount_extraction(self):
        """Note classification should include amount entities"""
        result = classify("John said budget is $5000")
        assert result.memory_type.value == "Note"
        assert "amounts" in result.entities
        assert "$5000" in result.entities["amounts"]

    def test_memory_stores_entities(self):
        """Memory objects should store extracted entities"""
        # This tests that entities are properly integrated
        # into the Memory object through the classification flow
        from datetime import datetime, timezone
        from src.agent import Memory, MemoryStatus
        from src.firestore_client import save_memory, get_memory, clear_memory_store

        # Clear any existing data
        clear_memory_store()

        # Create classification result and build memory
        classification = classify("John agreed to $5k budget")

        # Create a Memory with the extracted entities
        memory = Memory(
            id="test_entity_memory",
            text="John agreed to $5k budget",
            memory_type=classification.memory_type,
            status=MemoryStatus.PENDING,
            confidence=classification.confidence,
            entities=classification.entities,
            created_at=datetime.now(timezone.utc).isoformat(),
        )

        # Save and retrieve
        save_memory(memory)
        retrieved = get_memory("test_entity_memory")

        # Verify entities are stored and retrieved correctly
        assert retrieved is not None
        assert "people" in retrieved.entities
        assert "John" in retrieved.entities["people"]
        assert "amounts" in retrieved.entities
        assert "$5k" in retrieved.entities["amounts"]
