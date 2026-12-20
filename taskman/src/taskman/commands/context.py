"""`task context` and `task comment`: the shared state of a task, and the messages on it."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import typer

from taskman import lifecycle
from taskman.commands.checkout import checkout, key_of
from taskman.commands.outcome import reported
from taskman.storage.store import key_order, open_store


def read_body(source: str) -> str:
    try:
        if source == "-":
            sys.stdin.reconfigure(encoding="utf-8", errors="strict")  # for any locale
            return sys.stdin.read()
        return Path(source).read_text(encoding="utf-8")
    except OSError as exc:
        raise typer.BadParameter(str(exc)) from exc
    except UnicodeDecodeError as exc:
        raise typer.BadParameter(f"{'the standard input' if source == '-' else source} is not UTF-8 text") from exc


def comment(
    item_id: str = typer.Argument(..., metavar="ID", help="Task ID, for example TM-42."),
    kind: str | None = typer.Option(
        None, "--kind",
        help="comment, decision, progress, handoff, summary, verification or review. "
             "Required without --reply-to; a reply has the kind comment.",
    ),
    reply_to: int | None = typer.Option(None, "--reply-to", help="ID of the comment to reply to."),
    body: str | None = typer.Option(None, "--body", help="The text. Give this or --body-file."),
    body_file: str | None = typer.Option(None, "--body-file", metavar="FILE", help="File with the text; - reads stdin."),
    result: str | None = typer.Option(None, "--result", help="For a verification: pass, fail or blocked. For a review: pass or fail."),
    actor: str | None = typer.Option(None, "--actor", help="Author of the comment. Default: the person of the token."),
    edit: int | None = typer.Option(None, "--edit", help="ID of your own comment of kind comment: replace its text."),
    delete: int | None = typer.Option(None, "--delete", help="ID of your own comment of kind comment: delete it."),
) -> None:
    """Add a comment, such as a decision, progress, review, summary or verification.

    A decision or progress comment makes an earlier review, summary and verification out of date. With --edit or --delete, change your own comment of kind comment instead.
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


def sibling_order_key(store):
    """The sort key of siblings in the order set in the UI or with `task edit --position`, then by key."""
    position = {key: index for keys in store.sibling_order().values() for index, key in enumerate(keys)}
    return lambda item: (position.get(item.id, len(position)), key_order(item.id))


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
        raise typer.BadParameter(f"unknown cursor {since!r}; run `taskman task context {item_id}` for a new one")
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
    target: str = typer.Argument(
        ..., metavar="ID-OR-LINK", help="Task ID, for example TM-42, or a link from Copy link in the UI."
    ),
    since: str | None = typer.Option(
        None, "--since", metavar="CURSOR",
        help="Only the comments and changes after this cursor. Each output gives the next cursor."
    ),
) -> None:
    """For agents: print a task and everything related to it, as JSON.

    The output has the task, its parents, children and dependencies, the field changes and a cursor. Its field checkout gives the git remotes of this directory and the one that is a repository of the task, or null. A link to another server is refused.

    With --since CURSOR, the output has only the new comments and field changes of the task. A change of the description shows as a note without the text. When nothing is new, the output is one line.
    """
    item_id = key_of(target)
    store = open_store()
    if store.get(item_id) is None:
        typer.echo(f"Error: item not found: {item_id}", err=True)
        raise typer.Exit(1)
    if since is not None:
        news = _news(store, item_id, since)
        quiet = not news["comments"] and not news["changes"]
        typer.echo(json.dumps(news, indent=None if quiet else 2, default=str))
        return
    items = {item.id: item for item in store.items()}

    def payload(item):
        return {"id": item.id, "parent_id": item.parent_id, "path": item.location, "frontmatter": item.metadata, "body": item.body}

    def ancestor_ids(item):
        parent = item.parent_id
        while parent in items:
            yield parent
            parent = items[parent].parent_id

    ancestors = [payload(items[parent]) for parent in ancestor_ids(items[item_id])]
    inherited = lifecycle.inherited_repositories(items[item_id], items)
    item = payload(items[item_id]) | {"inherited_repositories": inherited}
    repositories = items[item_id].metadata.get("repositories") or (inherited["addresses"] if inherited else [])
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
              "descendant_pull_requests": lifecycle.pull_request_tree(item_id, items, sibling_order_key(store)),
              "checkout": checkout(repositories)}
    typer.echo(json.dumps(result, indent=2, default=str))
