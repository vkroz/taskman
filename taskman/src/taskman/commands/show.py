"""`task show`: print one task, with its history and its dependencies on request."""
from __future__ import annotations

import json

import typer

from taskman import lifecycle
from taskman.commands.context import sibling_order_key
from taskman.commands.list_cmd import as_row, line
from taskman.model.collection import in_manual_order
from taskman.storage.store import open_store


def _link_line(url: str) -> str:
    label = lifecycle.pull_request_label(url)
    return url if label == url else f"{label}  {url}"


def _change(entry: dict) -> str:
    """The text of an activity entry: the first value, or the old and the new one."""
    if entry["field"] == "created":
        return str(entry["new"])
    if entry["field"] == "description":
        return "changed"
    return f"{entry['old'] or '-'} -> {entry['new'] or '-'}"


def show(
    item_id: str = typer.Argument(..., metavar="ID", help="Task ID, for example TM-42."),
    history: bool = typer.Option(False, "--history", help="Add the field changes, oldest first."),
    deps: bool = typer.Option(
        False, "--deps", help="Add the unfinished dependencies of the task and its parents, and the open tasks "
                              "that depend on it."
    ),
    as_json: bool = typer.Option(False, "--json", help="Print JSON."),
) -> None:
    """Show one task: its fields, comments, description, repositories and pull requests."""
    store = open_store()
    items = {item.id: item for item in store.items()}
    item = items[item_id]
    if item.error:
        typer.echo(f"Error: {item.error}", err=True)
        raise typer.Exit(1)
    inherited = lifecycle.inherited_repositories(item, items)
    links = lifecycle.pull_request_tree(item_id, items, sibling_order_key(store))
    activity = store.activity(item_id) if history else []
    waiting = in_manual_order(store, [items[key] for key in lifecycle.blockers(item, items) if key in items]) if deps else []
    dependents = in_manual_order(
        store, [other for other in items.values() if other.status != "done" and item_id in other.depends_on]
    ) if deps else []

    if as_json:
        payload = {
            "frontmatter": item.metadata,
            "body": item.body,
            "path": item.location,
            "inherited_repositories": inherited,
            "descendant_pull_requests": links,
        }
        if history:
            payload["history"] = activity
        if deps:
            payload["waiting_on"] = [as_row(other, items) for other in waiting]
            payload["dependents"] = [as_row(other, items) for other in dependents]
        typer.echo(json.dumps(payload, indent=2, default=str))
        return

    typer.echo(store.document(item_id))
    if inherited:
        typer.echo(f"Repositories inherited from {inherited['from']}: {', '.join(inherited['addresses'])}")
    if links:
        typer.echo("\nPull requests of the child tasks:")
        for entry in links:
            indent = "  " * entry["depth"]
            typer.echo(f"{indent}{entry['id']} {entry['title']}")
            for url in entry["pull_requests"]:
                typer.echo(f"{indent}  {_link_line(url)}")
    if history:
        typer.echo("\nHistory:")
        for entry in activity:
            typer.echo(f"  {entry['at']}  {entry['author']}  {entry['field']}: {_change(entry)}")
    if deps:
        for heading, others in (("Waits for:", waiting), ("Open tasks that wait for it:", dependents)):
            typer.echo(f"\n{heading}" + ("" if others else " none"))
            for other in others:
                typer.echo(line(other))
