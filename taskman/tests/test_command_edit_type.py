"""Tests for `task edit --type`."""
from __future__ import annotations

import json

from typer.testing import CliRunner

from tests import sql_helpers as sql

runner = CliRunner()


def _new_sql(title: str, item_type: str, parent: str | None = None) -> str:
    key = sql.new(title, item_type, parent=parent)
    sql.prepare(key)
    return key


def test_convert_epic_to_feat(sqlite_env) -> None:
    key = _new_sql("Foo", "epic")
    assert sql.run("task", "edit", key, "--type", "feat") == f"Updated: {key}\n"
    assert sql.show(key)["frontmatter"]["type"] == "feat"


def test_convert_feat_to_task_on_leaf_succeeds(sqlite_env) -> None:
    key = _new_sql("Foo", "feat")
    sql.run("task", "edit", key, "--type", "task")
    assert sql.show(key)["frontmatter"]["type"] == "task"


def test_convert_feat_to_task_with_children_rejected(sqlite_env) -> None:
    epic = _new_sql("E", "epic")
    child = _new_sql("Child", "task", parent=epic)
    out = sql.run("task", "edit", epic, "--type", "task", code=1)
    assert f"has children: {child}" in out
    assert sql.show(epic)["frontmatter"]["type"] == "epic"


def test_convert_epic_with_children_to_feat_succeeds(sqlite_env) -> None:
    """epic↔feat on a parent is allowed — only →task is constrained."""
    epic = _new_sql("E", "epic")
    _new_sql("Child", "task", parent=epic)
    sql.run("task", "edit", epic, "--type", "feat")
    assert sql.show(epic)["frontmatter"]["type"] == "feat"


def test_convert_task_to_feat(sqlite_env) -> None:
    key = _new_sql("Foo", "task")
    sql.run("task", "edit", key, "--type", "feat")
    assert sql.show(key)["frontmatter"]["type"] == "feat"


def test_convert_task_to_epic(sqlite_env) -> None:
    key = _new_sql("Foo", "task")
    sql.run("task", "edit", key, "--type", "epic")
    assert sql.show(key)["frontmatter"]["type"] == "epic"


def test_convert_same_type_is_noop(sqlite_env) -> None:
    key = _new_sql("Foo", "epic")
    assert "No change" in sql.run("task", "edit", key, "--type", "epic")


def test_convert_missing_id(sqlite_env) -> None:
    assert "not found" in sql.run("task", "edit", "TM-99", "--type", "feat", code=1)


def test_convert_bad_target_type(sqlite_env) -> None:
    key = _new_sql("Foo", "epic")
    assert "must be one of" in sql.run("task", "edit", key, "--type", "story", code=2)


def test_convert_preserves_status_and_priority(sqlite_env) -> None:
    """Convert changes only the type, not status or priority."""
    key = _new_sql("Foo", "epic")
    sql.run("task", "status", key, "active")
    sql.run("task", "edit", key, "--type", "feat")
    row = next(row for row in json.loads(sql.run("task", "list", "--json")) if row["id"] == key)
    assert row["status"] == "active"
    assert row["priority"] == "00"
    assert row["type"] == "feat"


def test_convert_leaf_to_bugfix_and_back(sqlite_env) -> None:
    key = _new_sql("Foo", "task")
    sql.run("task", "edit", key, "--type", "bugfix")
    assert sql.show(key)["frontmatter"]["type"] == "bugfix"
    sql.run("task", "edit", key, "--type", "feat")
    assert sql.show(key)["frontmatter"]["type"] == "feat"


def test_convert_to_bugfix_with_children_rejected(sqlite_env) -> None:
    feat = _new_sql("F", "feat")
    child = _new_sql("Child", "task", parent=feat)
    out = sql.run("task", "edit", feat, "--type", "bugfix", code=1)
    assert f"cannot convert {feat} to bugfix — has children: {child}" in out
    assert sql.show(feat)["frontmatter"]["type"] == "feat"


def test_convert_names_bugfix_among_the_types(sqlite_env) -> None:
    key = _new_sql("Foo", "task")
    assert "epic, feat, task, bugfix" in sql.run("task", "edit", key, "--type", "story", code=2)
