"""Shared context, body updates, dependencies, and evidence for any agent."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import typer

from taskman import lifecycle
from taskman.commands.outcome import reported
from taskman.storage.store import key_order, open_store


def read_body(source: str) -> str:
    try:
        return sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
    except OSError as exc:
        raise typer.BadParameter(str(exc)) from exc


def update(
    item_id: str = typer.Argument(...),
    body_file: str = typer.Option(..., "--body-file", help="Replace Markdown body from file; - for stdin."),
) -> None:
    """Replace the specification/body while preserving managed metadata and journal."""
    body = read_body(body_file)
    with reported():
        item = lifecycle.update_body(open_store(), item_id, body)
    typer.echo(item.id)


def comment(
    item_id: str = typer.Argument(...),
    kind: str | None = typer.Option(
        None, "--kind",
        help="comment, decision, progress, handoff, summary, verification, or review. "
             "Required without --reply-to; a reply has the kind comment.",
    ),
    reply_to: int | None = typer.Option(None, "--reply-to", help="ID of the comment to reply to."),
    body: str | None = typer.Option(None, "--body", help="The comment text. Give this or --body-file."),
    body_file: str | None = typer.Option(None, "--body-file", help="Evidence or context; - reads stdin."),
    result: str | None = typer.Option(None, "--result", help="Verification: pass, fail, or blocked. Review: pass or fail."),
    actor: str | None = typer.Option(None, "--actor", help="Author of the comment. Default: the person of the token."),
    edit: int | None = typer.Option(None, "--edit", help="ID of your own comment of kind comment: replace its text."),
    delete: int | None = typer.Option(None, "--delete", help="ID of your own comment of kind comment: delete it."),
) -> None:
    """Add an attributed comment without replacing another agent's context. `record` is an alias.

    With --edit or --delete, change your own comment of kind comment instead.
    """
    if edit is not None or delete is not None:
        _change_comment(item_id, edit, delete, kind, reply_to, result, body, body_file, actor)
        return
    if kind is None and reply_to is None:
        raise typer.BadParameter("give --kind, or --reply-to for a reply", param_hint="'--kind'")
    if (body is None) == (body_file is None):
        raise typer.BadParameter("give exactly one of --body and --body-file")
    store = open_store()
    author = actor or store.actor
    with reported():
        kind = lifecycle.check_entry(kind, author, result, reply_to)
    text = body if body is not None else read_body(body_file)
    # Send reply_to only for a reply, so that a server without replies still takes other comments.
    extra = {"reply_to": reply_to} if reply_to is not None else {}
    with reported():
        lifecycle.record(store, item_id, kind, author, text, result, **extra)
    typer.echo(f"Recorded {kind}: {item_id}")


def _change_comment(item_id: str, edit: int | None, delete: int | None, kind: str | None, reply_to: int | None,
                    result: str | None, body: str | None, body_file: str | None, actor: str | None) -> None:
    """Edit or delete an own comment. The author of the change is --actor or the person of the token."""
    option = "--edit" if edit is not None else "--delete"
    if edit is not None and delete is not None:
        raise typer.BadParameter("give --edit or --delete, not both", param_hint="'--edit'")
    for name, value in (("--kind", kind), ("--reply-to", reply_to), ("--result", result)):
        if value is not None:
            raise typer.BadParameter(f"{option} takes no {name}", param_hint=f"'{option}'")
    store = open_store()
    if actor:
        store.actor = actor
    if delete is not None:
        if body is not None or body_file is not None:
            raise typer.BadParameter("--delete takes no --body or --body-file", param_hint="'--delete'")
        with reported():
            lifecycle.delete_comment(store, item_id, delete)
        typer.echo(f"Deleted comment {delete}: {item_id}")
        return
    if (body is None) == (body_file is None):
        raise typer.BadParameter("give exactly one of --body and --body-file")
    text = body if body is not None else read_body(body_file)
    with reported():
        lifecycle.edit_comment(store, item_id, edit, text)
    typer.echo(f"Edited comment {edit}: {item_id}")


def assign(
    item_id: str = typer.Argument(...),
    name: str = typer.Argument(..., help="Person or agent name, for example claude-code."),
) -> None:
    """Set the assignee of an open item."""
    with reported():
        item = lifecycle.assign(open_store(), item_id, name)
    typer.echo(f"Assigned {item_id} to {item.metadata['assignee']}")


def unassign(item_id: str = typer.Argument(...)) -> None:
    """Remove the assignee of an open item."""
    with reported():
        lifecycle.assign(open_store(), item_id, None)
    typer.echo(f"Unassigned: {item_id}")


def label(
    item_id: str = typer.Argument(...),
    add: list[str] | None = typer.Option(None, "--add", help="Label to add; repeat for more."),
    remove: list[str] | None = typer.Option(None, "--remove", help="Label to remove; repeat for more."),
) -> None:
    """Add or remove labels of an open item."""
    if not add and not remove:
        raise typer.BadParameter("supply --add or --remove labels")
    with reported():
        item = lifecycle.label(open_store(), item_id, add or [], remove or [])
    typer.echo(f"Labels of {item_id}: {', '.join(item.metadata['labels']) or 'none'}")


def repo(
    item_id: str = typer.Argument(...),
    addresses: list[str] | None = typer.Argument(None, help="Remote addresses, for example github.com/OWNER/NAME."),
    clear: bool = typer.Option(False, "--clear", help="Remove all repositories of the item."),
) -> None:
    """Show, replace or clear the repositories of an item. Without own repositories, an item inherits them."""
    if addresses and clear:
        raise typer.BadParameter("give addresses or --clear, not both")
    store = open_store()
    if addresses or clear:
        with reported():
            item = lifecycle.set_repositories(store, item_id, addresses or [])
        typer.echo(f"Repositories of {item_id}: {', '.join(item.metadata.get('repositories') or []) or 'none'}")
        return
    items = {item.id: item for item in store.items()}
    own = items[item_id].metadata.get("repositories") or []
    inherited = lifecycle.inherited_repositories(items[item_id], items)
    if own:
        typer.echo(f"Repositories of {item_id}: {', '.join(own)}")
    elif inherited:
        typer.echo(f"Repositories of {item_id}, inherited from {inherited['from']}: {', '.join(inherited['addresses'])}")
    else:
        typer.echo(f"Repositories of {item_id}: none")


def sibling_order_key(store):
    """The sort key of siblings in the order set in the UI or with `reorder`, then by key."""
    position = {key: index for keys in store.sibling_order().values() for index, key in enumerate(keys)}
    return lambda item: (position.get(item.id, len(position)), key_order(item.id))


def _link_line(url: str) -> str:
    label = lifecycle.pull_request_label(url)
    return url if label == url else f"{label}  {url}"


def pr(
    item_id: str = typer.Argument(...),
    add: list[str] | None = typer.Option(None, "--add", help="Pull request URL to add; repeat for more."),
    remove: list[str] | None = typer.Option(None, "--remove", help="Pull request URL to remove; repeat for more."),
) -> None:
    """Add or remove pull request links of an open item. Without options, list the links of the item and its descendants."""
    store = open_store()
    if add or remove:
        with reported():
            item = lifecycle.link_pull_requests(store, item_id, add or [], remove or [])
        typer.echo(f"Pull requests of {item_id}: {', '.join(item.metadata.get('pull_requests') or []) or 'none'}")
        return
    items = {item.id: item for item in store.items()}
    if item_id not in items:
        typer.echo(f"Error: item not found: {item_id}", err=True)
        raise typer.Exit(1)
    own = items[item_id].metadata.get("pull_requests") or []
    tree = lifecycle.pull_request_tree(item_id, items, sibling_order_key(store))
    if not own and not tree:
        typer.echo(f"Pull requests of {item_id}: none")
        return
    typer.echo(f"{item_id} {items[item_id].title}")
    for url in own:
        typer.echo(f"  {_link_line(url)}")
    for entry in tree:
        indent = "  " * entry["depth"]
        typer.echo(f"{indent}{entry['id']} {entry['title']}")
        for url in entry["pull_requests"]:
            typer.echo(f"{indent}  {_link_line(url)}")


def activity(
    item_id: str = typer.Argument(...),
    as_json: bool = typer.Option(False, "--json", help="Emit structured JSON."),
) -> None:
    """Show the field changes of an item, oldest first."""
    store = open_store()
    if store.get(item_id) is None:
        typer.echo(f"Error: item not found: {item_id}", err=True)
        raise typer.Exit(1)
    entries = store.activity(item_id)
    if as_json:
        typer.echo(json.dumps(entries, indent=2))
        return
    for entry in entries:
        change = entry["new"] if entry["field"] == "created" else f"{entry['old'] or '-'} -> {entry['new'] or '-'}"
        if entry["field"] == "description":
            change = "changed"
        typer.echo(f"{entry['at']}  {entry['author']}  {entry['field']}: {change}")


def depend(
    item_id: str = typer.Argument(...),
    on: list[str] | None = typer.Option(None, "--on", help="Dependency ID; repeat to set multiple dependencies."),
    clear: bool = typer.Option(False, "--clear", help="Remove all dependencies."),
) -> None:
    """Replace dependencies, rejecting unknown IDs and cycles before writing."""
    if bool(on) == clear:
        raise typer.BadParameter("supply --on IDs or --clear")
    with reported():
        lifecycle.set_dependencies(open_store(), item_id, on or [])
    typer.echo(f"Updated dependencies: {item_id}")


def discard(item_id: str = typer.Argument(...)) -> None:
    """Remove a draft leaf with no incoming dependencies."""
    with reported():
        lifecycle.discard(open_store(), item_id)
    typer.echo(f"Discarded: {item_id}")


# Only the form that Taskman prints: no leading zeros, nothing after the second number.
_CURSOR = re.compile(r"^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\Z")


def _cursor(item, activity: list) -> str:
    """The read position: the number of comments and of field changes. Both only grow."""
    return f"{len(item.metadata.get('journal') or [])}.{len(activity)}"


def _news(store, item_id: str, since: str) -> dict:
    """The comments and field changes of an item after ``since``, and the new cursor."""
    match = _CURSOR.match(since)
    item = store.get(item_id)
    activity = store.activity(item_id)
    comments = item.metadata.get("journal") or []
    if not match or int(match[1]) > len(comments) or int(match[2]) > len(activity):
        raise typer.BadParameter(f"unknown cursor {since!r}; run `taskman context {item_id}` for a new one")
    revision = item.metadata.get("revision", 0)
    changes = []
    for entry in activity[int(match[2]):]:
        if entry["field"] == "description":
            # The text can be long: an agent reads the item again when it needs it.
            entry = {"field": "description", "author": entry["author"], "at": entry["at"],
                     "note": f"changed; the current revision of the item is {revision}"}
        changes.append(entry)
    return {"id": item_id, "cursor": _cursor(item, activity), "revision": revision, "status": item.status,
            "draft": item.draft, "comments": comments[int(match[1]):], "changes": changes}


def context(
    item_id: str = typer.Argument(...),
    since: str | None = typer.Option(
        None, "--since", help="Only the comments and changes after this cursor. Each output gives the next cursor."
    ),
) -> None:
    """Emit task, ancestors, descendants, dependencies and the item's activity as JSON for a fresh agent.

    The output gives a cursor. With --since CURSOR, the output holds only the item's comments and field changes after that cursor, and a description change shows as a note without its text. When nothing is new, the output is one line.
    """
    store = open_store()
    if since is not None:
        news = _news(store, item_id, since)
        quiet = not news["comments"] and not news["changes"]
        typer.echo(json.dumps(news, indent=None if quiet else 2, default=str))
        return
    items = {item.id: item for item in store.items()}
    if item_id not in items:
        raise typer.BadParameter(f"item not found: {item_id}")

    def payload(item):
        return {"id": item.id, "parent_id": item.parent_id, "path": item.location, "frontmatter": item.metadata, "body": item.body}

    def ancestor_ids(item):
        parent = item.parent_id
        while parent in items:
            yield parent
            parent = items[parent].parent_id

    ancestors = [payload(items[parent]) for parent in ancestor_ids(items[item_id])]
    item = payload(items[item_id]) | {"inherited_repositories": lifecycle.inherited_repositories(items[item_id], items)}
    descendants = [payload(other) for other in items.values() if item_id in ancestor_ids(other)]
    dependencies = []
    seen = set()
    pending = [d for p in [item, *ancestors, *descendants] for d in p["frontmatter"].get("depends_on", [])]
    while pending:
        dep = str(pending.pop(0))
        if dep in seen:
            continue
        seen.add(dep)
        if dep in items:
            value = payload(items[dep])
            dependencies.append(value)
            pending.extend(value["frontmatter"].get("depends_on", []))
        else:
            dependencies.append({"id": dep, "missing": True})
    activity = store.activity(item_id)
    result = {"item": item, "ancestors": ancestors, "descendants": descendants, "dependencies": dependencies,
              "activity": activity, "cursor": _cursor(items[item_id], activity),
              "descendant_pull_requests": lifecycle.pull_request_tree(item_id, items, sibling_order_key(store))}
    typer.echo(json.dumps(result, indent=2, default=str))
