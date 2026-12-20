"""CLI commands through a server on SQLite: keys, projects, comments, assignees, labels and activity."""
from __future__ import annotations

import json
import os
import re
import time

import pytest
from typer.testing import CliRunner

from taskman.cli import app
from tests import sql_helpers
from tests.sql_helpers import app_for

runner = CliRunner()


# The person of the token of the sqlite_env server: the author of a change without --actor.
PERSON = "Vlad"


def _no_server(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith("TASKMAN_") and key != "TASKMAN_TEST_DATABASE_URL":
            monkeypatch.delenv(key)


def run(*args, input=None, code=0):
    result = runner.invoke(app_for(args), [str(a) for a in args], input=input)
    assert result.exit_code == code, result.output
    # Typer colors its usage errors when GITHUB_ACTIONS or FORCE_COLOR is set.
    return re.sub(r"\x1b\[[0-9;]*m", "", result.output)


@pytest.fixture
def cli(sqlite_env, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return run


def _json(*args):
    return json.loads(run(*args))


def _comment(item, kind, text="text", result=None, actor="pytest"):
    args = ["task", "comment", item, "--kind", kind, "--body-file", "-", "--actor", actor]
    run(*args, *(["--result", result] if result else []), input=text)


# ---- settings and connections ----------------------------------------------


def test_a_write_does_not_wait_for_its_own_lock(cli):
    started = time.monotonic()
    cli("task", "new", "Quick", "--project", "TM")
    sql_helpers.finalize("TM-1")
    assert time.monotonic() - started < 5  # a second connection would wait 30 s for the write lock


# ---- keys and projects -----------------------------------------------------


def test_new_prints_keys_and_needs_a_project(cli):
    assert "needs a project key" in cli("task", "new", "Orphan", code=1)
    assert "uppercase" in cli("task", "new", "Bad", "--project", "tm", code=2)
    assert _json("task", "new", "Epic", "--type", "epic", "--project", "TM", "--json") == {"id": "TM-1", "path": "server:TM-1"}
    assert cli("task", "new", "Child", "--parent", "TM-1") == "TM-2\n"
    assert cli("task", "edit", "TM-2", "--body-file", "-", input="Spec.\n") == "Updated: TM-2\n"
    assert _json("task", "show", "TM-2", "--json")["frontmatter"]["project"] == "TM"
    assert "item not found" in cli("task", "show", "TM-9", code=1)


def test_listings_filter_by_project(cli):
    for project in ("TM", "OPS", "TM"):
        cli("task", "new", f"{project} item", "--project", project)
    for key in ("TM-1", "OPS-1", "TM-2"):
        sql_helpers.finalize(key)
    assert [row["id"] for row in _json("task", "list", "--json", "--project", "OPS")] == ["OPS-1"]
    assert [row["id"] for row in _json("task", "list", "--ready", "--json", "--project", "TM")] == ["TM-1", "TM-2"]
    assert [row["id"] for row in _json("task", "list", "--search", "item", "--json", "--project", "OPS")] == ["OPS-1"]
    assert len(_json("task", "list", "--json")) == 3


def test_keys_sort_by_number(cli):
    for n in range(11):
        cli("task", "new", f"Item {n}", "--project", "TM")
    expected = [f"TM-{n}" for n in range(1, 12)]
    assert [row["id"] for row in _json("task", "list", "--json")] == expected


# ---- comments --------------------------------------------------------------


def test_comment_kinds_and_default_author(cli):
    cli("task", "new", "Item", "--project", "TM")
    _comment("TM-1", "decision", "Chose SQLite", actor="alice")
    cli("task", "comment", "TM-1", "--kind", "progress", "--body-file", "-", input="Half done")
    _comment("TM-1", "verification", "Tests pass", result="pass")
    assert "result" in cli("task", "comment", "TM-1", "--kind", "verification", "--body-file", "-", input="x", code=2)
    assert "result" in cli("task", "comment", "TM-1", "--kind", "decision", "--result", "pass", "--body-file", "-", input="x", code=2)
    journal = _json("task", "show", "TM-1", "--json")["frontmatter"]["journal"]
    assert [(e["kind"], e["actor"], e["text"], e.get("result")) for e in journal] == [
        ("decision", "alice for Vlad", "Chose SQLite", None),
        ("progress", PERSON, "Half done", None),
        ("verification", "pytest for Vlad", "Tests pass", "pass"),
    ]
    assert [e["revision"] for e in journal] == [1, 2, 2]


def test_comment_takes_the_text_inline_or_from_a_file(cli, tmp_path):
    cli("task", "new", "Item", "--project", "TM")
    assert cli("task", "comment", "TM-1", "--kind", "progress", "--body", "Short note").strip() == "Recorded progress: TM-1"
    cli("task", "comment", "TM-1", "--kind", "decision", "--body", "Inline alias", "--actor", "alice")
    (tmp_path / "note.md").write_text("From a file", encoding="utf-8")
    cli("task", "comment", "TM-1", "--kind", "progress", "--body-file", tmp_path / "note.md")
    journal = _json("task", "show", "TM-1", "--json")["frontmatter"]["journal"]
    assert [(e["kind"], e["actor"], e["text"]) for e in journal] == [
        ("progress", PERSON, "Short note"),
        ("decision", "alice for Vlad", "Inline alias"),
        ("progress", PERSON, "From a file"),
    ]


@pytest.mark.parametrize("text", [[], ["--body", "x", "--body-file", "-"]], ids=["neither", "both"])
def test_comment_needs_exactly_one_text_option(cli, text):
    cli("task", "new", "Item", "--project", "TM")
    output = cli("task", "comment", "TM-1", "--kind", "progress", *text, input="y", code=2)
    assert "exactly one of --body and --body-file" in output
    assert _json("task", "show", "TM-1", "--json")["frontmatter"]["journal"] == []


def test_discussion_comments_and_replies_through_the_cli(cli):
    cli("task", "new", "Item", "--project", "TM")
    revision = _json("task", "show", "TM-1", "--json")["frontmatter"]["revision"]
    assert cli("task", "comment", "TM-1", "--kind", "comment", "--body", "Question").strip() == "Recorded comment: TM-1"
    journal = _json("task", "context", "TM-1")["item"]["frontmatter"]["journal"]
    root = journal[0]["id"]
    assert isinstance(root, int) and "reply_to" not in journal[0]
    assert cli("task", "comment", "TM-1", "--reply-to", root, "--body", "Answer").strip() == "Recorded comment: TM-1"
    reply = _json("task", "context", "TM-1")["item"]["frontmatter"]["journal"][-1]
    assert (reply["kind"], reply["reply_to"], reply["text"]) == ("comment", root, "Answer")
    cli("task", "comment", "TM-1", "--reply-to", reply["id"], "--kind", "comment", "--body", "Again")
    frontmatter = _json("task", "context", "TM-1")["item"]["frontmatter"]
    assert [e.get("reply_to") for e in frontmatter["journal"]] == [None, root, root]
    assert frontmatter["revision"] == revision


def test_a_refused_comment_or_reply_stores_nothing(cli):
    cli("task", "new", "Item", "--project", "TM")
    cli("task", "new", "Other", "--project", "TM")
    _comment("TM-1", "decision", "here")
    _comment("TM-2", "decision", "there")
    foreign = _json("task", "context", "TM-2")["item"]["frontmatter"]["journal"][0]["id"]
    own = _json("task", "context", "TM-1")["item"]["frontmatter"]["journal"][0]["id"]
    assert "--kind" in cli("task", "comment", "TM-1", "--body", "x", code=2)
    assert f"comment {foreign} is not a comment of TM-1" in cli("task", "comment", "TM-1", "--reply-to", foreign,
                                                                "--body", "x", code=2)
    assert "is not a comment of TM-1" in cli("task", "comment", "TM-1", "--reply-to", 999999, "--body", "x", code=2)
    for kind in ("decision", ""):
        assert "a reply has the kind comment" in cli("task", "comment", "TM-1", "--reply-to", own, "--kind", kind,
                                                     "--body", "x", code=2)
    assert [e["text"] for e in _json("task", "context", "TM-1")["item"]["frontmatter"]["journal"]] == ["here"]


# ---- assignee and labels ---------------------------------------------------


def test_assignee_and_filter(cli):
    cli("task", "new", "Mine", "--project", "TM")
    cli("task", "new", "Other", "--project", "TM")
    assert cli("task", "edit", "TM-1", "--assignee", " codex ") == "Updated: TM-1\n"
    assert "No change" in cli("task", "edit", "TM-1", "--assignee", "codex")
    assert [row["id"] for row in _json("task", "list", "--json", "--assignee", "codex")] == ["TM-1"]
    cli("task", "edit", "TM-1", "--no-assignee")
    assert _json("task", "show", "TM-1", "--json")["frontmatter"]["assignee"] is None
    assert "1-100" in cli("task", "edit", "TM-1", "--assignee", "x" * 101, code=2)


def test_labels_and_filter(cli):
    cli("task", "new", "Item", "--project", "TM")
    cli("task", "new", "Other", "--project", "TM")
    cli("task", "edit", "TM-1", "--add-label", "ui", "--add-label", "db")
    cli("task", "edit", "TM-1", "--remove-label", "ui")
    assert _json("task", "show", "TM-1", "--json")["frontmatter"]["labels"] == ["db"]
    assert "a label has" in cli("task", "edit", "TM-1", "--add-label", "Bad Label", code=2)
    assert [row["id"] for row in _json("task", "list", "--json", "--label", "db")] == ["TM-1"]


def test_repositories_are_shown_and_inherited(cli):
    cli("task", "new", "Feat", "--type", "feat", "--project", "TM")
    cli("task", "new", "Task", "--parent", "TM-1")
    cli("task", "edit", "TM-1", "--add-repo", "git@github.com:vkroz/taskman.git")
    cli("task", "edit", "TM-1", "--add-repo", "https://github.com/vkroz/other")
    assert "remote address" in cli("task", "edit", "TM-1", "--add-repo", "/Users/me/taskman", code=2)

    inherited = {"from": "TM-1", "addresses": ["github.com/vkroz/other", "github.com/vkroz/taskman"]}
    shown = _json("task", "show", "TM-2", "--json")
    assert (shown["frontmatter"]["repositories"], shown["inherited_repositories"]) == ([], inherited)
    assert "Repositories inherited from TM-1: github.com/vkroz/other, github.com/vkroz/taskman" in cli("task", "show", "TM-2")
    context = _json("task", "context", "TM-2")["item"]
    assert (context["frontmatter"]["repositories"], context["inherited_repositories"]) == ([], inherited)
    rows = {row["id"]: row for row in _json("task", "list", "--json")}
    assert (rows["TM-1"]["repositories"], rows["TM-1"]["inherited_repositories"]) == (inherited["addresses"], None)
    assert (rows["TM-2"]["repositories"], rows["TM-2"]["inherited_repositories"]) == ([], inherited)

    cli("task", "edit", "TM-1", "--remove-repo", "github.com/vkroz/other", "--remove-repo", "github.com/vkroz/taskman")
    assert _json("task", "show", "TM-2", "--json")["inherited_repositories"] is None


def test_pull_request_links_show_in_the_tree_of_the_parents(cli):
    pr1, pr2 = "https://github.com/vkroz/taskman/pull/1", "https://gitlab.com/o/r/-/merge_requests/2"
    cli("task", "new", "Epic", "--type", "epic", "--project", "TM")
    cli("task", "new", "Feat", "--type", "feat", "--parent", "TM-1")
    cli("task", "new", "Task", "--parent", "TM-2")
    cli("task", "new", "Quiet task", "--parent", "TM-2")
    assert "Pull requests of the child tasks" not in cli("task", "show", "TM-1")
    cli("task", "edit", "TM-3", "--add-pr", pr1)
    cli("task", "edit", "TM-1", "--add-pr", pr2)
    assert "https URL" in cli("task", "edit", "TM-3", "--add-pr", "http://github.com/o/r/pull/1", code=2)

    # Each descendant on the path to a link, indented by depth.
    assert cli("task", "show", "TM-1").endswith(
        f"Pull requests of the child tasks:\n  TM-2 Feat\n    TM-3 Task\n      vkroz/taskman#1  {pr1}\n")
    assert "pull_requests: - -> " + pr1 in cli("task", "show", "TM-3", "--history")

    tree = [{"id": "TM-2", "title": "Feat", "type": "feat", "parent_id": "TM-1", "status": "backlog", "depth": 1,
             "pull_requests": []},
            {"id": "TM-3", "title": "Task", "type": "task", "parent_id": "TM-2", "status": "backlog", "depth": 2,
             "pull_requests": [pr1]}]
    shown = _json("task", "show", "TM-1", "--json")
    assert set(shown) == {"frontmatter", "body", "path", "inherited_repositories", "descendant_pull_requests"}
    assert (shown["frontmatter"]["pull_requests"], shown["descendant_pull_requests"]) == ([pr2], tree)
    context = _json("task", "context", "TM-1")
    assert set(context) == {"item", "ancestors", "descendants", "dependencies", "activity", "cursor",
                            "descendant_pull_requests", "checkout"}
    assert (context["item"]["frontmatter"]["pull_requests"], context["descendant_pull_requests"]) == ([pr2], tree)
    cli("task", "edit", "TM-3", "--remove-pr", pr1)
    assert _json("task", "show", "TM-1", "--json")["descendant_pull_requests"] == []


# ---- activity and context --------------------------------------------------


def test_activity_records_each_change_with_its_author(cli):
    cli("task", "new", "Item", "--project", "TM", "--actor", "alice")
    cli("task", "edit", "TM-1", "--assignee", "codex", "--actor", "bob")
    cli("task", "edit", "TM-1", "--add-label", "db")
    _comment("TM-1", "decision")
    entries = _json("task", "show", "TM-1", "--history", "--json")["history"]
    assert [(e["field"], e["author"]) for e in entries] == [
        ("created", "alice for Vlad"), ("assignee", "bob for Vlad"), ("labels", PERSON),
    ]
    assert (entries[1]["old"], entries[1]["new"]) == (None, "codex")
    text = cli("task", "show", "TM-1", "--history")
    assert "bob for Vlad  assignee: - -> codex" in text
    assert _json("task", "context", "TM-1")["activity"] == entries
    assert "item not found" in cli("task", "show", "TM-9", "--history", code=1)


# ---- lifecycle -------------------------------------------------------------


def test_close_and_convert_name_children_by_key(cli):
    cli("task", "new", "Feature", "--type", "feat", "--project", "TM")
    cli("task", "new", "Child", "--parent", "TM-1")
    assert "has children: TM-2" in cli("task", "edit", "TM-1", "--type", "task", code=1)
    output = cli("task", "done", "TM-1", code=1)
    assert "TM-2 not done" in output and "server:" not in output
    sql_helpers.finalize("TM-1")
    sql_helpers.finalize("TM-2")
    for key in ("TM-2", "TM-1"):
        _comment(key, "summary", "Done")
        _comment(key, "verification", "Checked", result="pass")
        assert cli("task", "done", key) == f"{key}: done\n"
    assert "immutable" in cli("task", "edit", "TM-2", "--assignee", "codex", code=2)
    assert [e["field"] for e in _json("task", "show", "TM-1", "--history", "--json")["history"]][-1] == "status"


def test_without_a_server_commands_name_how_to_set_one_and_create_no_database(tmp_path, monkeypatch):
    _no_server(monkeypatch, tmp_path)
    monkeypatch.setenv("TASKMAN_DATABASE_URL", f"sqlite://{tmp_path / 'taskman.db'}")
    for args in (("task", "show", "TM-1"), ("task", "list"), ("task", "new", "T", "--project", "TM")):
        output = run(*args, code=2)
        assert output.startswith("Error: No Taskman server is set."), args
        assert "`taskman config set-context NAME --server URL`, then `taskman auth login`" in output, args
        assert "To start a local Taskman server in Docker, run `taskmanctl init`." in output, args
        assert "database" not in output, args
    assert not (tmp_path / "taskman.db").exists()
    # The server's own commands open the database, so they name only the database.
    output = run("token", "create", "--person", "Ada", code=2)
    assert "There is no Taskman database" in output and "auth login" not in output
