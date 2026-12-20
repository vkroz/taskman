"""`task edit`: change the parts of a task together. If one change fails, nothing is saved."""
from __future__ import annotations

import typer

from taskman import lifecycle
from taskman.commands.context import read_body
from taskman.commands.outcome import reported
from taskman.storage.store import StorageError, open_store

_TEXT, _TYPE, _OWNER, _LABELS = "Text", "Type and order", "Assignee", "Labels"
_DEPENDENCIES, _REPOSITORIES, _PULL_REQUESTS = "Dependencies", "Repositories", "Pull requests"


def _many(option: str, metavar: str, panel: str, help: str):
    return typer.Option(None, option, metavar=metavar, rich_help_panel=panel, help=f"{help} Repeat for more.")


def edit(
    item_id: str = typer.Argument(..., metavar="ID", help="Task ID, for example TM-42."),
    title: str | None = typer.Option(None, "--title", rich_help_panel=_TEXT, help="New title."),
    body_file: str | None = typer.Option(
        None, "--body-file", metavar="FILE", rich_help_panel=_TEXT, help="New Markdown description; - reads stdin."
    ),
    item_type: str | None = typer.Option(
        None, "--type", rich_help_panel=_TYPE, help="epic, feat, task or bugfix. A task with children is an epic or feat."
    ),
    position: int | None = typer.Option(
        None, "--position", min=1, rich_help_panel=_TYPE, help="Place among its siblings; 1 is first."
    ),
    assignee: str | None = typer.Option(
        None, "--assignee", metavar="NAME", rich_help_panel=_OWNER, help="Person or agent, for example claude-code."
    ),
    no_assignee: bool = typer.Option(False, "--no-assignee", rich_help_panel=_OWNER, help="Remove the assignee."),
    add_label: list[str] | None = _many("--add-label", "LABEL", _LABELS, "Label to add."),
    remove_label: list[str] | None = _many("--remove-label", "LABEL", _LABELS, "Label to remove."),
    add_dependency: list[str] | None = _many(
        "--add-dependency", "ID", _DEPENDENCIES, "Task of the same project that must be done first."
    ),
    remove_dependency: list[str] | None = _many("--remove-dependency", "ID", _DEPENDENCIES, "Dependency to remove."),
    add_repo: list[str] | None = _many(
        "--add-repo", "ADDRESS", _REPOSITORIES, "Git address, for example github.com/OWNER/NAME."
    ),
    remove_repo: list[str] | None = _many("--remove-repo", "ADDRESS", _REPOSITORIES, "Repository to remove."),
    add_pr: list[str] | None = _many("--add-pr", "URL", _PULL_REQUESTS, "Pull request to add."),
    remove_pr: list[str] | None = _many("--remove-pr", "URL", _PULL_REQUESTS, "Pull request to remove."),
) -> None:
    """Change the parts of an open task. If one change fails, nothing is saved.

    A change of the title, description, type, dependencies or repositories makes an earlier review, summary and verification out of date. The other parts do not. To change the status, use `taskman task status`. To record why, use `taskman task comment`.
    """
    parts = {
        "title": title, "item_type": item_type, "position": position, "assignee": assignee,
        "clear_assignee": no_assignee or None,
        "add_labels": add_label, "remove_labels": remove_label,
        "add_dependencies": add_dependency, "remove_dependencies": remove_dependency,
        "add_repositories": add_repo, "remove_repositories": remove_repo,
        "add_pull_requests": add_pr, "remove_pull_requests": remove_pr,
    }
    parts = {name: value for name, value in parts.items() if value not in (None, [])}
    if body_file is not None:
        parts["body"] = read_body(body_file)
    if not parts:
        raise typer.BadParameter("give at least one change, for example --title; see `taskman task edit --help`")
    with reported():
        try:
            lifecycle.change(open_store(), item_id, **parts)
        except KeyError as exc:
            if "Unknown operation" in str(exc):
                raise StorageError("the Taskman server is older than this CLI and cannot save this edit. "
                                   "Ask the administrator of the server to upgrade it.") from None
            raise
    typer.echo(f"Updated: {item_id}")
