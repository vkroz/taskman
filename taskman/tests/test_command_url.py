"""`taskman url` prints the address of the workspace UI: the Taskman server that the CLI uses."""
from __future__ import annotations

import pytest
from typer.testing import CliRunner

from taskman.cli import app
from taskman.storage.credentials import save_login

runner = CliRunner()


@pytest.fixture(autouse=True)
def _no_settings(monkeypatch):
    for name in ("TASKMAN_SERVER_URL", "TASKMAN_TOKEN", "TASKMAN_BACKEND", "TASKMAN_DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)


def test_url_prints_the_server_of_the_login():
    save_login("https://taskman.example.com", "tm_secret")
    result = runner.invoke(app, ["url"])
    assert (result.exit_code, result.output) == (0, "https://taskman.example.com\n")
    assert "tm_secret" not in result.output


def test_url_prints_the_server_of_the_environment_without_a_token(monkeypatch):
    monkeypatch.setenv("TASKMAN_SERVER_URL", "http://127.0.0.1:8081/")
    result = runner.invoke(app, ["url"])
    assert (result.exit_code, result.output) == (0, "http://127.0.0.1:8081\n")


def test_url_without_a_server_tells_how_to_start_one():
    result = runner.invoke(app, ["url"])
    assert result.exit_code == 2
    assert "No Taskman server is set." in result.output
    assert "taskman init" in result.output and "taskman auth login --server URL" in result.output


def test_url_refuses_an_address_that_is_not_valid(monkeypatch):
    monkeypatch.setenv("TASKMAN_SERVER_URL", "http://taskman.example.com")
    result = runner.invoke(app, ["url"])
    assert result.exit_code == 2
    assert "must use https://" in result.output


def test_the_ui_command_is_removed():
    result = runner.invoke(app, ["ui"])
    assert result.exit_code == 2
    assert "No such command 'ui'" in result.output
