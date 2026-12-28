"""Lifecycle and HTTP acceptance with fresh clients sharing only persisted state."""
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from typer.testing import CliRunner

from taskman import lifecycle
from taskman.cli import app
from taskman.storage.sql_store import open_sql_store
from tests import sql_helpers
from tests.workspace_server import WorkspaceServer


def cli(*args, text=None, ok=True):
    r = CliRunner().invoke(app, list(args), input=text)
    if ok:
        assert r.exit_code == 0, r.output
    else:
        assert r.exit_code != 0, r.output
    return r.output


def new(title, kind="task", parent=None):
    args = ["task", "new", title, "--type", kind, "--body-file", "-", "--json"]
    args += ["--parent", parent] if parent else ["--project", "TM"]
    return json.loads(cli(*args, text=f"## Acceptance criteria\n{title} works locally.\n"))["id"]


def record(item, kind, text="Verified observable local behavior.", result=None, actor="Codex"):
    args = ["task", "comment", item, "--actor", actor, "--kind", kind, "--body-file", "-"]
    if result:
        args += ["--result", result]
    cli(*args, text=text)


def complete(item):
    record(item, "summary")
    record(item, "verification", result="pass", actor="Claude Code")
    cli("task", "done", item)


@contextmanager
def server(settings):
    store = open_sql_store(settings, actor="UI")
    http = WorkspaceServer(store)
    try:
        yield http
    finally:
        http.close()
        store.close()


def get(http, path):
    with urlopen(Request(http.base + path, headers=http.headers), timeout=3) as response:
        return json.load(response)


def post(http, path, data, header=True):
    headers = {k: v for k, v in http.headers.items() if header or k != "X-Taskman"}
    request = Request(http.base + path, json.dumps(data).encode(), headers=headers)
    with urlopen(request, timeout=3) as response:
        assert response.status == 201
        return json.load(response)


def test_ui_create_to_nested_plan_execution_and_fresh_agent_context(sqlite_env):
    with server(sqlite_env) as http:
        epic = post(http, "/api/items", {"title": "Local delivery", "type": "epic", "project": "TM", "body": "## Acceptance criteria\nA complete local workflow."})["id"]
        story = new("Story", "feat", epic)
        first = new("Implement", parent=story)
        second = new("Review", parent=story)
        cli("task", "edit", second, "--add-dependency", first)
        for item in (epic, story, first, second):
            sql_helpers.finalize(item)
        cli("task", "status", second, "active", ok=False)
        cli("task", "status", first, "active")
        record(first, "decision", "Reuse the existing public contract.")
        complete(first)
        cli("task", "status", second, "active")
        # Separate process: no CliRunner globals or conversation memory.
        result = subprocess.run([sys.executable, "-m", "taskman.cli", "task", "context", second],
                                env={**os.environ, "TASKMAN_BACKEND": "sqlite", "TASKMAN_DATABASE_URL": f"sqlite://{sqlite_env.sqlite_path}"}, capture_output=True, text=True, check=True)
        context = json.loads(result.stdout)
        assert [a["id"] for a in context["ancestors"]] == [story, epic]
        decisions = [e for e in context["dependencies"][0]["frontmatter"]["journal"] if e["kind"] == "decision"]
        assert decisions[0]["text"] == "Reuse the existing public contract."
        complete(second)
        complete(story)
        complete(epic)
        cli("project", "check")
        request = Request(http.base + "/api/query", json.dumps({"view": "done"}).encode(), headers=http.headers)
        with urlopen(request, timeout=3) as response:
            rows = json.load(response)["rows"]
        assert [(row["id"], row["depth"]) for row in rows] == [(epic, 0), (story, 1), (first, 2), (second, 2)]
        shown = get(http, "/api/show/" + second)["frontmatter"]
        assert shown["status"] == "done"
        assert shown["draft"] is False
        assert shown["depends_on"] == [first]
        assert shown["journal"][-1]["actor"] == "Claude Code for Vlad"


def test_close_requires_current_success_and_summary_and_cannot_be_bypassed(sqlite_env):
    item = new("Check me")
    cli("task", "done", item, ok=False)
    sql_helpers.finalize(item)
    record(item, "verification", result="pass")
    cli("task", "done", item, ok=False)  # no summary
    record(item, "summary")
    record(item, "verification", result="fail")
    cli("task", "status", item, "done", ok=False)
    record(item, "verification", result="pass")
    cli("task", "edit", item, "--body-file", "-", text="Changed acceptance criteria")
    cli("task", "done", item, ok=False)
    complete(item)
    frozen = json.loads(cli("task", "show", item, "--json"))
    for args in (("task", "status", item, "active"), ("task", "edit", item, "--type", "feat"),
                 ("task", "edit", item, "--body-file", "-"), ("task", "edit", item, "--add-label", "ui"),
                 ("task", "comment", item, "--kind", "progress", "--actor", "Codex", "--body-file", "-")):
        cli(*args, text="Must not modify a closed task.", ok=False)
    assert json.loads(cli("task", "show", item, "--json")) == frozen


def test_parent_evidence_becomes_stale_after_child_changes(sqlite_env):
    parent = new("Parent", "epic")
    child = new("Child", parent=parent)
    for item in (parent, child):
        sql_helpers.finalize(item)
    record(parent, "summary")
    record(parent, "verification", result="pass")
    complete(child)
    cli("task", "done", parent, ok=False)
    complete(parent)
    cli("task", "status", child, "active", ok=False)
    cli("task", "new", "Late child", "--parent", parent, ok=False)


def test_dependency_cycles_rejected_without_writes(sqlite_env):
    parent = new("Parent", "epic")
    a = new("A", parent=parent)
    b = new("B", parent=parent)
    cli("task", "edit", a, "--add-dependency", b)
    for dependency in (a, parent, "TM-99"):
        cli("task", "edit", b, "--add-dependency", dependency, ok=False)
    assert not json.loads(cli("task", "show", b, "--json"))["frontmatter"].get("depends_on")
    cli("task", "edit", a, "--remove-dependency", b)
    cli("project", "check")


def test_ready_respects_drafts_and_parent_dependencies(sqlite_env):
    dep = new("Dependency")
    parent = new("Parent", "epic")
    child = new("Child", parent=parent)
    assert json.loads(cli("task", "list", "--ready", "--json")) == []
    for item in (dep, parent, child):
        sql_helpers.finalize(item)
    cli("task", "edit", parent, "--add-dependency", dep)
    assert {i["id"] for i in json.loads(cli("task", "list", "--ready", "--json"))} == {dep}
    cli("task", "status", child, "active", ok=False)
    complete(dep)
    assert child in {i["id"] for i in json.loads(cli("task", "list", "--ready", "--json"))}


def test_discard_only_unreferenced_draft_leaves(sqlite_env):
    a, b = new("A"), new("B")
    cli("task", "edit", b, "--add-dependency", a)
    sql_helpers.finalize(a)
    store = open_sql_store(sqlite_env, actor="UI")
    try:
        for draft in (a,):
            with pytest.raises(lifecycle.LifecycleError):
                lifecycle.discard(store, draft)
        lifecycle.discard(store, b)
        assert store.get(b) is None
    finally:
        store.close()


def test_concurrent_ui_creation_unique_ids_and_invalid_requests(sqlite_env):
    with server(sqlite_env) as http:
        with ThreadPoolExecutor(max_workers=5) as pool:
            items = list(pool.map(lambda n: post(http, "/api/items", {"title": f"Task {n}", "project": "TM"}), range(8)))
        assert len({i["id"] for i in items}) == 8
        for data in ({"title": ""}, {"title": "Bad type", "type": "anything"}, {"title": "Missing parent", "parent": "TM-99"}):
            with pytest.raises(HTTPError) as err:
                post(http, "/api/items", data)
            assert err.value.code == 400
        with pytest.raises(HTTPError) as err:
            post(http, "/api/items", {"title": "Cross-origin write"}, header=False)
        assert err.value.code == 403
    cli("project", "check")


def test_type_conversion_invalidates_item_and_parent_evidence(sqlite_env):
    parent = new("Parent", "epic")
    item = new("Item", parent=parent)
    for value in (parent, item):
        sql_helpers.finalize(value)
        record(value, "summary")
        record(value, "verification", result="pass")
    before = json.loads(cli("task", "context", item))
    cli("task", "edit", item, "--type", "feat")
    after = json.loads(cli("task", "context", item))
    assert after["item"]["frontmatter"]["revision"] == before["item"]["frontmatter"].get("revision", 0) + 1
    assert after["ancestors"][0]["frontmatter"]["revision"] == before["ancestors"][0]["frontmatter"]["revision"] + 1
    cli("task", "done", item, ok=False)


def test_cannot_close_through_unfinished_parent_dependency(sqlite_env):
    dependency = new("Dependency")
    parent = new("Parent", "epic")
    child = new("Child", parent=parent)
    for item in (dependency, parent, child):
        sql_helpers.finalize(item)
    cli("task", "edit", parent, "--add-dependency", dependency)
    assert [v["id"] for v in json.loads(cli("task", "show", child, "--deps", "--json"))["waiting_on"]] == [dependency]
    record(child, "summary")
    record(child, "verification", result="pass")
    cli("task", "done", child, ok=False)
    complete(dependency)
    cli("task", "done", child)
