"""`task context` takes a key or a link, and compares the git checkout of the current directory."""
from __future__ import annotations

import json
import subprocess

import pytest

from tests.sql_helpers import new, run


@pytest.fixture(params=["sqlite_env", "remote_env"])
def env(request):
    return request.getfixturevalue(request.param)


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A git checkout whose origin is github.com/vkroz/taskman, as the current directory."""
    folder = tmp_path / "checkout"
    folder.mkdir()
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    subprocess.run(["git", "-C", str(folder), "remote", "add", "origin", "git@github.com:vkroz/taskman.git"], check=True)
    subprocess.run(["git", "-C", str(folder), "remote", "add", "local", str(tmp_path / "elsewhere")], check=True)
    monkeypatch.chdir(folder)
    return folder


def _checkout(target: str) -> dict:
    return json.loads(run("task", "context", target))["checkout"]


def test_a_checkout_of_an_inherited_repository_matches(env, checkout):
    feat = new("Feature", "feat")
    task = new("Task", parent=feat)
    run("task", "edit", feat, "--add-repo", "https://github.com/vkroz/taskman", "--add-repo", "github.com/vkroz/other")
    # A remote that is a local path is not an address, so it is left out.
    assert _checkout(task) == {"remotes": ["github.com/vkroz/taskman"], "match": "github.com/vkroz/taskman"}


def test_a_checkout_of_another_repository_has_no_match(env, checkout):
    key = new("Task")
    run("task", "edit", key, "--add-repo", "github.com/vkroz/reservoir")
    assert _checkout(key) == {"remotes": ["github.com/vkroz/taskman"], "match": None}


def test_a_partial_clone_matches(env, checkout):
    subprocess.run(["git", "config", "remote.origin.partialclonefilter", "blob:none"], check=True)
    subprocess.run(["git", "config", "remote.origin.promisor", "true"], check=True)
    key = new("Task")
    run("task", "edit", key, "--add-repo", "github.com/vkroz/taskman")
    assert _checkout(key)["match"] == "github.com/vkroz/taskman"


def test_a_task_without_repositories_has_no_match(env, checkout):
    assert _checkout(new("Task"))["match"] is None


def test_a_directory_outside_git_has_no_remotes(env, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    key = new("Task")
    run("task", "edit", key, "--add-repo", "github.com/vkroz/taskman")
    assert _checkout(key) == {"remotes": [], "match": None}


def test_the_news_have_no_checkout(env, checkout):
    key = new("Task")
    cursor = json.loads(run("task", "context", key))["cursor"]
    assert "checkout" not in json.loads(run("task", "context", key, "--since", cursor))


def test_a_link_of_this_server_gives_its_task(remote_env, checkout):
    key = new("Task")
    link = f"{remote_env.url.upper().replace('HTTP://', 'http://')}/items/{key}"
    result = json.loads(run("task", "context", link))
    assert result["item"]["id"] == key
    assert json.loads(run("task", "context", link, "--since", result["cursor"]))["id"] == key
    for other in (link.replace("http://", "HTTP://"), f"{link}?view=1", f"{link}#comments"):
        assert json.loads(run("task", "context", other))["item"]["id"] == key


def test_a_link_of_another_server_is_refused(remote_env, checkout):
    key = new("Task")
    output = run("task", "context", f"https://taskman.example.com/items/{key}", code=1)
    assert "the link names the server https://taskman.example.com, but this CLI works with" in output


def test_an_unknown_key_is_not_found(env, checkout):
    assert "item not found: TM-9" in run("task", "context", "TM-9", code=1)


def test_an_explicit_default_port_names_the_same_server(remote_env, checkout, monkeypatch):
    from taskman.commands.checkout import _origin

    assert _origin("https://Taskman.Example.com:443") == _origin("https://taskman.example.com")
    assert _origin("http://h:80") == "http://h" and _origin("http://h:8080") == "http://h:8080"
    assert _origin("http://h:443") == "http://h:443"


def test_a_link_with_an_invalid_port_is_an_error(remote_env, checkout):
    output = run("task", "context", "http://127.0.0.1:99999/items/TM-1", code=1)
    assert "the link has an invalid address or port" in output and "Traceback" not in output


def test_a_link_with_an_invalid_address_is_an_error(remote_env, checkout):
    assert "invalid address or port" in run("task", "context", "http://[bad/items/TM-1", code=1)
