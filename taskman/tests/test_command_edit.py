"""`task edit`: several changes in one call, all or nothing."""
from __future__ import annotations

import pytest

from tests import sql_helpers as sql


def test_edit_changes_several_parts_in_one_call(sqlite_env) -> None:
    key, other = sql.new("Item"), sql.new("Other")
    revision = sql.show(key)["frontmatter"]["revision"]
    out = sql.run("task", "edit", key, "--title", "Renamed", "--body-file", "-", "--type", "feat", "--position", "2",
                  "--assignee", "codex", "--add-label", "ui", "--add-label", "db", "--add-dependency", other,
                  "--add-repo", "git@github.com:o/r.git", "--add-pr", "https://example.com/1", "--actor", "claude",
                  input="Spec.\n")
    assert out == f"Updated: {key}\n"
    shown = sql.show(key)
    fields = shown["frontmatter"]
    assert (fields["title"], shown["body"], fields["type"], fields["assignee"]) == ("Renamed", "Spec.\n", "feat", "codex")
    assert (fields["labels"], fields["depends_on"]) == (["db", "ui"], [other])
    assert (fields["repositories"], fields["pull_requests"]) == (["github.com/o/r"], ["https://example.com/1"])
    assert fields["revision"] == revision + 1
    assert "claude for Vlad  title: Item -> Renamed" in sql.run("task", "show", key, "--history")


def test_edit_with_one_wrong_part_saves_nothing(sqlite_env) -> None:
    key = sql.new("Item")
    before = sql.show(key)
    assert "not found" in sql.run("task", "edit", key, "--title", "New", "--add-label", "ui",
                                  "--add-dependency", "TM-99", code=2)
    assert sql.show(key) == before


def test_edit_keeps_the_parts_that_it_does_not_name(sqlite_env) -> None:
    key = sql.new("Item", body="Spec.\n")
    sql.finalize(key)
    sql.run("task", "edit", key, "--title", "Renamed")
    assert (sql.show(key)["frontmatter"]["title"], sql.show(key)["body"]) == ("Renamed", "Spec.\n")
    sql.run("task", "edit", key, "--body-file", "-", input="New.\n")
    assert (sql.show(key)["frontmatter"]["title"], sql.show(key)["body"]) == ("Renamed", "New.\n")
    assert "No change" in sql.run("task", "edit", key, "--title", "Renamed")


@pytest.mark.parametrize("args, message", [
    ([], "give at least one change"),
    (["--assignee", "codex", "--no-assignee"], "give an assignee or clear it, not both"),
    (["--add-label", "ui", "--remove-label", "ui"], "labels to add and to remove at the same time: ui"),
    (["--body-file", "/no/such/file"], "No such file"),
    (["--status", "done"], "No such option: --status"),
])
def test_edit_refuses_wrong_options_with_exit_2(sqlite_env, args, message) -> None:
    key = sql.new("Item")
    assert message in " ".join(sql.run("task", "edit", key, *args, code=2).replace("│", " ").split())


def test_edit_names_a_server_that_is_too_old(remote_env, monkeypatch) -> None:
    from taskman import server

    key = sql.new("Item")
    monkeypatch.delitem(server.OPERATIONS, "change")
    out = sql.run("task", "edit", key, "--title", "New", code=1)
    assert out.startswith("Error: the Taskman server is older than this CLI") and out.count("\n") == 1


@pytest.mark.parametrize("args", [
    ["--title", "New"], ["--body-file", "-"], ["--type", "feat"], ["--position", "1"], ["--assignee", "codex"],
    ["--no-assignee"], ["--add-label", "ui"], ["--add-dependency", "TM-2"], ["--add-repo", "github.com/o/new"],
    ["--add-pr", "https://example.com/1"],
])
def test_edit_refuses_each_change_of_a_done_task(sqlite_env, args) -> None:
    key = sql.new("Item")
    sql.new("Other")
    sql.prepare(key)
    sql.run("task", "done", key)
    before = sql.show(key)
    sql.run("task", "edit", key, *args, code=2, input="New.\n")
    assert sql.show(key) == before


def test_edit_refuses_a_pull_request_link_that_is_not_a_url(sqlite_env) -> None:
    assert "a pull request link is an https URL" in sql.run("task", "edit", sql.new("Item"), "--add-pr", "https://[bad", code=2)


def test_edit_with_a_pull_request_keeps_the_revision(sqlite_env) -> None:
    key = sql.new("Item")
    revision = sql.show(key)["frontmatter"]["revision"]
    sql.run("task", "edit", key, "--add-pr", "https://example.com/1")
    assert sql.show(key)["frontmatter"]["revision"] == revision
