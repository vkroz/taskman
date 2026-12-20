"""`taskman configure`: the one server of this computer, config.toml, and the migration of an earlier login file."""
from __future__ import annotations

import json
import stat
import tomllib

import pytest

from taskman.commands import configure as module
from taskman.storage.config import config_path, load_config, name_for_address
from taskman.storage.credentials import credentials_path, load_credentials, save_token
from tests.conftest import write_old_login
from tests.sql_helpers import run

WORK = "https://taskman.example.com"
HOME = "https://home.example.com:8443"


def _file() -> dict:
    return tomllib.loads(config_path().read_text())


@pytest.fixture
def terminal(monkeypatch):
    monkeypatch.setattr(module, "_can_ask", lambda: True)


def test_configure_asks_for_the_server_and_prints_the_next_steps(terminal, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    output = run("configure", input=WORK + "/\n")
    assert output == f"Server URL: {WORK}/\nSaved.\n\nNext:\n  taskman auth login\n  taskman install\n"
    path = tmp_path / "xdg" / "taskman" / "config.toml"
    assert config_path() == path
    assert _file() == {"current-context": "taskman.example.com",
                       "contexts": {"taskman.example.com": {"backend": "taskman", "server": WORK}}}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_configure_offers_the_saved_server_and_enter_keeps_it(terminal):
    run("configure", "--server", HOME)
    before = config_path().read_bytes()
    assert run("configure", input="\n").startswith(f"Server URL [{HOME}]: ")
    assert config_path().read_bytes() == before


def test_configure_with_a_server_asks_nothing_and_changes_the_server():
    assert "Server URL" not in run("configure", "--server", WORK)
    run("configure", "--server", HOME)
    assert load_config().current_server() == HOME
    assert load_credentials()["server"] == HOME


def test_without_a_terminal_configure_needs_the_server_option():
    assert run("configure", code=2) == "Error: There is no terminal to ask for the server. Run: taskman configure --server URL\n"
    assert not config_path().exists()


@pytest.mark.parametrize("url, message", [
    ("http://taskman.example.com", "must use https://"),
    ("ftp://taskman.example.com", "must start with http:// or https://"),
    ("taskman.example.com", "must start with http:// or https://"),
    ("", "must start with http:// or https://"),
])
def test_configure_refuses_a_wrong_address_and_changes_nothing(terminal, url, message):
    run("configure", "--server", WORK)
    before = config_path().read_bytes()
    assert message in run("configure", "--server", url, code=2)
    if url:
        assert message in run("configure", input=url + "\n", code=2)
    assert config_path().read_bytes() == before


def test_configure_warns_about_the_environment(monkeypatch):
    monkeypatch.setenv("TASKMAN_TOKEN", "tmn_secret")
    monkeypatch.setenv("TASKMAN_SERVER_URL", HOME)
    output = run("configure", "--server", WORK)
    # The token goes to the server of the variable, so only the first warning applies.
    assert "Warning: TASKMAN_SERVER_URL is set in the environment and wins over this server." in output
    assert "TASKMAN_TOKEN" not in output
    monkeypatch.delenv("TASKMAN_SERVER_URL")
    output = run("configure", "--server", WORK)
    assert f"Warning: TASKMAN_TOKEN is set in the environment. The CLI sends it to {WORK}." in output
    assert "tmn_secret" not in output and load_config().current_server() == WORK


def test_a_change_of_server_keeps_the_login_and_the_printed_command_revokes_it(server, monkeypatch):
    from taskman.storage.accounts import list_tokens

    run("configure", "--server", server.url)
    run("auth", "login", "--with-token", input=server.token + "\n")
    output = run("configure", "--server", WORK)
    assert load_credentials()["tokens"] == {server.url: server.token} and server.token not in output
    assert (f"The login for {server.url} stays saved and valid. To revoke it, run:\n"
            f"  TASKMAN_SERVER_URL={server.url} taskman auth logout\n") in output
    monkeypatch.setenv("TASKMAN_SERVER_URL", server.url)
    assert f"Logged out of {server.url}." in run("auth", "logout")
    assert list_tokens(server.store)[0]["revoked_at"] and load_config().current_server() == WORK


def test_configure_says_that_a_login_exists():
    save_token(WORK, "tmn_work")
    output = run("configure", "--server", WORK)
    assert f"A login for {WORK} is already saved." in output
    assert output.endswith("\nNext:\n  taskman install\n") and "stays saved" not in output


def test_an_earlier_login_file_becomes_the_saved_server_and_the_server_mirror_follows(server):
    write_old_login(server.url, server.token)
    before = credentials_path().read_bytes()
    assert not config_path().exists()

    assert run("auth", "status") == f"Logged in to {server.url} as Vlad. Token from {credentials_path()}.\n"
    assert _file() == {"current-context": "local", "contexts": {"local": {"backend": "taskman", "server": server.url}}}
    assert credentials_path().read_bytes() == before
    assert run("task", "list") == "(no tasks)\n"

    run("configure", "--server", WORK)
    assert load_credentials() == {"server": WORK, "tokens": {server.url: server.token}}
    # The configuration file wins over the login file from now on.
    assert load_config().current_server() == WORK


def test_an_earlier_login_to_a_remote_server_gets_the_host_name(sqlite_db):
    write_old_login(HOME, "tmn_home")
    assert load_config().current == "home.example.com-8443"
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
    assert run("configure", "--server", WORK, code=2).startswith(f"Error: Taskman cannot read {path}:")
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


def test_configure_keeps_the_entry_of_another_server_with_the_same_name(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    for port in (8080, 8081, 8082):
        run("configure", "--server", f"http://localhost:{port}")
    data = _file()
    assert data["current-context"] == "local-3"
    assert [entry["server"] for entry in data["contexts"].values()] == [f"http://localhost:{port}" for port in (8080, 8081, 8082)]
    run("configure", "--server", "http://localhost:8080")
    assert (_file()["current-context"], len(_file()["contexts"])) == ("local", 3)


@pytest.mark.parametrize("url", ["https://[bad", "https://h:99999", "https://u:p@h", "https://h/?q=1", "https://h/#x"])
def test_an_address_that_is_not_valid_is_one_line(tmp_path, monkeypatch, url):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert run("configure", "--server", url, code=2).startswith("Error: The Taskman server address")
    assert not config_path().exists()
    monkeypatch.setenv("TASKMAN_SERVER_URL", url)
    assert "The Taskman server address" in run("auth", "status", code=1)
