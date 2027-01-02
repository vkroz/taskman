import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from taskman.cli import app
from taskman.commands import install as module


@pytest.fixture(autouse=True)
def no_grok_build_app(monkeypatch):
    monkeypatch.setattr(module, "GROK_BUILD_APPS", ())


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
                             "  copilot       not found\n"
                             "  grok-build    not found\n\n"
                             "Example: taskman install claude-code\n")
    result = CliRunner().invoke(app, ["install", "emacs"])
    assert result.exit_code == 2 and "supported: claude-code, codex, copilot, grok-build" in output(result)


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


def make_checkout(root, text="first"):
    plugin = root / "plugins/tm"
    for path, content in {root / ".claude-plugin/marketplace.json": json.dumps({"name": "taskman", "plugins": [{"name": "tm"}]}),
                          plugin / ".cursor-plugin/plugin.json": "{}", plugin / "skills/review/SKILL.md": text}.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return root


def give_claude_code_the_plugin(enabled=True, scope="user"):
    claude = Path.home() / ".claude"
    (claude / "plugins").mkdir(parents=True, exist_ok=True)
    (claude / "plugins/installed_plugins.json").write_text(json.dumps({"plugins": {"tm@taskman": [{"scope": scope}]}}))
    (claude / "settings.json").write_text(json.dumps({"enabledPlugins": {"tm@taskman": enabled}}))


def grok_build_folder():
    return Path.home() / ".cursor/plugins/local/tm"


def test_grok_build_gets_a_copy_and_a_second_run_replaces_it(monkeypatch, tmp_path):
    calls = fake_host(monkeypatch, [])
    root = make_checkout(tmp_path / "checkout")
    result = CliRunner().invoke(app, ["install", "grok-build", "--source", str(root)])
    assert result.exit_code == 0, result.output
    assert "Installed Taskman plugin for grok-build." in result.output
    assert (grok_build_folder() / "skills/review/SKILL.md").read_text() == "first"

    (root / "plugins/tm/skills/review/SKILL.md").unlink()
    make_checkout(root).joinpath("plugins/tm/skills/review/SKILL.md").rename(root / "plugins/tm/skills/review/NEW.md")
    result = CliRunner().invoke(app, ["install", "grok-build", "--source", str(root)])
    assert result.exit_code == 0, result.output
    assert [path.name for path in (grok_build_folder() / "skills/review").iterdir()] == ["NEW.md"]
    assert [path.name for path in grok_build_folder().parent.iterdir()] == ["tm"]
    assert calls == []


def test_grok_build_copy_comes_from_the_branch_on_github(monkeypatch):
    monkeypatch.setattr(module.shutil, "which", lambda cmd: cmd)
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        make_checkout(Path(args[-1]), "from GitHub")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(module.subprocess, "run", run)
    result = CliRunner().invoke(app, ["install", "grok-build"])
    assert result.exit_code == 0, result.output
    assert [call[:-1] for call in calls] == [["git", "clone", "--quiet", "--depth", "1", "--branch", "main", "https://github.com/vkroz/taskman.git"]]
    assert (grok_build_folder() / "skills/review/SKILL.md").read_text() == "from GitHub"


def test_grok_build_failure_keeps_the_earlier_copy(monkeypatch, tmp_path):
    fake_host(monkeypatch, [])
    root = make_checkout(tmp_path / "checkout")
    assert CliRunner().invoke(app, ["install", "grok-build", "--source", str(root)]).exit_code == 0

    (root / "plugins/tm/.cursor-plugin/plugin.json").unlink()
    result = CliRunner().invoke(app, ["install", "grok-build", "--source", str(root)])
    assert result.exit_code == 2 and "choose a newer source" in output(result)

    monkeypatch.setattr(module.subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(args, 128, "", "no network"))
    result = CliRunner().invoke(app, ["install", "grok-build"])
    assert result.exit_code == 2 and "no network" in output(result)
    assert "Installed Taskman" not in result.output
    assert (grok_build_folder() / "skills/review/SKILL.md").read_text() == "first"


@pytest.mark.parametrize("link", [False, True])
def test_grok_build_folder_from_another_origin_is_not_replaced(monkeypatch, tmp_path, link):
    calls = fake_host(monkeypatch, [])
    root = make_checkout(tmp_path / "checkout")
    grok_build_folder().parent.mkdir(parents=True)
    if link:
        (tmp_path / "other").mkdir()
        (tmp_path / "other" / module.GrokBuild.MARKER).write_text("")
        grok_build_folder().symlink_to(tmp_path / "other")
    else:
        grok_build_folder().mkdir()
    (grok_build_folder() / "mine.md").write_text("mine")
    result = CliRunner().invoke(app, ["install", "claude-code", "grok-build", "--source", str(root)])
    assert result.exit_code == 2
    assert ".cursor/plugins/local/tm" in "".join(output(result).split())
    assert (grok_build_folder() / "mine.md").read_text() == "mine"
    assert all("list" in call for call in calls), "no other tool may change"


def test_grok_build_needs_no_copy_when_claude_code_has_the_plugin(monkeypatch, tmp_path):
    """Grok Build loads the plugins of Claude Code too, and would show each skill two times."""
    fake_host(monkeypatch, [])
    root = make_checkout(tmp_path / "checkout")
    assert CliRunner().invoke(app, ["install", "grok-build", "--source", str(root)]).exit_code == 0
    give_claude_code_the_plugin()

    result = CliRunner().invoke(app, ["install", "claude-code", "--source", str(root)])
    assert "Grok Build now has the plugin two times." in result.output
    assert grok_build_folder().exists()

    result = CliRunner().invoke(app, ["install", "grok-build", "--source", str(root)])
    assert result.exit_code == 0, result.output
    assert "Grok Build uses the plugin of Claude Code" in result.output
    assert "Installed Taskman" not in result.output
    assert not grok_build_folder().exists()


def test_grok_build_comes_after_claude_code(monkeypatch, tmp_path):
    monkeypatch.setattr(module.shutil, "which", lambda cmd: cmd)

    def run(args, **kwargs):
        if args[:3] == ["claude", "plugin", "install"]:
            give_claude_code_the_plugin()
        return subprocess.CompletedProcess(args, 0, "[]", "")

    monkeypatch.setattr(module.subprocess, "run", run)
    root = make_checkout(tmp_path / "checkout")
    result = CliRunner().invoke(app, ["install", "grok-build", "claude-code", "--source", str(root)])
    assert result.exit_code == 0, result.output
    assert "Grok Build uses the plugin of Claude Code" in result.output
    assert not grok_build_folder().exists()


@pytest.mark.parametrize("state", [{"enabled": False}, {"scope": "project"}])
def test_grok_build_gets_a_copy_when_claude_code_does_not_share_the_plugin(monkeypatch, tmp_path, state):
    fake_host(monkeypatch, [])
    give_claude_code_the_plugin(**state)
    result = CliRunner().invoke(app, ["install", "grok-build", "--source", str(make_checkout(tmp_path / "checkout"))])
    assert result.exit_code == 0, result.output
    assert grok_build_folder().exists()


def test_grok_build_is_found_by_its_app_or_its_command(monkeypatch, tmp_path):
    monkeypatch.setattr(module.shutil, "which", lambda cmd: None)
    result = CliRunner().invoke(app, ["install", "grok-build"])
    assert result.exit_code == 2 and "install Grok Build before" in output(result)
    monkeypatch.setattr(module, "GROK_BUILD_APPS", (tmp_path,))
    assert "grok-build    found on this computer" in CliRunner().invoke(app, ["install"]).output
    monkeypatch.setattr(module, "GROK_BUILD_APPS", ())
    monkeypatch.setattr(module.shutil, "which", lambda cmd: cmd if cmd == "cursor" else None)
    assert "grok-build    found on this computer" in CliRunner().invoke(app, ["install"]).output


def test_the_plugin_gives_grok_build_no_rules():
    """Grok Build would put the rules with `alwaysApply` in every session of every project."""
    plugin = Path(__file__).parents[2] / "plugins/tm"
    manifest = json.loads((plugin / ".cursor-plugin/plugin.json").read_text())
    shared = json.loads((plugin / ".claude-plugin/plugin.json").read_text())
    assert manifest == {**{key: value for key, value in shared.items() if key != "version"}, "rules": []}
