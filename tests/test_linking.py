"""
Tests for Linking Features (F030-F032)

These tests verify that users can:
- Link tasks to existing projects (F030)
- Promote ideas to projects (F031)
- Promote ideas to tasks (F032)
"""

import pytest
from src.agent import Memory, MemoryType, MemoryStatus
from src.firestore_client import (
    save_memory,
    get_memory,
    update_memory,
    list_by_type,
    get_memories_by_project,
)


class TestLinkTaskToProject:
    """F030: Link task to project"""

    def test_create_project_and_task(self):
        """T001: Create Project 'Kitchen Reno'"""
        project = Memory(
            id="project-kitchen",
            text="Kitchen renovation project",
            memory_type=MemoryType.PROJECT,
            status=MemoryStatus.ACTIVE,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(project)

        retrieved = get_memory("project-kitchen")
        assert retrieved is not None
        assert retrieved.memory_type == MemoryType.PROJECT

    def test_link_task_to_project(self):
        """T002: Create Task 'Buy paint' and link to Kitchen Reno"""
        # First create the project
        project = Memory(
            id="project-kitchen",
            text="Kitchen renovation project",
            memory_type=MemoryType.PROJECT,
            status=MemoryStatus.ACTIVE,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(project)

        # Create and link a task
        task = Memory(
            id="task-paint",
            text="Buy paint",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T01:00:00Z",
            project_id="project-kitchen",  # Linked at creation
        )
        save_memory(task)

        # Verify the link
        retrieved_task = get_memory("task-paint")
        assert retrieved_task is not None
        assert retrieved_task.project_id == "project-kitchen"

    def test_link_existing_task_to_project(self):
        """T003: Verify task has project_id in metadata"""
        # Create an unlinked task
        task = Memory(
            id="task-unlinked",
            text="Buy brushes",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T01:00:00Z",
        )
        save_memory(task)

        # Create project
        project = Memory(
            id="project-kitchen",
            text="Kitchen renovation project",
            memory_type=MemoryType.PROJECT,
            status=MemoryStatus.ACTIVE,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(project)

        # Link the task to the project using update
        update_memory("task-unlinked", {"project_id": "project-kitchen"})

        # Verify the link
        updated_task = get_memory("task-unlinked")
        assert updated_task is not None
        assert updated_task.project_id == "project-kitchen"

    def test_get_tasks_by_project(self):
        """T004: Ask about Kitchen Reno - verify linked task mentioned"""
        # Create project
        project = Memory(
            id="project-kitchen",
            text="Kitchen renovation project",
            memory_type=MemoryType.PROJECT,
            status=MemoryStatus.ACTIVE,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(project)

        # Create 3 tasks linked to the project
        for i, task_name in enumerate(["Buy paint", "Buy brushes", "Hire contractor"]):
            task = Memory(
                id=f"task-{i}",
                text=task_name,
                memory_type=MemoryType.TASK,
                status=MemoryStatus.PENDING,
                confidence=0.90,
                entities={},
                created_at=f"2026-01-21T0{i}:00:00Z",
                project_id="project-kitchen",
            )
            save_memory(task)

        # Create an unrelated task
        unrelated = Memory(
            id="task-unrelated",
            text="Buy groceries",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T03:00:00Z",
        )
        save_memory(unrelated)

        # Query tasks by project
        linked_tasks = get_memories_by_project("project-kitchen")
        assert len(linked_tasks) == 3
        assert all(t.project_id == "project-kitchen" for t in linked_tasks)


class TestPromoteIdeaToProject:
    """F031: Promote idea to project"""

    def test_create_idea(self):
        """T001: Create Idea 'Build a garden'"""
        idea = Memory(
            id="idea-garden",
            text="Build a garden",
            memory_type=MemoryType.IDEA,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(idea)

        retrieved = get_memory("idea-garden")
        assert retrieved is not None
        assert retrieved.memory_type == MemoryType.IDEA

    def test_promote_idea_to_project(self):
        """T002-T003: Send 'Make that idea a project' - verify new Project created"""
        from src.agent import promote_to_project

        # Create the idea
        idea = Memory(
            id="idea-garden",
            text="Build a garden",
            memory_type=MemoryType.IDEA,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(idea)

        # Promote to project
        project = promote_to_project("idea-garden")

        # Verify the promotion
        assert project is not None
        assert project.memory_type == MemoryType.PROJECT
        assert project.text == "Build a garden"
        assert project.status == MemoryStatus.ACTIVE  # Projects start active

        # Verify persisted in store
        stored_project = get_memory("idea-garden")
        assert stored_project.memory_type == MemoryType.PROJECT

    def test_promote_preserves_entities(self):
        """Verify entities are preserved during promotion"""
        from src.agent import promote_to_project

        idea = Memory(
            id="idea-entities",
            text="Build a garden for Sarah",
            memory_type=MemoryType.IDEA,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={"people": ["Sarah"]},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(idea)

        project = promote_to_project("idea-entities")
        assert project is not None
        assert project.entities.get("people") == ["Sarah"]

    def test_original_idea_archived(self):
        """T004: Verify original Idea is archived or linked"""
        from src.agent import promote_to_project

        idea = Memory(
            id="idea-to-archive",
            text="Learn to cook",
            memory_type=MemoryType.IDEA,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(idea)

        # Promote to project (in-place conversion)
        promote_to_project("idea-to-archive")

        # After promotion, the memory becomes a project
        # The original ID is preserved but type changes
        result = get_memory("idea-to-archive")
        assert result.memory_type == MemoryType.PROJECT

    def test_promote_nonexistent_fails(self):
        """Promoting a non-existent memory returns None"""
        from src.agent import promote_to_project

        result = promote_to_project("nonexistent-id")
        assert result is None

    def test_promote_non_idea_fails(self):
        """Promoting a non-Idea type returns None (only Ideas can be promoted)"""
        from src.agent import promote_to_project

        task = Memory(
            id="task-not-idea",
            text="Buy milk",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(task)

        result = promote_to_project("task-not-idea")
        assert result is None

        # Verify task unchanged
        unchanged = get_memory("task-not-idea")
        assert unchanged.memory_type == MemoryType.TASK


class TestPromoteIdeaToTask:
    """F032: Promote idea to task"""

    def test_create_idea_for_task(self):
        """T001: Create Idea 'Try the new restaurant'"""
        idea = Memory(
            id="idea-restaurant",
            text="Try the new restaurant",
            memory_type=MemoryType.IDEA,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(idea)

        retrieved = get_memory("idea-restaurant")
        assert retrieved is not None
        assert retrieved.memory_type == MemoryType.IDEA

    def test_promote_idea_to_task(self):
        """T002-T003: Send 'Make that idea a task' - verify new Task created"""
        from src.agent import promote_to_task

        # Create the idea
        idea = Memory(
            id="idea-restaurant",
            text="Try the new restaurant",
            memory_type=MemoryType.IDEA,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(idea)

        # Promote to task
        task = promote_to_task("idea-restaurant")

        # Verify the promotion
        assert task is not None
        assert task.memory_type == MemoryType.TASK
        assert task.text == "Try the new restaurant"
        assert task.status == MemoryStatus.PENDING  # Tasks start pending

        # Verify persisted in store
        stored_task = get_memory("idea-restaurant")
        assert stored_task.memory_type == MemoryType.TASK

    def test_promote_task_preserves_entities(self):
        """Verify entities are preserved during task promotion"""
        from src.agent import promote_to_task

        idea = Memory(
            id="idea-with-entities",
            text="Call John about the restaurant",
            memory_type=MemoryType.IDEA,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={"people": ["John"]},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(idea)

        task = promote_to_task("idea-with-entities")
        assert task is not None
        assert task.entities.get("people") == ["John"]

    def test_promote_to_task_nonexistent_fails(self):
        """Promoting a non-existent memory returns None"""
        from src.agent import promote_to_task

        result = promote_to_task("nonexistent-id")
        assert result is None

    def test_promote_to_task_non_idea_fails(self):
        """Promoting a non-Idea type to task returns None"""
        from src.agent import promote_to_task

        note = Memory(
            id="note-not-idea",
            text="John said meeting is at 3",
            memory_type=MemoryType.NOTE,
            status=MemoryStatus.PENDING,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(note)

        result = promote_to_task("note-not-idea")
        assert result is None

        # Verify note unchanged
        unchanged = get_memory("note-not-idea")
        assert unchanged.memory_type == MemoryType.NOTE


class TestProjectSummary:
    """Additional tests for project status queries (related to F020)"""

    def test_project_with_task_counts(self):
        """Verify we can get task count for a project"""
        # Create project
        project = Memory(
            id="project-counts",
            text="Test project",
            memory_type=MemoryType.PROJECT,
            status=MemoryStatus.ACTIVE,
            confidence=0.95,
            entities={},
            created_at="2026-01-21T00:00:00Z",
        )
        save_memory(project)

        # Create 2 pending tasks and 1 done task
        for i in range(2):
            task = Memory(
                id=f"task-pending-{i}",
                text=f"Pending task {i}",
                memory_type=MemoryType.TASK,
                status=MemoryStatus.PENDING,
                confidence=0.90,
                entities={},
                created_at=f"2026-01-21T0{i}:00:00Z",
                project_id="project-counts",
            )
            save_memory(task)

        done_task = Memory(
            id="task-done",
            text="Done task",
            memory_type=MemoryType.TASK,
            status=MemoryStatus.DONE,
            confidence=0.90,
            entities={},
            created_at="2026-01-21T02:00:00Z",
            project_id="project-counts",
        )
        save_memory(done_task)

        # Get all tasks for project
        tasks = get_memories_by_project("project-counts")
        assert len(tasks) == 3

        # Count by status
        pending = [t for t in tasks if t.status == MemoryStatus.PENDING]
        done = [t for t in tasks if t.status == MemoryStatus.DONE]
        assert len(pending) == 2
        assert len(done) == 1
