"""`show` command — print a work item's frontmatter and body."""
from __future__ import annotations

import json

import typer

from taskman import lifecycle
from taskman.commands.context import sibling_order_key
from taskman.storage.store import open_store


def show(
    item_id: str = typer.Argument(..., help="Item ID."),
    as_json: bool = typer.Option(False, "--json", help="Emit structured JSON."),
) -> None:
    """Print a work item's frontmatter and body."""
    store = open_store()
    item = store.get(item_id)
    if item is None:
        typer.echo(f"Error: item not found: {item_id}", err=True)
        raise typer.Exit(1)
    if item.error:
        typer.echo(f"Error: {item.error}", err=True)
        raise typer.Exit(1)

    inherited = None
    if not item.metadata.get("repositories") and item.parent_id:
        inherited = lifecycle.inherited_repositories(item, {other.id: other for other in store.items()})

    if as_json:
        items = {other.id: other for other in store.items()}
        payload = {
            "frontmatter": item.metadata,
            "body": item.body,
            "path": item.location,
            "inherited_repositories": inherited,
            "descendant_pull_requests": lifecycle.pull_request_tree(item_id, items, sibling_order_key(store)),
        }
        typer.echo(json.dumps(payload, indent=2, default=str))
        return

    typer.echo(store.document(item_id))
    if inherited:
        typer.echo(f"Repositories inherited from {inherited['from']}: {', '.join(inherited['addresses'])}")
