"""CLI helpers for tests through the server of the ``sqlite_env`` fixture."""
from __future__ import annotations

import json

from typer.testing import CliRunner

from taskman.cli import app
from taskman.ctl import app as ctl_app

runner = CliRunner()

# The commands of `taskmanctl`; every other command belongs to `taskman`.
CTL_COMMANDS = {"init", "start", "stop", "restart", "status", "logs", "db", "serve", "token"}


def app_for(args) -> object:
    """The CLI app that has the command ``args[0]``."""
    return ctl_app if args and str(args[0]) in CTL_COMMANDS else app


def run(*args, input: str | None = None, code: int | None = 0) -> str:
    """Run a CLI command; check its exit code unless ``code`` is None. Returns stdout and stderr."""
    result = runner.invoke(app_for(args), [str(a) for a in args], input=input)
    if code is not None:
        assert result.exit_code == code, result.output
    return result.output


def new(title: str, item_type: str = "task", parent: str | None = None, project: str = "TM", body: str | None = None) -> str:
    """Create an item and return its key. A top-level item goes into ``project``."""
    args = ["task", "new", title, "--type", item_type, "--json"]
    args += ["--parent", parent] if parent else ["--project", project]
    if body is not None:
        args += ["--body-file", "-"]
    return json.loads(run(*args, input=body))["id"]


def comment(key: str, kind: str, text: str = "Checked.", result: str | None = None, actor: str = "pytest") -> None:
    args = ["task", "comment", key, "--kind", kind, "--actor", actor, "--body-file", "-"]
    run(*args, *(["--result", result] if result else []), input=text)


def finalize(key: str, code: int | None = 0) -> str:
    """Give the item what the definition of ready needs, through the CLI, then run `finalize`."""
    shown = show(key)
    if shown["body"].strip() in ("", f"# {shown['frontmatter']['title']}"):
        run("task", "edit", key, "--body-file", "-", input=f"# {shown['frontmatter']['title']}\n\nFixture requirements.\n")
    if not shown["frontmatter"].get("repositories") and not shown.get("inherited_repositories"):
        run("task", "edit", key, "--add-repo", "github.com/test/fixture")
    comment(key, "review", "Fixture review: the checklist passes.", result="pass")
    return run("task", "finalize", key, code=code)


def prepare(key: str) -> None:
    """Finalize the item and add a current summary and passing verification, so it can close."""
    if show(key)["frontmatter"]["draft"]:
        finalize(key)
    comment(key, "summary", "Fixture summary.")
    comment(key, "verification", "Fixture verification.", result="pass")


def show(key: str) -> dict:
    """The item's ``show --json`` payload: frontmatter, body and path."""
    return json.loads(run("task", "show", key, "--json"))
