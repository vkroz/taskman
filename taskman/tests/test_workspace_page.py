"""Tests of the workspace page: rendering, and a smoke test of the server that hosts it."""
from __future__ import annotations

import json
import urllib.request

import pytest

from tests import sql_helpers as sql
from taskman.commands.ui import render_page
from taskman.storage.sql_store import open_sql_store
from tests.workspace_server import WorkspaceServer


@pytest.fixture
def store(sqlite_env):
    store = open_sql_store(sqlite_env, actor="pytest")
    yield store
    store.close()


def _new(title: str, item_type: str = "task") -> str:
    key = sql.new(title, item_type)
    sql.prepare(key)
    return key


# ---- rendering ----


def test_render_page_contains_required_sections(store) -> None:
    html = render_page()
    assert 'id="tree" role="treegrid"' in html
    assert 'aria-label="Work views"' in html
    assert 'id="search"' in html
    assert 'id="toolbar"' in html
    assert 'id="preview"' in html
    assert 'role="status"' in html and 'role="alert"' in html
    for removed in ('id="apply-filters"', 'id="hide-done"', "Apply filters", "Plan, follow through",
                    "Shared context. Work that moves forward.", "Changes stay in your local Taskman project.", "Pri."):
        assert removed not in html
    assert 'type="checkbox"' not in html and 'id="bulk"' not in html  # rows have no selection
    assert "cdn." not in html and "<link" not in html  # works offline
    assert ".innerHTML" not in html  # components use DOM APIs and textContent


def test_render_page_holds_no_item_data(store) -> None:
    """Item data arrives through JSON, never interpolated into the page."""
    _new("<script>alert(1)</script>")
    html = render_page()
    assert "<script>alert" not in html
    assert "alert(1)" not in html


# ---- server smoke ----


def test_server_smoke_serves_html(store) -> None:
    """Start the server on an ephemeral port, fetch /, assert 200 + section markers."""
    _new("Smoke Test Item")
    server = WorkspaceServer(store)
    try:
        request = urllib.request.Request(f"{server.base}/", headers=server.headers)
        with urllib.request.urlopen(request, timeout=3) as r:
            assert r.status == 200
            body = r.read().decode("utf-8")
        assert 'id="tree"' in body
        assert 'aria-label="Work views"' in body
        assert 'id="preview"' in body
    finally:
        server.close()


def test_server_api_show_returns_json(store) -> None:
    """The /api/show/<id> endpoint returns JSON with frontmatter + body."""
    item_id = _new("Api Test")
    server = WorkspaceServer(store)
    try:
        request = urllib.request.Request(f"{server.base}/api/show/{item_id}", headers=server.headers)
        with urllib.request.urlopen(request, timeout=3) as r:
            assert r.status == 200
            data = json.loads(r.read())
        assert "frontmatter" in data
        assert "body" in data
        assert data["frontmatter"]["title"] == "Api Test"
    finally:
        server.close()


def test_server_api_show_missing_returns_404(store) -> None:
    server = WorkspaceServer(store)
    try:
        try:
            urllib.request.urlopen(urllib.request.Request(f"{server.base}/api/show/TM-99", headers=server.headers), timeout=3)
            raised = False
        except urllib.error.HTTPError as e:
            assert e.code == 404
            raised = True
        assert raised
    finally:
        server.close()


def test_server_api_reorder_persists_and_rejects_invalid_position(store) -> None:
    from urllib.error import HTTPError

    ids = [_new(title) for title in ("A", "B", "C")]
    server = WorkspaceServer(store)

    def post(data):
        request = urllib.request.Request(
            f"{server.base}/api/reorder",
            data=json.dumps(data).encode(),
            headers=server.headers,
        )
        with urllib.request.urlopen(request) as response:
            return json.load(response)

    try:
        assert post({"id": ids[2], "position": 1})["order"] == [ids[2], ids[0], ids[1]]
        before = store.sibling_order()
        assert before["root:TM"] == [ids[2], ids[0], ids[1]]
        with pytest.raises(HTTPError) as error:
            post({"id": ids[0], "position": 99})
        assert error.value.code == 400
        assert store.sibling_order() == before
    finally:
        server.close()
