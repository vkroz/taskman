"""Tests for `task list --ready` and `task show --deps`."""
from __future__ import annotations

import json

from typer.testing import CliRunner

from taskman.cli import app
from taskman.storage.sql_store import open_sql_store
from tests import sql_helpers as sql

runner = CliRunner()


def _item(title: str) -> str:
    """Create a finalized item that can close; return its key."""
    key = sql.new(title)
    sql.prepare(key)
    return key


def _item_under(title: str, parent: str) -> str:
    """Create a finalized child item; return its key."""
    key = sql.new(title, parent=parent)
    sql.finalize(key)
    return key


def _depend(key: str, *deps: str) -> None:
    sql.run("task", "edit", key, *[arg for dep in deps for arg in ("--add-dependency", dep)])


def _done(key: str) -> None:
    sql.prepare(key)
    sql.run("task", "done", key)


def _deps(key: str, field: str) -> list[str]:
    return [row["id"] for row in json.loads(sql.run("task", "show", key, "--deps", "--json"))[field]]


def _ids(*args: str) -> list[str]:
    return [row["id"] for row in json.loads(sql.run(*args, "--json"))]


# ---- ready ----


def test_ready_empty_tree(sqlite_env) -> None:
    assert "(no tasks)" in sql.run("task", "list", "--ready")


def test_ready_includes_items_with_no_deps(sqlite_env) -> None:
    a = _item("A")
    assert f" {a} " in sql.run("task", "list", "--ready")


def test_ready_excludes_done_items(sqlite_env) -> None:
    a = _item("A")
    _done(a)
    assert "(no tasks)" in sql.run("task", "list", "--ready")


def test_ready_excludes_items_with_open_deps(sqlite_env) -> None:
    a = _item("A")
    b = _item("B")
    _depend(b, a)
    # A is ready (no deps), B is not (depends on open A).
    ids = _ids("task", "list", "--ready")
    assert a in ids
    assert b not in ids


def test_ready_includes_items_after_deps_done(sqlite_env) -> None:
    a = _item("A")
    b = _item("B")
    _depend(b, a)
    _done(a)
    assert b in _ids("task", "list", "--ready")


def test_ready_transitive_chain(sqlite_env) -> None:
    a = _item("A")
    b = _item("B")
    c = _item("C")
    _depend(b, a)
    _depend(c, b)
    # Only A is ready initially.
    assert _ids("task", "list", "--ready") == [a]


def test_ready_no_infinite_loop_on_cycle(sqlite_env) -> None:
    """Cycle in deps should not infinite-loop the query."""
    a = _item("A")
    b = _item("B")
    _depend(a, b)
    # `depend` rejects cycles; the store does not, so write the second edge directly.
    store = open_sql_store(sqlite_env, actor="pytest")
    try:
        store.save(b, {"depends_on": [a]}, store.get(b).body)
    finally:
        store.close()
    # Both have open deps; neither is ready. Should complete.
    assert _ids("task", "list", "--ready") == []


def _ready(*args: str):
    result = runner.invoke(app, ["task", "list", "--ready", *args])
    assert result.exit_code == 0, result.output
    return result


def test_ready_names_the_open_items_it_leaves_out_on_stderr(sqlite_env) -> None:
    feat = sql.new("Feature", "feat")
    sql.prepare(feat)
    first = _item_under("First", feat)
    blocked = _item_under("Blocked", feat)
    _depend(blocked, first)
    draft = sql.new("Draft leaf", parent=feat)
    draft_feat = sql.new("Draft feature", "feat")
    under_draft = _item_under("Under draft", draft_feat)
    result = _ready()
    assert [line.split()[2] for line in result.stdout.splitlines()] == [feat, first]
    assert result.stderr == (
        f"Not ready: {draft}, {draft_feat} (draft); {under_draft} (under a draft); "
        f"{blocked} (waiting on dependencies). To see them, run: taskman task list\n"
    )
    json_result = _ready("--json")
    assert [row["id"] for row in json.loads(json_result.stdout)] == [feat, first]
    assert json_result.stderr == ""


def test_ready_names_at_most_ten_left_out_items(sqlite_env) -> None:
    keys = [sql.new(f"Draft {n}") for n in range(12)]
    result = _ready()
    assert result.stdout == "(no tasks)\n"
    assert result.stderr == (
        f"Not ready: {', '.join(keys[:10])} (draft); and 2 more. To see them, run: taskman task list\n"
    )


def test_ready_prints_no_note_when_it_leaves_nothing_out(sqlite_env) -> None:
    a = _item("A")
    _done(_item("Closed"))
    other = sql.new("Other project draft", project="OPS")
    result = _ready("--project", "TM")
    assert f" {a} " in result.stdout and result.stderr == ""
    assert other in _ready().stderr


def test_ready_follows_the_order_set_with_reorder(sqlite_env) -> None:
    feat = sql.new("Feature", "feat")
    sql.prepare(feat)
    first, second, third = (_item_under(title, feat) for title in ("First", "Second", "Third"))
    blocked = _item_under("Blocked", feat)
    _depend(blocked, first)
    other = _item("Other")
    assert _ids("task", "list", "--ready") == [feat, first, second, third, other]
    sql.run("task", "edit", third, "--position", "1")
    sql.run("task", "edit", other, "--position", "1")
    # The same items as before, in the new order; the blocked item stays out.
    order = [other, feat, third, first, second]
    assert _ids("task", "list", "--ready") == order
    assert [line.split()[2] for line in _ready().stdout.splitlines()] == order


def test_ready_keeps_its_order_when_reorder_is_refused(sqlite_env) -> None:
    first, second = _item("First"), _item("Second")
    assert "the position must be between 1 and 2" in sql.run("task", "edit", second, "--position", "3", code=2)
    assert _ids("task", "list", "--ready") == [first, second]


# ---- dependents ----


def test_dependents_returns_items_referencing_target(sqlite_env) -> None:
    a = _item("A")
    b = _item("B")
    c = _item("C")
    _depend(b, a)
    _depend(c, a)
    assert set(_deps(a, "dependents")) == {b, c}


def test_dependents_excludes_done_items(sqlite_env) -> None:
    a = _item("A")
    b = _item("B")
    _depend(b, a)
    _done(a)
    _done(b)
    assert _deps(a, "dependents") == []


# ---- waiting-on ----


def test_waiting_on_returns_open_deps_of_target(sqlite_env) -> None:
    a = _item("A")
    b = _item("B")
    c = _item("C")
    _depend(c, a, b)
    assert set(_deps(c, "waiting_on")) == {a, b}


def test_waiting_on_excludes_done_deps(sqlite_env) -> None:
    a = _item("A")
    b = _item("B")
    c = _item("C")
    _depend(c, a, b)
    _done(a)
    assert set(_deps(c, "waiting_on")) == {b}


def test_dependents_and_waiting_on_follow_the_order_set_with_reorder(sqlite_env) -> None:
    target = _item("Target")
    first, second, third = (_item(title) for title in ("First", "Second", "Third"))
    for key in (first, second, third):
        _depend(key, target)
    waiting = _item("Waiting")
    _depend(waiting, first, second, third)
    sql.run("task", "edit", third, "--position", "1")
    assert _deps(target, "dependents") == [third, first, second]
    assert _deps(waiting, "waiting_on") == [third, first, second]
    lines = sql.run("task", "show", waiting, "--deps").split("Waits for:")[1].splitlines()
    assert [line.split()[2] for line in lines if line.startswith("  ")] == [third, first, second]
    lines = sql.run("task", "show", target, "--deps").split("Open tasks that wait for it:")[1].splitlines()
    assert [line.split()[2] for line in lines if line.startswith("  ")] == [third, first, second]


def test_show_deps_says_none_and_names_inherited_dependencies(sqlite_env) -> None:
    dependency = _item("Dependency")
    parent = sql.new("Parent", "feat")
    child = sql.new("Child", parent=parent)
    assert "Waits for: none" in sql.run("task", "show", child, "--deps")
    assert "Open tasks that wait for it: none" in sql.run("task", "show", child, "--deps")
    _depend(parent, dependency)
    assert _deps(child, "waiting_on") == [dependency]
    assert "waiting_on" not in sql.show(child)


def test_ready_shows_a_bugfix_in_an_aligned_type_column(sqlite_env) -> None:
    bugfix, task = _item("Fix Crash"), _item("A Task")
    sql.run("task", "edit", bugfix, "--type", "bugfix")
    lines = sql.run("task", "list", "--ready").splitlines()
    assert f"  00 bugfix {bugfix} backlog fix_crash                      Fix Crash" in lines
    assert f"  00 task   {task} backlog a_task                         A Task" in lines
