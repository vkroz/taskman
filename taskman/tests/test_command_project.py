"""`taskman project create|list`: projects without items, through the server of the ``sqlite_env`` fixture."""
from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from taskman.cli import app
from tests import sql_helpers as sql

runner = CliRunner()


def invoke(*args, code: int = 0):
    result = runner.invoke(app, [str(arg) for arg in args])
    assert result.exit_code == code, (result.stdout, result.stderr)
    return result


def _text(output: str) -> str:
    """The output without the frame and the line breaks of the usage error box."""
    return " ".join(output.replace("│", " ").split())


def _projects() -> list[dict]:
    return json.loads(invoke("project", "list", "--json").stdout)


def test_create_prints_the_key_and_the_name(sqlite_env) -> None:
    assert invoke("project", "create", "OPS", "--name", "Ops tools").stdout == "Created project OPS · Ops tools\n"
    assert _projects() == [{"key": "OPS", "name": "Ops tools"}]


def test_without_a_name_the_name_is_the_key(sqlite_env) -> None:
    assert invoke("project", "create", "AB").stdout == "Created project AB · AB\n"
    assert _projects() == [{"key": "AB", "name": "AB"}]


def test_an_existing_key_is_an_error_on_stderr(sqlite_env) -> None:
    sql.new("First", project="TM")
    result = invoke("project", "create", "TM", "--name", "Again", code=1)
    assert (result.stdout, result.stderr) == ("", "Error: Project TM exists.\n")
    assert _projects() == [{"key": "TM", "name": "TM"}]


@pytest.mark.parametrize("key", ["a1", "1AB", "A", "ABCDEFGHIJK"])
def test_an_invalid_key_prints_the_rule_and_creates_nothing(sqlite_env, key) -> None:
    result = invoke("project", "create", key, "--name", "Name", code=2)
    assert "a project key has 2-10 uppercase letters and digits and starts with a letter" in _text(result.stderr)
    assert _projects() == []


@pytest.mark.parametrize("name", ["", "   ", "x" * 201])
def test_an_invalid_name_prints_the_rule_and_creates_nothing(sqlite_env, name) -> None:
    result = invoke("project", "create", "OPS", "--name", name, code=2)
    assert "a project name has 1-200 characters" in _text(result.stderr)
    assert _projects() == []


def test_list_shows_projects_without_items_in_sidebar_order(sqlite_env) -> None:
    sql.new("First", project="TM")
    invoke("project", "create", "OPS", "--name", "Ops tools")
    assert invoke("project", "list").stdout == "TM · TM\nOPS · Ops tools\n"
    assert _projects() == [{"key": "TM", "name": "TM"}, {"key": "OPS", "name": "Ops tools"}]


def test_the_first_item_of_a_new_project_is_key_1(sqlite_env) -> None:
    sql.new("First", project="TM")
    invoke("project", "create", "OPS", "--name", "Ops tools")
    assert sql.new("Plan", project="OPS") == "OPS-1"
    assert _projects()[1] == {"key": "OPS", "name": "Ops tools"}


def test_the_ui_and_the_cli_list_the_same_projects(sqlite_env, server) -> None:
    invoke("project", "create", "OPS", "--name", "Ops tools")
    assert [p["key"] for p in server.store.projects()] == [p["key"] for p in _projects()]
