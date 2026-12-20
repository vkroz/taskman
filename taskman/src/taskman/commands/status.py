"""`task status` and `task done`: show or set the status of a task."""
from __future__ import annotations

import typer

from taskman import lifecycle
from taskman.commands.list_cmd import STATUSES
from taskman.commands.outcome import reported
from taskman.storage.store import open_store


def status(
    item_id: str = typer.Argument(..., metavar="ID", help="Task ID, for example TM-42."),
    new_status: str | None = typer.Argument(
        None, metavar="[STATUS]", help="backlog, active or done. Without it, print the current status."
    ),
) -> None:
    """Show or set the status: backlog, active or done.

    Active needs a finalized task with finalized parents and finished dependencies. Done needs what `taskman task done` needs. A done task never changes again.
    """
    store = open_store()
    if new_status is None:
        item = store.get(item_id)
        typer.echo(f"{item.status} (draft)" if item.draft else item.status)
        return
    if new_status not in STATUSES:
        raise typer.BadParameter(f"the status must be one of {', '.join(STATUSES)}, got: {new_status!r}")
    with reported():
        item = lifecycle.move(store, item_id, new_status)
    typer.echo(f"{item.id}: {item.status}")


def done(item_id: str = typer.Argument(..., metavar="ID", help="Task ID, for example TM-42.")) -> None:
    """Finish a task. Needs a current summary and a current passing verification.

    All child tasks and dependencies must be done. The command names each check that fails.
    """
    with reported():
        item = lifecycle.close(open_store(), item_id)
    typer.echo(f"{item.id}: {item.status}")
