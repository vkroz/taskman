"""The command tree: its help screens, the removed names, the examples, and every text that names a command."""
from __future__ import annotations

import os
import re
import shlex
from pathlib import Path

import pytest
from typer.main import get_command
from typer.testing import CliRunner

from taskman import ctl
from taskman.cli import app
from taskman.commands.screens import MAIN, TASK
from tests import sql_helpers as sql

runner = CliRunner()
REPOSITORY = Path(__file__).parents[2]
TREE = get_command(app)


def _paths(group, path=()) -> list[tuple[str, ...]]:
    """Each command and each group, as the words after `taskman`. Hidden commands are left out."""
    found = []
    for name, command in group.commands.items():
        if not command.hidden:
            found.append((*path, name))
            found += _paths(command, (*path, name)) if hasattr(command, "commands") else []
    return found


def _listed(screen: str) -> list[str]:
    """The command names of a help screen: the indented words above the examples."""
    return re.findall(r"^  ([a-z]+) {2,}\S", screen.split("Start here:")[0].split("Plan a task:")[0], re.M)


# ---- help screens ----------------------------------------------------------


def test_the_screens_name_every_command() -> None:
    assert sorted(_listed(MAIN)) == sorted(path[0] for path in _paths(TREE) if len(path) == 1)
    assert sorted(_listed(TASK)) == sorted(TREE.commands["task"].commands)
    assert [line for line in (MAIN + TASK).splitlines() if len(line) > 88] == []


@pytest.mark.parametrize("environment", [{}, {"TASKMAN_SERVER_URL": "https://taskman.example.com"},
                                         {"TASKMAN_SERVER_URL": "not a url"}], ids=["no server", "no login", "wrong server"])
def test_every_help_screen_works_before_login(tmp_path, monkeypatch, environment) -> None:
    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith("TASKMAN_"):
            monkeypatch.delenv(key)
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    for path in [(), *_paths(TREE)]:
        result = runner.invoke(app, [*path, "--help"])
        assert result.exit_code == 0 and "Usage: taskman" in result.output, (path, result.output)
    for group in ("task", "project", "auth"):
        assert "Usage: taskman" in runner.invoke(app, [group]).output
    assert runner.invoke(app, ["guide"]).exit_code == 0


@pytest.mark.parametrize("name", [
    "new", "finalize", "move", "close", "discard", "list", "ready", "search", "browse", "show", "activity", "waiting-on",
    "dependents", "context", "locate", "edit", "update", "assign", "unassign", "label", "depend", "repo", "pr", "convert",
    "reorder", "comment", "record", "validate", "help", "version", "serve", "db", "token", "config",
])
def test_a_removed_command_exits_2(name) -> None:
    result = runner.invoke(app, [name])
    assert result.exit_code == 2 and f"No such command '{name}'" in result.output


# ---- examples --------------------------------------------------------------


def test_the_examples_of_the_task_screen_run_from_start_to_end(sqlite_env, tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "spec.md").write_text("Export the tasks of a project as a CSV file.\n")
    examples = [line.strip() for line in TASK.split("Plan a task:")[1].splitlines() if line.startswith("  taskman ")]
    assert len(examples) == 9
    for example in examples:
        result = runner.invoke(app, shlex.split(example.replace("TM-42", "TM-1"))[1:])
        assert result.exit_code == 0, (example, result.output)
    assert sql.run("task", "status", "TM-1") == "done\n"


# ---- texts that name a command ---------------------------------------------

_SKIPPED = ("tasks/", "docs/taskman-history/", "taskman/tests/", "taskman/.venv/", ".claude/plans/", "taskman/uv.lock")
# A command in code style, in a code block or in a string: `taskman WORD ...`.
_COMMAND = re.compile(r"(?<![\w/.\-@])(taskman|taskmanctl|tm) ((?:[a-z][a-z-]*)(?: [a-z][a-z-]*)*)")
# Prose and names that follow the word taskman and are no command.
_PROSE = {"marketplace", "plugin", "import", "entry"}


def _code(text: str, name: str) -> str:
    """The parts of a file that hold commands: code blocks and code spans of Markdown, else the whole text."""
    if not name.endswith(".md"):
        return text
    blocks = re.findall(r"```.*?\n(.*?)```", text, re.S)
    return "\n".join([*blocks, *re.findall(r"`([^`\n]+)`", re.sub(r"```.*?```", "", text, flags=re.S))])


def _unknown(program: str, words: list[str]) -> bool:
    """Whether ``words`` name no command of ``program``. The words after a command are its arguments."""
    command = get_command(ctl.app) if program == "taskmanctl" else TREE
    for word in words:
        if not hasattr(command, "commands"):
            return False
        if word not in command.commands:
            return True
        command = command.commands[word]
    return False


def test_every_command_in_a_text_exists() -> None:
    texts = [path for root in ("plugins", "docs", "deploy", "taskman/src", "taskman/README.md", "README.md", "AGENTS.md",
                               "CLAUDE.md", "install.sh")
             for path in ([REPOSITORY / root] if (REPOSITORY / root).is_file() else sorted((REPOSITORY / root).rglob("*")))
             if path.suffix in (".md", ".py", ".html", ".sh", ".env", ".json", ".yml")]
    unknown, count = [], 0
    for path in texts:
        name = str(path.relative_to(REPOSITORY))
        if name.startswith(_SKIPPED):
            continue
        for match in _COMMAND.finditer(_code(path.read_text(encoding="utf-8"), name)):
            words = match[2].split()
            if words[0] in _PROSE:
                continue
            count += 1
            if _unknown(match[1], words):
                unknown.append(f"{name}: {match[0]}")
    assert unknown == []
    assert count > 100


@pytest.mark.parametrize("group", [(), ("task",), ("project",), ("auth",), ("auth", "token")])
def test_a_group_without_a_command_prints_its_help(group) -> None:
    result = CliRunner().invoke(app, list(group))
    assert (result.exit_code, "--help" in result.output) == (0, True)
