"""Tests for the new and finalize commands."""
from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from tests import sql_helpers as sql

runner = CliRunner()


# ---- top-level creation ----


def _row(key: str) -> dict:
    """The item's ``list --json`` row, which carries its slug, priority and parent."""
    return next(row for row in json.loads(sql.run("task", "list", "--json")) if row["id"] == key)


def test_new_top_level_creates_backlog_draft(sqlite_env) -> None:
    out = sql.run("task", "new", "Hello", "--type", "task", "--project", "TM")
    assert out == "TM-1\n"
    fm = sql.show("TM-1")["frontmatter"]
    assert fm["type"] == "task"
    assert fm["status"] == "backlog"
    assert _row("TM-1")["slug"] == "hello"


def test_new_top_level_frontmatter(sqlite_env) -> None:
    key = sql.new("World", "epic")
    data = sql.show(key)
    fm = data["frontmatter"]
    assert fm["id"] == key
    assert fm["project"] == "TM"
    assert fm["type"] == "epic"
    assert fm["status"] == "backlog"
    assert fm["title"] == "World"
    assert fm["draft"] is True
    assert data["body"].startswith("# World")
    row = _row(key)
    assert row["slug"] == "world"
    assert row["priority"] == "00"


def test_new_takes_the_title_as_an_argument(sqlite_env) -> None:
    sql.run("task", "new", "Epic A", "--type", "epic", "--project", "TM")
    sql.run("task", "new", "--parent", "TM-1", "Child B")
    assert sql.show("TM-1")["frontmatter"]["title"] == "Epic A"
    assert sql.show("TM-2")["frontmatter"]["title"] == "Child B"


def test_new_needs_a_title(sqlite_env) -> None:
    assert "Missing argument 'TITLE'" in sql.run("task", "new", "--project", "TM", code=2)
    assert json.loads(sql.run("task", "list", "--json")) == []


# ---- nested creation ----


def test_new_child_under_parent(sqlite_env) -> None:
    epic = sql.new("Epic Root", "epic")
    first = sql.new("First", parent=epic)
    second = sql.new("Second", parent=epic)
    assert _row(first)["parent_id"] == epic
    assert _row(second)["parent_id"] == epic
    assert sql.show(first)["frontmatter"]["project"] == "TM"


# ---- task = leaf rejection ----


def test_new_rejects_task_as_parent(sqlite_env) -> None:
    task = sql.new("Leaf")
    out = sql.run("task", "new", "Sub", "--type", "task", "--parent", task, code=1)
    assert "task = leaf" in out


# ---- bad type ----


def test_new_rejects_bad_type(sqlite_env) -> None:
    out = sql.run("task", "new", "X", "--type", "story", "--project", "TM", code=2)
    assert "must be one of" in out


# ---- missing parent ----


def test_new_rejects_missing_parent(sqlite_env) -> None:
    out = sql.run("task", "new", "X", "--type", "task", "--parent", "TM-99", code=1)
    assert "parent not found" in out


# ---- key allocation ----


def test_new_allocates_sequential_keys(sqlite_env) -> None:
    assert [sql.new("A"), sql.new("B")] == ["TM-1", "TM-2"]


# ---- finalize ----


def test_finalize_clears_draft(sqlite_env) -> None:
    key = sql.new("X")
    assert sql.show(key)["frontmatter"]["draft"] is True
    sql.finalize(key)
    assert sql.show(key)["frontmatter"]["draft"] is False


def test_finalize_missing_id(sqlite_env) -> None:
    assert "not found" in sql.run("task", "finalize", "TM-99", code=1)


def test_finalize_parent_item(sqlite_env) -> None:
    parent = sql.new("Parent", "epic")
    sql.new("Child", parent=parent)
    sql.finalize(parent)
    assert sql.show(parent)["frontmatter"]["draft"] is False


# ---- bugfix ----


def test_new_creates_a_bugfix(sqlite_env) -> None:
    key = sql.new("Fix crash", "bugfix")
    assert sql.show(key)["frontmatter"]["type"] == "bugfix"
    assert "type: bugfix" in sql.run("task", "show", key)


def test_new_rejects_a_bugfix_as_parent(sqlite_env) -> None:
    bugfix = sql.new("Fix crash", "bugfix")
    out = sql.run("task", "new", "Sub", "--parent", bugfix, code=1)
    assert f"cannot add child to a bugfix ({bugfix}): bugfix = leaf invariant" in out
    assert [row["id"] for row in json.loads(sql.run("task", "list", "--json"))] == [bugfix]


def test_new_names_bugfix_among_the_types(sqlite_env) -> None:
    out = sql.run("task", "new", "X", "--type", "bug", "--project", "TM", code=2)
    assert "--type must be one of epic|feat|task|bugfix, got: 'bug'" in out
    assert "epic, feat, task or bugfix" in sql.run("task", "new", "--help")


@pytest.mark.parametrize("title", ["", "   ", "x" * 201])
def test_new_refuses_a_title_that_is_empty_or_too_long(sqlite_env, title) -> None:
    assert "a title has 1-200 characters" in sql.run("task", "new", title, "--project", "TM", code=2)
    assert sql.run("task", "list") == "(no tasks)\n"


def test_new_refuses_a_project_key_with_a_line_break(sqlite_env) -> None:
    assert "a project key has" in sql.run("task", "new", "Foo", "--project", "AB\n", code=2)


@pytest.mark.parametrize("command", [("new", "Foo", "--project", "TM"), ("edit", "TM-1"),
                                     ("comment", "TM-1", "--kind", "progress")])
def test_a_body_file_must_be_readable_utf8_text(sqlite_env, tmp_path, command) -> None:
    sql.new("Item")
    path = tmp_path / "body.md"
    path.write_bytes(b"\xff\xfe")
    assert "is not UTF-8 text" in " ".join(sql.run("task", *command, "--body-file", str(path), code=2).replace("│", " ").split())
    assert "Error" in sql.run("task", *command, "--body-file", str(tmp_path / "none.md"), code=2)


def test_standard_input_must_be_utf8_text(sqlite_env) -> None:
    out = sql.run("task", "new", "Foo", "--project", "TM", "--body-file", "-", code=2, input=b"\xff\xfe")
    assert "is not UTF-8 text" in out
