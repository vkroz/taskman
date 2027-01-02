"""The workspace page and the answers of its API, which the Taskman server hosts (``taskman.server``)."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from taskman import lifecycle
from taskman.model.collection import collection, in_project_order, query
from taskman.storage.store import Item, Store, StorageError, key_order


# ---- data preparation ----

VIEWS = ("all", "attention", "drafts", "ready", "active", "done", "blocked")
# Sort names the UI offers, and the row field each one orders by.
SORTS = {"manual": "priority", "key": "id", "title": "title", "state": "state", "type": "type",
         "assignee": "assignee", "created": "created_at", "updated": "updated_at"}
# The page of one item: /KEY, or /items/KEY as Copy link gives it.
PAGE_PATH = re.compile(r"^/(items/)?[A-Z][A-Z0-9]*-\d+$")


def _derive(items: dict[str, Item]) -> dict[str, dict[str, Any]]:
    """Signals for each item: state, blockers, leaf progress, verification, attention and last update."""
    children: dict[str, list[str]] = {}
    for item in items.values():
        if item.parent_id in items:
            children.setdefault(item.parent_id, []).append(item.id)

    def leaves(item_id: str) -> list[Item]:
        found = []
        for child in children.get(item_id, []):
            found.extend(leaves(child) if child in children else [items[child]])
        return found

    derived = {}
    for item in items.values():
        entries = item.metadata.get("journal") or []
        if item.status == "done":
            state = "done"
        elif item.draft:
            state = "draft"
        elif lifecycle.is_ready(item, items):
            state = item.status if item.status == "active" else "ready"
        else:
            state = "blocked"
        checks = [e for e in entries if e.get("kind") == "verification"]
        verification = None
        if checks:
            stale = checks[-1].get("revision") != item.metadata.get("revision", 0)
            verification = "stale" if stale else checks[-1].get("result")
        # A discussion comment does not hide a handoff.
        latest = next((e for e in reversed(entries) if e.get("kind") != "comment"), None)
        attention = None
        if state != "done":
            if verification == "fail":
                attention = "verification_failed"
            elif verification == "blocked":
                attention = "verification_blocked"
            elif latest and latest.get("kind") == "handoff":
                attention = "handoff"
            elif verification == "pass" and all(g["ok"] for g in lifecycle.close_gates(item, items)):
                attention = "ready_to_close"
        progress = None
        if item.type in ("epic", "feat"):
            found = leaves(item.id)
            progress = {"done": sum(leaf.status == "done" for leaf in found), "total": len(found)}
        changed_at = str(item.metadata.get("changed_at") or "")
        derived[item.id] = {
            "state": state,
            "blockers": [] if state == "done" else lifecycle.blockers(item, items),
            "progress": progress,
            "verification": verification,
            "attention": attention,
            "updated_at": max([changed_at, *(str(e.get("at") or "") for e in entries)]),
        }
    return derived


def _in_view(view: str, item: Item, signals: dict[str, Any]) -> bool:
    if view == "all":
        return True
    if view == "attention":
        return signals["attention"] is not None
    if view == "drafts":
        return signals["state"] == "draft"
    if view in ("ready", "blocked"):
        return signals["state"] == view
    return item.status == view  # active, done


def _snapshot(store: Store) -> tuple[dict[str, Item], list[dict], dict[str, dict[str, Any]]]:
    """Items, ordered collection rows with derived state and updated time, and derived signals."""
    items = {item.id: item for item in store.items()}
    derived = _derive(items)
    rows = collection(store)
    for row in rows:
        # Sorting and filtering read derived values from the row metadata.
        signals = derived[row["id"]]
        row["metadata"] = {**row["metadata"], "state": signals["state"], "updated_at": signals["updated_at"]}
    return items, rows, derived


def _slim(row: dict, signals: dict[str, Any]) -> dict[str, Any]:
    """The row fields the workspace shows: no body, journal or internal fields."""
    meta = row["metadata"]
    return {
        "id": row["id"], "project": meta.get("project"), "parent_id": row["parent_id"],
        "order": row.get("order", 0), "depth": row.get("depth", 0), "context": row.get("context", False),
        "type": meta.get("type"), "title": meta.get("title"), "status": meta.get("status"),
        "draft": bool(meta.get("draft")), "assignee": meta.get("assignee"), "labels": meta.get("labels") or [],
        "depends_on": meta.get("depends_on") or [], "created_at": meta.get("created_at"),
        "changed_at": meta.get("changed_at"), **signals,
    }


def _row(items: dict[str, Item], rows: list[dict], derived: dict[str, dict[str, Any]], item_id: str) -> dict[str, Any]:
    """One item's workspace row, outside any view."""
    row = next(row for row in rows if row["id"] == item_id)
    depth = len(lifecycle.ancestors(items, items[item_id]))
    return _slim({**row, "depth": depth}, derived[item_id])


def workspace(store: Store, data: dict) -> dict[str, Any]:
    """The ``/api/query`` result: projects, view counts, facets and the rows of one view."""
    project, view = data.get("project") or "", data.get("view") or ""
    keyword, epic = data.get("keyword", ""), data.get("epic", "")
    sort, descending = data.get("sort") or "manual", bool(data.get("descending", False))
    if not isinstance(project, str) or not isinstance(view, str):
        raise ValueError("Project and view must be text")
    if view and view not in VIEWS:
        raise ValueError(f"Unknown view: {view}")
    if sort not in SORTS:
        raise ValueError(f"Unknown sort: {sort}")
    items, rows, derived = _snapshot(store)
    scoped = [item for item in items.values() if not project or item.metadata.get("project") == project]
    counts = {name: sum(_in_view(name, item, derived[item.id]) for item in scoped) for name in VIEWS}
    in_view = [item for item in scoped if not view or _in_view(view, item, derived[item.id])]
    facets: dict[str, dict[str, int]] = {"assignee": {}, "labels": {}, "type": {}, "state": {}}
    for item in in_view:
        values = {"assignee": [item.metadata.get("assignee")] if item.metadata.get("assignee") else [],
                  "labels": item.metadata.get("labels") or [], "type": [item.type],
                  "state": [derived[item.id]["state"]]}
        for facet, names in values.items():
            for name in names:
                facets[facet][name] = facets[facet].get(name, 0) + 1
    members = {item.id for item in in_view}
    matched = query(rows, data.get("filters") or [], keyword, epic, SORTS[sort], descending,
                    where=lambda row: row["id"] in members)
    projects = store.projects()
    matched = in_project_order(matched, projects)
    open_count: dict[str, int] = {}
    for item in items.values():
        if item.status != "done":
            key = item.metadata.get("project")
            open_count[key] = open_count.get(key, 0) + 1
    result = {
        "actor": store.actor,
        "projects": [{**p, "open": open_count.get(p["key"], 0)} for p in projects],
        "counts": counts,
        "facets": {facet: dict(sorted(values.items())) for facet, values in facets.items()},
        "rows": [_slim(row, derived[row["id"]]) for row in matched],
    }
    return _tagged(result, data.get("etag"))


def _tagged(result: dict[str, Any], etag: Any) -> dict[str, Any]:
    """The result with its ``etag``, or only ``unchanged`` when the client already has it."""
    current = hashlib.sha1(json.dumps(result, sort_keys=True, default=str).encode()).hexdigest()
    if etag == current:
        return {"etag": current, "unchanged": True}
    return {"etag": current, **result}


def show(store: Store, item_id: str, etag: str | None = None, server: str = "") -> dict[str, Any] | None:
    """The ``/api/show`` result, or ``None`` when the item does not exist. ``server`` is the address for Copy link."""
    items, rows, derived = _snapshot(store)
    item = items.get(item_id)
    if item is None:
        return None
    order = {row["id"]: row.get("order", 0) for row in rows}

    def brief(other_id: str) -> dict[str, Any]:
        other = items.get(other_id)
        return {"id": other_id, "title": other.title if other else "",
                "state": derived[other_id]["state"] if other else None}

    ancestors = list(reversed(lifecycle.ancestors(items, item)))
    children = sorted((other for other in items.values() if other.parent_id == item_id),
                      key=lambda other: (order[other.id], key_order(other.id)))
    blocker = lifecycle.discard_blocker(item, items)
    return _tagged({
        "frontmatter": item.metadata, "body": item.body, "path": item.location,
        "activity": store.activity(item_id),
        "row": _row(items, rows, derived, item_id),
        "ancestors": [{"id": a.id, "type": a.type, "title": a.title} for a in ancestors],
        "children": [{"id": c.id, "type": c.type, "title": c.title, "state": derived[c.id]["state"],
                      "assignee": c.metadata.get("assignee")} for c in children],
        "depends_on": [brief(dep) for dep in item.depends_on],
        "dependents": [brief(other.id) for other in sorted(items.values(), key=lambda o: key_order(o.id))
                       if item_id in other.depends_on],
        "close_gates": None if item.status == "done" else lifecycle.close_gates(item, items),
        "ready_gates": lifecycle.ready_gates(item, items) if item.draft and item.status != "done" else None,
        "link": item_link(store, item_id, server),
        "inherited_repositories": lifecycle.inherited_repositories(item, items),
        "pull_requests": {
            "own": _links(item.metadata.get("pull_requests") or []),
            "descendants": [entry | {"pull_requests": _links(entry["pull_requests"])} for entry in
                            lifecycle.pull_request_tree(item_id, items, lambda o: (order[o.id], key_order(o.id)))],
        },
        "can_discard": blocker is None,
        "discard_blocked_reason": blocker,
    }, etag)


def _links(urls: list[str]) -> list[dict[str, str]]:
    """Pull request links with the text that the UI shows."""
    return [{"url": url, "label": lifecycle.pull_request_label(url)} for url in urls]


def item_link(store: Store, item_id: str, server: str = "") -> str:
    """The link to paste into a coding session: the server address and the key, or the key alone without a server."""
    server = server or getattr(store, "url", "")
    return f"{server}/items/{item_id}" if server else item_id


def edit_conflict(store: Store, data: dict) -> dict[str, Any] | None:
    """The 409 body when the stored title or body differs from the base the editor opened."""
    item = store.get(str(data.get("id", "")))
    if item is None:
        return None
    base_title, base_body = data.get("base_title"), data.get("base_body")
    if (base_title is None or base_title == item.title) and (base_body is None or base_body == item.body):
        return None
    changes = [a for a in store.activity(item.id) if a["field"] in ("title", "description")]
    actor = changes[-1]["author"] if changes else item.metadata.get("created_by")
    changed_at = changes[-1]["at"] if changes else item.metadata.get("created_at")
    return {"error": f"{item.id} was changed by {actor} after you opened it",
            "current": {"title": item.title, "body": item.body, "changed_at": changed_at, "actor": actor}}


def render_page() -> str:
    return Path(__file__).with_name("workspace.html").read_text(encoding="utf-8")


# ---- workspace API ----


def _unchanged_ok(change) -> dict:
    """Run a change; a request for the current state is not an error."""
    try:
        change()
    except lifecycle.NoChange as exc:
        return {'ok': True, 'message': exc.message}
    return {'ok': True}


UI_POSTS = ('/api/items', '/api/query', '/api/edit', '/api/discard', '/api/reorder', '/api/comment', '/api/assign',
            '/api/comment/edit', '/api/comment/delete', '/api/label', '/api/fields', '/api/move', '/api/repositories', '/api/pull_requests', '/api/finalize',
            '/api/projects')
# The errors that a UI request answers with 400 and the message.
UI_ERRORS = (ValueError, StorageError, OSError, TypeError, KeyError)


def ui_post(store: Store, path: str, data: dict) -> tuple[int, dict[str, Any]]:
    """Run one workspace POST request of ``UI_POSTS``. The author is ``store.actor``.

    Returns the status and the answer. Raises one of ``UI_ERRORS`` for a request that is not valid.
    """
    if path != '/api/items':
        from taskman.model.ordering import reorder_item
        status = 200
        item_id = str(data.get('id', ''))
        with store.lock():
            if path == '/api/query':
                result = workspace(store, data)
            elif path == '/api/edit':
                conflict = edit_conflict(store, data)
                if conflict:
                    status, result = 409, conflict
                else:
                    lifecycle.edit(store, item_id, data.get('title'), data.get('body'), data.get('reason'))
                    result = {'ok': True}
            elif path == '/api/comment':
                kind, result_value = data.get('kind'), data.get('result') or None
                reply_to = data.get('reply_to')
                author = store.actor
                kind = lifecycle.check_entry(kind, author, result_value, reply_to)
                text = data.get('text')
                if not isinstance(text, str) or not text.strip():
                    raise ValueError('Enter the comment text')
                lifecycle.record(store, item_id, kind, author, text, result_value, reply_to)
                result = {'ok': True}
            elif path in ('/api/comment/edit', '/api/comment/delete'):
                # The author of the change is the person of the browser session: only the owner may change it.
                comment_id = data.get('comment')
                if isinstance(comment_id, bool) or not isinstance(comment_id, int):
                    raise ValueError('Select a comment ID')
                if path == '/api/comment/edit':
                    text = data.get('text')
                    if not isinstance(text, str) or not text.strip():
                        raise ValueError('Enter the comment text')
                    result = _unchanged_ok(lambda: lifecycle.edit_comment(store, item_id, comment_id, text))
                else:
                    lifecycle.delete_comment(store, item_id, comment_id)
                    result = {'ok': True}
            elif path == '/api/assign':
                assignee = data.get('assignee') or None
                if assignee is not None and not isinstance(assignee, str):
                    raise ValueError('Enter an assignee name')
                result = _unchanged_ok(lambda: lifecycle.assign(store, item_id, assignee))
            elif path == '/api/label':
                add, remove = data.get('add') or [], data.get('remove') or []
                if not all(isinstance(v, list) and all(isinstance(x, str) for x in v) for v in (add, remove)):
                    raise ValueError('Labels must be lists of text')
                result = _unchanged_ok(lambda: lifecycle.label(store, item_id, add, remove))
            elif path == '/api/finalize':
                result = _unchanged_ok(lambda: lifecycle.finalize(store, item_id))
            elif path == '/api/repositories':
                addresses = data.get('repositories')
                if not isinstance(addresses, list) or not all(isinstance(x, str) for x in addresses):
                    raise ValueError('Repositories must be a list of text')
                result = _unchanged_ok(lambda: lifecycle.set_repositories(store, item_id, addresses))
            elif path == '/api/pull_requests':
                add, remove = data.get('add') or [], data.get('remove') or []
                if not all(isinstance(v, list) and all(isinstance(x, str) for x in v) for v in (add, remove)):
                    raise ValueError('Pull requests must be lists of text')
                result = _unchanged_ok(lambda: lifecycle.link_pull_requests(store, item_id, add, remove))
            elif path == '/api/fields':
                # One transaction: an error in either field rolls back both.
                assignee, labels = data.get('assignee') or None, data.get('labels')
                if assignee is not None and not isinstance(assignee, str):
                    raise ValueError('Enter an assignee name')
                if not isinstance(labels, list) or not all(isinstance(x, str) for x in labels):
                    raise ValueError('Labels must be a list of text')
                current = store.get(item_id)
                if current is None:
                    raise ValueError(f'item not found: {item_id}')
                removed = [name for name in current.metadata.get('labels') or [] if name not in labels]
                _unchanged_ok(lambda: lifecycle.label(store, item_id, labels, removed))
                _unchanged_ok(lambda: lifecycle.assign(store, item_id, assignee))
                result = {'ok': True}
            elif path == '/api/move':
                target = data.get('status')
                if target not in ('backlog', 'active', 'done'):
                    raise ValueError('Choose the status backlog, active or done')
                result = _unchanged_ok(lambda: lifecycle.move(store, item_id, target))
            elif path == '/api/discard':
                lifecycle.discard(store, item_id)
                result = {'ok': True}
            elif path == '/api/projects':
                status, result = new_project(store, data)
            else:
                position = data.get('position')
                if not isinstance(data.get('id'), str):
                    raise ValueError('Select a valid task ID')
                result = {'order': reorder_item(store, item_id, position)}
            if status == 200 and path in ('/api/edit', '/api/comment', '/api/comment/edit', '/api/comment/delete',
                                          '/api/assign', '/api/label', '/api/fields',
                                          '/api/move', '/api/repositories', '/api/pull_requests', '/api/finalize'):
                result['row'] = _row(*_snapshot(store), item_id)
        return status, result
    title, kind = data.get('title', ''), data.get('type', 'task')
    body, parent = data.get('body', ''), data.get('parent') or None
    if not isinstance(title, str) or not title.strip() or len(title) > 200:
        raise ValueError('Enter a title of 1–200 characters')
    if kind not in lifecycle.ITEM_TYPES or not isinstance(body, str):
        raise ValueError('Invalid task type or description')
    project = data.get('project') or None
    if parent is not None and not isinstance(parent, str):
        raise ValueError('Invalid parent ID')
    if project is not None and not isinstance(project, str):
        raise ValueError('Invalid project key')
    with store.lock():
        item = lifecycle.create(store, title.strip(), kind, parent, body or None,
                                project=project.strip() if project else None)
        row = _row(*_snapshot(store), item.id)
    return 201, {'id': item.id, 'path': item.location, 'row': row}


def _project_field_error(key: Any, name: Any) -> tuple[str, str] | None:
    """The field and the text of the New project dialog for a key or a name that the rules refuse."""
    if not isinstance(name, str) or not name.strip():
        return "name", "Enter a name."
    if len(name.strip()) > 200:
        return "name", "A name has 1 to 200 characters."
    if isinstance(key, str) and key[:1].isdigit():
        return "key", "A key starts with a letter."
    if not isinstance(key, str) or not lifecycle._PROJECT_KEY.fullmatch(key):
        return "key", "A key has 2 to 10 letters or digits."
    return None


def new_project(store: Store, data: dict) -> tuple[int, dict[str, Any]]:
    """``POST /api/projects``: create a project. A refused key or name answers 400 with the field to mark."""
    key, name = data.get('key'), data.get('name')
    refused = _project_field_error(key, name)
    if refused:
        return 400, {'error': refused[1], 'field': refused[0]}
    try:
        project = lifecycle.create_project(store, key, name)
    except lifecycle.LifecycleError as exc:
        return 400, {'error': exc.message, 'field': None if exc.usage else 'key'}
    return 201, project


def ui_show(store: Store, item_id: str, etag: str | None, server: str = "") -> tuple[int, dict[str, Any]]:
    """The status and answer of ``GET /api/show/ITEM``. ``server`` is the address for Copy link."""
    item = store.get(item_id)
    if item is None:
        return 404, {'error': f'item not found: {item_id}'}
    if item.error:
        return 500, {'error': item.error}
    return 200, show(store, item_id, etag, server)


def read_json(headers, rfile) -> dict:
    """The JSON object of a workspace POST request. Raises ``ValueError`` for a request that is not valid."""
    length = int(headers.get('Content-Length', '0'))
    if length <= 0 or length > 131072:
        raise ValueError('Invalid request size')
    if headers.get('Content-Type') != 'application/json':
        raise ValueError('Expected JSON')
    data = json.loads(rfile.read(length))
    if not isinstance(data, dict):
        raise ValueError('Expected an object')
    return data
