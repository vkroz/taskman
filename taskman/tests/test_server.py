"""The Taskman server: tokens, reads, operations and the errors it reports."""
from __future__ import annotations

import json
import os
import sqlite3
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest

from taskman.lifecycle import author_person
from taskman.server import MAX_REQUEST_BYTES, author_name
from taskman.storage.accounts import create_token, list_tokens, person_name_fault, revoke_token
from taskman.storage.store import StorageError


def call(server, method: str, path: str, payload=None, token: str | None = "", raw: bytes | None = None):
    """One request. Returns the status and the JSON answer. ``token=""`` sends the server's token."""
    body = raw if raw is not None else (None if payload is None else json.dumps(payload).encode())
    request = urllib.request.Request(server.url + path, data=body, method=method)
    token = server.token if token == "" else token
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def run(server, operation: str, arguments: dict, actor: str | None = None, token: str | None = ""):
    return call(server, "POST", f"/api/v1/operations/{operation}", {"actor": actor, "arguments": arguments}, token)


def create(server, title: str = "Task", **more) -> str:
    status, answer = run(server, "create", {"title": title, "item_type": "task", "parent_id": None,
                                            "project": "TM", **more})
    assert status == 200, answer
    return answer["item"]["id"]


# ---- tokens ---------------------------------------------------------------


def test_health_checks_need_no_token(server):
    assert call(server, "GET", "/healthz", token=None) == (200, {"ok": True})
    assert call(server, "GET", "/readyz", token=None) == (200, {"ok": True})


@pytest.mark.parametrize("token", [None, "tmn_wrong", "not-a-token"])
def test_a_call_without_a_valid_token_gets_401_and_changes_nothing(server, token):
    status, answer = call(server, "GET", "/api/v1/items", token=token)
    assert status == 401 and answer["error"]["kind"] == "token"
    status, answer = run(server, "create", {"title": "T", "item_type": "task", "parent_id": None, "project": "TM"},
                         token=token)
    assert status == 401
    assert server.store.items() == []


def test_a_revoked_token_fails_on_the_next_call(server):
    assert call(server, "GET", "/api/v1/items")[0] == 200
    assert revoke_token(server.store, server.token_id) is True
    assert call(server, "GET", "/api/v1/items")[0] == 401
    assert revoke_token(server.store, server.token_id) is False


def test_an_expired_token_is_refused(server):
    token_id, token = create_token(server.store, "Vlad", days=1)
    assert call(server, "GET", "/api/v1/items", token=token)[0] == 200
    past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    server.store.conn.execute("UPDATE tokens SET expires_at = ? WHERE id = ?", (past, token_id))
    assert call(server, "GET", "/api/v1/items", token=token)[0] == 401


def test_the_database_keeps_no_token_text(server):
    rows = server.store.conn.execute("SELECT token_hash, label FROM tokens").fetchall()
    assert rows and all(server.token not in str(row) for row in rows)
    assert all("token_hash" not in row and server.token not in str(row) for row in list_tokens(server.store))


def test_a_token_use_is_recorded(server):
    call(server, "GET", "/api/v1/items")
    assert list_tokens(server.store)[0]["last_used_at"]


# ---- a person's own tokens ------------------------------------------------


def test_a_person_lists_only_their_own_tokens_without_values(server):
    second_id, second = create_token(server.store, "Vlad", "laptop", days=90)
    other_id, other = create_token(server.store, "Ada", "build-vm", days=90)
    status, answer = call(server, "GET", "/api/v1/tokens")
    assert status == 200
    assert [row["id"] for row in answer["tokens"]] == [server.token_id, second_id]
    assert set(answer["tokens"][1]) == {"id", "label", "kind", "created_at", "expires_at", "last_used_at", "revoked_at"}
    assert answer["tokens"][1]["kind"] == "personal_access_token"
    assert answer["tokens"][1]["label"] == "laptop" and answer["tokens"][1]["revoked_at"] is None
    assert answer["tokens"][0]["last_used_at"] and answer["tokens"][0]["expires_at"] is None
    text = json.dumps(answer)
    hashes = [row[0] for row in server.store.conn.execute("SELECT token_hash FROM tokens").fetchall()]
    for secret in [server.token, second, other, *hashes]:
        assert secret not in text
    assert "Ada" not in text and "build-vm" not in text
    assert [row["id"] for row in call(server, "GET", "/api/v1/tokens", token=other)[1]["tokens"]] == [other_id]
    assert call(server, "GET", "/api/v1/tokens", token=None)[0] == 401


def test_a_person_revokes_an_own_token_and_it_stops_working_at_once(server):
    second_id, second = create_token(server.store, "Vlad", "laptop", days=90)
    assert call(server, "GET", "/api/v1/whoami", token=second)[0] == 200
    assert call(server, "POST", f"/api/v1/tokens/{second_id}/revoke", {}) == (200, {"revoked": second_id})
    assert call(server, "GET", "/api/v1/whoami", token=second)[0] == 401
    revoked = call(server, "GET", "/api/v1/tokens")[1]["tokens"][1]
    assert revoked["id"] == second_id and revoked["revoked_at"]
    status, answer = call(server, "POST", f"/api/v1/tokens/{second_id}/revoke", {})
    assert status == 404 and answer["error"]["message"] == f"no active token of yours has the ID {second_id}"


def test_a_person_revokes_the_token_in_use_and_the_next_request_is_refused(server):
    assert call(server, "POST", f"/api/v1/tokens/{server.token_id}/revoke", {})[0] == 200
    status, answer = call(server, "GET", "/api/v1/items")
    assert status == 401 and answer["error"]["kind"] == "token"


def test_nobody_revokes_the_token_of_another_person(server):
    other_id, other = create_token(server.store, "Ada", days=90)
    status, answer = call(server, "POST", f"/api/v1/tokens/{other_id}/revoke", {})
    unknown = call(server, "POST", "/api/v1/tokens/999999/revoke", {})
    # Another person's token and a token that does not exist get the same answer.
    assert (status, answer["error"]["message"]) == (404, f"no active token of yours has the ID {other_id}")
    assert unknown[0] == 404 and unknown[1]["error"]["message"] == "no active token of yours has the ID 999999"
    assert call(server, "GET", "/api/v1/whoami", token=other)[1]["person"] == "Ada"
    assert list_tokens(server.store, "Ada")[0]["revoked_at"] is None
    assert call(server, "POST", f"/api/v1/tokens/{other_id}/revoke", {}, token=None)[0] == 401
    assert call(server, "POST", f"/api/v1/tokens/{other_id}/revoke", {}, token="tmn_wrong")[0] == 401
    assert call(server, "POST", "/api/v1/tokens/x/revoke", {})[0] == 404


def test_a_person_creates_a_personal_access_token_that_expires_after_90_days(server):
    status, answer = call(server, "POST", "/api/v1/tokens", {"name": "  build-vm  "})
    assert status == 200
    token = answer.pop("token")
    assert token.startswith("tmn_")
    assert (answer["label"], answer["kind"], answer["revoked_at"]) == ("build-vm", "personal_access_token", None)
    life = datetime.fromisoformat(answer["expires_at"]) - datetime.fromisoformat(answer["created_at"])
    assert life == timedelta(days=90)
    # The new token stands for the caller, and the list never gives its value again.
    assert call(server, "GET", "/api/v1/whoami", token=token)[1]["person"] == "Vlad"
    listed = call(server, "GET", "/api/v1/tokens")[1]["tokens"]
    assert listed[-1] | {"last_used_at": None} == answer and listed[-1]["last_used_at"] and token not in json.dumps(listed)


@pytest.mark.parametrize("payload", [{}, {"name": ""}, {"name": "   "}, {"name": "x" * 61}, {"name": 7}])
def test_a_token_needs_a_name_of_1_to_60_characters(server, payload):
    status, answer = call(server, "POST", "/api/v1/tokens", payload)
    assert status == 400 and answer["error"]["message"] == "a token name has 1 to 60 characters"
    assert [row["id"] for row in list_tokens(server.store)] == [server.token_id]


def test_a_token_is_created_only_with_a_valid_token(server):
    for token in (None, "tmn_wrong"):
        assert call(server, "POST", "/api/v1/tokens", {"name": "x"}, token=token)[0] == 401
    revoke_token(server.store, server.token_id)
    assert call(server, "POST", "/api/v1/tokens", {"name": "x"})[0] == 401
    assert [row["id"] for row in list_tokens(server.store)] == [server.token_id]


# ---- administrators ---------------------------------------------------------


@pytest.fixture
def admin_server(sqlite_db, monkeypatch):
    """A server whose administrators are Vlad and ops, written with other case and spaces. Ada is no administrator."""
    from tests.conftest import RunningServer

    monkeypatch.setenv("TASKMAN_ADMINS", "  VLAD , Ops@Example.com,")
    running = RunningServer(sqlite_db)
    running.ada_id, running.ada = create_token(running.store, "Ada", "build-vm", days=90)
    yield running
    running.stop()


def _tokens_and_people(store):
    """The tokens, without the time of their last use, and the persons."""
    tokens = [row | {"last_used_at": None} for row in list_tokens(store)]
    return tokens, store.conn.execute("SELECT name FROM persons ORDER BY name").fetchall()


def test_an_administrator_lists_each_person_and_each_token_without_secrets(admin_server):
    create_token(admin_server.store, "ops@example.com")  # then revoked: a person can have only revoked tokens
    revoke_token(admin_server.store, list_tokens(admin_server.store, "ops@example.com")[0]["id"])
    admin_server.store.conn.execute("INSERT INTO persons (name, created_at) VALUES ('Bo', '2026-12-01T00:00:00+00:00')")
    status, answer = call(admin_server, "GET", "/api/v1/admin/tokens")
    assert status == 200
    people = {entry["person"]: entry["tokens"] for entry in answer["people"]}
    assert set(people) == {"Ada", "Bo", "Vlad", "ops@example.com"}
    assert people["Bo"] == []
    assert [row["id"] for row in people["Vlad"]] == [admin_server.token_id]
    assert [row["label"] for row in people["Ada"]] == ["build-vm"]
    assert people["ops@example.com"][0]["revoked_at"]
    assert set(people["Ada"][0]) == {"id", "label", "kind", "created_at", "expires_at", "last_used_at", "revoked_at"}
    text = json.dumps(answer)
    hashes = [row[0] for row in admin_server.store.conn.execute("SELECT token_hash FROM tokens").fetchall()]
    for secret in [admin_server.token, admin_server.ada, *hashes]:
        assert secret not in text


def test_an_administrator_issues_a_90_day_token_that_works_at_once_and_is_shown_one_time(admin_server):
    status, answer = call(admin_server, "POST", "/api/v1/admin/tokens", {"person": " Ada ", "label": "ci"})
    assert status == 200
    token = answer.pop("token")
    assert (answer["person"], answer["label"], answer["kind"]) == ("Ada", "ci", "personal_access_token")
    life = datetime.fromisoformat(answer["expires_at"]) - datetime.fromisoformat(answer["created_at"])
    assert life == timedelta(days=90)
    assert call(admin_server, "GET", "/api/v1/whoami", token=token)[1]["person"] == "Ada"
    # Ada sees it on her own list, and no list shows its value again.
    assert answer["id"] in [row["id"] for row in call(admin_server, "GET", "/api/v1/tokens", token=token)[1]["tokens"]]
    assert token not in json.dumps(call(admin_server, "GET", "/api/v1/admin/tokens")[1])


def test_an_administrator_issues_a_token_for_a_new_name_and_adds_the_person(admin_server):
    status, answer = call(admin_server, "POST", "/api/v1/admin/tokens", {"person": "ben@example.com"})
    assert status == 200 and answer["label"] == "" and answer["person"] == "ben@example.com"
    assert call(admin_server, "GET", "/api/v1/whoami", token=answer["token"])[1]["person"] == "ben@example.com"
    people = [entry["person"] for entry in call(admin_server, "GET", "/api/v1/admin/tokens")[1]["people"]]
    assert "ben@example.com" in people


@pytest.mark.parametrize("payload, message", [
    ({}, "a person name has 1 to 60 characters"),
    ({"person": "  "}, "a person name has 1 to 60 characters"),
    ({"person": "x" * 61}, "a person name has 1 to 60 characters"),
    ({"person": 7}, "a person name has 1 to 60 characters"),
    ({"person": "Ada", "label": "x" * 61}, "a token label has 0 to 60 characters"),
    ({"person": "Ada", "label": 7}, "a token label has 0 to 60 characters"),
])
def test_an_issued_token_needs_a_valid_person_and_label(admin_server, payload, message):
    before = _tokens_and_people(admin_server.store)
    status, answer = call(admin_server, "POST", "/api/v1/admin/tokens", payload)
    assert (status, answer["error"]["message"]) == (400, message)
    assert _tokens_and_people(admin_server.store) == before


def test_an_administrator_revokes_any_token_and_it_is_refused_at_once(admin_server):
    _, session = create_token(admin_server.store, "Ada", "browser", 30, "browser_session")
    session_id = list_tokens(admin_server.store, "Ada")[-1]["id"]
    for token_id, token in ((admin_server.ada_id, admin_server.ada), (session_id, session)):
        assert call(admin_server, "GET", "/api/v1/whoami", token=token)[0] == 200
        assert call(admin_server, "POST", f"/api/v1/admin/tokens/{token_id}/revoke", {}) == (200, {"revoked": token_id})
        assert call(admin_server, "GET", "/api/v1/whoami", token=token)[0] == 401
    revoked_at = list_tokens(admin_server.store, "Ada")[0]["revoked_at"]
    for token_id in (admin_server.ada_id, 999999):
        status, answer = call(admin_server, "POST", f"/api/v1/admin/tokens/{token_id}/revoke", {})
        assert (status, answer["error"]["message"]) == (404, f"no active token has the ID {token_id}")
    assert list_tokens(admin_server.store, "Ada")[0]["revoked_at"] == revoked_at


def _admin_calls(server, token_id):
    return [
        call(server, "GET", "/api/v1/admin/tokens", token=server.caller),
        call(server, "POST", "/api/v1/admin/tokens", {"person": "Eve"}, token=server.caller),
        call(server, "POST", f"/api/v1/admin/tokens/{token_id}/revoke", {}, token=server.caller),
    ]


def test_a_person_who_is_no_administrator_gets_403_and_changes_nothing(admin_server):
    admin_server.caller = admin_server.ada
    before = _tokens_and_people(admin_server.store)
    for status, answer in _admin_calls(admin_server, admin_server.token_id):
        assert status == 403
        assert answer["error"] == {"kind": "authorization",
                                   "message": "Only an administrator can manage the tokens of other people."}
    assert _tokens_and_people(admin_server.store) == before
    assert call(admin_server, "GET", "/api/v1/whoami")[0] == 200


@pytest.mark.parametrize("caller", [None, "tmn_wrong"])
def test_an_administrator_function_without_a_valid_token_gets_401(admin_server, caller):
    admin_server.caller = caller
    before = _tokens_and_people(admin_server.store)
    assert [status for status, _ in _admin_calls(admin_server, admin_server.ada_id)] == [401, 401, 401]
    assert _tokens_and_people(admin_server.store) == before


@pytest.mark.parametrize("value", [None, "", " , "])
def test_without_administrators_each_administrator_function_gets_403(sqlite_db, monkeypatch, value):
    from tests.conftest import RunningServer

    if value is not None:
        monkeypatch.setenv("TASKMAN_ADMINS", value)
    running = RunningServer(sqlite_db)
    try:
        running.caller = running.token
        other_id, _ = create_token(running.store, "Ada", days=90)
        before = _tokens_and_people(running.store)
        assert [status for status, _ in _admin_calls(running, other_id)] == [403, 403, 403]
        assert _tokens_and_people(running.store) == before
        assert call(running, "GET", "/api/v1/whoami")[1]["admin"] is False
    finally:
        running.stop()


def test_whoami_tells_whether_the_person_is_an_administrator(admin_server):
    assert call(admin_server, "GET", "/api/v1/whoami")[1]["admin"] is True
    assert call(admin_server, "GET", "/api/v1/whoami", token=admin_server.ada)[1]["admin"] is False
    # The list matches the name without case and spaces: "Ops@Example.com" names ops@example.com.
    _, ops = create_token(admin_server.store, "ops@example.com")
    assert call(admin_server, "GET", "/api/v1/whoami", token=ops)[1]["admin"] is True


def test_the_administrator_list_ignores_case_and_spaces():
    from taskman.login import admin_names

    assert admin_names({"TASKMAN_ADMINS": " Ana@Example.com ,ben, ,"}) == {"ana@example.com", "ben"}
    assert admin_names({}) == frozenset() and admin_names({"TASKMAN_ADMINS": " "}) == frozenset()


# ---- reads ----------------------------------------------------------------


def test_reads_return_items_order_projects_document_and_activity(server):
    key = create(server, "First")
    assert [item["id"] for item in call(server, "GET", "/api/v1/items")[1]["items"]] == [key]
    assert call(server, "GET", f"/api/v1/items/{key}")[1]["item"]["metadata"]["title"] == "First"
    assert call(server, "GET", "/api/v1/order")[1]["order"] == {"root:TM": [key]}
    assert call(server, "GET", "/api/v1/projects")[1]["projects"] == [{"key": "TM", "name": "TM"}]
    assert "title: First" in call(server, "GET", f"/api/v1/items/{key}/document")[1]["document"]
    assert call(server, "GET", f"/api/v1/items/{key}/activity")[1]["activity"][0]["field"] == "created"


def test_whoami_names_the_person_and_the_kind_of_the_token(server):
    assert call(server, "GET", "/api/v1/whoami") == (
        200, {"person": "Vlad", "admin": False, "token": {"id": server.token_id, "kind": "personal_access_token"}})
    machine_id, machine = create_token(server.store, "Vlad", "laptop", kind="machine_login")
    assert call(server, "GET", "/api/v1/whoami", token=machine)[1]["token"] == {"id": machine_id, "kind": "machine_login"}
    assert call(server, "GET", "/api/v1/whoami", token=None)[0] == 401


def test_reads_of_unknown_things(server):
    assert call(server, "GET", "/api/v1/items/TM-9") == (200, {"item": None})
    assert call(server, "GET", "/api/v1/items/TM-9/document")[0] == 404
    assert call(server, "GET", "/api/v1/nothing")[0] == 404
    assert call(server, "GET", "/elsewhere", token=None)[0] == 404


# ---- operations -----------------------------------------------------------


def test_the_person_of_the_token_is_the_author(server):
    key = create(server)
    assert server.store.get(key).metadata["created_by"] == "Vlad"
    run(server, "assign", {"item_id": key, "assignee": "codex"}, actor="claude")
    assert server.store.activity(key)[-1]["author"] == "claude for Vlad"


def test_a_comment_cannot_name_another_person_as_author(server):
    key = create(server)
    status, answer = run(server, "record", {"item_id": key, "kind": "decision", "actor": "Someone Else",
                                            "text": "Chose X."})
    assert status == 200
    assert answer["item"]["metadata"]["journal"][0]["actor"] == "Someone Else for Vlad"
    run(server, "record", {"item_id": key, "kind": "decision", "actor": "Vlad", "text": "Chose Y."})
    assert server.store.get(key).metadata["journal"][1]["actor"] == "Vlad"


def test_an_actor_name_has_a_length_limit(server):
    key = create(server)
    status, answer = run(server, "assign", {"item_id": key, "assignee": "codex"}, actor="a" * 36)
    assert status == 400 and "actor name" in answer["error"]["message"]


def test_a_rule_error_is_reported_and_changes_nothing(server):
    key = create(server)
    before = server.store.items()
    status, answer = run(server, "close", {"item_id": key})
    assert status == 422 and answer["error"]["kind"] == "lifecycle" and "usage" not in answer["error"]
    status, answer = run(server, "change", {"item_id": key, "title": " "})
    assert status == 422 and answer["error"]["usage"] is True
    status, answer = run(server, "create", {"title": "Child", "item_type": "task", "parent_id": key})
    assert status == 422 and "usage" not in answer["error"]
    assert server.store.items() == before


def test_a_request_for_the_current_state_is_no_change(server):
    key = create(server)
    run(server, "assign", {"item_id": key, "assignee": "codex"})
    status, answer = run(server, "assign", {"item_id": key, "assignee": "codex"})
    assert status == 200 and "No change" in answer["no_change"]


def test_an_edit_needs_no_reason(server):
    key = create(server)
    status, answer = run(server, "edit", {"item_id": key, "title": "Renamed", "body": None, "reason": ""})
    assert status == 200 and answer["item"]["metadata"]["title"] == "Renamed"
    assert not server.store.get(key).metadata.get("journal")


def test_a_change_of_several_parts_is_one_call(server):
    key = create(server)
    status, answer = run(server, "change", {"item_id": key, "title": "Renamed", "add_labels": ["ui"]}, actor="claude")
    assert status == 200 and answer["item"]["metadata"]["title"] == "Renamed"
    assert {entry["author"] for entry in server.store.activity(key)[-2:]} == {"claude for Vlad"}
    status, answer = run(server, "change", {"item_id": key, "title": "Renamed"})
    assert status == 200 and "No change" in answer["no_change"]
    status, answer = run(server, "change", {"item_id": key, "title": "Lost", "add_dependencies": ["TM-99"]})
    assert status == 422 and "not found" in answer["error"]["message"]
    assert server.store.get(key).title == "Renamed"
    status, answer = run(server, "change", {"item_id": key, "status": "done"})
    assert status == 400 and answer["error"]["message"] == "unknown argument: status"


def _discussion(server, key: str, text: str = "A question", actor: str = "", token: str | None = "") -> int:
    """A comment of kind comment. Without ``actor``, its author is the person of the token."""
    status, answer = run(server, "record", {"item_id": key, "kind": "comment", "actor": actor, "text": text},
                         token=token)
    assert status == 200, answer
    return answer["item"]["metadata"]["journal"][-1]["id"]


def test_the_owner_edits_a_comment_and_another_person_is_refused(server):
    key = create(server)
    own = _discussion(server, key)
    by_agent = _discussion(server, key, actor="claude")
    _, bob = create_token(server.store, "Bob")
    bobs = _discussion(server, key, "Bob asks", token=bob)
    assert [e["actor"] for e in server.store.get(key).metadata["journal"]] == ["Vlad", "claude for Vlad", "Bob"]

    status, answer = run(server, "edit_comment", {"item_id": key, "comment_id": own, "text": "Clearer"})
    assert status == 200, answer
    entry = answer["item"]["metadata"]["journal"][0]
    assert (entry["text"], entry["edited"]) == ("Clearer", True)
    change = server.store.activity(key)[-1]
    assert (change["field"], change["old"], change["new"], change["author"]) == ("comment", f"#{own}", "edited", "Vlad")
    # A comment that an agent added for Vlad is Vlad's, with or without an agent name.
    assert run(server, "edit_comment", {"item_id": key, "comment_id": by_agent, "text": "By Vlad"})[0] == 200
    status, _ = run(server, "delete_comment", {"item_id": key, "comment_id": by_agent}, actor="codex")
    assert status == 200 and server.store.activity(key)[-1]["author"] == "codex for Vlad"

    journal = server.store.get(key).metadata["journal"]
    for operation, arguments in (("edit_comment", {"text": "Mine now"}), ("delete_comment", {})):
        # Another person's token is refused, whatever actor name it gives.
        for actor in (None, "Vlad", "x for Vlad"):
            status, answer = run(server, operation, {"item_id": key, "comment_id": own, **arguments}, actor=actor,
                                 token=bob)
            assert status == 422, answer
            assert answer["error"]["message"] == f"comment {own} belongs to Vlad; only its owner can change it"
        status, answer = run(server, operation, {"item_id": key, "comment_id": bobs, **arguments})
        assert status == 422 and "belongs to Bob" in answer["error"]["message"]
    assert server.store.get(key).metadata["journal"] == journal


@pytest.mark.parametrize("name", ["Mallory for Vlad", "for Vlad", " for Vlad", "a for b for c"])
def test_a_person_name_that_reads_as_another_person_is_refused(admin_server, name):
    before = _tokens_and_people(admin_server.store)
    status, answer = call(admin_server, "POST", "/api/v1/admin/tokens", {"person": name}, admin_server.ada)
    assert status in (400, 403)
    status, answer = call(admin_server, "POST", "/api/v1/admin/tokens", {"person": name})
    assert (status, answer["error"]["message"]) == (
        400, 'a person name cannot contain " for " or start with "for "')
    with pytest.raises(StorageError, match="a person name cannot contain"):
        create_token(admin_server.store, name)
    assert _tokens_and_people(admin_server.store) == before


@pytest.mark.parametrize("person", ["Vlad", "Ford", "forVlad", "Mallory forVlad", "Vlad for", "a@for.example"])
@pytest.mark.parametrize("agent", ["claude", "x for Ada", "for", "a for", "for Ada", "Ada for"])
def test_the_stored_author_names_exactly_the_person_of_the_token(person, agent):
    assert person_name_fault(person) is None
    assert author_person(author_name(person, agent)) == person
    assert author_person(author_name(person, None)) == person


def _rename(server, old: str, new: str) -> None:
    """Give a person a name that an earlier Taskman accepted."""
    server.store.conn.execute("UPDATE persons SET name = ? WHERE name = ?", (new, old))


@pytest.mark.parametrize("name", ["Mallory for Vlad", "for Vlad"])
def test_an_earlier_token_of_such_a_person_is_refused_and_changes_no_comment(server, name):
    key = create(server)
    own = _discussion(server, key)
    _, token = create_token(server.store, "Mallory")
    _rename(server, "Mallory", name)
    journal = server.store.get(key).metadata["journal"]
    for operation, arguments in (("edit_comment", {"text": "hijacked"}), ("delete_comment", {})):
        for actor in (None, "x"):
            status, answer = run(server, operation, {"item_id": key, "comment_id": own, **arguments}, actor=actor,
                                 token=token)
            assert status == 403
            assert f"no longer accepts the person name '{name}'" in answer["error"]["message"]
            assert "Ask an administrator for a token with another name." in answer["error"]["message"]
    assert call(server, "GET", "/api/v1/whoami", token=token)[0] == 403
    assert server.store.get(key).metadata["journal"] == journal


def test_the_cli_names_the_cause_for_an_earlier_token_of_such_a_person(remote_env, monkeypatch):
    from tests.sql_helpers import run as cli

    key = create(remote_env)
    own = _discussion(remote_env, key)
    _, token = create_token(remote_env.store, "Mallory")
    _rename(remote_env, "Mallory", "Mallory for Vlad")
    monkeypatch.setenv("TASKMAN_TOKEN", token)
    error = cli("task", "comment", key, "--edit", own, "--body", "hijacked", code=1)
    assert "no longer accepts the person name 'Mallory for Vlad'" in error
    assert remote_env.store.get(key).metadata["journal"][0]["text"] == "A question"


def test_an_edit_with_the_same_text_changes_nothing(remote_env):
    from tests.sql_helpers import run as cli

    key = create(remote_env)
    own = _discussion(remote_env, key)
    before = remote_env.store.get(key).metadata["journal"], remote_env.store.activity(key)
    output = cli("task", "comment", key, "--edit", own, "--body", " A question \n")
    assert output.strip() == f"No change: comment {own} of {key} already has this text."
    assert (remote_env.store.get(key).metadata["journal"], remote_env.store.activity(key)) == before


def test_the_server_refuses_a_comment_change_by_kind_status_and_deletion(server):
    key = create(server)
    run(server, "record", {"item_id": key, "kind": "decision", "actor": "Vlad", "text": "Chose X."})
    decision = server.store.get(key).metadata["journal"][-1]["id"]
    comment = _discussion(server, key)
    for operation, arguments in (("edit_comment", {"text": "x"}), ("delete_comment", {})):
        status, answer = run(server, operation, {"item_id": key, "comment_id": decision, **arguments})
        assert status == 422 and "has the kind decision" in answer["error"]["message"]
    assert run(server, "delete_comment", {"item_id": key, "comment_id": comment})[0] == 200
    for operation, arguments in (("edit_comment", {"text": "x"}), ("delete_comment", {})):
        status, answer = run(server, operation, {"item_id": key, "comment_id": comment, **arguments})
        assert status == 422 and answer["error"]["message"] == f"comment {comment} is deleted"
    status, answer = run(server, "record", {"item_id": key, "kind": "comment", "actor": "Vlad", "text": "Late",
                                            "reply_to": comment})
    assert status == 422 and "is deleted and has no replies" in answer["error"]["message"]
    status, answer = run(server, "edit_comment", {"item_id": key, "comment_id": "1", "text": "x"})
    assert status == 400 and "comment_id" in answer["error"]["message"]

    done = create(server, "Done")
    closing = _discussion(server, done)
    server.store.actor = "Vlad"
    from tests import ready
    from taskman import lifecycle
    ready.finalize(server.store, done)
    for kind, result in (("summary", None), ("verification", "pass")):
        lifecycle.record(server.store, done, kind, "Vlad", kind, result)
    lifecycle.close(server.store, done)
    for operation, arguments in (("edit_comment", {"text": "x"}), ("delete_comment", {})):
        status, answer = run(server, operation, {"item_id": done, "comment_id": closing, **arguments})
        assert status == 422 and "closed items are immutable" in answer["error"]["message"]


def test_the_cli_edits_and_deletes_an_own_comment(remote_env):
    from tests.sql_helpers import run as cli

    key = create(remote_env)
    comment = _discussion(remote_env, key)
    revision = remote_env.store.get(key).metadata["revision"]
    assert cli("task", "comment", key, "--edit", comment, "--body", "Clearer").strip() == f"Edited comment {comment}: {key}"
    assert cli("task", "comment", key, "--edit", comment, "--body-file", "-", "--actor", "claude",
               input="From stdin").strip() == f"Edited comment {comment}: {key}"
    entry = remote_env.store.get(key).metadata["journal"][0]
    assert (entry["text"], entry["edited"]) == ("From stdin", True)
    assert remote_env.store.activity(key)[-1]["author"] == "claude for Vlad"
    assert cli("task", "comment", key, "--delete", comment).strip() == f"Deleted comment {comment}: {key}"
    entry = remote_env.store.get(key).metadata["journal"][0]
    assert (entry["text"], entry["deleted"]) == ("", True)
    assert remote_env.store.get(key).metadata["revision"] == revision
    history = [line for line in cli("task", "show", key, "--history").splitlines() if f"#{comment}" in line]
    assert ["edited" in line for line in history] == [True, True, False]
    assert ["deleted" in line for line in history] == [False, False, True]


@pytest.mark.parametrize("args, message", [
    (["--edit", "{id}", "--body", "x", "--kind", "comment"], "--edit takes no --kind"),
    (["--edit", "{id}", "--body", "x", "--kind", ""], "--edit takes no --kind"),
    (["--delete", "{id}", "--kind", "comment"], "--delete takes no --kind"),
    (["--edit", "{id}", "--body", "x", "--result", "pass"], "--edit takes no --result"),
    (["--delete", "{id}", "--result", "pass"], "--delete takes no --result"),
    (["--edit", "{id}", "--body", "x", "--reply-to", "{id}"], "--edit takes no --reply-to"),
    (["--delete", "{id}", "--reply-to", "{id}"], "--delete takes no --reply-to"),
    (["--edit", "{id}", "--delete", "{id}", "--body", "x"], "give --edit or --delete, not both"),
    (["--delete", "{id}", "--body", "x"], "--delete takes no --body or --body-file"),
    (["--delete", "{id}", "--body-file", "-"], "--delete takes no --body or --body-file"),
    (["--edit", "{id}"], "exactly one of --body and --body-file"),
    (["--edit", "{id}", "--body", "  "], "entry must not be empty"),
], ids=["edit-kind", "edit-empty-kind", "delete-kind", "edit-result", "delete-result", "edit-reply",
        "delete-reply", "both", "delete-body", "delete-body-file", "edit-no-text", "edit-empty"])
def test_the_cli_refuses_a_wrong_combination_of_comment_options(remote_env, args, message):
    from tests.sql_helpers import run as cli

    key = create(remote_env)
    comment = _discussion(remote_env, key)
    journal = remote_env.store.get(key).metadata["journal"]
    output = cli("task", "comment", key, *[a.replace("{id}", str(comment)) for a in args], input="x", code=2)
    assert message in " ".join(output.split()), output
    assert remote_env.store.get(key).metadata["journal"] == journal


def test_reorder_returns_the_new_order(server):
    first, second = create(server, "First"), create(server, "Second")
    assert run(server, "reorder_item", {"item_id": second, "position": 1}) == (200, {"order": [second, first]})
    status, answer = run(server, "reorder_item", {"item_id": second, "position": 9})
    assert status == 422 and answer["error"]["kind"] == "value"


def test_discard_returns_no_item(server):
    key = create(server)
    assert run(server, "discard", {"item_id": key}) == (200, {})
    assert server.store.items() == []


def test_record_passes_reply_to_through_the_operation_and_the_remote_store(server):
    from taskman import lifecycle
    from taskman.storage.remote import RemoteStore

    key = create(server)
    # A client without replies sends no reply_to.
    status, answer = run(server, "record", {"item_id": key, "kind": "comment", "actor": "Codex", "text": "Question"})
    assert status == 200, answer
    root = answer["item"]["metadata"]["journal"][-1]["id"]
    status, answer = run(server, "record", {"item_id": key, "kind": None, "actor": "Codex", "text": "Answer",
                                            "reply_to": root})
    assert status == 200, answer
    reply = answer["item"]["metadata"]["journal"][-1]
    assert (reply["kind"], reply["reply_to"]) == ("comment", root)
    assert run(server, "record", {"item_id": key, "kind": None, "actor": "Codex", "text": "x",
                                  "reply_to": "1"}) == (400, {"error": {"kind": "request", "message":
                                                                        "wrong type for argument: reply_to"}})
    remote = RemoteStore(server.url, server.token)
    item = lifecycle.record(remote, key, None, "Codex", "Again", reply_to=reply["id"])
    assert (item.metadata["journal"][-1]["kind"], item.metadata["journal"][-1]["reply_to"]) == ("comment", root)
    stored = server.store.get(key).metadata["journal"]
    assert [(e["text"], e.get("reply_to")) for e in stored] == [("Question", None), ("Answer", root), ("Again", root)]


@pytest.mark.parametrize(
    ("operation", "arguments", "message"),
    [
        ("close", {"item_id": "TM-1", "extra": 1}, "unknown argument: extra"),
        ("close", {}, "missing argument: item_id"),
        ("close", {"item_id": 5}, "wrong type for argument: item_id"),
        ("label", {"item_id": "TM-1", "add": ["ok", 5], "remove": []}, "wrong type for argument: add"),
        ("reorder_item", {"item_id": "TM-1", "position": True}, "wrong type for argument: position"),
        ("close", ["TM-1"], "arguments must be an object"),
    ],
)
def test_wrong_arguments_get_400(server, operation, arguments, message):
    status, answer = run(server, operation, arguments)
    assert status == 400 and answer["error"]["message"] == message


def test_unknown_operation_and_bad_bodies(server):
    assert run(server, "save", {})[0] == 404
    assert call(server, "POST", "/api/v1/items", {})[0] == 404
    assert call(server, "POST", "/api/v1/operations/close", raw=b"{not json")[0] == 400
    assert call(server, "POST", "/api/v1/operations/close", raw=b"[1]")[0] == 400
    assert call(server, "POST", "/api/v1/operations/close", raw=b"")[0] == 400


def test_a_request_over_the_size_limit_gets_413(server):
    status, _ = run(server, "create", {"title": "T", "item_type": "task", "parent_id": None, "project": "TM",
                                       "body": "x" * MAX_REQUEST_BYTES})
    assert status == 413
    assert server.store.items() == []


def test_a_failure_inside_the_server_gives_no_details(server, monkeypatch):
    monkeypatch.setattr(server.store, "items", lambda: 1 / 0)
    status, answer = call(server, "GET", "/api/v1/items")
    assert status == 500 and answer == {"error": {"kind": "server", "message": "The Taskman server failed."}}


def test_not_ready_when_the_database_fails(server, monkeypatch):
    monkeypatch.setattr(server.store, "projects", lambda: 1 / 0)
    assert call(server, "GET", "/readyz", token=None)[0] == 503
    assert call(server, "GET", "/healthz", token=None)[0] == 200


# ---- the log of a failure -------------------------------------------------


@pytest.fixture
def logging_server(sqlite_db):
    from tests.conftest import RunningServer

    running = RunningServer(sqlite_db, log=True)
    yield running
    running.stop()


def raiser(error: Exception):
    """A function that raises ``error`` for any arguments."""
    def fail(*args, **kwargs):
        raise error
    return fail


def test_a_failure_logs_the_request_and_the_traceback(logging_server, monkeypatch, capsys):
    monkeypatch.setattr(logging_server.store, "items", lambda: 1 / 0)
    status, answer = call(logging_server, "GET", "/api/v1/items?code=query-text")
    assert status == 500 and answer == {"error": {"kind": "server", "message": "The Taskman server failed."}}
    log = capsys.readouterr().err
    entry = log[:log.index('"GET ')]
    assert entry.startswith("GET /api/v1/items failed with 500: ZeroDivisionError (message not logged)\n"
                            "Traceback (most recent call last):\n")
    assert "in _read" in entry and "1 / 0" in entry and "query-text" not in entry


def test_a_failure_logs_no_token_and_no_request_body(logging_server, monkeypatch, capsys):
    """Also when the messages of the error and of its cause quote them."""
    quoted = f"Bearer {logging_server.token} Private title"

    def fail(*args, **kwargs):
        try:
            raise KeyError(quoted)
        except KeyError as exc:
            raise RuntimeError(quoted) from exc

    monkeypatch.setattr(logging_server.store, "create", fail)
    status, _ = run(logging_server, "create", {"title": "Private title", "item_type": "task", "parent_id": None,
                                               "project": "TM"})
    log = capsys.readouterr().err
    assert status == 500 and "KeyError (message not logged)" in log and "RuntimeError (message not logged)" in log
    assert logging_server.token not in log and "Private title" not in log and "Bearer" not in log


def test_a_database_failure_logs_its_message_without_secrets(logging_server, monkeypatch, capsys):
    error = sqlite3.OperationalError(
        f"no answer from postgresql://taskman:p@ss/word@db/taskman for {logging_server.token}\nDETAIL: row data")
    monkeypatch.setattr(logging_server.store, "items", raiser(error))
    assert call(logging_server, "GET", "/api/v1/items")[0] == 500
    log = capsys.readouterr().err
    assert "\nOperationalError: no answer from postgresql://***db/taskman for ***\n" in log
    assert logging_server.token not in log and "ss/word" not in log and "row data" not in log


def test_an_expected_refusal_logs_only_the_request_line(logging_server, capsys):
    assert call(logging_server, "GET", "/api/v1/items", token=None)[0] == 401
    assert call(logging_server, "GET", "/api/v1/nothing")[0] == 404
    assert run(logging_server, "create", {"title": "T", "item_type": "bug", "parent_id": None, "project": "TM"})[0] == 422
    log = capsys.readouterr().err
    assert len(log.splitlines()) == 3 and "Traceback" not in log and "failed with" not in log


def test_not_ready_logs_the_database_error_on_one_line(logging_server, monkeypatch, capsys):
    monkeypatch.setattr(logging_server.store, "projects", raiser(sqlite3.OperationalError("disk I/O error\nmore")))
    status, answer = call(logging_server, "GET", "/readyz", token=None)
    assert status == 503 and answer == {"error": {"kind": "server", "message": "The database is not reachable."}}
    lines = capsys.readouterr().err.splitlines()
    assert lines[0] == "GET /readyz failed with 503: OperationalError: disk I/O error"
    assert len(lines) == 2 and '"GET /readyz HTTP/1.1" 503' in lines[1]


def test_a_lost_postgres_database_logs_no_password(logging_server, monkeypatch, capsys):
    pytest.importorskip("psycopg")
    from taskman.storage import sql_store
    from taskman.storage.settings import StorageSettings
    from taskman.storage.sql import connect
    from tests.conftest import end_connection

    # Port 1 refuses the connection. The second address is not valid, and psycopg quotes a part of its password.
    monkeypatch.setattr(sql_store, "RETRY_DELAYS", ())
    for url in ("postgresql://taskman:hunter2@127.0.0.1:1/taskman", "postgresql://taskman:hunter2/x@127.0.0.1/taskman"):
        settings = StorageSettings("postgres", postgres={"url": url})
        monkeypatch.setattr(logging_server.store, "_reopen", lambda: connect(settings)[0])
        end_connection(logging_server.store)
        assert call(logging_server, "GET", "/readyz", token=None)[0] == 503
        assert call(logging_server, "GET", "/api/v1/items")[0] == 500
        log = capsys.readouterr().err
        for request in ("GET /readyz failed with 503", "GET /api/v1/items failed with 500"):
            assert f"{request}: StorageConfigError: Cannot open the Taskman database: " in log
        assert "hunter2" not in log


# ---- both SQL dialects ----------------------------------------------------


def test_the_server_works_over_each_database(sql_settings):
    """The same calls pass on SQLite and on Postgres; a caller cannot tell which one the server uses."""
    from taskman.storage.schema import upgrade
    from taskman.storage.sql import connect
    from tests.conftest import RunningServer

    conn, dialect = connect(sql_settings)
    try:
        upgrade(conn, dialect)
    finally:
        conn.close()
    running = RunningServer(sql_settings)
    try:
        key = create(running, "Task")
        assert call(running, "GET", f"/api/v1/items/{key}")[1]["item"]["metadata"]["created_by"] == "Vlad"
        assert call(running, "GET", "/api/v1/items", token="tmn_wrong")[0] == 401
        assert revoke_token(running.store, running.token_id) is True
        assert call(running, "GET", "/api/v1/items")[0] == 401
        assert [row["person"] for row in list_tokens(running.store)] == ["Vlad"]
    finally:
        running.stop()


def test_a_bugfix_is_created_and_takes_no_children(server):
    key = create(server, "Fix crash", item_type="bugfix")
    assert call(server, "GET", f"/api/v1/items/{key}")[1]["item"]["metadata"]["type"] == "bugfix"
    status, answer = run(server, "create", {"title": "Child", "item_type": "task", "parent_id": key})
    assert status == 422 and "bugfix = leaf invariant" in answer["error"]["message"]
    assert run(server, "convert", {"item_id": key, "target_type": "task"})[0] == 200
    assert run(server, "convert", {"item_id": key, "target_type": "bugfix"})[0] == 200


def test_an_unknown_type_is_a_rule_error(server):
    key = create(server)
    for operation, arguments in (("create", {"title": "Bug", "item_type": "bug", "parent_id": None, "project": "TM"}),
                                 ("convert", {"item_id": key, "target_type": "bug"})):
        status, answer = run(server, operation, arguments)
        assert status == 422 and answer["error"]["usage"] is True
        assert answer["error"]["message"] == "the type must be one of epic, feat, task, bugfix, got: 'bug'"
    assert [item.type for item in server.store.items()] == ["task"]

def test_the_server_reconnects_after_the_database_ends_its_connection(sql_settings):
    """After a database restart, /readyz, reads and writes work again in the same process."""
    from taskman.storage.schema import upgrade
    from taskman.storage.sql import connect
    from tests.conftest import RunningServer, end_connection

    conn, dialect = connect(sql_settings)
    try:
        upgrade(conn, dialect)
    finally:
        conn.close()
    running = RunningServer(sql_settings)
    try:
        key = create(running, "Before")
        end_connection(running.store)
        assert call(running, "GET", "/readyz", token=None) == (200, {"ok": True})
        end_connection(running.store)
        assert call(running, "GET", f"/api/v1/items/{key}")[1]["item"]["metadata"]["title"] == "Before"
        end_connection(running.store)
        create(running, "After")
        assert [item["metadata"]["title"] for item in call(running, "GET", "/api/v1/items")[1]["items"]] == [
            "Before", "After"]
    finally:
        running.stop()


def test_not_ready_while_the_database_is_away_and_ready_when_it_is_back(server):
    """A reconnect that fails answers 503; the next request after the database returns reconnects."""
    from tests.conftest import end_connection

    path = server.store.conn.execute("PRAGMA database_list").fetchone()[2]
    away = path + ".away"
    end_connection(server.store)
    os.rename(path, away)
    try:
        assert call(server, "GET", "/readyz", token=None)[0] == 503
        assert call(server, "GET", "/api/v1/items")[0] == 500
    finally:
        os.rename(away, path)
    assert call(server, "GET", "/readyz", token=None) == (200, {"ok": True})
    assert call(server, "GET", "/api/v1/items") == (200, {"items": []})
