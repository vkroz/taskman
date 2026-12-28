"""Tests for `task done`."""
from __future__ import annotations

import json

from typer.testing import CliRunner

from tests import sql_helpers as sql

runner = CliRunner()


def test_close_leaf_task_marks_done(sqlite_env) -> None:
    key = sql.new("Foo")
    sql.prepare(key)
    assert sql.run("task", "done", key) == f"{key}: done\n"
    assert sql.show(key)["frontmatter"]["status"] == "done"


def test_close_epic_with_all_done_children(sqlite_env) -> None:
    """An epic closes when every child is in done."""
    epic = sql.new("E", "epic")
    child = sql.new("Child", parent=epic)
    sql.prepare(epic)
    sql.prepare(child)
    sql.run("task", "done", child)
    sql.prepare(epic)
    sql.run("task", "done", epic)
    assert sql.show(epic)["frontmatter"]["status"] == "done"


def test_close_epic_rejects_when_child_not_done(sqlite_env) -> None:
    epic = sql.new("E", "epic")
    child = sql.new("Child", parent=epic)
    sql.prepare(epic)
    sql.prepare(child)
    out = sql.run("task", "done", epic, code=1)
    assert f"cannot finish {epic}:" in out
    assert f"  Sub-items done (0/1): {child} not done" in out
    assert sql.show(epic)["frontmatter"]["status"] == "backlog"


def test_close_nested_item_keeps_parent(sqlite_env) -> None:
    """Closing a nested item changes only its own status; it keeps its parent."""
    epic = sql.new("E", "epic")
    child = sql.new("Child", parent=epic)
    sql.prepare(epic)
    sql.prepare(child)
    sql.run("task", "done", child)
    assert sql.show(child)["frontmatter"]["status"] == "done"
    assert sql.show(epic)["frontmatter"]["status"] == "backlog"
    rows = {row["id"]: row for row in json.loads(sql.run("task", "list", "--json"))}
    assert rows[child]["parent_id"] == epic


def test_close_already_done_is_noop(sqlite_env) -> None:
    key = sql.new("Foo")
    sql.prepare(key)
    sql.run("task", "done", key)
    assert "No change" in sql.run("task", "done", key)


def test_close_missing_id(sqlite_env) -> None:
    assert "not found" in sql.run("task", "done", "TM-99", code=1)


def test_done_names_the_draft_and_its_draft_parents(sqlite_env) -> None:
    epic = sql.new("E", "epic")
    key = sql.new("Foo", parent=epic)
    assert f"  Not finalized (draft); draft ancestor: {epic}\n" in sql.run("task", "done", key, code=1)
    assert f"Drafts: {key}, {epic}" in sql.run("task", "status", key, "active", code=2)


def test_done_names_every_check_that_fails(sqlite_env) -> None:
    dependency, key = sql.new("Dependency"), sql.new("Foo")
    sql.run("task", "edit", key, "--add-dependency", dependency)
    assert sql.run("task", "done", key, code=1) == (
        f"Error: cannot finish {key}:\n"
        "  Not finalized (draft)\n"
        f"  Waiting on {dependency}\n"
        "  Summary for rev 1: missing\n"
        "  Verification for rev 1: missing\n"
        f"  Approve the draft first: taskman task finalize {key}\n"
        "  Record what is missing, after the last change of the task:\n"
        f"  taskman task comment {key} --kind summary --body-file FILE\n"
        f"  taskman task comment {key} --kind verification --result pass --body-file FILE\n"
    )
    assert sql.run("task", "status", key, "done", code=1) == sql.run("task", "done", key, code=1)
