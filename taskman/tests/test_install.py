import json
import subprocess

import pytest
from typer.testing import CliRunner

from taskman.cli import app
from taskman.commands import install as module


def output(result):
    return " ".join(result.output.replace("│", " ").split())


def test_install_two_hosts_uses_same_local_source_without_shell(monkeypatch, tmp_path):
    root = tmp_path / "a checkout with spaces"
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin/marketplace.json").write_text(json.dumps({"name": "taskman", "plugins": [{"name": "tm"}]}))
    calls = []
    monkeypatch.setattr(module.shutil, "which", lambda cmd: cmd)

    def run(args, **kwargs):
        assert not kwargs.get("shell")
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "[]" if "list" in args else "ok", "")

    monkeypatch.setattr(module.subprocess, "run", run)
    result = CliRunner().invoke(app, ["install", "codex", "claude-code", "--source", str(root)])
    assert result.exit_code == 0, result.output
    assert [c[-1] for c in calls if c[1:4] == ["plugin", "marketplace", "add"]] == [str(root), str(root)]
    assert ["codex", "plugin", "add", "tm@taskman"] in calls
    assert ["claude", "plugin", "install", "tm@taskman", "--scope", "user"] in calls
    assert ["claude", "plugin", "update", "tm@taskman", "--scope", "user"] in calls
    assert "If no server is set yet, run `taskman configure`, then `taskman auth login`." in result.output
    assert "To start a local server, run `taskmanctl init`." in result.output


def test_missing_host_fails_before_installing_anything(monkeypatch):
    monkeypatch.setattr(module.shutil, "which", lambda cmd: cmd if cmd == "codex" else None)
    monkeypatch.setattr(module.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not run")))
    result = CliRunner().invoke(app, ["install", "codex", "claude-code"])
    assert result.exit_code != 0
    assert "install claude" in result.output


def test_wrong_existing_source_is_not_silently_reused(monkeypatch):
    monkeypatch.setattr(module.shutil, "which", lambda cmd: cmd)
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, json.dumps([{"name": "taskman", "path": "/old/checkout"}]), "")

    monkeypatch.setattr(module.subprocess, "run", run)
    result = CliRunner().invoke(app, ["install", "claude-code"])
    assert result.exit_code != 0
    assert all("list" in call for call in calls)


def test_install_failure_is_not_reported_as_success(monkeypatch):
    monkeypatch.setattr(module.shutil, "which", lambda cmd: cmd)
    monkeypatch.setattr(module.subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(args, 0 if "list" in args else 1, "[]", "host failure"))
    result = CliRunner().invoke(app, ["install", "codex"])
    assert result.exit_code != 0
    assert "Installed Taskman" not in result.output
    assert "taskman auth login" not in result.output


def fake_host(monkeypatch, marketplaces):
    monkeypatch.setattr(module.shutil, "which", lambda cmd: cmd)
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, json.dumps(marketplaces) if "list" in args else "ok", "")

    monkeypatch.setattr(module.subprocess, "run", run)
    return calls


def test_default_source_is_the_production_branch(monkeypatch):
    calls = fake_host(monkeypatch, [])
    result = CliRunner().invoke(app, ["install", "codex", "claude-code"])
    assert result.exit_code == 0, result.output
    assert [c[-1] for c in calls if c[1:4] == ["plugin", "marketplace", "add"]] == ["vkroz/taskman@main", "vkroz/taskman@main"]


def test_registration_with_the_same_ref_is_reused(monkeypatch):
    calls = fake_host(monkeypatch, [{"name": "taskman", "source": "github", "repo": "vkroz/taskman", "ref": "main"}])
    result = CliRunner().invoke(app, ["install", "claude-code"])
    assert result.exit_code == 0, result.output
    assert not [c for c in calls if c[1:4] == ["plugin", "marketplace", "add"]]
    assert ["claude", "plugin", "marketplace", "update", "taskman"] in calls


def test_registration_of_the_default_branch_is_a_conflict(monkeypatch):
    calls = fake_host(monkeypatch, [{"name": "taskman", "source": "github", "repo": "vkroz/taskman"}])
    result = CliRunner().invoke(app, ["install", "claude-code"])
    assert result.exit_code != 0
    assert "'vkroz/taskman'" in result.output
    assert all("list" in call for call in calls)


def test_without_a_tool_install_changes_nothing_and_prints_the_tools(monkeypatch):
    monkeypatch.setattr(module.shutil, "which", lambda cmd: cmd if cmd == "claude" else None)
    monkeypatch.setattr(module.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not run")))
    result = CliRunner().invoke(app, ["install"])
    assert result.exit_code == 0
    assert result.output == ("Choose where to install the tm plugin:\n"
                             "  claude-code   found on this computer\n"
                             "  codex         not found\n"
                             "  copilot       not found\n\n"
                             "Example: taskman install claude-code\n")
    result = CliRunner().invoke(app, ["install", "emacs"])
    assert result.exit_code == 2 and "supported: claude-code, codex, copilot" in output(result)


def test_codex_is_updated_when_it_has_the_same_git_source(monkeypatch):
    """Codex reports the full address without the branch; its own `add` compares the branch."""
    entry = {"name": "taskman", "marketplaceSource": {"sourceType": "git", "source": "https://github.com/vkroz/taskman.git"}}
    calls = fake_host(monkeypatch, {"marketplaces": [entry]})
    result = CliRunner().invoke(app, ["install", "codex"])
    assert result.exit_code == 0, result.output
    assert calls[1:] == [["codex", "plugin", "marketplace", "add", "vkroz/taskman@main"],
                         ["codex", "plugin", "marketplace", "upgrade", "taskman"],
                         ["codex", "plugin", "add", "tm@taskman"]]


def test_codex_with_another_branch_is_a_conflict(monkeypatch):
    entry = {"name": "taskman", "marketplaceSource": {"sourceType": "git", "source": "https://github.com/vkroz/taskman.git"}}
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        if "add" in args:
            return subprocess.CompletedProcess(args, 1, "", "already added from a different source")
        return subprocess.CompletedProcess(args, 0, json.dumps({"marketplaces": [entry]}), "")

    monkeypatch.setattr(module.shutil, "which", lambda cmd: cmd)
    monkeypatch.setattr(module.subprocess, "run", run)
    result = CliRunner().invoke(app, ["install", "codex"])
    assert result.exit_code == 2
    assert "already added from a different source" in output(result)
    assert not [call for call in calls if "upgrade" in call or call[1:3] == ["plugin", "add"]]


def fake_copilot(monkeypatch, tmp_path, listed, registered):
    """Copilot lists a source as text without the branch; its settings file has the branch."""
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path))
    settings = {"extraKnownMarketplaces": {"taskman": {"source": registered}}} if registered else {}
    (tmp_path / "settings.json").write_text(json.dumps(settings))
    entries = [{"name": "awesome-copilot", "source": "GitHub: github/awesome-copilot", "isDefault": True}]
    return fake_host(monkeypatch, entries + ([{"name": "taskman", "source": listed, "isDefault": False}] if listed else []))


COPILOT_LIST = ["copilot", "plugin", "marketplace", "list", "--json"]
COPILOT_INSTALL = ["copilot", "plugin", "install", "tm@taskman"]
COPILOT_UPDATE = ["copilot", "plugin", "marketplace", "update", "taskman"]


def test_copilot_gets_the_branch_after_a_hash(monkeypatch, tmp_path):
    calls = fake_copilot(monkeypatch, tmp_path, None, None)
    result = CliRunner().invoke(app, ["install", "copilot"])
    assert result.exit_code == 0, result.output
    assert calls == [COPILOT_LIST, ["copilot", "plugin", "marketplace", "add", "vkroz/taskman#main"], COPILOT_INSTALL]
    assert "Installed Taskman plugin for copilot." in result.output


def test_copilot_is_updated_when_it_has_the_same_source(monkeypatch, tmp_path):
    calls = fake_copilot(monkeypatch, tmp_path, "GitHub: vkroz/taskman", {"source": "github", "repo": "vkroz/taskman", "ref": "main"})
    result = CliRunner().invoke(app, ["install", "copilot"])
    assert result.exit_code == 0, result.output
    assert calls == [COPILOT_LIST, COPILOT_UPDATE, COPILOT_INSTALL]


@pytest.mark.parametrize("registered, name", [
    ({"source": "github", "repo": "vkroz/taskman", "ref": "staging"}, "'vkroz/taskman#staging'"),
    ({"source": "github", "repo": "vkroz/taskman"}, "'vkroz/taskman'"),
])
def test_copilot_with_another_branch_is_a_conflict(monkeypatch, tmp_path, registered, name):
    calls = fake_copilot(monkeypatch, tmp_path, "GitHub: vkroz/taskman", registered)
    result = CliRunner().invoke(app, ["install", "copilot"])
    assert result.exit_code == 2
    assert name in output(result)
    assert calls == [COPILOT_LIST]


def test_copilot_installs_and_updates_from_a_checkout(monkeypatch, tmp_path):
    root = tmp_path / "me@home"
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin/marketplace.json").write_text(json.dumps({"name": "taskman", "plugins": [{"name": "tm"}]}))
    calls = fake_copilot(monkeypatch, tmp_path, None, None)
    result = CliRunner().invoke(app, ["install", "copilot", "--source", str(root)])
    assert result.exit_code == 0, result.output
    assert calls == [COPILOT_LIST, ["copilot", "plugin", "marketplace", "add", str(root)], COPILOT_INSTALL]

    calls = fake_copilot(monkeypatch, tmp_path, f"Local: {root}", {"source": "directory", "path": str(root)})
    result = CliRunner().invoke(app, ["install", "copilot", "--source", str(root)])
    assert result.exit_code == 0, result.output
    assert calls == [COPILOT_LIST, COPILOT_UPDATE, COPILOT_INSTALL]

    calls = fake_copilot(monkeypatch, tmp_path, "Local: /old/checkout", {"source": "directory", "path": "/old/checkout"})
    result = CliRunner().invoke(app, ["install", "copilot", "--source", str(root)])
    assert result.exit_code == 2 and "'/old/checkout'" in output(result)
    assert calls == [COPILOT_LIST]


@pytest.mark.parametrize("settings", ["{ // not plain JSON", "{}", None])
def test_copilot_with_an_unknown_branch_changes_nothing(monkeypatch, tmp_path, settings):
    calls = fake_copilot(monkeypatch, tmp_path, "GitHub: vkroz/taskman", None)
    (tmp_path / "settings.json").unlink()
    if settings is not None:
        (tmp_path / "settings.json").write_text(settings)
    result = CliRunner().invoke(app, ["install", "copilot"])
    assert result.exit_code == 2
    assert "cannot read the branch of the taskman marketplace" in output(result)
    assert calls == [COPILOT_LIST]


def test_copilot_failure_is_not_reported_as_success(monkeypatch, tmp_path):
    fake_copilot(monkeypatch, tmp_path, None, None)
    monkeypatch.setattr(module.subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(
        args, 1 if args[1:3] == ["plugin", "install"] else 0, "[]", "host failure"))
    result = CliRunner().invoke(app, ["install", "copilot"])
    assert result.exit_code == 2 and "host failure" in output(result)
    assert "Installed Taskman" not in result.output
