"""Workspace API on SQLite and Postgres: views, derived signals, detail, conflicts, fields and order."""
from __future__ import annotations

import json
import urllib.request
from urllib.error import HTTPError

import pytest

from taskman import lifecycle
from taskman.commands import ui
from taskman.storage.schema import upgrade
from taskman.storage.sql import connect
from taskman.storage.sql_store import open_sql_store
from tests.ui_seed import seed
from tests import ready
from tests.workspace_server import WorkspaceServer

class Api:
    def __init__(self, store):
        self.store = store
        self.server = WorkspaceServer(store)
        self.base = self.server.base

    def raw(self, path, data=None):
        """Status, content type and body text of a request; POST when ``data`` is given."""
        body = None if data is None else json.dumps(data).encode()
        request = urllib.request.Request(self.base + path, data=body, headers=self.server.headers)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, response.headers["Content-Type"], response.read().decode()
        except HTTPError as error:
            return error.code, error.headers["Content-Type"], error.read().decode()

    def __call__(self, path, data=None, status=200):
        code, content_type, text = self.raw(path, data)
        assert content_type == "application/json"
        value = json.loads(text)
        assert code == status, value
        return value

    def query(self, **data):
        return self("/api/query", data)

    def ids(self, **data):
        """Keys of the rows that match, without context ancestors."""
        return [row["id"] for row in self.query(**data)["rows"] if not row["context"]]


@pytest.fixture
def store(sql_settings):
    conn, dialect = connect(sql_settings)
    try:
        upgrade(conn, dialect)
    finally:
        conn.close()
    store = open_sql_store(sql_settings, actor="Vlad")
    yield store
    store.close()


@pytest.fixture
def api(store):
    api = Api(store)
    yield api
    api.server.close()


@pytest.fixture
def seeded(store, api):
    seed(store)
    return api


def _create(api, title, **fields):
    return api("/api/items", {"title": title, "type": "task", "body": "Body", **fields}, status=201)["id"]


# ---- /api/query --------------------------------------------------------------


def test_query_returns_projects_view_counts_and_view_rows(seeded):
    result = seeded.query(view="attention")
    assert result["actor"] == "Vlad"
    assert result["projects"] == [{"key": "TM", "name": "TM", "open": 9}, {"key": "RES", "name": "RES", "open": 12},
                                  {"key": "DIV", "name": "DIV", "open": 1}]
    assert result["counts"] == {"all": 28, "attention": 1, "drafts": 6, "ready": 5, "active": 7, "done": 6,
                                "blocked": 4}
    assert seeded.ids(view="all") == seeded.ids() and len(seeded.ids(view="all")) == 28
    assert seeded.ids(view="attention") == ["RES-4"]
    assert set(seeded.ids(view="ready")) == {"RES-5", "RES-7", "RES-9", "RES-11", "RES-13"}
    assert set(seeded.ids(view="blocked")) == {"TM-8", "TM-9", "TM-10", "TM-11"}
    assert set(seeded.ids(view="drafts")) == {"TM-12", "TM-13", "RES-6", "RES-8", "RES-10", "RES-12"}
    assert len(seeded.ids(view="active")) == 7
    assert set(seeded.ids(view="done")) == {"TM-2", "TM-3", "TM-4", "TM-5", "RES-3", "DIV-2"}
    # Context ancestors come with the matches, flagged.
    rows = seeded.query(view="attention")["rows"]
    assert [(row["id"], row["context"], row["depth"]) for row in rows] == [
        ("RES-1", True, 0), ("RES-2", True, 1), ("RES-4", False, 2)]


def test_query_rows_are_slim_and_carry_derived_signals(seeded):
    rows = {row["id"]: row for row in seeded.query()["rows"]}
    assert len(rows) == 28
    assert set(rows["RES-4"]) == {
        "id", "project", "parent_id", "order", "depth", "context", "type", "title", "status", "draft", "assignee",
        "labels", "depends_on", "created_at", "changed_at", "state", "blockers", "progress", "verification",
        "attention", "updated_at"}
    res4 = rows["RES-4"]
    assert (res4["assignee"], res4["labels"], res4["verification"], res4["attention"], res4["state"]) == (
        "Vlad", ["aws", "bug"], "fail", "verification_failed", "active")
    assert (rows["TM-10"]["state"], rows["TM-10"]["blockers"]) == ("blocked", ["TM-8", "TM-9"])
    assert (rows["TM-8"]["blockers"], rows["TM-8"]["assignee"]) == (["TM-7"], "Codex")
    assert rows["TM-12"]["blockers"] == ["TM-6"]  # an ancestor's dependency also waits
    assert {key: rows[key]["progress"] for key in ("TM-1", "TM-6", "RES-1")} == {
        "TM-1": {"done": 3, "total": 8}, "TM-6": {"done": 0, "total": 4}, "RES-1": {"done": 1, "total": 2}}
    assert rows["TM-7"]["progress"] is None
    assert {rows[key]["state"] for key in ("TM-12", "TM-13")} == {"draft"}
    assert (rows["RES-5"]["state"], rows["TM-7"]["state"], rows["TM-2"]["state"]) == ("ready", "active", "done")
    assert rows["TM-2"]["verification"] == "pass"
    assert rows["TM-1"]["verification"] is None
    assert rows["TM-7"]["updated_at"] >= rows["TM-7"]["changed_at"]
    # Rows are grouped by project in project order.
    projects = [row["project"] for row in seeded.query()["rows"]]
    assert projects == sorted(projects, key=["TM", "RES", "DIV"].index)


def test_query_project_scope_facets_sort_and_filters(seeded):
    scoped = seeded.query(project="RES", view="all")
    assert {row["project"] for row in scoped["rows"]} == {"RES"}
    assert scoped["counts"]["all"] == 13 and scoped["counts"]["attention"] == 1
    assert scoped["facets"]["labels"] == {"aws": 1, "bug": 2, "ui": 1}
    assert scoped["facets"]["state"] == {"active": 3, "done": 1, "draft": 4, "ready": 5}
    facets = seeded.query(view="active")["facets"]
    assert facets["assignee"] == {"Claude Code": 1, "Vlad": 1}
    assert facets["type"] == {"epic": 3, "feat": 2, "task": 2}
    assert seeded.ids(view="blocked", filters=[{"field": "state", "op": "eq", "value": "blocked"}],
                      keyword="remote") == ["TM-8", "TM-10"]
    assert seeded.ids(filters=[{"field": "labels", "op": "eq", "value": "backend"}]) == ["TM-7"]
    keys = seeded.ids(project="RES", sort="key")
    assert keys[keys.index("RES-5"):] == ["RES-5", "RES-6", "RES-7", "RES-8", "RES-9", "RES-10", "RES-11",
                                          "RES-12", "RES-13"]
    # Sort applies among siblings; the client flattens and sorts the Done view itself.
    assert seeded.ids(project="TM", view="done", sort="updated", descending=True) == ["TM-2", "TM-5", "TM-4", "TM-3"]


def test_responses_are_compact_json(seeded):
    _, _, text = seeded.raw("/api/query", {"view": "all"})
    assert '", "' not in text and '": ' not in text
    assert json.loads(text)["counts"]["all"] == 28


def test_show_etag_reports_unchanged_until_the_item_changes(seeded):
    first = seeded("/api/show/RES-5")
    assert seeded(f"/api/show/RES-5?etag={first['etag']}") == {"etag": first["etag"], "unchanged": True}
    assert "frontmatter" in seeded(f"/api/show/RES-7?etag={first['etag']}")
    seeded("/api/comment", {"id": "RES-5", "kind": "progress", "text": "Moved on"})
    changed = seeded(f"/api/show/RES-5?etag={first['etag']}")
    assert changed["etag"] != first["etag"] and "frontmatter" in changed
    assert seeded("/api/show/RES-99?etag=x", status=404) == {"error": "item not found: RES-99"}


def test_query_etag_reports_unchanged_until_data_changes(seeded):
    first = seeded.query(view="ready")
    assert seeded.query(view="ready", etag=first["etag"]) == {"etag": first["etag"], "unchanged": True}
    assert "rows" in seeded.query(view="active", etag=first["etag"])
    seeded("/api/assign", {"id": "RES-5", "assignee": "Codex"})
    changed = seeded.query(view="ready", etag=first["etag"])
    assert changed["etag"] != first["etag"] and "rows" in changed


def test_create_filter_and_show_a_bugfix(api):
    bugfix = _create(api, "Fix crash", type="bugfix", project="TM")
    _create(api, "Other", project="TM")
    query = api.query(view="drafts", project="TM", filters=[{"field": "type", "op": "eq", "value": "bugfix"}])
    assert [(row["id"], row["type"], row["progress"]) for row in query["rows"]] == [(bugfix, "bugfix", None)]
    assert api.query(view="drafts", project="TM")["facets"]["type"] == {"bugfix": 1, "task": 1}
    assert api(f"/api/show/{bugfix}")["frontmatter"]["type"] == "bugfix"
    error = api("/api/items", {"title": "Child", "type": "task", "body": "", "parent": bugfix}, status=400)["error"]
    assert "bugfix = leaf invariant" in error
    assert "Invalid task type" in api("/api/items", {"title": "Bug", "type": "bug", "body": "", "project": "TM"},
                                      status=400)["error"]


def test_create_a_project_without_items(api, store):
    _create(api, "First", project="TM")
    assert api("/api/projects", {"key": "OPS", "name": " Ops tools "}, status=201) == {"key": "OPS", "name": "Ops tools"}
    projects = api.query(view="")["projects"]
    assert projects[-1] == {"key": "OPS", "name": "Ops tools", "open": 0}
    assert _create(api, "Plan", project="OPS") == "OPS-1"


@pytest.mark.parametrize(("key", "name", "field", "text"), [
    ("OPS", "", "name", "Enter a name."),
    ("OPS", "   ", "name", "Enter a name."),
    ("OPS", "x" * 201, "name", "A name has 1 to 200 characters."),
    ("1AB", "Name", "key", "A key starts with a letter."),
    ("A", "Name", "key", "A key has 2 to 10 letters or digits."),
    ("ab", "Name", "key", "A key has 2 to 10 letters or digits."),
    ("ABCDEFGHIJK", "Name", "key", "A key has 2 to 10 letters or digits."),
    ("TM", "Again", "key", "Project TM exists."),
])
def test_a_refused_project_names_the_field_and_creates_nothing(api, store, key, name, field, text):
    _create(api, "First", project="TM")
    assert api("/api/projects", {"key": key, "name": name}, status=400) == {"error": text, "field": field}
    assert store.projects() == [{"key": "TM", "name": "TM"}]


def test_sort_by_type_follows_the_type_order_not_the_names(api):
    # TASKMAN-39: epic, feat, task, bugfix, as in the type filter; descending reverses it.
    keys = {kind: _create(api, kind.title(), type=kind, project="TM") for kind in ("bugfix", "task", "feat", "epic")}
    rows = api.query(view="drafts", project="TM", sort="type")["rows"]
    assert [row["id"] for row in rows] == [keys[k] for k in ("epic", "feat", "task", "bugfix")]
    rows = api.query(view="drafts", project="TM", sort="type", descending=True)["rows"]
    assert [row["id"] for row in rows] == [keys[k] for k in ("bugfix", "task", "feat", "epic")]


def test_query_rejects_unknown_view_sort_and_filters(seeded):
    assert "Unknown view" in seeded("/api/query", {"view": "current"}, status=400)["error"]
    assert "Unknown sort" in seeded("/api/query", {"sort": "journal"}, status=400)["error"]
    assert "text" in seeded("/api/query", {"project": 3}, status=400)["error"]
    assert "Filters" in seeded("/api/query", {"filters": [{"op": "eq"}]}, status=400)["error"]


def test_attention_includes_handoffs_and_items_ready_to_close(api, store):
    for title in ("Handoff", "Closable", "Plain"):
        _create(api, title, project="TM")
    ready.finalize(store, "TM-2")
    lifecycle.record(store, "TM-1", "handoff", "Codex", "Next agent: continue.")
    lifecycle.record(store, "TM-2", "summary", "Codex", "Done.")
    lifecycle.record(store, "TM-2", "verification", "Codex", "Passed.", "pass")
    rows = {row["id"]: row["attention"] for row in api.query()["rows"]}
    assert rows == {"TM-1": "handoff", "TM-2": "ready_to_close", "TM-3": None}
    lifecycle.record(store, "TM-2", "decision", "Codex", "Scope changed.")  # the pass is now stale
    row = api.query()["rows"][1]
    assert (row["id"], row["verification"], row["attention"]) == ("TM-2", "stale", None)


def test_a_discussion_comment_or_reply_keeps_a_handoff(api, store):
    _create(api, "Handoff", project="TM")
    lifecycle.record(store, "TM-1", "handoff", "Codex", "Next agent: continue.")
    assert [(r["id"], r["attention"]) for r in api.query(view="attention")["rows"]] == [("TM-1", "handoff")]
    api("/api/comment", {"id": "TM-1", "kind": "comment", "text": "Who takes this?"})
    root = store.get("TM-1").metadata["journal"][-1]["id"]
    api("/api/comment", {"id": "TM-1", "reply_to": root, "text": "I do."})
    assert [(r["id"], r["attention"]) for r in api.query(view="attention")["rows"]] == [("TM-1", "handoff")]
    api("/api/comment", {"id": "TM-1", "kind": "progress", "text": "Started."})
    assert api.query(view="attention")["rows"] == []


def test_comment_api_adds_comments_and_replies(api, store):
    _create(api, "Item", project="TM")
    revision = store.get("TM-1").metadata["revision"]
    answer = api("/api/comment", {"id": "TM-1", "kind": "comment", "text": "Question"})
    assert answer["ok"] is True and answer["row"]["id"] == "TM-1"
    root = store.get("TM-1").metadata["journal"][-1]
    assert (root["kind"], "reply_to" in root) == ("comment", False)
    api("/api/comment", {"id": "TM-1", "reply_to": root["id"], "text": "Answer"})
    reply = store.get("TM-1").metadata["journal"][-1]
    assert (reply["kind"], reply["reply_to"], reply["text"]) == ("comment", root["id"], "Answer")
    assert store.get("TM-1").metadata["revision"] == revision


def test_comment_api_refuses_a_wrong_reply_and_stores_nothing(api, store):
    _create(api, "Item", project="TM")
    _create(api, "Other", project="TM")
    lifecycle.record(store, "TM-1", "decision", "Vlad", "here")
    lifecycle.record(store, "TM-2", "decision", "Vlad", "there")
    own = store.get("TM-1").metadata["journal"][0]["id"]
    foreign = store.get("TM-2").metadata["journal"][0]["id"]
    refused = [
        ({"reply_to": 999999}, "comment 999999 is not a comment of TM-1"),
        ({"reply_to": foreign}, f"comment {foreign} is not a comment of TM-1"),
        ({"reply_to": own, "kind": "decision"}, "a reply has the kind comment"),
        ({"reply_to": own, "kind": ""}, "a reply has the kind comment"),
        ({"reply_to": str(own)}, "reply_to must be a comment ID"),
        ({"reply_to": True}, "reply_to must be a comment ID"),
    ]
    for fields, message in refused:
        assert message in api("/api/comment", {"id": "TM-1", "text": "x", **fields}, status=400)["error"]
    assert [e["text"] for e in store.get("TM-1").metadata["journal"]] == ["here"]


def test_comment_edit_and_delete_routes_change_an_own_comment(api, store):
    _create(api, "Item", project="TM")
    api("/api/comment", {"id": "TM-1", "kind": "comment", "text": "Question"})
    root = store.get("TM-1").metadata["journal"][-1]["id"]
    api("/api/comment", {"id": "TM-1", "reply_to": root, "text": "Answer"})
    revision = store.get("TM-1").metadata["revision"]

    answer = api("/api/comment/edit", {"id": "TM-1", "comment": root, "text": "Better question"})
    assert answer["ok"] is True and answer["row"]["id"] == "TM-1"
    entry = store.get("TM-1").metadata["journal"][0]
    assert (entry["text"], entry["edited"]) == ("Better question", True)
    again = api("/api/comment/edit", {"id": "TM-1", "comment": root, "text": "Better question"})
    assert again["ok"] is True and again["message"] == f"No change: comment {root} of TM-1 already has this text."
    answer = api("/api/comment/delete", {"id": "TM-1", "comment": root})
    assert answer["ok"] is True and answer["row"]["id"] == "TM-1"
    journal = store.get("TM-1").metadata["journal"]
    assert (journal[0]["text"], journal[0]["deleted"], journal[1]["text"]) == ("", True, "Answer")
    assert store.get("TM-1").metadata["revision"] == revision
    shown = api("/api/show/TM-1")
    assert "Question" not in json.dumps(shown) and "Better question" not in json.dumps(shown)
    assert [(a["field"], a["old"], a["new"], a["author"]) for a in store.activity("TM-1") if a["field"] == "comment"] == [
        ("comment", f"#{root}", "edited", "Vlad"), ("comment", f"#{root}", "deleted", "Vlad")]


def test_comment_edit_and_delete_routes_refuse_and_change_nothing(api, store):
    _create(api, "Item", project="TM")
    lifecycle.record(store, "TM-1", "decision", "Vlad", "Chose X.")
    lifecycle.record(store, "TM-1", "comment", "Alice", "Alice asks")
    lifecycle.record(store, "TM-1", "comment", "Vlad", "Gone")
    decision, foreign, gone = (e["id"] for e in store.get("TM-1").metadata["journal"])
    api("/api/comment/delete", {"id": "TM-1", "comment": gone})
    journal = store.get("TM-1").metadata["journal"]
    refused = [
        ({"comment": decision, "text": "x"}, "has the kind decision"),
        ({"comment": foreign, "text": "x"}, "belongs to Alice; only its owner can change it"),
        ({"comment": gone, "text": "x"}, f"comment {gone} is deleted"),
        ({"comment": 999999, "text": "x"}, "comment 999999 is not a comment of TM-1"),
        ({"comment": str(decision), "text": "x"}, "Select a comment ID"),
        ({"comment": True, "text": "x"}, "Select a comment ID"),
        ({"comment": foreign, "text": " "}, "Enter the comment text"),
        ({"comment": foreign}, "Enter the comment text"),
    ]
    for fields, message in refused:
        assert message in api("/api/comment/edit", {"id": "TM-1", **fields}, status=400)["error"]
        if "text" in fields and fields["text"] == "x":
            assert message in api("/api/comment/delete", {"id": "TM-1", **fields}, status=400)["error"]
    assert store.get("TM-1").metadata["journal"] == journal


# ---- /api/show and GET routing -----------------------------------------------


def test_show_adds_relations_close_gates_and_discard_state(seeded):
    tm10 = seeded("/api/show/TM-10")
    assert [a["id"] for a in tm10["ancestors"]] == ["TM-1", "TM-6"]
    assert tm10["ancestors"][1] == {"id": "TM-6", "type": "feat", "title": "Serve Taskman over HTTP with a remote backend"}
    assert [(d["id"], d["state"]) for d in tm10["depends_on"]] == [("TM-8", "blocked"), ("TM-9", "blocked")]
    assert (tm10["row"]["id"], tm10["row"]["depth"], tm10["row"]["blockers"]) == ("TM-10", 2, ["TM-8", "TM-9"])
    assert [d["id"] for d in seeded("/api/show/TM-7")["dependents"]] == ["TM-8", "TM-9"]
    tm11 = seeded("/api/show/TM-11")
    assert tm11["children"] == [{"id": "TM-12", "type": "task", "title": "Write the deploy document",
                                 "state": "draft", "assignee": None}]
    assert [d["id"] for d in tm11["depends_on"]] == ["TM-6"]
    res4 = seeded("/api/show/RES-4")
    gates = {gate["check"]: gate for gate in res4["close_gates"]}
    assert [g["ok"] for g in gates.values()] == [True, True, True, False, False]
    assert (gates["verification"]["status"], gates["summary"]["status"]) == ("fail", "missing")
    # The seed gives RES-4 a description before its review (its repository comes from RES-1): revision 1.
    assert res4["frontmatter"]["revision"] == 1
    assert gates["verification"]["detail"] == "Verification for rev 1: fail"
    tm1 = {gate["check"]: gate for gate in seeded("/api/show/TM-1")["close_gates"]}
    assert (tm1["children"]["ok"], tm1["children"]["detail"]) == (False, "Sub-items done (4/11)")
    assert seeded("/api/show/TM-2")["close_gates"] is None
    assert (seeded("/api/show/TM-7")["can_discard"], seeded("/api/show/TM-7")["discard_blocked_reason"]) == (
        False, "not a draft")
    assert (seeded("/api/show/TM-13")["can_discard"], seeded("/api/show/TM-13")["discard_blocked_reason"]) == (
        True, None)
    # The existing record stays for the timeline.
    assert seeded("/api/show/RES-4")["frontmatter"]["journal"][-1]["result"] == "fail"


def test_show_names_why_a_draft_cannot_be_discarded(api):
    parent = _create(api, "Parent", type="feat", project="TM")
    _create(api, "Child", parent=parent)
    other = _create(api, "Other", project="TM")
    assert api(f"/api/show/{parent}")["discard_blocked_reason"] == "has 1 child"
    lifecycle.set_dependencies(api.store, other, ["TM-2"])
    assert api("/api/show/TM-2")["discard_blocked_reason"] == "TM-3 depends on it"


def test_get_errors_are_json_and_item_paths_serve_the_page(seeded, monkeypatch):
    assert seeded("/api/show/RES-99", status=404) == {"error": "item not found: RES-99"}
    assert "Not found" in seeded("/api/nothing", status=404)["error"]["message"]
    assert "Not found" in seeded("/tm-7", status=404)["error"]["message"]
    for path in ("/", "/TM-7", "/RES-99", "/?item=TM-7&view=done"):
        status, content_type, text = seeded.raw(path)
        assert (status, content_type) == (200, "text/html; charset=utf-8")
        assert 'id="preview"' in text
    monkeypatch.setattr(ui, "show", lambda *args: 1 / 0)
    assert seeded("/api/show/TM-7", status=500) == {"error": "The Taskman server failed."}


# ---- /api/edit -----------------------------------------------------------------


def test_edit_with_a_stale_base_returns_409_and_changes_nothing(api, store, sql_settings):
    key = _create(api, "Item", project="TM")
    agent = open_sql_store(sql_settings, actor="Codex")
    try:
        lifecycle.edit(agent, key, "Their title", "Their body", "Agent refined it")
    finally:
        agent.close()
    before = store.get(key)
    conflict = api("/api/edit", {"id": key, "title": "Mine", "body": "My body", "reason": "Mine",
                                 "base_title": "Item", "base_body": "Body"}, status=409)
    assert "changed by Codex" in conflict["error"]
    assert {k: conflict["current"][k] for k in ("title", "body", "actor")} == {
        "title": "Their title", "body": "Their body", "actor": "Codex"}
    assert conflict["current"]["changed_at"]
    assert store.get(key) == before
    saved = api("/api/edit", {"id": key, "title": "Mine", "body": "My body", "reason": "Mine",
                              "base_title": "Their title", "base_body": "Their body"})
    assert (saved["ok"], saved["row"]["title"]) == (True, "Mine")


def test_edit_after_a_child_change_is_not_a_conflict(api, store):
    parent = _create(api, "Parent", type="feat", project="TM")
    child = _create(api, "Child", parent=parent)
    opened = api(f"/api/show/{parent}")
    lifecycle.record(store, child, "decision", "Codex", "Changed the child.")  # bumps the parent revision
    assert store.get(parent).metadata["revision"] > opened["frontmatter"]["revision"]
    api("/api/edit", {"id": parent, "title": "Parent v2", "body": "Body", "reason": "Rename",
                      "base_title": opened["frontmatter"]["title"], "base_body": opened["body"]})
    assert store.get(parent).title == "Parent v2"


def test_edit_journals_the_store_actor_and_allows_title_only_drafts(api, store):
    key = _create(api, "Draft", project="TM")
    api("/api/edit", {"id": key, "title": "Draft", "body": "", "reason": "Title only"})
    item = store.get(key)
    assert (item.body, item.metadata["journal"][-1]["actor"]) == ("", "Vlad")
    ready.finalize(store, key)
    error = api("/api/edit", {"id": key, "title": "Draft", "body": " ", "reason": "Empty"}, status=400)["error"]
    assert "must not be empty" in error
    assert api("/api/edit", {"id": key, "title": "Draft", "body": "B", "reason": ""})["ok"]
    decisions = [e for e in store.get(key).metadata["journal"] if e["kind"] == "decision"]
    assert (store.get(key).body, decisions[-1]["text"]) == ("B", "Title only")
    assert "not found" in api("/api/edit", {"id": "TM-99", "title": "T", "body": "B", "reason": "R",
                                            "base_title": "T"}, status=400)["error"]


def test_edit_without_a_body_keeps_the_description(api, store):
    key = _create(api, "Item", project="TM")
    ready.finalize(store, key)
    saved = api("/api/edit", {"id": key, "title": "Renamed", "reason": "Rename only"})
    assert (saved["ok"], saved["row"]["title"], store.get(key).body) == (True, "Renamed", "Body")
    error = api("/api/edit", {"id": key, "title": "Renamed", "body": "", "reason": "Clear"}, status=400)["error"]
    assert "must not be empty" in error and store.get(key).body == "Body"


def test_lifecycle_edit_records_the_store_actor(store):
    with store.lock():
        key = lifecycle.create(store, "Item", "task", None, "Body", project="TM").id
    edited = lifecycle.edit(store, key, "Renamed", "Body", "Clarify")
    assert edited.metadata["journal"][-1]["actor"] == store.actor == "Vlad"


# ---- /api/move -----------------------------------------------------------------


def test_move_changes_the_status_and_returns_the_row(api, store):
    key = _create(api, "Item", project="TM")
    ready.finalize(store, key)
    result = api("/api/move", {"id": key, "status": "active"})
    assert (result["ok"], result["row"]["status"], result["row"]["state"]) == (True, "active", "active")
    assert api("/api/move", {"id": key, "status": "active"})["message"] == f"No change: {key} already in active."
    assert api("/api/move", {"id": key, "status": "backlog"})["row"]["status"] == "backlog"
    lifecycle.record(store, key, "summary", "Codex", "Done.")
    lifecycle.record(store, key, "verification", "Codex", "Passed.", "pass")
    assert api("/api/move", {"id": key, "status": "done"})["row"]["status"] == "done"
    assert "immutable" in api("/api/move", {"id": key, "status": "active"}, status=400)["error"]


def test_move_reports_the_lifecycle_refusal_and_changes_nothing(api, store):
    key = _create(api, "Draft", project="TM")
    before = store.get(key)
    assert "finalize" in api("/api/move", {"id": key, "status": "active"}, status=400)["error"]
    assert "Not finalized" in api("/api/move", {"id": key, "status": "done"}, status=400)["error"]
    assert "Choose the status" in api("/api/move", {"id": key, "status": "closed"}, status=400)["error"]
    assert "not found" in api("/api/move", {"id": "TM-99", "status": "active"}, status=400)["error"]
    assert store.get(key) == before


# ---- /api/fields ---------------------------------------------------------------


def test_fields_set_assignee_and_labels_together(api, store):
    key = _create(api, "Item", project="TM")
    result = api("/api/fields", {"id": key, "assignee": "Codex", "labels": ["db", "ui"]})
    assert (result["row"]["assignee"], result["row"]["labels"]) == ("Codex", ["db", "ui"])
    api("/api/fields", {"id": key, "assignee": "Codex", "labels": ["db"]})
    api("/api/fields", {"id": key, "assignee": "", "labels": ["db"]})
    item = store.get(key)
    assert (item.metadata["assignee"], item.metadata["labels"]) == (None, ["db"])
    assert [a["field"] for a in store.activity(key)] == ["created", "labels", "assignee", "labels", "assignee"]


def test_fields_are_atomic_and_validated(api, store):
    key = _create(api, "Item", project="TM")
    before = store.get(key)
    assert "label" in api("/api/fields", {"id": key, "assignee": "bob", "labels": ["Bad Label"]}, status=400)["error"]
    assert "1-100" in api("/api/fields", {"id": key, "assignee": "x" * 101, "labels": ["ok"]}, status=400)["error"]
    assert "list" in api("/api/fields", {"id": key, "assignee": "bob", "labels": "db"}, status=400)["error"]
    assert "not found" in api("/api/fields", {"id": "TM-9", "assignee": "bob", "labels": []}, status=400)["error"]
    assert store.get(key) == before
    ready.finalize(store, key)
    lifecycle.record(store, key, "summary", "Codex", "Done.")
    lifecycle.record(store, key, "verification", "Codex", "Passed.", "pass")
    lifecycle.close(store, key)
    assert "immutable" in api("/api/fields", {"id": key, "assignee": "bob", "labels": []}, status=400)["error"]


# ---- /api/finalize and the item link ---------------------------------------------


def test_finalize_applies_the_definition_of_ready(api, store):
    key = _create(api, "Item", project="TM")
    gates = api(f"/api/show/{key}")["ready_gates"]
    assert [(g["check"], g["ok"]) for g in gates] == [("title", True), ("description", True), ("repositories", False),
                                                      ("review", False)]
    assert "cannot finalize" in api("/api/finalize", {"id": key}, status=400)["error"]
    lifecycle.set_repositories(store, key, ["github.com/o/r"])
    lifecycle.record(store, key, "review", "Codex", "The checklist passes.", "pass")
    result = api("/api/finalize", {"id": key})
    assert result["ok"] and result["row"]["draft"] is False
    shown = api(f"/api/show/{key}")
    assert shown["ready_gates"] is None and shown["frontmatter"]["draft"] is False
    assert api("/api/finalize", {"id": key})["message"].endswith("nothing to do.")
    assert "not found" in api("/api/finalize", {"id": "TM-99"}, status=400)["error"]


def test_the_link_holds_the_server_address_and_the_key():
    class Remote:
        url = "https://taskman.example.com"

    assert ui.item_link(Remote(), "TM-4") == "https://taskman.example.com/items/TM-4"
    assert ui.item_link(object(), "TM-4") == "TM-4"


def test_show_gives_the_link(api):
    key = _create(api, "Item", project="TM")
    assert api(f"/api/show/{key}")["link"] == f"{api.base}/items/{key}"


# ---- /api/pull_requests ------------------------------------------------------


def test_pull_requests_are_added_removed_and_shown_with_the_descendant_tree(api, store):
    pr1, pr2 = "https://github.com/o/r/pull/1", "https://gitlab.com/o/r/-/merge_requests/2"
    parent = _create(api, "Parent", project="TM")
    lifecycle.convert(store, parent, "feat")
    child = _create(api, "Child", parent=parent)
    revision = store.get(child).metadata["revision"]
    result = api("/api/pull_requests", {"id": child, "add": [pr1, pr2]})
    assert result["ok"] and result["row"]["id"] == child
    assert "unchanged" in api("/api/pull_requests", {"id": child, "add": [pr1]})["message"]
    assert store.get(child).metadata["revision"] == revision
    assert api(f"/api/show/{child}")["pull_requests"] == {
        "own": [{"url": pr1, "label": "o/r#1"}, {"url": pr2, "label": pr2}], "descendants": []}
    assert api(f"/api/show/{parent}")["pull_requests"] == {"own": [], "descendants": [
        {"id": child, "title": "Child", "type": "task", "parent_id": parent, "status": "backlog", "depth": 1,
         "pull_requests": [{"url": pr1, "label": "o/r#1"}, {"url": pr2, "label": pr2}]}]}
    # A change through the store, as from the CLI, shows in the UI.
    lifecycle.link_pull_requests(store, child, [], [pr2])
    assert [link["url"] for link in api(f"/api/show/{child}")["pull_requests"]["own"]] == [pr1]
    api("/api/pull_requests", {"id": child, "remove": [pr1]})
    assert store.get(child).metadata["pull_requests"] == []


def test_pull_requests_are_validated(api, store):
    key = _create(api, "Item", project="TM")
    assert "https URL" in api("/api/pull_requests", {"id": key, "add": ["http://x.com/1"]}, status=400)["error"]
    assert "lists" in api("/api/pull_requests", {"id": key, "add": "https://x.com/1"}, status=400)["error"]
    assert "not found" in api("/api/pull_requests", {"id": "TM-9", "add": ["https://x.com/1"]}, status=400)["error"]
    assert store.get(key).metadata["pull_requests"] == []


# ---- /api/repositories -------------------------------------------------------


def test_repositories_save_normalized_and_show_what_a_child_inherits(api, store):
    parent = _create(api, "Parent", project="TM")
    lifecycle.convert(store, parent, "feat")
    child = _create(api, "Child", parent=parent)
    result = api("/api/repositories", {"id": parent, "repositories": ["git@github.com:o/r.git", "github.com/o/s"]})
    assert result["ok"] and result["row"]["id"] == parent
    assert api(f"/api/show/{parent}")["frontmatter"]["repositories"] == ["github.com/o/r", "github.com/o/s"]
    assert api(f"/api/show/{parent}")["inherited_repositories"] is None
    assert api(f"/api/show/{child}")["inherited_repositories"] == {"from": parent,
                                                                   "addresses": ["github.com/o/r", "github.com/o/s"]}
    assert api("/api/repositories", {"id": parent, "repositories": ["github.com/o/s", "github.com/o/r"]})["ok"]
    assert [a["field"] for a in store.activity(parent)].count("repositories") == 1


def test_repositories_are_validated(api, store):
    key = _create(api, "Item", project="TM")
    assert "remote address" in api("/api/repositories", {"id": key, "repositories": ["/tmp/repo"]}, status=400)["error"]
    assert "list" in api("/api/repositories", {"id": key, "repositories": "github.com/o/r"}, status=400)["error"]
    assert "not found" in api("/api/repositories", {"id": "TM-9", "repositories": []}, status=400)["error"]
    assert store.get(key).metadata["repositories"] == []


# ---- per-project order ------------------------------------------------------------


def test_top_level_order_is_kept_per_project(api, store):
    for title, project in (("T1", "TM"), ("R1", "RES"), ("T2", "TM"), ("R2", "RES"), ("T3", "TM")):
        _create(api, title, project=project)
    assert store.sibling_order() == {"root:TM": ["TM-1", "TM-2", "TM-3"], "root:RES": ["RES-1", "RES-2"]}
    assert api("/api/reorder", {"id": "RES-2", "position": 1})["order"] == ["RES-2", "RES-1"]
    # A move outside the project's top level is not a position it can take.
    assert "between 1 and 2" in api("/api/reorder", {"id": "RES-2", "position": 3}, status=400)["error"]
    assert api("/api/reorder", {"id": "TM-3", "position": 1})["order"] == ["TM-3", "TM-1", "TM-2"]
    rows = api.query()["rows"]
    assert [(row["id"], row["order"]) for row in rows] == [
        ("TM-3", 0), ("TM-1", 1), ("TM-2", 2), ("RES-2", 0), ("RES-1", 1)]
    assert store.sibling_order() == {"root:TM": ["TM-3", "TM-1", "TM-2"], "root:RES": ["RES-2", "RES-1"]}


# ---- lifecycle gates -------------------------------------------------------------


def _gate_fixtures(store):
    """Ten open items in distinct close states. Returns their keys."""
    def item(title, parent=None, final=True):
        key = lifecycle.create(store, title, "task" if parent else "feat", parent, "Body",
                               project=None if parent else "TM").id
        if final:
            ready.finalize(store, key)
        return key

    def evidence(key, *kinds, result="pass"):
        for kind in kinds:
            lifecycle.record(store, key, kind, "Codex", f"{kind}.", result if kind == "verification" else None)

    keys = []
    keys.append(item("Draft", final=False))
    evidence(keys[-1], "summary", "verification")
    keys.append(item("No evidence"))
    keys.append(item("Summary only"))
    evidence(keys[-1], "summary")
    keys.append(item("Verification only"))
    evidence(keys[-1], "verification")
    keys.append(item("Complete"))
    evidence(keys[-1], "summary", "verification")
    keys.append(item("Failed"))
    evidence(keys[-1], "summary", "verification", result="fail")
    keys.append(item("Stale"))
    evidence(keys[-1], "summary", "verification", "decision")
    keys.append(item("Blocked result"))
    evidence(keys[-1], "summary", "verification", result="blocked")
    keys.append(item("Waiting"))
    lifecycle.set_dependencies(store, keys[-1], [keys[1]])
    evidence(keys[-1], "summary", "verification")
    parent = item("Open child")
    child = item("Child of open", parent)
    evidence(parent, "summary", "verification")
    keys.append(parent)
    draft_parent = item("Draft parent", final=False)
    keys.append(item("Child of draft", draft_parent))
    evidence(keys[-1], "summary", "verification")
    assert child
    return keys


def test_close_gates_agree_with_close(store):
    keys = _gate_fixtures(store)
    outcomes = {}
    for key in keys:
        items = {item.id: item for item in store.items()}
        gates = lifecycle.close_gates(items[key], items)
        try:
            lifecycle.close(store, key)
            closed = True
        except lifecycle.LifecycleError:
            closed = False
        assert closed == all(gate["ok"] for gate in gates), (key, gates)
        outcomes[store.get(key).title] = [gate["check"] for gate in gates if not gate["ok"]]
    assert outcomes == {
        "Draft": ["finalized"], "No evidence": ["summary", "verification"], "Summary only": ["verification"],
        "Verification only": ["summary"], "Complete": [], "Failed": ["verification"],
        "Stale": ["summary", "verification"], "Blocked result": ["verification"], "Waiting": ["dependencies"],
        "Open child": ["children"], "Child of draft": ["finalized"]}


def test_close_gate_details_name_the_failing_items(store):
    keys = _gate_fixtures(store)
    items = {item.id: item for item in store.items()}
    by_title = {item.title: item for item in items.values()}

    def gates(title):
        return {g["check"]: g for g in lifecycle.close_gates(by_title[title], items)}

    assert gates("Waiting")["dependencies"] == {"check": "dependencies", "ok": False,
                                                "detail": f"Waiting on {keys[1]}", "refs": [keys[1]]}
    assert gates("Child of draft")["finalized"]["detail"] == f"Draft ancestor: {by_title['Draft parent'].id}"
    assert gates("Draft")["finalized"]["detail"] == "Not finalized (draft)"
    stale = gates("Stale")["verification"]
    revision = by_title["Stale"].metadata["revision"]
    assert (stale["status"], stale["detail"]) == ("stale", f"Verification for rev {revision}: stale at rev {revision - 1}")
    assert gates("Open child")["children"]["refs"] == [by_title["Child of open"].id]
    assert gates("Complete")["dependencies"]["detail"] == "No dependencies"


def test_discard_blocker_agrees_with_discard(store):
    with store.lock():
        feat = lifecycle.create(store, "Feature", "feat", None, project="TM").id
        child = lifecycle.create(store, "Child", "task", feat).id
        other = lifecycle.create(store, "Other", "task", None, project="TM").id
        final = lifecycle.create(store, "Final", "task", None, project="TM").id
    lifecycle.set_dependencies(store, other, [child])
    ready.finalize(store, final)
    for key in (feat, child, final, other):
        items = {item.id: item for item in store.items()}
        reason = lifecycle.discard_blocker(items[key], items)
        try:
            lifecycle.discard(store, key)
            discarded = True
        except lifecycle.LifecycleError:
            discarded = False
        assert discarded == (reason is None), (key, reason)
    assert store.get(other) is None and store.get(feat) is not None
