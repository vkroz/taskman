"""Tests for `task status`."""
from __future__ import annotations


from typer.testing import CliRunner

from tests import sql_helpers as sql

runner = CliRunner()


def test_move_backlog_to_active(sqlite_env) -> None:
    key = sql.new("Foo")
    sql.prepare(key)
    assert sql.run("task", "status", key, "active") == f"{key}: active\n"
    assert sql.show(key)["frontmatter"]["status"] == "active"


def test_move_active_to_done(sqlite_env) -> None:
    key = sql.new("Foo")
    sql.prepare(key)
    sql.run("task", "status", key, "active")
    sql.run("task", "status", key, "done")
    assert sql.show(key)["frontmatter"]["status"] == "done"


def test_move_same_status_is_noop(sqlite_env) -> None:
    key = sql.new("Foo")
    sql.prepare(key)
    assert "No change" in sql.run("task", "status", key, "backlog")


def test_move_missing_id(sqlite_env) -> None:
    assert "not found" in sql.run("task", "status", "TM-99", "active", code=None)


def test_move_bad_target_status(sqlite_env) -> None:
    key = sql.new("Foo")
    assert "must be one of" in sql.run("task", "status", key, "pending", code=2)


def test_move_activates_nested_item(sqlite_env) -> None:
    epic = sql.new("Epic", "epic")
    child = sql.new("Child", parent=epic)
    sql.prepare(epic)
    sql.prepare(child)
    sql.run("task", "status", child, "active")
    assert sql.show(child)["frontmatter"]["status"] == "active"
    assert sql.show(epic)["frontmatter"]["status"] == "backlog"


def test_moving_a_parent_keeps_child_status(sqlite_env) -> None:
    epic = sql.new("Epic", "epic")
    child = sql.new("Child", parent=epic)
    sql.prepare(epic)
    sql.run("task", "status", epic, "active")
    assert sql.show(epic)["frontmatter"]["status"] == "active"
    assert sql.show(child)["frontmatter"]["status"] == "backlog"


def test_status_without_a_new_status_prints_the_current_one(sqlite_env) -> None:
    key = sql.new("Foo")
    before = sql.show(key)
    assert sql.run("task", "status", key) == "backlog (draft)\n"
    assert sql.show(key) == before
    sql.prepare(key)
    assert sql.run("task", "status", key) == "backlog\n"
    sql.run("task", "status", key, "active")
    assert sql.run("task", "status", key) == "active\n"
    sql.run("task", "done", key)
    assert sql.run("task", "status", key) == "done\n"


def test_a_done_task_keeps_its_status(sqlite_env) -> None:
    key = sql.new("Foo")
    sql.prepare(key)
    sql.run("task", "done", key)
    assert "immutable" in sql.run("task", "status", key, "active", code=2)
