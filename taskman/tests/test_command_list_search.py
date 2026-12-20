"""Tests for `task list --search`."""
from __future__ import annotations

import json

from tests import sql_helpers as sql


def _search(text: str) -> list[str]:
    return [row["id"] for row in json.loads(sql.run("task", "list", "--search", text, "--json"))]


def test_search_without_a_match(sqlite_env) -> None:
    sql.new("Hello World")
    assert sql.run("task", "list", "--search", "zzzzz") == "(no tasks)\n"


def test_search_reads_the_key_title_description_and_comments(sqlite_env) -> None:
    title = sql.new("Alpha one")
    description = sql.new("Two", body="# Two\n\nThe ALPHA text.\n")
    comment = sql.new("Three")
    sql.comment(comment, "decision", "Chose alpha.")
    sql.new("Four")
    assert _search("alpha") == [title, description, comment]
    assert _search("tm-3") == [comment]


def test_search_puts_the_exact_key_first(sqlite_env) -> None:
    key = sql.new("First")
    for n in range(8):
        sql.new(f"Item {n}")
    tenth = sql.new("Follows TM-1")
    sql.run("task", "edit", key, "--position", "10")
    assert _search("TM-1") == [key, tenth]
    lines = sql.run("task", "list", "--search", "tm-1").splitlines()
    assert [line.split()[2] for line in lines] == [key, tenth]


def test_search_finds_child_tasks(sqlite_env) -> None:
    epic = sql.new("Parent Epic", "epic")
    child = sql.new("Nested Child", parent=epic)
    assert _search("nested") == [child]
