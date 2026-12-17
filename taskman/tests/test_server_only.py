"""The taskman CLI works only through a server: without one, work-item commands stop with exit code 2."""
from __future__ import annotations

import os

import pytest
from typer.testing import CliRunner

from taskman.cli import app
from tests.sql_helpers import new, run

runner = CliRunner()


@pytest.fixture
def no_server(tmp_path, monkeypatch):
    """No server, no login and no TASKMAN_ variable of the person running the tests."""
    for key in list(os.environ):
        if key.startswith("TASKMAN_") and key != "TASKMAN_TEST_DATABASE_URL":
            monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)


def _assert_guidance(output: str) -> None:
    assert output.startswith("Error: No Taskman server is set.")
    assert "taskman config set-context NAME --server URL" in output
    assert "taskman auth login" in output and "taskmanctl init" in output
    lowered = output.lower()
    for word in ("database", "backend", "sqlite", "postgres", "taskman_backend", "taskman_database_url", "taskman_db_"):
        assert word not in lowered, word


@pytest.mark.parametrize("args", [["list"], ["new", "--title", "Task", "--project", "TM"], ["show", "TM-1"],
                                  ["validate"], ["config", "token", "list"], ["search", "x"], ["ready"],
                                  ["context", "TM-1"], ["comment", "TM-1", "--kind", "progress", "--body", "x"],
                                  ["browse"], ["locate", "TM-1"], ["move", "TM-1", "active"], ["activity", "TM-1"],
                                  ["dependents", "TM-1"], ["waiting-on", "TM-1"], ["reorder", "TM-1", "--position", "1"],
                                  ["convert", "TM-1", "feat"]])
def test_without_a_server_each_work_item_command_exits_2_with_one_message(no_server, args):
    result = runner.invoke(app, args)
    assert result.exit_code == 2, result.output
    assert result.output.count("\n") == 1
    _assert_guidance(result.output)


def test_without_a_server_command_help_still_works(no_server):
    result = runner.invoke(app, ["list", "--help"])
    assert result.exit_code == 0 and "Usage" in result.output


def test_the_database_variables_do_not_open_a_database_without_a_server(sqlite_db, no_server, monkeypatch):
    # sqlite_db names an upgraded database; with no server, the CLI does not open it.
    monkeypatch.setenv("TASKMAN_BACKEND", "sqlite")
    monkeypatch.setenv("TASKMAN_DATABASE_URL", f"sqlite://{sqlite_db.sqlite_path}")
    import taskman.storage.sql as sql
    import taskman.storage.sql_store as sql_store

    def refuse(*args, **kwargs):
        raise AssertionError("the CLI opened a database")

    monkeypatch.setattr(sql, "connect", refuse)
    monkeypatch.setattr(sql_store, "open_sql_store", refuse)
    result = runner.invoke(app, ["list"])
    assert result.exit_code == 2, result.output
    _assert_guidance(result.output)


@pytest.mark.parametrize("variable, value", [("TASKMAN_BACKEND", "bogus"), ("TASKMAN_BACKEND", "file"),
                                             ("TASKMAN_DATABASE_URL", "not-a-url"), ("TASKMAN_TASKS_DIR", "/tmp/tasks"),
                                             ("TASKMAN_DB_PASSWORD_FILE", "/no/such/file")])
def test_with_a_server_wrong_database_variables_change_nothing(sqlite_env, monkeypatch, variable, value):
    key = new("Task")
    monkeypatch.setenv(variable, value)
    assert key in run("list")


def test_without_a_server_a_link_names_the_server_of_the_link(no_server):
    result = runner.invoke(app, ["locate", "https://taskman.example.com/items/TM-1"])
    assert result.exit_code == 2, result.output
    _assert_guidance(result.output)
    assert "run `taskman auth login --server https://taskman.example.com`" in result.output


def test_taskman_has_no_token_group(no_server):
    for args in (["token", "create", "--person", "Ada"], ["token", "list", "--database"],
                 ["token", "revoke", "1", "--database"]):
        result = runner.invoke(app, args)
        assert result.exit_code == 2 and "No such command 'token'" in result.output, (args, result.output)
