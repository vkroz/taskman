"""`taskman config token list|create|revoke`: a person's own tokens on the server of the current context."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from typer.testing import CliRunner

from taskman.cli import app
from taskman.storage.accounts import create_token, list_tokens
from taskman.storage.credentials import save_token
from taskman.storage.remote import RemoteStore
from taskman.storage.schema import upgrade
from taskman.storage.settings import StorageSettings
from taskman.storage.sql import connect
from taskman.storage.store import StorageConfigError
from tests.conftest import RunningServer

runner = CliRunner()


def invoke(*args, code: int = 0):
    result = runner.invoke(app, [str(arg) for arg in args])
    assert result.exit_code == code, (result.stdout, result.stderr)
    return result


@pytest.fixture
def two_persons(sqlite_db):
    """A server with Vlad, who is logged in through the current context, and Ada."""
    running = RunningServer(sqlite_db)
    other_id, other = create_token(running.store, "Ada", "build-vm", days=90)
    invoke("config", "set-context", "work", "--server", running.url)
    result = runner.invoke(app, ["auth", "login", "--with-token"], input=running.token + "\n")
    assert result.exit_code == 0, result.stderr
    yield running, other_id, other
    running.stop()


def test_create_prints_one_token_and_list_shows_it_as_a_personal_access_token(two_persons):
    server, _, other = two_persons
    created = invoke("config", "token", "create", "ci runner")
    assert created.stdout.count("\n") == 1
    token = created.stdout.strip()
    assert token.startswith("tmn_") and "not shown again" in created.stderr and token not in created.stderr
    assert RemoteStore(server.url, token).whoami() == "Vlad"

    rows = json.loads(invoke("config", "token", "list", "--json").stdout)
    assert rows == RemoteStore(server.url, server.token).tokens()
    new = rows[-1]
    assert (new["label"], new["kind"], new["revoked_at"]) == ("ci runner", "personal_access_token", None)
    life = datetime.fromisoformat(new["expires_at"]) - datetime.fromisoformat(new["created_at"])
    assert life == timedelta(days=90)
    assert [row["id"] for row in rows] == [server.token_id, new["id"]]

    listing = invoke("config", "token", "list").stdout
    line = listing.splitlines()[-1]
    assert line.startswith(f"{new['id']}  ci runner  personal access token  created 20") and line.endswith("not revoked")
    for secret in (server.token, token, other):
        assert secret not in listing and secret not in json.dumps(rows)
    assert "Ada" not in listing and "build-vm" not in listing


def test_a_created_token_logs_in_another_computer_with_auth_login_with_token(two_persons, tmp_path, monkeypatch):
    server, _, _ = two_persons
    token = invoke("config", "token", "create", "build-vm").stdout.strip()
    # Another computer: a home folder without contexts or logins.
    monkeypatch.setenv("HOME", str(tmp_path / "other-computer"))
    result = runner.invoke(app, ["auth", "login", "--server", server.url, "--with-token"], input=token + "\n")
    assert result.exit_code == 0, result.stderr
    assert f"Logged in to {server.url} as Vlad." in result.stdout


def test_revoke_stops_a_token_and_the_list_shows_when(two_persons):
    server, _, _ = two_persons
    token = invoke("config", "token", "create", "short-lived").stdout.strip()
    token_id = list_tokens(server.store, "Vlad")[-1]["id"]
    assert invoke("config", "token", "revoke", token_id).stdout == f"Revoked token {token_id}.\n"
    with pytest.raises(StorageConfigError, match="refused the token"):
        RemoteStore(server.url, token).whoami()
    assert " revoked 20" in invoke("config", "token", "list").stdout.splitlines()[-1]
    again = invoke("config", "token", "revoke", token_id, code=1)
    assert again.stderr == f"Error: no active token of yours has the ID {token_id}.\n"


def test_the_token_of_another_person_gets_the_message_of_an_unknown_id(two_persons):
    server, other_id, other = two_persons
    other_error = invoke("config", "token", "revoke", other_id, code=1).stderr
    unknown_error = invoke("config", "token", "revoke", 999999, code=1).stderr
    assert other_error == f"Error: no active token of yours has the ID {other_id}.\n"
    assert unknown_error == other_error.replace(str(other_id), "999999")
    assert RemoteStore(server.url, other).whoami() == "Ada"


def test_the_commands_use_the_server_of_the_current_context(two_persons, tmp_path):
    server, _, _ = two_persons

    settings = StorageSettings("sqlite", sqlite_path=tmp_path / "second.db")
    conn, dialect = connect(settings)
    upgrade(conn, dialect)
    conn.close()
    second = RunningServer(settings, person="Bea")
    try:
        invoke("config", "set-context", "home", "--server", second.url)
        invoke("config", "use-context", "home")
        assert runner.invoke(app, ["auth", "login", "--with-token"], input=second.token + "\n").exit_code == 0
        invoke("config", "token", "create", "on-home")
        assert [row["label"] for row in list_tokens(second.store, "Bea")] == ["", "on-home"]
        assert "on-home" not in json.dumps(list_tokens(server.store))
        invoke("config", "use-context", "work")
        assert [row["label"] for row in json.loads(invoke("config", "token", "list", "--json").stdout)] == [""]
    finally:
        second.stop()


@pytest.mark.parametrize("name", ["", "   ", "x" * 61])
def test_create_needs_a_name_of_1_to_60_characters(two_persons, name):
    server, _, _ = two_persons
    result = invoke("config", "token", "create", name, code=1)
    assert result.stdout == "" and result.stderr == "Error: a token name has 1 to 60 characters\n"
    assert len(list_tokens(server.store, "Vlad")) == 1


def test_the_commands_need_a_current_context_and_a_login():
    for args in (["list"], ["create", "x"], ["revoke", "1"]):
        error = invoke("config", "token", *args, code=2).stderr
        assert error.startswith("Error: No Taskman server is set.") and "taskmanctl init" in error
    invoke("config", "set-context", "work", "--server", "http://127.0.0.1:1")
    assert "Not logged in to http://127.0.0.1:1" in invoke("config", "token", "list", code=2).stderr
    save_token("http://127.0.0.1:1", "tmn_x")
    assert "Cannot reach the Taskman server" in invoke("config", "token", "list", code=2).stderr


def test_a_refused_token_names_the_tokens_page(two_persons, monkeypatch):
    server, _, _ = two_persons
    monkeypatch.setenv("TASKMAN_TOKEN", "tmn_wrong")
    error = invoke("config", "token", "list", code=2).stderr
    assert "refused the token" in error and f"{server.url}/tokens" in error


# ---- administrators: the tokens of all people --------------------------------


@pytest.fixture
def admin_cli(sqlite_db, monkeypatch):
    """A server whose administrator is Vlad, who is logged in through the current context, and Ada, who is not."""
    monkeypatch.setenv("TASKMAN_ADMINS", "vlad")
    running = RunningServer(sqlite_db)
    other_id, other = create_token(running.store, "Ada", "build-vm", days=90)
    invoke("config", "set-context", "work", "--server", running.url)
    result = runner.invoke(app, ["auth", "login", "--with-token"], input=running.token + "\n")
    assert result.exit_code == 0, result.stderr
    yield running, other_id, other
    running.stop()


def test_config_token_admin_lists_each_person_and_token_without_values(admin_cli):
    server, other_id, other = admin_cli
    server.store.conn.execute("INSERT INTO persons (name, created_at) VALUES ('Bo', '2026-12-01T00:00:00+00:00')")
    people = json.loads(invoke("config", "token", "list", "--all", "--json").stdout)
    assert people == RemoteStore(server.url, server.token).all_tokens()
    assert [(entry["person"], [row["id"] for row in entry["tokens"]]) for entry in people] == [
        ("Ada", [other_id]), ("Bo", []), ("Vlad", [server.token_id])]
    listing = invoke("config", "token", "list", "--all").stdout
    lines = listing.splitlines()
    assert lines[0].startswith(f"{other_id}  Ada  build-vm  personal access token  created 20")
    assert lines[1] == "-  Bo  (no tokens)"
    assert lines[2].startswith(f"{server.token_id}  Vlad  -  personal access token")
    for secret in (server.token, other):
        assert secret not in listing and secret not in json.dumps(people)


def test_config_token_admin_issues_a_token_for_a_person_and_prints_it_one_time(admin_cli):
    server, _, _ = admin_cli
    created = invoke("config", "token", "create", "ci", "--person", "Ada")
    token = created.stdout.strip()
    assert created.stdout.count("\n") == 1 and token.startswith("tmn_")
    assert "for Ada (ci)" in created.stderr and "not shown again" in created.stderr and token not in created.stderr
    assert RemoteStore(server.url, token).whoami() == "Ada"
    row = list_tokens(server.store, "Ada")[-1]
    assert (row["label"], row["kind"]) == ("ci", "personal_access_token")
    assert datetime.fromisoformat(row["expires_at"]) - datetime.fromisoformat(row["created_at"]) == timedelta(days=90)
    assert token not in invoke("config", "token", "list", "--all", "--json").stdout
    # Without a name, and for a new person.
    new = invoke("config", "token", "create", "--person", "ben@example.com")
    assert RemoteStore(server.url, new.stdout.strip()).whoami() == "ben@example.com"
    assert list_tokens(server.store, "ben@example.com")[0]["label"] == ""


def test_config_token_admin_revokes_the_token_of_any_person(admin_cli):
    server, other_id, other = admin_cli
    assert invoke("config", "token", "revoke", other_id, "--any-person").stdout == f"Revoked token {other_id}.\n"
    with pytest.raises(StorageConfigError, match="refused the token"):
        RemoteStore(server.url, other).whoami()
    again = invoke("config", "token", "revoke", other_id, "--any-person", code=1)
    assert again.stderr == f"Error: no active token has the ID {other_id}.\n"
    # Without --any-person, the token of another person stays someone else's.
    _, third = create_token(server.store, "Ada", "laptop", days=90)
    third_id = list_tokens(server.store, "Ada")[-1]["id"]
    assert "no active token of yours" in invoke("config", "token", "revoke", third_id, code=1).stderr


def test_config_token_admin_functions_refuse_a_person_who_is_no_administrator(admin_cli, monkeypatch):
    server, _, other = admin_cli
    monkeypatch.setenv("TASKMAN_TOKEN", other)
    before = [row | {"last_used_at": None} for row in list_tokens(server.store)]
    message = "Error: Only an administrator can manage the tokens of other people.\n"
    for args in (["list", "--all"], ["create", "x", "--person", "Eve"], ["revoke", server.token_id, "--any-person"]):
        result = invoke("config", "token", *args, code=1)
        assert (result.stdout, result.stderr) == ("", message)
    assert [row | {"last_used_at": None} for row in list_tokens(server.store)] == before


def test_config_token_admin_create_needs_a_name_or_a_person(admin_cli):
    result = invoke("config", "token", "create", code=2)
    assert "Name the token" in result.stderr
    assert "a person name has 1 to 60 characters" in invoke("config", "token", "create", "--person", " ", code=1).stderr
