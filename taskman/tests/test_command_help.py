"""Tests for the help command."""
from __future__ import annotations

import pytest
import typer.main
from typer.testing import CliRunner

from taskman.cli import app

runner = CliRunner()


def _help() -> str:
    result = runner.invoke(app, ["help"])
    assert result.exit_code == 0
    return result.output


def test_help_documents_sql_storage_and_keys() -> None:
    text = _help()
    assert "STORAGE" in text and "taskmanctl db upgrade" in text
    assert "TM-42" in text and "--project KEY" in text


def test_help_leaves_the_schema_upgrade_to_an_administrator() -> None:
    text = " ".join(_help().split())
    assert "An administrator runs `taskmanctl db upgrade`" in text
    assert "An agent that gets a schema error stops and reports it to the person." in text
    assert "agents use `taskman` only and never run `taskmanctl`" in text


def test_help_names_comment_edits_and_deletes() -> None:
    text = " ".join(_help().split())
    assert "Nobody can change or delete a comment" not in text
    assert "`--edit ID --body TEXT` replaces the text of your own comment of kind comment; `--delete ID` deletes it." in text
    assert "The changes include edits and deletes of comments." in text
    assert "pushes new comments of the watched item into the session, and edits and deletes of its comments." in text


def test_help_documents_invariants() -> None:
    text = _help()
    assert "task = leaf" in text
    assert "Free type ladder" in text


def test_help_names_no_database_variable_and_no_database_command() -> None:
    text = _help()
    for removed in ("TASKMAN_BACKEND", "TASKMAN_DATABASE_URL", "TASKMAN_DB_", "taskman serve", "taskman db",
                    "taskman token create", "user.name", "sqlite", "SQLite", "Postgres"):
        assert removed not in text, removed


def test_help_environment_lists_only_the_variables_of_the_cli() -> None:
    environment = _help().split("ENVIRONMENT")[1].split("CONTEXTS.")[0]
    import re

    assert sorted(set(re.findall(r"\bTASKMAN_[A-Z_]+", environment))) == ["TASKMAN_SERVER_URL", "TASKMAN_TOKEN"]
    assert "never from a .env file" in " ".join(environment.split())


def test_help_describes_only_the_sql_model() -> None:
    text = _help()
    for removed in ("TASKMAN_TASKS_DIR", "file backend", "YYMMDD", "consolidat", "_<id>.md", "backlog/"):
        assert removed not in text


def test_help_says_how_list_orders_items() -> None:
    assert "List items in the order set in the UI or with `reorder`" in " ".join(_help().split())


def test_help_documents_server_mode_and_the_proxy_token() -> None:
    text = _help()
    storage = text.split("ITEMS AND KEYS")[0]
    flat = " ".join(storage.split())
    assert "The `taskman` CLI works only through a Taskman server." in flat
    assert "The CLI never opens a database." in flat and "`taskman auth status`" in flat
    assert "With no server set, every work-item command exits with code 2." in flat
    for way in ("taskman config set-context NAME --server URL, then taskman auth login",
                "taskman auth login --server URL", "taskmanctl init"):
        assert way in storage
    assert "TASKMAN_TOKEN=proxy-injected" in text


def test_help_documents_self_service_tokens() -> None:
    text = " ".join(_help().split())
    assert "makes a machine login: its name is the --label or the host name, and it does not expire." in text
    assert "A new login to the same server revokes the machine login that it replaces." in text
    assert "A personal access token expires after 90 days" in text
    for command in ("taskman config token list [--json]", "taskman config token create NAME",
                    "taskman config token revoke ID"):
        assert command in text
    assert "The Tokens page of the workspace UI (SERVER/tokens, also in the account menu)" in text
    assert "Nobody sees or revokes another person's tokens" not in text
    assert "Only the administrators that the server names see and revoke the tokens of other people" in text
    assert "`taskmanctl token create --person NAME`, `taskmanctl token list` and `taskmanctl token revoke ID`" in text
    assert ("On the computer of the local server of `taskmanctl init`, they do not open the database in Docker: "
            "use `taskman config token create` there.") in text
    for command in ("taskman config token list --all", "taskman config token create [NAME] --person PERSON",
                    "taskman config token revoke ID --any-person"):
        assert command in text
    # `taskman token list|revoke` do not exist: only `taskman config token` and `taskmanctl token`.
    assert "taskman token" not in text
    assert "/auth/token" not in text and "valid for 90 days" not in text


def test_help_lists_the_query_and_edit_commands() -> None:
    lifecycle = _help().split("LIFECYCLE")[1].split("INVARIANTS")[0]
    for name in ("ready", "edit", "browse", "search", "waiting-on", "dependents"):
        assert f"\n  {name} " in lifecycle or f"\n  {name}\n" in lifecycle, name


def test_help_documents_the_project_commands() -> None:
    text = " ".join(_help().split())
    assert "`taskman project create KEY --name NAME` creates a project without items." in text
    assert "`taskman project list` prints each project as `KEY · NAME`" in text
    assert 'the "+" at the Projects heading of the sidebar adds a project' in text


def test_help_lines_fit_80_columns() -> None:
    assert [line for line in _help().splitlines() if len(line) > 80] == []


def test_help_keeps_the_unknown_key_error_with_the_project_rules() -> None:
    paragraphs = [" ".join(p.split()) for p in _help().split("\n\n")]
    rules = next(p for p in paragraphs if p.startswith("A new top-level item needs --project KEY"))
    assert rules.endswith("Dependencies stay inside one project. A command finds the item and its project "
                          "from the key. For an unknown key, every command prints `Error: item not found: KEY` "
                          "and exits with code 1.")
    create = next(p for p in paragraphs if p.startswith("`taskman project create KEY"))
    assert "item not found" not in create


def test_help_describes_the_bugfix_type() -> None:
    text = _help()
    assert "epic | feat | task | bugfix" in text
    assert "A `task` or `bugfix` item has no children" in text


def test_help_documents_the_error_for_an_unknown_key() -> None:
    assert "every command prints `Error: item not found: KEY` and exits with code 1" in " ".join(_help().split())


def test_help_gives_the_person_of_the_token_as_the_default_author() -> None:
    text = " ".join(_help().split())
    assert "Without it, the author is the person of the token." in text
    assert "--actor NAME gives the author `NAME for <person>`" in text


def _commands_with_actor() -> list[str]:
    group = typer.main.get_command(app)
    return [name for name, command in group.commands.items()
            if not hasattr(command, "commands") and any("--actor" in p.opts for p in command.params)]


def test_the_commands_with_actor_include_the_writes() -> None:
    names = _commands_with_actor()
    for name in ("new", "finalize", "move", "close", "comment", "record", "edit", "assign", "depend", "discard"):
        assert name in names, name


@pytest.mark.parametrize("command", _commands_with_actor())
def test_every_actor_help_gives_the_person_of_the_token_as_the_default(command) -> None:
    result = runner.invoke(app, [command, "--help"], env={"COLUMNS": "400"})
    assert result.exit_code == 0, result.output
    line = next(line for line in result.output.splitlines() if "--actor" in line)
    assert "Default: the person of the token." in line
    assert "user.name" not in result.output


def test_help_documents_contexts_and_their_file() -> None:
    text = " ".join(_help().split())
    for phrase in ("config.toml", "taskman config set-context NAME --server URL", "taskman config use-context NAME",
                   "taskman config get-contexts", "taskman config current-context", "taskman config delete-context NAME",
                   "It is not `taskman context KEY`", "Logged in to URL as PERSON (context NAME).",
                   "the context stays", "becomes one current context in config.toml"):
        assert phrase in text
