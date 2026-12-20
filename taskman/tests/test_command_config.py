"""The `taskman config` commands: contexts in config.toml, the migration of an earlier login file, and the server mirror."""
from __future__ import annotations

import json
import stat
import tomllib

import pytest

from taskman.storage.config import config_path, load_config, name_for_address
from taskman.storage.credentials import credentials_path, load_credentials, save_token
from tests.conftest import write_old_login
from tests.sql_helpers import run

WORK = "https://taskman.example.com"
HOME = "https://home.example.com:8443"


def _file() -> dict:
    return tomllib.loads(config_path().read_text())


def test_set_context_in_an_empty_folder_creates_config_toml_with_a_current_context(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    output = run("config", "set-context", "work", "--server", WORK)
    assert output == f"Context work uses {WORK}. It is the current context.\n"
    path = tmp_path / "xdg" / "taskman" / "config.toml"
    assert config_path() == path
    assert tomllib.loads(path.read_text()) == {
        "current-context": "work", "contexts": {"work": {"backend": "taskman", "server": WORK}}}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert "token" not in path.read_text() and "tmn_" not in path.read_text()


def test_a_second_context_leaves_the_current_one_and_use_context_changes_it():
    run("config", "set-context", "work", "--server", WORK)
    save_token(WORK, "tmn_secret_work")
    assert run("config", "set-context", "home.v2", "--server", HOME + "/") == f"Context home.v2 uses {HOME}.\n"
    assert run("config", "current-context") == "work\n"
    assert _file()["contexts"]["home.v2"] == {"backend": "taskman", "server": HOME}

    assert run("config", "use-context", "home.v2") == f"The current context is home.v2 ({HOME}).\n"
    assert run("config", "current-context") == "home.v2\n"
    lines = run("config", "get-contexts").splitlines()
    assert lines[0].split() == ["CURRENT", "NAME", "BACKEND", "SERVER", "TOKEN"]
    assert lines[1].split() == ["work", "taskman", WORK, "saved"]
    assert lines[2].split() == ["*", "home.v2", "taskman", HOME, "none"]
    assert "tmn_" not in "\n".join(lines)


def test_set_context_changes_the_server_of_an_existing_context():
    run("config", "set-context", "work", "--server", WORK)
    run("config", "set-context", "work", "--server", HOME)
    assert load_config().contexts["work"].server == HOME
    assert load_credentials()["server"] == HOME


@pytest.mark.parametrize("args, message", [
    (["work", "--server", "http://taskman.example.com"], "must use https://"),
    (["work", "--server", "ftp://taskman.example.com"], "must start with http:// or https://"),
    (["my work", "--server", WORK], "A context name has 1 to 63 characters"),
    (["", "--server", WORK], "A context name has 1 to 63 characters"),
    (["x" * 64, "--server", WORK], "A context name has 1 to 63 characters"),
])
def test_set_context_refuses_a_wrong_address_or_name_and_changes_nothing(args, message):
    run("config", "set-context", "keep", "--server", WORK)
    before = config_path().read_bytes()
    assert message in run("config", "set-context", *args, code=2)
    assert config_path().read_bytes() == before


def test_unknown_names_exit_1_and_name_the_known_contexts():
    run("config", "set-context", "work", "--server", WORK)
    before = config_path().read_bytes()
    assert "No context nosuch. Known contexts: work." in run("config", "use-context", "nosuch", code=1)
    assert "No context nosuch. Known contexts: work." in run("config", "delete-context", "nosuch", code=1)
    assert config_path().read_bytes() == before


def test_without_contexts_the_commands_say_how_to_add_one():
    assert run("config", "get-contexts") == "No contexts. Add one: taskman config set-context NAME --server URL\n"
    assert "No current context." in run("config", "current-context", code=1)
    assert not config_path().exists()


def test_delete_context_of_the_current_context_leaves_none_current_and_warns_about_its_token():
    run("config", "set-context", "work", "--server", WORK)
    run("config", "set-context", "home", "--server", HOME)
    save_token(WORK, "tmn_work")
    output = run("config", "delete-context", "work")
    assert "Context work is deleted. No context is current." in output
    assert (f"Warning: the token of {WORK} stays saved on this computer and valid on the server. "
            f"To revoke it now, run: taskman auth login --server {WORK}, then taskman auth logout") in output
    assert "tmn_work" not in output
    assert load_credentials()["tokens"] == {WORK: "tmn_work"}
    assert "server" not in load_credentials()
    assert "current-context" not in _file() and list(_file()["contexts"]) == ["home"]
    assert "No current context." in run("config", "current-context", code=1)


def test_delete_context_does_not_warn_while_another_context_uses_the_server_or_no_token_is_saved():
    run("config", "set-context", "work", "--server", WORK)
    run("config", "set-context", "also", "--server", WORK)
    run("config", "set-context", "home", "--server", HOME)
    save_token(WORK, "tmn_work")
    assert "Warning" not in run("config", "delete-context", "also")
    assert "Warning" not in run("config", "delete-context", "home")
    assert run("config", "current-context") == "work\n"


def test_an_earlier_login_file_becomes_one_current_context_and_the_server_mirror_follows(server):
    write_old_login(server.url, server.token)
    before = credentials_path().read_bytes()
    assert not config_path().exists()

    assert run("auth", "status") == f"Logged in to {server.url} as Vlad (context local). Token from {credentials_path()}.\n"
    assert _file() == {"current-context": "local", "contexts": {"local": {"backend": "taskman", "server": server.url}}}
    assert credentials_path().read_bytes() == before
    assert run("task", "list") == "(no tasks)\n"

    run("config", "set-context", "work", "--server", WORK)
    run("config", "use-context", "work")
    assert load_credentials() == {"server": WORK, "tokens": {server.url: server.token}}
    # The configuration file wins over the login file from now on.
    assert run("config", "current-context") == "work\n"
    run("config", "delete-context", "work")
    assert load_credentials() == {"tokens": {server.url: server.token}}


def test_an_earlier_login_to_a_remote_server_gets_the_host_name(sqlite_db):
    write_old_login(HOME, "tmn_home")
    assert run("config", "current-context") == "home.example.com-8443\n"
    assert load_config().contexts["home.example.com-8443"].server == HOME


def test_a_login_file_without_a_server_creates_no_configuration(sqlite_db):
    credentials_path().parent.mkdir(parents=True)
    credentials_path().write_text(json.dumps({"tokens": {WORK: "tmn_work"}}))
    assert "No Taskman server is set" in run("task", "list", code=2)
    assert not config_path().exists()


def test_a_damaged_configuration_file_is_reported_in_one_line(sqlite_db):
    path = config_path()
    path.parent.mkdir(parents=True)
    path.write_text("current-context = \n")
    assert run("config", "get-contexts", code=2).startswith(f"Error: Taskman cannot read {path}:")
    assert f"Taskman cannot read {path}" in run("task", "list", code=2)


@pytest.mark.parametrize("url, name", [
    ("http://127.0.0.1:8080", "local"),
    ("http://localhost", "local"),
    ("http://[::1]:9000", "local"),
    ("https://taskman.example.com", "taskman.example.com"),
    ("https://taskman.example.com/", "taskman.example.com"),
    ("https://taskman.example.com:8443", "taskman.example.com-8443"),
])
def test_the_address_name_rule(url, name):
    assert name_for_address(url) == name


def test_config_help_says_that_a_context_is_a_server():
    text = " ".join(run("config", "--help").split())
    assert "A context here is a server, not the item state of `taskman task context KEY`." in text
    for command in ("set-context", "use-context", "get-contexts", "current-context", "delete-context"):
        assert command in text
        assert "Usage:" in run("config", command, "--help")
