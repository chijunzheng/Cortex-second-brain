"""
Tests for Command Shortcuts Features (F058-F060)

These tests verify:
- F058: Force type with !task (and other types like !event, !note, etc.)
- F059: Force search with !find
- F060: Tag with hashtag extraction
"""

import pytest
from src.main import app
from src.agent import (
    MemoryType,
    extract_hashtags,
    format_search_results,
    Memory,
    MemoryStatus,
    parse_force_type_command,
    search,
    strip_hashtags,
)
from src.firestore_client import clear_memory_store, get_memory_store, save_memory


@pytest.fixture(autouse=True)
def clear_store():
    """Clear the memory store before each test for isolation."""
    clear_memory_store()
    yield
    clear_memory_store()


class TestForceTypeCommand:
    """F058: Force type with !task and other types"""

    def test_task_blueberries_forced(self):
        """T001: Send '!task Blueberries' - verify saved as Task"""
        with app.test_client() as client:
            response = client.post(
                "/chat", json={"message": {"text": "!task Blueberries"}}
            )
            assert response.status_code == 200

            # Verify it was saved as Task
            store = get_memory_store()
            assert len(store) == 1
            memory = list(store.values())[0]
            assert memory.memory_type == MemoryType.TASK
            assert memory.text == "Blueberries"

    def test_task_saved_without_clarification(self):
        """T002: Verify saved as Task without clarification"""
        with app.test_client() as client:
            response = client.post(
                "/chat", json={"message": {"text": "!task Blueberries"}}
            )
            data = response.get_json()

            # Response should be a confirmation card, not a clarification question
            assert "cards" in data
            # Check confidence is 100% (1.0)
            store = get_memory_store()
            memory = list(store.values())[0]
            assert memory.confidence == 1.0

    def test_no_confidence_question_for_forced_type(self):
        """T003: Verify no confidence question asked"""
        with app.test_client() as client:
            response = client.post("/chat", json={"message": {"text": "!task X"}})
            data = response.get_json()

            # Even for very short/ambiguous input, no clarification is asked
            # because the type was forced
            assert "cards" in data
            store = get_memory_store()
            memory = list(store.values())[0]
            assert memory.memory_type == MemoryType.TASK
            assert memory.confidence == 1.0

    def test_event_force_command(self):
        """Verify !event forces Event classification"""
        with app.test_client() as client:
            response = client.post(
                "/chat", json={"message": {"text": "!event Birthday party"}}
            )
            assert response.status_code == 200

            store = get_memory_store()
            memory = list(store.values())[0]
            assert memory.memory_type == MemoryType.EVENT
            assert memory.text == "Birthday party"
            assert memory.confidence == 1.0

    def test_note_force_command(self):
        """Verify !note forces Note classification"""
        with app.test_client() as client:
            response = client.post(
                "/chat", json={"message": {"text": "!note Quick reminder"}}
            )
            assert response.status_code == 200

            store = get_memory_store()
            memory = list(store.values())[0]
            assert memory.memory_type == MemoryType.NOTE
            assert memory.text == "Quick reminder"

    def test_idea_force_command(self):
        """Verify !idea forces Idea classification"""
        with app.test_client() as client:
            response = client.post(
                "/chat", json={"message": {"text": "!idea New app concept"}}
            )
            assert response.status_code == 200

            store = get_memory_store()
            memory = list(store.values())[0]
            assert memory.memory_type == MemoryType.IDEA

    def test_project_force_command(self):
        """Verify !project forces Project classification"""
        with app.test_client() as client:
            response = client.post(
                "/chat", json={"message": {"text": "!project Kitchen renovation"}}
            )
            assert response.status_code == 200

            store = get_memory_store()
            memory = list(store.values())[0]
            assert memory.memory_type == MemoryType.PROJECT

    def test_memory_force_command(self):
        """Verify !memory forces Memory classification"""
        with app.test_client() as client:
            response = client.post(
                "/chat", json={"message": {"text": "!memory First day of school"}}
            )
            assert response.status_code == 200

            store = get_memory_store()
            memory = list(store.values())[0]
            assert memory.memory_type == MemoryType.MEMORY

    def test_inventory_force_command(self):
        """Verify !inventory forces Inventory classification"""
        with app.test_client() as client:
            response = client.post(
                "/chat", json={"message": {"text": "!inventory eggs, milk, bread"}}
            )
            assert response.status_code == 200

            store = get_memory_store()
            memory = list(store.values())[0]
            assert memory.memory_type == MemoryType.INVENTORY

    def test_force_command_case_insensitive(self):
        """Verify force commands work regardless of case"""
        with app.test_client() as client:
            response = client.post(
                "/chat", json={"message": {"text": "!TASK Uppercase test"}}
            )
            assert response.status_code == 200

            store = get_memory_store()
            memory = list(store.values())[0]
            assert memory.memory_type == MemoryType.TASK
            assert memory.text == "Uppercase test"


class TestParseForceTypeCommand:
    """Unit tests for parse_force_type_command function"""

    def test_parse_task_command(self):
        """Parse !task command correctly"""
        result = parse_force_type_command("!task Blueberries")
        assert result is not None
        assert result[0] == MemoryType.TASK
        assert result[1] == "Blueberries"

    def test_parse_event_command(self):
        """Parse !event command correctly"""
        result = parse_force_type_command("!event Meeting tomorrow")
        assert result is not None
        assert result[0] == MemoryType.EVENT
        assert result[1] == "Meeting tomorrow"

    def test_parse_no_command(self):
        """Return None when no command present"""
        result = parse_force_type_command("Buy milk")
        assert result is None

    def test_parse_command_preserves_case(self):
        """Command parsing preserves case in remaining text"""
        result = parse_force_type_command("!task BUY MILK NOW")
        assert result is not None
        assert result[1] == "BUY MILK NOW"

    def test_parse_command_needs_space(self):
        """Command must be followed by space"""
        result = parse_force_type_command("!taskBlueberries")
        assert result is None

    def test_parse_all_commands(self):
        """Verify all force type commands are recognized"""
        commands = [
            ("!task Test", MemoryType.TASK),
            ("!event Test", MemoryType.EVENT),
            ("!note Test", MemoryType.NOTE),
            ("!idea Test", MemoryType.IDEA),
            ("!project Test", MemoryType.PROJECT),
            ("!memory Test", MemoryType.MEMORY),
            ("!inventory Test", MemoryType.INVENTORY),
        ]
        for text, expected_type in commands:
            result = parse_force_type_command(text)
            assert result is not None, f"Failed to parse: {text}"
            assert result[0] == expected_type, f"Wrong type for: {text}"


class TestForceSearch:
    """F059: Force search with !find"""

    def test_find_budget_executes_search(self):
        """T001: Send '!find budget' - verify search executed"""
        # First create a memory to search for
        memory = Memory(
            id="test-budget-123",
            text="Budget is $5000 for the project",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={"amounts": ["$5000"]},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        with app.test_client() as client:
            response = client.post("/chat", json={"message": {"text": "!find budget"}})
            assert response.status_code == 200

    def test_find_returns_results_not_capture(self):
        """T002: Verify search executed, not capture"""
        # Create a searchable memory
        memory = Memory(
            id="test-search-123",
            text="Budget meeting notes",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(memory)

        initial_count = len(get_memory_store())

        with app.test_client() as client:
            response = client.post("/chat", json={"message": {"text": "!find budget"}})
            assert response.status_code == 200

            # No new memory should be created
            assert len(get_memory_store()) == initial_count

    def test_find_returns_matching_results(self):
        """T003: Verify results returned"""
        # Create memories to search
        save_memory(
            Memory(
                id="search-1",
                text="Budget report for Q1",
                memory_type=MemoryType.NOTE,
                status=MemoryStatus.PENDING,
                confidence=0.95,
                entities={},
                created_at="2026-01-21T00:00:00Z",
            )
        )
        save_memory(
            Memory(
                id="search-2",
                text="Unrelated task",
                memory_type=MemoryType.TASK,
                status=MemoryStatus.PENDING,
                confidence=0.95,
                entities={},
                created_at="2026-01-21T00:00:00Z",
            )
        )

        with app.test_client() as client:
            response = client.post("/chat", json={"message": {"text": "!find budget"}})
            data = response.get_json()

            # Should return search results format
            assert "cards" in data or "text" in data

    def test_find_empty_query(self):
        """Verify !find with no query returns helpful message"""
        with app.test_client() as client:
            response = client.post("/chat", json={"message": {"text": "!find "}})
            data = response.get_json()

            assert "text" in data
            assert "query" in data["text"].lower()

    def test_find_no_results(self):
        """Verify !find with no matches returns appropriate message"""
        with app.test_client() as client:
            response = client.post(
                "/chat", json={"message": {"text": "!find nonexistent12345"}}
            )
            data = response.get_json()

            assert "text" in data
            assert "No results found" in data["text"]


class TestFormatSearchResults:
    """Unit tests for format_search_results function"""

    def test_empty_results(self):
        """Format empty results correctly"""
        result = format_search_results([])
        assert result == {"text": "No results found."}

    def test_single_result(self):
        """Format single result correctly"""
        memory = Memory(
            id="test-123",
            text="Test memory content",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        result = format_search_results([memory])

        assert "cards" in result
        assert len(result["cards"]) == 1
        assert "Search Results" in result["cards"][0]["header"]["title"]

    def test_multiple_results(self):
        """Format multiple results correctly"""
        memories = [
            Memory(
                id=f"test-{i}",
                text=f"Memory {i}",
                memory_type=MemoryType.NOTE,
                status=MemoryStatus.PENDING,
                confidence=0.95,
                entities={},
                created_at="2026-01-21T00:00:00Z",
            )
            for i in range(3)
        ]
        result = format_search_results(memories)

        assert "cards" in result
        # Should show count in subtitle
        assert "3 item(s)" in result["cards"][0]["header"]["subtitle"]


class TestHashtagExtraction:
    """F060: Tag with hashtag"""

    def test_extract_tags_from_text(self):
        """T001: Send 'Great article #toread #leadership' - verify tags extracted"""
        with app.test_client() as client:
            response = client.post(
                "/chat",
                json={"message": {"text": "Great article #toread #leadership"}},
            )
            assert response.status_code == 200

            store = get_memory_store()
            memory = list(store.values())[0]

            # Tags should be in entities
            assert "tags" in memory.entities
            assert "toread" in memory.entities["tags"]
            assert "leadership" in memory.entities["tags"]

    def test_tags_stored_in_metadata(self):
        """T002: Verify tags stored in metadata.tags"""
        with app.test_client() as client:
            response = client.post(
                "/chat", json={"message": {"text": "Important note #urgent #work"}}
            )

            store = get_memory_store()
            memory = list(store.values())[0]

            assert memory.entities.get("tags") == ["urgent", "work"]

    def test_tags_searchable(self):
        """T003: Search '#toread' - verify item found"""
        # Create memory with tag
        save_memory(
            Memory(
                id="tagged-123",
                text="Great article",
                memory_type=MemoryType.NOTE,
                status=MemoryStatus.PENDING,
                confidence=0.95,
                entities={"tags": ["toread", "leadership"]},
                created_at="2026-01-21T00:00:00Z",
            )
        )

        # Search for the tag (search function checks entities)
        results = search("toread")
        assert len(results) > 0

    def test_hashtags_stripped_from_stored_text(self):
        """Verify hashtags are removed from the stored text"""
        with app.test_client() as client:
            response = client.post(
                "/chat", json={"message": {"text": "Great article #toread #leadership"}}
            )

            store = get_memory_store()
            memory = list(store.values())[0]

            # Text should not contain hashtags
            assert "#toread" not in memory.text
            assert "#leadership" not in memory.text
            assert "Great article" in memory.text

    def test_no_tags_when_none_present(self):
        """Verify no tags key when no hashtags in input"""
        with app.test_client() as client:
            response = client.post(
                "/chat", json={"message": {"text": "Plain text without tags"}}
            )

            store = get_memory_store()
            memory = list(store.values())[0]

            # No tags key should be present, or it should be empty
            assert (
                memory.entities.get("tags") is None or memory.entities.get("tags") == []
            )


class TestExtractHashtags:
    """Unit tests for extract_hashtags function"""

    def test_extract_multiple_tags(self):
        """Extract multiple hashtags correctly"""
        result = extract_hashtags("Great article #toread #leadership")
        assert result == ["toread", "leadership"]

    def test_extract_no_tags(self):
        """Return empty list when no tags present"""
        result = extract_hashtags("No tags here")
        assert result == []

    def test_extract_tag_with_numbers(self):
        """Extract tags containing numbers"""
        result = extract_hashtags("Event #q12024 planning")
        assert result == ["q12024"]

    def test_extract_tag_with_underscore(self):
        """Extract tags with underscores"""
        result = extract_hashtags("Note #to_read later")
        assert result == ["to_read"]

    def test_tags_preserve_order(self):
        """Tags should be in order of appearance"""
        result = extract_hashtags("#first #second #third")
        assert result == ["first", "second", "third"]


class TestStripHashtags:
    """Unit tests for strip_hashtags function"""

    def test_strip_tags(self):
        """Remove hashtags from text"""
        result = strip_hashtags("Great article #toread #leadership")
        assert result == "Great article"

    def test_strip_no_tags(self):
        """Return original text when no tags"""
        result = strip_hashtags("No tags here")
        assert result == "No tags here"

    def test_strip_normalizes_whitespace(self):
        """Whitespace is normalized after stripping"""
        result = strip_hashtags("Text   #tag   more text")
        assert result == "Text more text"


class TestCombinedFeatures:
    """Test interactions between shortcut features"""

    def test_force_type_with_hashtags(self):
        """Force type command works with hashtags"""
        with app.test_client() as client:
            response = client.post(
                "/chat", json={"message": {"text": "!task Buy milk #groceries #urgent"}}
            )
            assert response.status_code == 200

            store = get_memory_store()
            memory = list(store.values())[0]

            # Type should be forced
            assert memory.memory_type == MemoryType.TASK
            # Tags should be extracted
            assert "tags" in memory.entities
            assert "groceries" in memory.entities["tags"]
            assert "urgent" in memory.entities["tags"]

    def test_search_does_not_save(self):
        """!find command should never save to store"""
        initial_count = len(get_memory_store())

        with app.test_client() as client:
            # Run multiple searches
            client.post("/chat", json={"message": {"text": "!find test"}})
            client.post("/chat", json={"message": {"text": "!find another"}})
            client.post("/chat", json={"message": {"text": "!find query"}})

            # Store should not have grown
            assert len(get_memory_store()) == initial_count
