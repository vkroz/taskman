"""`task list`: list, search and filter the tasks."""
from __future__ import annotations

import json

import typer

from taskman.lifecycle import ITEM_TYPES, inherited_repositories, is_ready
from taskman.model.collection import in_manual_order
from taskman.storage.store import Item, key_order, open_store

_NOTE_LIMIT = 10
STATUSES = ("backlog", "active", "done")


def as_row(item: Item, items: dict[str, Item]) -> dict:
    """One item as a JSON row: every field except the description and the comments.

    ``items`` gives the ancestors whose repositories the item inherits.
    """
    fields = {name: value for name, value in item.metadata.items() if name != "journal"}
    return fields | {
        "id": item.id,
        "type": item.type,
        "status": item.status,
        "priority": item.priority,
        "slug": item.slug,
        "title": item.title,
        "path": item.location,
        "depends_on": list(item.depends_on),
        "draft": item.draft,
        "parent_id": item.parent_id,
        "repositories": list(item.metadata.get("repositories") or []),
        "inherited_repositories": inherited_repositories(item, items),
    }


def line(item: Item) -> str:
    """One item as a line of text, with its status. A draft shows "draft" in the priority column."""
    return (f"  {'draft' if item.draft else item.priority} {item.type:6} {item.id} {item.status:7} "
            f"{item.slug:30} {item.title}")


def _not_ready_reason(item: Item, items: dict[str, Item]) -> str:
    """Why an open item is not ready: a draft, under a draft, or waiting on dependencies."""
    if item.draft:
        return "draft"
    parent = items.get(item.parent_id)
    while parent:
        if parent.draft:
            return "under a draft"
        parent = items.get(parent.parent_id)
    return "waiting on dependencies"


def _not_ready_note(left_out: list[Item], items: dict[str, Item]) -> str:
    """One line that names the open items that ``--ready`` leaves out, and why."""
    groups: dict[str, list[str]] = {"draft": [], "under a draft": [], "waiting on dependencies": []}
    for item in left_out[:_NOTE_LIMIT]:
        groups[_not_ready_reason(item, items)].append(item.id)
    named = "; ".join(f"{', '.join(keys)} ({reason})" for reason, keys in groups.items() if keys)
    more = f"; and {len(left_out) - _NOTE_LIMIT} more" if len(left_out) > _NOTE_LIMIT else ""
    return f"Not ready: {named}{more}. To see them, run: taskman task list"


def _contains(item: Item, text: str) -> bool:
    comments = (str(entry.get("text") or "") for entry in item.metadata.get("journal") or [])
    return any(text in part.casefold() for part in (item.id, item.title, item.body, *comments))


def list_items(
    status: list[str] | None = typer.Option(
        None, "--status", help="Only this status: backlog, active or done. Repeat for more."
    ),
    item_type: str | None = typer.Option(None, "--type", help="Only this type: epic, feat, task or bugfix."),
    project: str | None = typer.Option(None, "--project", metavar="KEY", help="Only tasks of this project."),
    assignee: str | None = typer.Option(None, "--assignee", metavar="NAME", help="Only tasks with this assignee."),
    label: str | None = typer.Option(None, "--label", help="Only tasks with this label."),
    parent: str | None = typer.Option(None, "--parent", metavar="ID", help="Only the children of this task."),
    recursive: bool = typer.Option(False, "--recursive", help="With --parent: all levels below the task."),
    ready: bool = typer.Option(
        False, "--ready", help="Only tasks that can start now: finalized with their parents, not done, and no unfinished dependency."
    ),
    search: str | None = typer.Option(
        None, "--search", metavar="TEXT", help="Only tasks with this text in the ID, title, description or comments."
    ),
    as_json: bool = typer.Option(False, "--json", help="Print JSON: all fields except the description and comments."),
) -> None:
    """List, search and filter tasks. A task must match every filter.

    Tasks show in the order of the plan, which you set in the UI or with `taskman task edit --position`: by project, each parent before its children. Text output groups them by status. With --search, the task with that exact ID comes first.
    """
    if recursive and not parent:
        raise typer.BadParameter("--recursive needs --parent")
    for name in status or []:
        if name not in STATUSES:
            raise typer.BadParameter(f"--status must be one of {', '.join(STATUSES)}, got: {name!r}")
    if item_type is not None and item_type not in ITEM_TYPES:
        raise typer.BadParameter(f"--type must be one of {', '.join(ITEM_TYPES)}, got: {item_type!r}")
    store = open_store()
    items = {item.id: item for item in store.items()}
    if parent and parent not in items:
        raise typer.BadParameter(f"parent not found: {parent}")
    if project is not None and project not in {row["key"] for row in store.projects()}:
        raise typer.BadParameter(f"project not found: {project}. To see the projects, run: taskman project list")

    def under_parent(item: Item) -> bool:
        current = item.parent_id
        while current:
            if current == parent:
                return True
            if not recursive:
                return False
            current = items[current].parent_id if current in items else None
        return False

    text = search.strip().casefold() if search is not None else ""

    def matches(item: Item) -> bool:
        return (
            (not parent or under_parent(item))
            and (not status or item.status in status)
            and (item_type is None or item.type == item_type)
            and (project is None or item.metadata.get("project") == project)
            and (assignee is None or item.metadata.get("assignee") == assignee)
            and (label is None or label in (item.metadata.get("labels") or []))
            and (not text or _contains(item, text))
        )

    found = [item for item in in_manual_order(store, list(items.values())) if matches(item)]
    left_out: list[Item] = []
    if ready:
        left_out = [item for item in found if item.status != "done" and not is_ready(item, items)]
        found = [item for item in found if is_ready(item, items)]
    if text:
        found.sort(key=lambda item: item.id.casefold() != text)

    if as_json:
        typer.echo(json.dumps([as_row(item, items) for item in found], indent=2, default=str))
        return
    if not found:
        typer.echo("(no tasks)")
    elif ready or text:
        for item in found:
            typer.echo(line(item))
    else:
        for name in STATUSES:
            group = [item for item in found if item.status == name]
            if group:
                typer.echo(f"\n[{name.upper()}]")
            for item in group:
                typer.echo(f"  {'draft' if item.draft else item.priority} {item.type:6} {item.id} "
                           f"{item.slug:30} {item.title}")
    if left_out:
        left_out.sort(key=lambda item: key_order(item.id))
        typer.echo(_not_ready_note(left_out, items), err=True)
