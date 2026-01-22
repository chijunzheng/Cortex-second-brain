"""
Setup Verification Tests

Basic tests that verify the project structure is correct.
These should pass even before implementation begins.
"""

import pytest
import os
import json


class TestProjectStructure:
    """Verify project files exist."""

    def test_features_json_exists(self):
        """features.json file exists"""
        assert os.path.exists("features.json")

    def test_features_json_valid(self):
        """features.json is valid JSON with correct structure"""
        with open("features.json") as f:
            data = json.load(f)

        assert "project_name" in data
        assert "features" in data
        assert len(data["features"]) > 0

    def test_requirements_exists(self):
        """requirements.txt exists"""
        assert os.path.exists("requirements.txt")

    def test_src_directory_exists(self):
        """src/ directory exists"""
        assert os.path.isdir("src")

    def test_tests_directory_exists(self):
        """tests/ directory exists"""
        assert os.path.isdir("tests")

    def test_app_spec_exists(self):
        """app_spec.md exists"""
        assert os.path.exists("app_spec.md")


class TestSourceFiles:
    """Verify source files exist."""

    def test_main_py_exists(self):
        """src/main.py exists"""
        assert os.path.exists("src/main.py")

    def test_agent_py_exists(self):
        """src/agent.py exists"""
        assert os.path.exists("src/agent.py")

    def test_firestore_client_exists(self):
        """src/firestore_client.py exists"""
        assert os.path.exists("src/firestore_client.py")

    def test_sheets_sync_exists(self):
        """src/sheets_sync.py exists"""
        assert os.path.exists("src/sheets_sync.py")


class TestImports:
    """Verify imports work (syntax is correct)."""

    def test_import_main(self):
        """Can import src.main"""
        from src import main

        assert hasattr(main, "app")

    def test_import_agent(self):
        """Can import src.agent"""
        from src import agent

        assert hasattr(agent, "MemoryType")
        assert hasattr(agent, "classify")

    def test_import_firestore(self):
        """Can import src.firestore_client"""
        from src import firestore_client

        assert hasattr(firestore_client, "save_memory")

    def test_import_sheets(self):
        """Can import src.sheets_sync"""
        from src import sheets_sync

        assert hasattr(sheets_sync, "append_to_master_index")
