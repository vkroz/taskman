"""`task new` and `task finalize`: create a draft, and approve it."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import typer

from taskman import lifecycle
from taskman.commands.outcome import reported
from taskman.storage.store import open_store


def new(
    title: str = typer.Argument(..., metavar="TITLE", help="Title of the task."),
    item_type: str = typer.Option("task", "--type", help="epic, feat, task or bugfix."),
    parent: str | None = typer.Option(
        None, "--parent", metavar="ID", help="Parent task. The new task gets its project."
    ),
    project: str | None = typer.Option(
        None, "--project", metavar="KEY", help="Project of a task without a parent, for example TM."
    ),
    body_file: str | None = typer.Option(None, "--body-file", metavar="FILE", help="Markdown description; - reads stdin."),
    as_json: bool = typer.Option(False, "--json", help="Print the ID and the path as JSON."),
) -> None:
    """Create a draft. Give --project, or --parent for a child task.

    The output is the ID of the task. Taskman creates the project on first use.
    """
    if item_type not in lifecycle.ITEM_TYPES:
        typer.echo(
            f"Error: --type must be one of {'|'.join(lifecycle.ITEM_TYPES)}, got: {item_type!r}",
            err=True,
        )
        raise typer.Exit(2)
    try:
        body = (sys.stdin.read() if body_file == "-" else Path(body_file).read_text(encoding="utf-8")) if body_file else None
    except OSError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    with reported():
        item = lifecycle.create(open_store(), title, item_type, parent, body, project=project)
    typer.echo(json.dumps({"id": item.id, "path": item.location}) if as_json else item.id)


def finalize(
    item_id: str = typer.Argument(..., metavar="ID", help="Task ID, for example TM-42."),
) -> None:
    """Approve a draft. Needs a description, a repository and a passing review.

    The repository can be on a parent. The review must cover the current text. Only a person approves a draft, or an agent after the person said yes. The command names each check that fails.
    """
    with reported():
        lifecycle.finalize(open_store(), item_id)
    typer.echo(f"Finalized: {item_id}")
