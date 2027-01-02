"""The web UI on the Taskman server: the page, browser sign-in, the session cookie and the workspace API."""
from __future__ import annotations

import http.client
import json
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from taskman.login import local_path
from taskman.storage.accounts import list_tokens, revoke_token
from tests.conftest import RunningServer
from tests.test_login import FakeGoogle, settings


class Browser:
    """Requests as a browser sends them to one server: its own Origin, and the cookies that the server set."""

    def __init__(self, server, scheme: str = "http", host: str = "") -> None:
        # The scheme and host of the address that the person opens, for example the public address of the server.
        self.scheme = scheme
        self.server = server
        self.netloc = urlsplit(server.url).netloc
        self.host = host or self.netloc
        self.cookies: dict[str, str] = {}

    @property
    def cookie(self) -> str:
        """The session token in the browser, or ``""``."""
        return self.cookies.get("taskman_session", "")

    def request(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None,
                origin: str | None = "own") -> tuple[int, dict, str]:
        sent = {"Host": self.host} | (headers or {})
        if origin:
            sent["Origin"] = f"{self.scheme}://{self.host}" if origin == "own" else origin
        if self.cookies:
            sent["Cookie"] = "; ".join(f"{name}={value}" for name, value in self.cookies.items())
        conn = http.client.HTTPConnection(self.netloc, timeout=10)
        try:
            conn.request(method, path, body=body, headers=sent)
            response = conn.getresponse()
            answer = (response.status, dict(response.getheaders()), response.read().decode())
        finally:
            conn.close()
        cookie = answer[1].get("Set-Cookie", "")
        if cookie:
            name, value = cookie.split(";")[0].split("=", 1)
            self.cookies[name] = value
        return answer

    def get(self, path: str, **more) -> tuple[int, dict, str]:
        return self.request("GET", path, origin=None, **more)

    def form(self, path: str, form: dict[str, str], **more) -> tuple[int, dict, str]:
        return self.request("POST", path, urlencode(form).encode(),
                            {"Content-Type": "application/x-www-form-urlencoded"}, **more)

    def api(self, path: str, data: dict | None = None, headers: dict | None = None, **more) -> tuple[int, dict]:
        """A workspace API request as the page sends it. POST when ``data`` is given."""
        if data is None:
            status, _, text = self.get(path)
        else:
            status, _, text = self.request("POST", path, json.dumps(data).encode(),
                                           {"Content-Type": "application/json", "X-Taskman": "1"} | (headers or {}),
                                           **more)
        return status, json.loads(text)

    def sign_in(self, token: str, next_page: str = "/") -> tuple[int, dict, str]:
        return self.form("/auth/web", {"token": token, "next": next_page})


@pytest.fixture
def browser(server):
    return Browser(server)


@pytest.fixture
def signed_in(server, browser):
    status, headers, _ = browser.sign_in(server.token)
    assert status == 302 and browser.cookie, headers
    return browser


# ---- page and sign-in without Google ---------------------------------------


@pytest.mark.parametrize("path", ["/", "/items/TM-1", "/TM-1", "/?view=done&item=TM-1"])
def test_a_page_without_a_session_goes_to_the_sign_in_and_back(browser, path):
    status, headers, _ = browser.get(path)
    assert status == 302
    assert parse_qs(urlsplit(headers["Location"]).query)["next"] == [path]
    status, headers, body = browser.get(headers["Location"])
    assert status == 200 and 'action="/auth/web"' in body and 'type="password"' in body
    # The page names the ways to make a personal access token, and no removed command.
    assert "Tokens page" in body and "taskman auth token create NAME" in body and "token list" not in body
    # On the local server of taskmanctl init, taskmanctl on the host does not open the database in Docker.
    assert "taskmanctl" not in body
    # With "no-referrer", a browser sends the form with the Origin "null", and the server refuses it.
    assert headers["Referrer-Policy"] == "same-origin"


def test_a_token_starts_a_session_with_a_browser_token_of_its_own(server, browser):
    status, headers, _ = browser.sign_in(server.token, "/items/TM-1")
    assert (status, headers["Location"]) == (302, "/items/TM-1")
    cookie = headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Path=/" in cookie
    assert "Secure" not in cookie  # plain http on 127.0.0.1
    assert browser.cookie and browser.cookie != server.token
    assert [(row["label"], row["kind"]) for row in list_tokens(server.store, "Vlad")] == [
        ("", "personal_access_token"), ("browser", "browser_session")]
    status, headers, body = browser.get("/items/TM-1")
    assert status == 200 and '<body data-session data-person="Vlad">' in body and 'action="/auth/logout"' in body
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert headers["Cache-Control"] == "no-store"


def test_a_session_behind_https_gets_a_secure_cookie(server, browser):
    status, headers, _ = browser.request("POST", "/auth/web", urlencode({"token": server.token}).encode(),
                                         {"Content-Type": "application/x-www-form-urlencoded",
                                          "X-Forwarded-Proto": "https"}, origin=f"https://{browser.netloc}")
    assert status == 302 and "; Secure" in headers["Set-Cookie"]


def test_an_http_page_at_the_same_host_is_another_origin_for_an_https_server(server, browser):
    status, headers, _ = browser.request("POST", "/auth/web", urlencode({"token": server.token}).encode(),
                                         {"Content-Type": "application/x-www-form-urlencoded",
                                          "X-Forwarded-Proto": "https"}, origin=f"http://{browser.netloc}")
    assert status == 403 and "Set-Cookie" not in headers


@pytest.mark.parametrize("token", ["", "tmn_wrong"])
def test_a_wrong_token_starts_no_session(server, browser, token):
    status, headers, body = browser.sign_in(token)
    assert status == 401 and "unknown, expired or revoked" in body and "Set-Cookie" not in headers
    assert len(list_tokens(server.store)) == 1


@pytest.mark.parametrize("origin", [None, "http://evil.example"])
def test_a_sign_in_form_from_another_site_is_refused(server, browser, origin):
    status, headers, _ = browser.form("/auth/web", {"token": server.token}, origin=origin)
    assert status == 403 and "Set-Cookie" not in headers


@pytest.mark.parametrize("value, expected", [
    ("/items/TM-1?view=done", "/items/TM-1?view=done"),
    ("/", "/"),
    ("//evil.example/x", "/"),
    ("https://evil.example/", "/"),
    ("/\\evil.example", "/"),
    ("evil", "/"),
    ("/a\r\nSet-Cookie: x=1", "/"),
    ("//[", "/"),
])
def test_a_sign_in_returns_only_to_a_page_of_this_server(value, expected):
    assert local_path(value) == expected


def test_a_signed_in_browser_skips_the_sign_in(signed_in):
    status, headers, _ = signed_in.get("/auth/web?next=/TM-3")
    assert (status, headers["Location"]) == (302, "/TM-3")


# ---- workspace API ----------------------------------------------------------


def test_the_page_creates_and_shows_work_as_the_signed_in_person(server, signed_in):
    status, created = signed_in.api("/api/items", {"title": "Hosted", "type": "task", "project": "TM"})
    assert status == 201, created
    key = created["id"]
    status, query = signed_in.api("/api/query", {"project": "TM"})
    assert status == 200 and query["actor"] == "Vlad" and [row["id"] for row in query["rows"]] == [key]
    status, shown = signed_in.api(f"/api/show/{key}")
    assert status == 200
    assert shown["frontmatter"]["created_by"] == "Vlad"
    assert shown["link"] == f"{server.url}/items/{key}"
    assert signed_in.api("/api/comment", {"id": key, "kind": "decision", "text": "Hosted UI"})[0] == 200
    assert server.store.get(key).metadata["journal"][-1]["actor"] == "Vlad"


def test_copy_link_uses_the_public_address_when_it_is_set(sqlite_db, monkeypatch):
    monkeypatch.setenv("TASKMAN_PUBLIC_URL", "https://taskman.example.com/")
    running = RunningServer(sqlite_db)
    try:
        browser = Browser(running, "https")
        browser.sign_in(running.token)
        key = browser.api("/api/items", {"title": "Linked", "type": "task", "project": "TM"})[1]["id"]
        assert browser.api(f"/api/show/{key}")[1]["link"] == f"https://taskman.example.com/items/{key}"
    finally:
        running.stop()


def test_workspace_errors_reach_the_page_as_text(signed_in):
    assert signed_in.api("/api/show/TM-99") == (404, {"error": "item not found: TM-99"})
    status, answer = signed_in.api("/api/items", {"title": "", "type": "task", "project": "TM"})
    assert status == 400 and answer["error"].startswith("Enter a title")


def test_the_workspace_api_needs_a_session(server, browser):
    assert browser.api("/api/show/TM-1")[0] == 401
    status, answer = browser.api("/api/query", {})
    assert status == 401 and "sign in again" in answer["error"]
    # A token for the CLI is not a browser session.
    status, _ = browser.api("/api/query", {}, headers={"Authorization": f"Bearer {server.token}"})
    assert status == 401


@pytest.mark.parametrize("headers, origin", [
    ({"X-Taskman": ""}, "own"),
    ({}, None),
    ({}, "http://evil.example"),
])
def test_a_workspace_change_from_another_site_is_refused(server, signed_in, headers, origin):
    status, answer = signed_in.api("/api/items", {"title": "Forged", "type": "task", "project": "TM"},
                                   headers=headers, origin=origin)
    assert status == 403 and "Taskman page" in answer["error"]
    assert server.store.items() == []


def test_a_revoked_session_token_ends_the_session(server, signed_in):
    browser_token = next(row["id"] for row in list_tokens(server.store) if row["label"] == "browser")
    revoke_token(server.store, browser_token)
    assert signed_in.api("/api/query", {})[0] == 401
    assert signed_in.get("/")[0] == 302


def test_sign_out_revokes_the_session_token_and_keeps_the_pasted_one(server, signed_in):
    status, headers, body = signed_in.form("/auth/logout", {})
    assert status == 200 and "Signed out" in body and "Max-Age=0" in headers["Set-Cookie"]
    revoked = {row["label"]: row["revoked_at"] for row in list_tokens(server.store)}
    assert revoked["browser"] and not revoked[""]
    assert signed_in.get("/")[0] == 302


def test_sign_out_from_another_site_is_refused(server, signed_in):
    status, _, _ = signed_in.form("/auth/logout", {}, origin="http://evil.example")
    assert status == 403
    assert all(not row["revoked_at"] for row in list_tokens(server.store))


# ---- the Tokens page ----------------------------------------------------------


def test_the_tokens_page_is_the_workspace_page_with_its_own_address(server, signed_in):
    status, headers, _ = Browser(server).get("/tokens")
    assert (status, headers["Location"]) == (302, "/auth/web?next=%2Ftokens")
    status, headers, body = signed_in.get("/tokens")
    assert status == 200 and '<body data-session data-person="Vlad">' in body
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert signed_in.get("/auth/token")[1]["Location"] == "/tokens"


def test_the_tokens_page_lists_only_the_tokens_of_the_person_and_marks_this_browser(server, signed_in):
    from taskman.storage.accounts import create_token

    _, other = create_token(server.store, "Ada", "build-vm", days=90)
    status, answer = signed_in.api("/api/tokens")
    assert status == 200 and answer["person"] == "Vlad"
    rows = answer["tokens"]
    assert [(row["label"], row["kind"]) for row in rows] == [("", "personal_access_token"),
                                                             ("browser", "browser_session")]
    assert answer["current"] == rows[1]["id"]
    text = json.dumps(answer)
    for secret in (server.token, signed_in.cookie, other, "Ada", "build-vm"):
        assert secret not in text


def test_the_tokens_page_creates_a_personal_access_token(server, signed_in):
    status, answer = signed_in.api("/api/tokens/create", {"name": "build-vm"})
    assert status == 200 and answer["token"].startswith("tmn_")
    assert (answer["label"], answer["kind"]) == ("build-vm", "personal_access_token")
    # The value works for the API, and the list never gives it again.
    status, _, body = signed_in.get("/api/v1/whoami", headers={"Authorization": f"Bearer {answer['token']}"})
    assert status == 200 and json.loads(body)["person"] == "Vlad"
    assert answer["token"] not in json.dumps(signed_in.api("/api/tokens")[1])
    status, error = signed_in.api("/api/tokens/create", {"name": "x" * 61})
    assert status == 400 and error["error"] == "a token name has 1 to 60 characters"


def test_the_tokens_page_revokes_a_token_of_the_person_at_any_time(server, signed_in):
    from datetime import datetime, timedelta, timezone

    from taskman.storage.accounts import create_token

    laptop_id, laptop = create_token(server.store, "Vlad", "laptop", days=90)
    other_id, other = create_token(server.store, "Ada", "build-vm", days=90)
    # No time limit: a session that signed in 11 minutes ago still revokes.
    old = (datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat()
    server.store.conn.execute("UPDATE tokens SET created_at = ? WHERE label = 'browser'", (old,))
    assert signed_in.api("/api/tokens/revoke", {"id": laptop_id}) == (200, {"revoked": laptop_id, "signed_out": False})
    status, _, _ = signed_in.get("/api/v1/whoami", headers={"Authorization": f"Bearer {laptop}"})
    assert status == 401
    status, error = signed_in.api("/api/tokens/revoke", {"id": other_id})
    unknown = signed_in.api("/api/tokens/revoke", {"id": 999999})
    assert (status, error["error"]) == (404, f"No active token of yours has the ID {other_id}.")
    assert unknown == (404, {"error": "No active token of yours has the ID 999999."})
    assert not list_tokens(server.store, "Ada")[0]["revoked_at"]
    assert signed_in.api("/api/tokens/revoke", {"id": "1"})[0] == 400


def test_revoking_the_session_of_this_browser_signs_it_out(server, signed_in):
    current = signed_in.api("/api/tokens")[1]["current"]
    assert signed_in.api("/api/tokens/revoke", {"id": current}) == (200, {"revoked": current, "signed_out": True})
    assert signed_in.get("/tokens")[0] == 302


@pytest.mark.parametrize("headers, origin", [
    ({"X-Taskman": ""}, "own"),
    ({}, None),
    ({}, "http://evil.example"),
])
def test_a_token_change_from_another_site_is_refused_and_changes_nothing(server, signed_in, headers, origin):
    before = list_tokens(server.store)
    status, answer = signed_in.api("/api/tokens/create", {"name": "forged"}, headers=headers, origin=origin)
    assert status == 403 and "Taskman page" in answer["error"]
    status, answer = signed_in.api("/api/tokens/revoke", {"id": server.token_id}, headers=headers, origin=origin)
    assert status == 403
    assert list_tokens(server.store) == before


def test_a_token_change_without_a_session_is_refused_and_changes_nothing(server, browser):
    before = list_tokens(server.store)
    assert browser.api("/api/tokens")[0] == 401
    status, answer = browser.api("/api/tokens/create", {"name": "x"})
    assert status == 401 and "sign-in ended" in answer["error"]
    assert browser.api("/api/tokens/revoke", {"id": server.token_id})[0] == 401
    # A bearer token is no browser session.
    bearer = {"Authorization": f"Bearer {server.token}"}
    assert browser.api("/api/tokens/create", {"name": "x"}, headers=bearer)[0] == 401
    assert list_tokens(server.store) == before


def test_the_api_for_the_cli_is_unchanged(server, browser):
    status, _, body = browser.get("/api/v1/whoami", headers={"Authorization": f"Bearer {server.token}"})
    assert status == 200 and json.loads(body)["person"] == "Vlad"
    status, _, body = browser.get("/healthz")
    assert status == 200
    status, _, body = browser.get("/nothing")
    assert status == 404 and json.loads(body)["error"]["kind"] == "missing"


# ---- Admin page --------------------------------------------------------------


@pytest.fixture
def admin(sqlite_db, monkeypatch):
    """A server whose administrator is Vlad, with Vlad signed in, and a token of Ada, who is no administrator."""
    from taskman.storage.accounts import create_token

    monkeypatch.setenv("TASKMAN_ADMINS", "vlad")
    server = RunningServer(sqlite_db)
    server.ada_id, server.ada = create_token(server.store, "Ada", "build-vm", days=90)
    browser = Browser(server)
    assert browser.sign_in(server.token)[0] == 302
    yield server, browser
    server.stop()


def test_the_admin_page_marks_only_the_page_of_an_administrator(admin):
    server, browser = admin
    status, _, body = browser.get("/admin")
    assert status == 200 and '<body data-session data-person="Vlad" data-admin>' in body
    other = Browser(server)
    other.sign_in(server.ada)
    status, _, body = other.get("/admin")
    assert status == 200 and '<body data-session data-person="Ada">' in body
    assert "data-admin>" not in other.get("/")[2]
    assert Browser(server).get("/admin")[1]["Location"] == "/auth/web?next=%2Fadmin"


def test_the_admin_page_lists_people_issues_and_revokes(admin):
    server, browser = admin
    status, answer = browser.api("/api/admin/tokens")
    assert status == 200
    assert [entry["person"] for entry in answer["people"]] == ["Ada", "Vlad"]
    assert answer["current"] == answer["people"][1]["tokens"][-1]["id"]
    assert server.ada not in json.dumps(answer) and browser.cookie not in json.dumps(answer)
    status, created = browser.api("/api/admin/tokens/create", {"person": "Ada", "label": "ci"})
    assert status == 200 and (created["person"], created["label"]) == ("Ada", "ci")
    assert created["token"] not in json.dumps(browser.api("/api/admin/tokens")[1])
    assert browser.api("/api/admin/tokens/revoke", {"id": server.ada_id}) == (
        200, {"revoked": server.ada_id, "signed_out": False})
    assert browser.get("/api/v1/whoami", headers={"Authorization": f"Bearer {server.ada}"})[0] == 401
    status, error = browser.api("/api/admin/tokens/revoke", {"id": server.ada_id})
    assert (status, error["error"]) == (404, f"No active token has the ID {server.ada_id}.")
    status, error = browser.api("/api/admin/tokens/create", {"person": ""})
    assert (status, error["error"]) == (400, "a person name has 1 to 60 characters")
    # Revoking the session of this browser signs it out.
    current = browser.api("/api/admin/tokens")[1]["current"]
    assert browser.api("/api/admin/tokens/revoke", {"id": current}) == (200, {"revoked": current, "signed_out": True})


def test_a_browser_sign_in_with_a_person_name_of_the_old_form_is_refused(admin):
    server, browser = admin
    signed_in = Browser(server)
    signed_in.sign_in(server.ada)
    server.store.conn.execute("UPDATE persons SET name = ? WHERE name = ?", ("Ada for Vlad", "Ada"))
    # A running session ends, and the sign-in page says why the token does not work.
    assert signed_in.get("/")[0] == 302
    status, _, body = Browser(server).sign_in(server.ada)
    assert status == 403 and "no longer accepts the person name" in body
    status, error = browser.api("/api/admin/tokens/create", {"person": "Ada for Vlad"})
    assert (status, error["error"]) == (400, 'a person name cannot contain " for " or start with "for "')


def test_the_admin_requests_of_a_person_who_is_no_administrator_get_403(admin):
    server, _ = admin
    other = Browser(server)
    other.sign_in(server.ada)
    unused = lambda: [row | {"last_used_at": None} for row in list_tokens(server.store)]  # noqa: E731
    before = unused()
    status, answer = other.api("/api/admin/tokens")
    assert status == 403 and answer["error"] == "Only an administrator can manage the tokens of other people."
    assert other.api("/api/admin/tokens/create", {"person": "Eve"})[0] == 403
    assert other.api("/api/admin/tokens/revoke", {"id": server.token_id})[0] == 403
    assert unused() == before
    # Without a session.
    assert Browser(server).api("/api/admin/tokens")[0] == 401
    assert Browser(server).api("/api/admin/tokens/create", {"person": "Eve"})[0] == 401


@pytest.mark.parametrize("headers, origin", [
    ({"X-Taskman": ""}, "own"),
    ({}, None),
    ({}, "http://evil.example"),
])
def test_an_admin_change_from_another_site_is_refused_and_changes_nothing(admin, headers, origin):
    server, browser = admin
    before = list_tokens(server.store)
    status, answer = browser.api("/api/admin/tokens/create", {"person": "Eve"}, headers=headers, origin=origin)
    assert status == 403 and "Taskman page" in answer["error"]
    status, answer = browser.api("/api/admin/tokens/revoke", {"id": server.ada_id}, headers=headers, origin=origin)
    assert status == 403 and "Taskman page" in answer["error"]
    assert list_tokens(server.store) == before


# ---- sign-in with Google ----------------------------------------------------


@pytest.fixture
def google():
    return FakeGoogle()


@pytest.fixture
def login_server(sqlite_db, google):
    running = RunningServer(sqlite_db, login=settings("https://taskman.example.com"), post_form=google.post_form)
    yield running
    running.stop()


def test_google_sign_in_returns_to_the_page_with_a_session(login_server, google):
    browser = Browser(login_server, "https", "taskman.example.com")
    status, headers, _ = browser.get("/items/TM-1")
    status, headers, _ = browser.get(headers["Location"])
    assert status == 302 and headers["Location"].startswith("https://accounts.example/auth?")
    query = google.sign_in(headers["Location"])
    status, headers, _ = browser.get("/auth/callback?" + urlencode(query))
    assert (status, headers["Location"]) == (302, "/items/TM-1")
    assert "; Secure" in headers["Set-Cookie"]  # the public address is https
    assert [(row["label"], row["kind"]) for row in list_tokens(login_server.store, "ada@example.com")] == [
        ("browser", "browser_session")]
    status, _, body = browser.get("/items/TM-1")
    assert status == 200 and '<body data-session data-person="ada@example.com">' in body
    assert browser.api("/api/query", {})[1]["actor"] == "ada@example.com"


def test_a_google_sign_in_ends_only_in_the_browser_that_started_it(login_server, google):
    """A person who sends their unused callback address to another person cannot sign that person in as themselves."""
    attacker = Browser(login_server, "https", "taskman.example.com")
    victim = Browser(login_server, "https", "taskman.example.com")
    _, headers, _ = attacker.get("/auth/web")
    callback = "/auth/callback?" + urlencode(google.sign_in(headers["Location"]))
    status, headers, body = victim.get(callback)
    assert status == 400 and "another browser" in body and "Set-Cookie" not in headers
    assert not victim.cookie
    assert list_tokens(login_server.store, "ada@example.com") == []


def test_a_google_sign_in_starts_at_the_public_address(login_server):
    """The login cookie must be on the host that Google returns to."""
    status, headers, _ = Browser(login_server, "https").get("/auth/web?next=/TM-2")
    assert (status, headers["Location"]) == (302, "https://taskman.example.com/auth/web?next=%2FTM-2")
    assert "Set-Cookie" not in headers


def test_a_malformed_return_path_goes_to_the_start_page(browser):
    status, _, body = browser.get("/auth/web?next=%2F%2F%5B")
    assert status == 200 and 'name="next" value="/"' in body


@pytest.mark.parametrize("public_url", ["https://Taskman.Example.com", "https://taskman.example.com:443/"])
def test_a_public_address_with_capitals_or_the_default_port_starts_google_at_once(sqlite_db, google, public_url):
    running = RunningServer(sqlite_db, login=settings(public_url), post_form=google.post_form)
    try:
        _, headers, _ = Browser(running, "https", "taskman.example.com").get("/auth/web")
        assert headers["Location"].startswith("https://accounts.example/auth?")
    finally:
        running.stop()


def test_a_google_sign_in_never_returns_to_another_site(login_server, google):
    browser = Browser(login_server, "https", "taskman.example.com")
    _, headers, _ = browser.get("/auth/web?next=" + "https://evil.example/")
    _, headers, _ = browser.get("/auth/callback?" + urlencode(google.sign_in(headers["Location"])))
    assert headers["Location"] == "/"


def test_a_server_with_google_takes_no_token_form(login_server):
    browser = Browser(login_server, "https", "taskman.example.com")
    status, headers, _ = browser.sign_in(login_server.token)
    assert status == 404 and "Set-Cookie" not in headers


# ---- the log of a failure --------------------------------------------------


@pytest.mark.parametrize("method, path, broken", [
    ("POST", "/api/query", "taskman.server.ui_post"),
    ("GET", "/auth/callback", "taskman.login.Logins.finish"),
    ("GET", "/auth/web", "taskman.server.person_for_token"),
    ("POST", "/auth/web", "taskman.server.person_for_token"),
])
def test_a_failure_logs_the_traceback_without_secrets(sqlite_db, google, monkeypatch, capsys, method, path, broken):
    login = settings("https://taskman.example.com") if path == "/auth/callback" else None
    running = RunningServer(sqlite_db, login=login, post_form=google.post_form if login else None, log=True)
    try:
        browser = Browser(running)
        browser.cookies["taskman_session"] = running.token
        hidden = [running.token, "login-code", "body-text"]

        def fail(*args, **kwargs):
            raise RuntimeError(" ".join(hidden))

        monkeypatch.setattr(broken, fail)
        if path == "/api/query":
            status, answer = browser.api(path, {"text": "body-text"})
            assert answer == {"error": "The Taskman server failed."}
        else:
            form = {"token": running.token, "next": "/body-text"}
            status, _, text = (browser.form(path, form) if method == "POST"
                               else browser.get(path + "?code=login-code&state=login-code"))
            assert "The Taskman server failed." in text and "RuntimeError" not in text
    finally:
        running.stop()
    log = capsys.readouterr().err
    assert status == 500
    assert f"{method} {path} failed with 500: RuntimeError (message not logged)\nTraceback (most recent call last):\n" in log
    assert "in fail" in log and "RuntimeError (message not logged)" in log
    assert not [text for text in hidden if text in log]
