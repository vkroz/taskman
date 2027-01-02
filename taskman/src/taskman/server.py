"""Taskman server: the HTTP API that the CLI calls, and the web UI.

The server alone opens the database. A caller proves who they are with a
token (``Authorization: Bearer ...``); the person of the token is the author
of every change. Changes arrive as whole operations and run here, under the
store lock, so the lifecycle rules are checked next to the data.

The server also hosts the workspace UI at ``/`` and ``/items/KEY``, its
Tokens page at ``/tokens`` and its Admin page at ``/admin``. A browser signs in
at ``/auth/web``, with Google or with a token, and keeps a session cookie that
holds a token of its own.

The administrators are the persons of ``TASKMAN_ADMINS``. Only they list the
tokens of all people, issue a token for a person and revoke any token.
"""
from __future__ import annotations

import html
import inspect
import json
import os
import re
import secrets
import sqlite3
import sys
import traceback
import types
import typing
from collections.abc import Callable
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, parse_qsl, quote, unquote, urlsplit

from taskman import lifecycle
from taskman.commands.ui import PAGE_PATH, UI_ERRORS, UI_POSTS, read_json, render_page, ui_post, ui_show
from taskman.model.ordering import reorder_item
from taskman.login import (
    LOGIN_TIME, SESSION_DAYS, TOKEN_DAYS, LoginError, Logins, admin_names, error_page, local_path, sign_in_page,
    signed_out_page,
)
from taskman.storage.accounts import (
    BROWSER_SESSION, create_token, list_people, list_tokens, person_for_token, person_name_fault, revoke_own_token,
    revoke_token, token_info,
)
from taskman.storage.sql_store import SqlStore
from taskman.storage.store import Item, StorageConfigError, StorageError, item_data

API = "/api/v1"
MAX_REQUEST_BYTES = 1024 * 1024
_ACTOR_LIMIT = 35
_TOKEN_REVOKE = re.compile(r"^/api/v1/tokens/(\d{1,18})/revoke$")
_ADMIN_REVOKE = re.compile(r"^/api/v1/admin/tokens/(\d{1,18})/revoke$")
_TOKEN_FIELDS = ("id", "label", "kind", "created_at", "expires_at", "last_used_at", "revoked_at")
# The Tokens page of the workspace UI.
TOKENS_PATH = "/tokens"
# The requests of the Tokens page. They use the browser session, as the other workspace requests do.
_TOKEN_POSTS = ("/api/tokens/create", "/api/tokens/revoke")
# The Admin page of the workspace UI, and its requests. Only an administrator gets an answer.
ADMIN_PATH = "/admin"
_ADMIN_POSTS = ("/api/admin/tokens/create", "/api/admin/tokens/revoke")
NOT_ADMIN = "Only an administrator can manage the tokens of other people."
# The cookie of a browser session of the web UI. It holds a token labeled "browser".
SESSION_COOKIE = "taskman_session"
# The cookie that binds a Google sign-in of the web UI to the browser that started it.
LOGIN_COOKIE = "taskman_login"
LOGIN_SECONDS = int(LOGIN_TIME.total_seconds())
# The workspace page has its script and styles inline, and calls only this server.
_WORKSPACE_POLICY = ("default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; "
                     "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")

# The user and password of an address, and any text as long as a token, a login code or a fingerprint.
_SECRET = re.compile(r"(?<=://)\S*@|[\w-]{32,}")

OPERATIONS: dict[str, Callable] = {
    operation.__name__: operation
    for operation in (
        lifecycle.create, lifecycle.finalize, lifecycle.update_body, lifecycle.record,
        lifecycle.edit_comment, lifecycle.delete_comment,
        lifecycle.set_dependencies, lifecycle.discard, lifecycle.move, lifecycle.convert,
        lifecycle.close, lifecycle.change, lifecycle.edit, lifecycle.assign, lifecycle.label, lifecycle.set_repositories,
        lifecycle.link_pull_requests, lifecycle.create_project, reorder_item,
    )
}


def _public(item: Item) -> dict[str, Any]:
    """An item for a caller. The location names the server, not its database type."""
    return item_data(item) | {"location": f"server:{item.id}"}


class _Refused(Exception):
    """A request that the server answers with an error status."""

    def __init__(self, status: int, kind: str, message: str, usage: bool = False) -> None:
        super().__init__(message)
        self.status, self.kind, self.message, self.usage = status, kind, message, usage


def _matches(value: Any, hint: Any) -> bool:
    """Whether a JSON value fits a parameter annotation of an operation."""
    if hint is Any:
        return True
    origin = typing.get_origin(hint)
    if origin in (typing.Union, types.UnionType):
        return any(_matches(value, option) for option in typing.get_args(hint))
    if hint is type(None):
        return value is None
    if origin is list:
        (inner,) = typing.get_args(hint)
        return isinstance(value, list) and all(_matches(entry, inner) for entry in value)
    if hint is int:
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, hint)


def _arguments(operation: Callable, given: Any) -> dict[str, Any]:
    """The checked keyword arguments for an operation."""
    if not isinstance(given, dict):
        raise _Refused(400, "request", "arguments must be an object")
    parameters = list(inspect.signature(operation).parameters.values())[1:]
    hints = typing.get_type_hints(operation)
    names = {parameter.name for parameter in parameters}
    unknown = sorted(set(given) - names)
    if unknown:
        raise _Refused(400, "request", f"unknown argument: {unknown[0]}")
    for parameter in parameters:
        if parameter.name not in given:
            if parameter.default is inspect.Parameter.empty:
                raise _Refused(400, "request", f"missing argument: {parameter.name}")
        elif not _matches(given[parameter.name], hints.get(parameter.name, Any)):
            raise _Refused(400, "request", f"wrong type for argument: {parameter.name}")
    return dict(given)


def own_tokens(store: SqlStore, person: str) -> list[dict[str, Any]]:
    """The tokens of ``person``, without their secrets and without the person's name."""
    return [{field: row[field] for field in _TOKEN_FIELDS} for row in list_tokens(store, person)]


def new_token(store: SqlStore, person: str, name: Any) -> dict[str, Any]:
    """A new personal access token of ``person`` that expires 90 days later: its fields and, one time, its value."""
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
        raise _Refused(400, "request", "a token name has 1 to 60 characters")
    token_id, token = create_token(store, person, name, TOKEN_DAYS)
    row = next(row for row in own_tokens(store, person) if row["id"] == token_id)
    return row | {"token": token}


def issue_token(store: SqlStore, person: Any, label: Any) -> dict[str, Any]:
    """A new personal access token of ``person``, from an administrator: valid for 90 days, its fields, its person
    and, one time, its value. A new name adds the person."""
    fault = person_name_fault(person.strip() if isinstance(person, str) else "")
    if fault:
        raise _Refused(400, "request", fault)
    if label is None:
        label = ""
    if not isinstance(label, str) or len(label.strip()) > 60:
        raise _Refused(400, "request", "a token label has 0 to 60 characters")
    person = person.strip()
    token_id, token = create_token(store, person, label, TOKEN_DAYS)
    row = next(row for row in own_tokens(store, person) if row["id"] == token_id)
    return row | {"person": person, "token": token}


def _name_refused(person: str) -> str:
    """The refusal of a token whose person got a name before Taskman checked names."""
    return (f"Taskman no longer accepts the person name {person!r}: {person_name_fault(person)}. "
            "Ask an administrator for a token with another name.")


def _token_id(value: Any) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise _Refused(400, "request", "name a token by its ID")
    return value


def author_name(person: str, actor: Any) -> str:
    """The author of a change: the person, or ``<actor> for <person>`` when the caller names an agent."""
    if actor is None or actor == person:
        return person
    if not isinstance(actor, str) or not 1 <= len(actor.strip()) <= _ACTOR_LIMIT:
        raise _Refused(400, "request", f"an actor name has 1 to {_ACTOR_LIMIT} characters")
    return f"{actor.strip()} for {person}"


def authority(scheme: str, netloc: str) -> str:
    """Host and port in the form that browsers send: lower case, without the default port of the scheme."""
    parts = urlsplit(f"//{netloc}")
    try:
        port = parts.port
    except ValueError:
        port = None
    default = 443 if scheme == "https" else 80
    return (parts.hostname or "").lower() + (f":{port}" if port and port != default else "")


def _database_error(exc: BaseException) -> bool:
    """Whether the database cannot be used. The message of such an error holds no data of a request."""
    psycopg = sys.modules.get("psycopg")  # loaded only for a Postgres database
    return (isinstance(exc, (StorageConfigError, sqlite3.OperationalError))
            or psycopg is not None and isinstance(exc, psycopg.OperationalError))


def _with_message(exc: BaseException) -> str:
    """The type and the first line of the message, without secrets. Postgres puts row data on the next lines."""
    line = next(iter(str(exc).splitlines()), "")
    return f"{type(exc).__name__}: {_SECRET.sub('***', line)}"


def _name(exc: BaseException) -> str:
    """The type of an error, and its message when the database cannot be used.

    Another message can quote the request, for example a token or the text of a task.
    """
    return _with_message(exc) if _database_error(exc) else f"{type(exc).__name__} (message not logged)"


def _trace(exc: BaseException) -> str:
    """The traceback of an error and of the errors that caused it."""
    cause = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    before = _trace(cause) + "\nThen this error occurred:\n\n" if cause else ""
    frames = "".join(traceback.format_tb(exc.__traceback__))
    return f"{before}Traceback (most recent call last):\n{frames}{_name(exc)}\n"


def make_handler(store: SqlStore, log: bool = True, logins: Logins | None = None) -> type[BaseHTTPRequestHandler]:
    # The administrators of TASKMAN_ADMINS, in lower case. The server reads them once, at start.
    admins = admin_names()

    def is_admin(person: str) -> bool:
        return person.strip().lower() in admins

    # The address that people open. Without it, the server uses the address of each request.
    public_url = logins.settings.public_url if logins else os.environ.get("TASKMAN_PUBLIC_URL", "").strip().rstrip("/")

    class Handler(BaseHTTPRequestHandler):
        server_version = "taskman"
        # A caller that stops sending must not hold a thread.
        timeout = 30

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            # The request line and the status go to stderr. A token is in a header, so it is not logged.
            if log:
                super().log_message(format, *args)

        def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
            # Google returns the sign-in code and the state in the query of an /auth/ path: log only the path.
            url = urlsplit(getattr(self, "path", ""))
            if url.path.startswith("/auth/") and url.query:
                self.requestline = f"{self.command} {url.path} {self.request_version}"
            super().log_request(code, size)

        def _log_failure(self, status: int, cause: str, trace: str = "") -> None:
            """Write why the server failed. The query is left out: it can hold a login code."""
            if log:
                path = quote(urlsplit(self.path).path, safe="/%")
                # One write, so that entries of other threads do not mix with this one.
                sys.stderr.write(f"{self.command} {path} failed with {status}: {cause}\n{trace}")
                sys.stderr.flush()

        def _send(self, status: int, data: dict[str, Any]) -> None:
            body = json.dumps(data, default=str, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if status == 401:
                self.send_header("WWW-Authenticate", "Bearer")
            self.end_headers()
            self.wfile.write(body)

        def _answer(self, respond: Callable[[], tuple[int, dict[str, Any]]]) -> None:
            """Send what ``respond`` returns, or the error it raises. No error leaves a partial change."""
            try:
                status, data = respond()
            except _Refused as exc:
                error = {"kind": exc.kind, "message": exc.message}
                if exc.usage:
                    error["usage"] = True
                status, data = exc.status, {"error": error}
            except Exception as exc:  # noqa: BLE001 - the caller always gets JSON, never a traceback
                self._log_failure(500, _name(exc), _trace(exc))
                status, data = 500, {"error": {"kind": "server", "message": "The Taskman server failed."}}
            self._send(status, data)

        def _token(self) -> str:
            scheme, _, token = self.headers.get("Authorization", "").partition(" ")
            return token.strip() if scheme == "Bearer" else ""

        def _person(self) -> str:
            token = self._token()
            person = person_for_token(store, token) if token else None
            if person is None:
                raise _Refused(401, "token", "a valid token is required")
            if person_name_fault(person):
                raise _Refused(403, "authorization", _name_refused(person))
            return person

        def _admin(self) -> str:
            """The person of a valid token, who must be an administrator."""
            person = self._person()
            if not is_admin(person):
                raise _Refused(403, "authorization", NOT_ADMIN)
            return person

        def _raw_body(self) -> bytes:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if length <= 0 or length > MAX_REQUEST_BYTES:
                raise _Refused(413 if length > MAX_REQUEST_BYTES else 400, "request", "invalid request size")
            return self.rfile.read(length)

        def _body(self) -> dict[str, Any]:
            raw = self._raw_body()
            try:
                data = json.loads(raw)
            except ValueError:
                raise _Refused(400, "request", "the request body must be JSON") from None
            if not isinstance(data, dict):
                raise _Refused(400, "request", "the request body must be an object")
            return data

        # ---- browser login ---------------------------------------------

        def _send_page(self, status: int, text: str, location: str | None = None, cookie: str | None = None,
                       referrer: str = "no-referrer") -> None:
            body = text.encode("utf-8")
            self.send_response(status)
            if location:
                self.send_header("Location", location)
            if cookie is not None:
                self.send_header("Set-Cookie", cookie)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            # The pages carry one-time codes and tokens: no other site may frame them or see their address.
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'")
            # A form page needs "same-origin": with "no-referrer", the browser sends the Origin of its POST as "null".
            self.send_header("Referrer-Policy", referrer)
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def _login_page(self, path: str, query: dict[str, str]) -> None:
            try:
                if logins is None:
                    raise LoginError(404, "Browser login is not set up on this server. Use a personal access token.")
                if path == "/auth/cli":
                    self._send_page(302, "", logins.start("cli", query))
                elif path == "/auth/callback":
                    kind, result = logins.finish(query, self._cookies().get(LOGIN_COOKIE, ""))
                    if kind == "redirect":
                        self._send_page(302, "", result)
                    else:
                        token, next_page = result
                        self._send_page(302, "", next_page, self._cookie(token))
                else:
                    raise LoginError(404, f"Not found: {path}")
            except LoginError as exc:
                self._send_page(exc.status, error_page(exc.message))
            except Exception as exc:  # noqa: BLE001 - the browser gets a page, never a traceback
                self._log_failure(500, _name(exc), _trace(exc))
                self._send_page(500, error_page("The Taskman server failed."))

        def _exchange(self) -> tuple[int, dict[str, Any]]:
            if logins is None:
                raise _Refused(404, "missing", "Browser login is not set up on this server.")
            try:
                return 200, logins.exchange(self._body())
            except LoginError as exc:
                raise _Refused(exc.status, "login", exc.message) from None

        # ---- web UI ----------------------------------------------------

        def _https(self) -> bool:
            # Cloud Run and other proxies end TLS and name the scheme of the browser's request.
            return public_url.startswith("https://") or self.headers.get("X-Forwarded-Proto", "") == "https"

        def _address(self) -> str:
            """The address that people open, for Copy link."""
            return public_url or f"{'https' if self._https() else 'http'}://{self.headers.get('Host', '')}"

        def _cookie(self, value: str, seconds: int = SESSION_DAYS * 86400, name: str = SESSION_COOKIE) -> str:
            secure = "; Secure" if self._https() else ""
            return f"{name}={value}; Max-Age={seconds}; Path=/; HttpOnly; SameSite=Lax{secure}"

        def _cookies(self) -> dict[str, str]:
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get("Cookie", ""))
            except CookieError:
                return {}
            return {name: morsel.value for name, morsel in cookie.items()}

        def _session(self) -> tuple[str, str] | None:
            """The person and the token of the browser session, or ``None``."""
            token = self._cookies().get(SESSION_COOKIE, "")
            person = person_for_token(store, token) if token else None
            return (person, token) if person and not person_name_fault(person) else None

        def _session_person(self) -> str:
            session = self._session()
            if session is None:
                raise _Refused(401, "session", "Your sign-in ended. Reload the page to sign in again.")
            return session[0]

        def _same_origin(self) -> bool:
            """Whether a browser POST comes from a page of this server: same scheme, host and port.

            Browsers send Origin with each POST. An http page at the same host is another origin.
            """
            scheme = "https" if self._https() else "http"
            origin = urlsplit(self.headers.get("Origin", ""))
            return (origin.scheme == scheme and bool(origin.netloc)
                    and authority(scheme, origin.netloc) == authority(scheme, self.headers.get("Host", "")))

        def _other_address(self) -> bool:
            """Whether the request reached another address than the public address, such as a second Cloud Run address."""
            public = urlsplit(public_url)
            return authority(public.scheme, public.netloc) != authority(public.scheme, self.headers.get("Host", ""))

        def _ui(self, respond: Callable[[], tuple[int, dict[str, Any]]]) -> None:
            """Send an answer of the workspace API, with errors in the form that the page reads."""
            try:
                status, data = respond()
            except _Refused as exc:
                status, data = exc.status, {"error": exc.message}
            except UI_ERRORS as exc:
                status, data = 400, {"error": str(exc)}
            except Exception as exc:  # noqa: BLE001 - the page always gets JSON, never a traceback
                self._log_failure(500, _name(exc), _trace(exc))
                status, data = 500, {"error": "The Taskman server failed."}
            self._send(status, data)

        def _workspace(self) -> None:
            """The workspace page for a signed-in person. Others go to the sign-in first and come back."""
            session = self._session()
            if session is None:
                self._send_page(302, "", "/auth/web?next=" + quote(self.path, safe=""))
                return
            # data-session shows the account menu, with the person and Sign out. data-admin shows the Admin link.
            person = html.escape(session[0], quote=True)
            admin = " data-admin" if is_admin(session[0]) else ""
            body = render_page().replace("<body>", f'<body data-session data-person="{person}"{admin}>', 1).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", _WORKSPACE_POLICY)
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def _show(self) -> tuple[int, dict[str, Any]]:
            url = urlsplit(self.path)
            person = self._session_person()
            with store.lock():
                store.actor = person
                return ui_show(store, url.path[len("/api/show/"):], parse_qs(url.query).get("etag", [None])[0],
                               self._address())

        def _page_request(self) -> None:
            """Refuse a POST that does not come from the Taskman page of this server.

            A cookie goes with each request of the browser. The header and the origin prove that the page
            of this server sends the request, not another site.
            """
            if self.headers.get("X-Taskman") != "1" or not self._same_origin():
                raise _Refused(403, "origin", "Only requests from the Taskman page of this server are accepted.")

        def _ui_post(self) -> tuple[int, dict[str, Any]]:
            self._page_request()
            person = self._session_person()
            data = read_json(self.headers, self.rfile)
            with store.lock():
                store.actor = person
                return ui_post(store, urlsplit(self.path).path, data)

        def _session_tokens(self) -> tuple[int, dict[str, Any]]:
            """``GET /api/tokens``: the tokens of the person of the browser session, and the ID of the session token."""
            session = self._session()
            if session is None:
                raise _Refused(401, "session", "Your sign-in ended. Reload the page to sign in again.")
            person, token = session
            return 200, {"person": person, "tokens": own_tokens(store, person),
                         "current": (token_info(store, token) or {}).get("id")}

        def _session_token_post(self) -> tuple[int, dict[str, Any]]:
            """Create or revoke a token of the person of the browser session, from the Tokens page."""
            self._page_request()
            session = self._session()
            if session is None:
                raise _Refused(401, "session", "Your sign-in ended. Reload the page to sign in again.")
            person, token = session
            try:
                data = read_json(self.headers, self.rfile)
            except ValueError as exc:
                raise _Refused(400, "request", str(exc)) from None
            if urlsplit(self.path).path == "/api/tokens/create":
                return 200, new_token(store, person, data.get("name"))
            token_id = _token_id(data.get("id"))
            if not revoke_token(store, token_id, person):
                raise _Refused(404, "missing", f"No active token of yours has the ID {token_id}.")
            # Revoking the token of this browser session signs the browser out.
            return 200, {"revoked": token_id, "signed_out": token_id == (token_info(store, token) or {}).get("id")}

        def _admin_session(self) -> tuple[str, str]:
            """The person and the token of the browser session of an administrator."""
            session = self._session()
            if session is None:
                raise _Refused(401, "session", "Your sign-in ended. Reload the page to sign in again.")
            if not is_admin(session[0]):
                raise _Refused(403, "authorization", NOT_ADMIN)
            return session

        def _admin_tokens(self) -> tuple[int, dict[str, Any]]:
            """``GET /api/admin/tokens``: each person with their tokens, and the ID of the session token."""
            _, token = self._admin_session()
            return 200, {"people": list_people(store), "current": (token_info(store, token) or {}).get("id")}

        def _admin_token_post(self) -> tuple[int, dict[str, Any]]:
            """Issue a token for a person, or revoke any token, from the Admin page."""
            self._page_request()
            _, token = self._admin_session()
            try:
                data = read_json(self.headers, self.rfile)
            except ValueError as exc:
                raise _Refused(400, "request", str(exc)) from None
            if urlsplit(self.path).path == "/api/admin/tokens/create":
                return 200, issue_token(store, data.get("person"), data.get("label"))
            token_id = _token_id(data.get("id"))
            if not revoke_token(store, token_id):
                raise _Refused(404, "missing", f"No active token has the ID {token_id}.")
            # Revoking the token of this browser session signs the browser out.
            return 200, {"revoked": token_id, "signed_out": token_id == (token_info(store, token) or {}).get("id")}

        def _web_sign_in(self) -> None:
            """``GET /auth/web``: sign in with Google, or with a token when the server has no Google sign-in."""
            next_page = local_path(dict(parse_qsl(urlsplit(self.path).query)).get("next", "/"))
            try:
                if self._session() is not None:
                    self._send_page(302, "", next_page)
                elif logins is not None and self._other_address():
                    # Google returns to the public address, so the login cookie must be set there:
                    # another address of the service, such as the second Cloud Run address, sends the browser there.
                    self._send_page(302, "", f"{public_url}/auth/web?next=" + quote(next_page, safe=""))
                elif logins is not None:
                    browser_key = secrets.token_urlsafe(32)
                    self._send_page(302, "", logins.start("web", {"next": next_page, "browser_key": browser_key}),
                                    self._cookie(browser_key, LOGIN_SECONDS, LOGIN_COOKIE))
                else:
                    self._send_page(200, sign_in_page(next_page), referrer="same-origin")
            except LoginError as exc:
                self._send_page(exc.status, error_page(exc.message))
            except Exception as exc:  # noqa: BLE001 - the browser gets a page, never a traceback
                self._log_failure(500, _name(exc), _trace(exc))
                self._send_page(500, error_page("The Taskman server failed."))

        def _token_sign_in(self) -> None:
            """``POST /auth/web``: start a browser session with a personal access token."""
            try:
                if logins is not None:
                    raise LoginError(404, "This server signs you in with Google. Open /auth/web.")
                if not self._same_origin():
                    raise LoginError(403, "Sign in on the sign-in page of this server.")
                try:
                    form = dict(parse_qsl(self._raw_body().decode("utf-8", "replace")))
                except _Refused as exc:
                    raise LoginError(exc.status, "The form is empty or too large.") from None
                next_page, token = local_path(form.get("next", "/")), form.get("token", "").strip()
                person = person_for_token(store, token) if token else None
                if person is None:
                    self._send_page(401, sign_in_page(next_page, "This token is unknown, expired or revoked."),
                                    referrer="same-origin")
                    return
                if person_name_fault(person):
                    raise LoginError(403, _name_refused(person))
                # The session has a token of its own: Sign out revokes it and leaves the pasted token working.
                _, session = create_token(store, person, "browser", SESSION_DAYS, BROWSER_SESSION)
                self._send_page(302, "", next_page, self._cookie(session))
            except LoginError as exc:
                self._send_page(exc.status, error_page(exc.message))
            except Exception as exc:  # noqa: BLE001 - the browser gets a page, never a traceback
                self._log_failure(500, _name(exc), _trace(exc))
                self._send_page(500, error_page("The Taskman server failed."))

        def _sign_out(self) -> None:
            """``POST /auth/logout``: end the browser session and revoke its token."""
            if not self._same_origin():
                self._send_page(403, error_page("Sign out on a page of this server."))
                return
            session = self._session()
            if session is not None:
                revoke_own_token(store, session[1])
            self._send_page(200, signed_out_page(), cookie=self._cookie("", 0))

        # ---- GET -------------------------------------------------------

        def do_GET(self) -> None:  # noqa: N802
            url = urlsplit(self.path)
            if url.path == "/auth/web":
                self._web_sign_in()
                return
            if url.path == "/auth/token":
                # The token page of earlier versions: old links and notes reach the Tokens page.
                self._send_page(302, "", TOKENS_PATH)
                return
            if url.path.startswith("/auth/"):
                self._login_page(url.path, dict(parse_qsl(url.query)))
                return
            if url.path in ("/", TOKENS_PATH, ADMIN_PATH) or PAGE_PATH.match(url.path):
                self._workspace()
                return
            if url.path.startswith("/api/show/"):
                self._ui(self._show)
                return
            if url.path == "/api/tokens":
                self._ui(self._session_tokens)
                return
            if url.path == "/api/admin/tokens":
                self._ui(self._admin_tokens)
                return
            self._answer(self._get)

        def _get(self) -> tuple[int, dict[str, Any]]:
            path = urlsplit(self.path).path
            if path == "/healthz":
                return 200, {"ok": True}
            if path == "/readyz":
                try:
                    store.projects()
                except Exception as exc:  # noqa: BLE001 - any database failure means not ready
                    # One line, because health checks repeat.
                    self._log_failure(503, _with_message(exc))
                    raise _Refused(503, "server", "The database is not reachable.") from None
                return 200, {"ok": True}
            if not path.startswith(API + "/"):
                raise _Refused(404, "missing", f"Not found: {path}")
            person = self._person()
            if path == API + "/whoami":
                # The ID and kind of the calling token: `taskman auth login` revokes a machine login that it replaces.
                return 200, {"person": person, "admin": is_admin(person), "token": token_info(store, self._token())}
            if path == API + "/tokens":
                return 200, {"tokens": own_tokens(store, person)}
            if path == API + "/admin/tokens":
                self._admin()
                return 200, {"people": list_people(store)}
            parts = [unquote(part) for part in path[len(API) + 1:].split("/")]
            # Readers share the write lock so one answer never mixes two states.
            with store.lock():
                return 200, self._read(parts, path)

        def _read(self, parts: list[str], path: str) -> dict[str, Any]:
            if parts == ["items"]:
                return {"items": [_public(item) for item in store.items()]}
            if parts == ["order"]:
                return {"order": store.sibling_order()}
            if parts == ["projects"]:
                return {"projects": store.projects()}
            if len(parts) == 2 and parts[0] == "items":
                item = store.get(parts[1])
                return {"item": _public(item) if item else None}
            if len(parts) == 3 and parts[0] == "items" and parts[2] in ("document", "activity"):
                try:
                    if parts[2] == "document":
                        return {"document": store.document(parts[1])}
                    return {"activity": store.activity(parts[1])}
                except KeyError:
                    raise _Refused(404, "missing", parts[1]) from None
                except StorageError as exc:
                    raise _Refused(409, "storage", str(exc)) from None
            raise _Refused(404, "missing", f"Not found: {path}")

        # ---- POST ------------------------------------------------------

        def do_POST(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path
            if path == "/auth/web":
                self._token_sign_in()
            elif path == "/auth/logout":
                self._sign_out()
            elif path in UI_POSTS:
                self._ui(self._ui_post)
            elif path in _TOKEN_POSTS:
                self._ui(self._session_token_post)
            elif path in _ADMIN_POSTS:
                self._ui(self._admin_token_post)
            else:
                self._answer(self._post)

        def _post(self) -> tuple[int, dict[str, Any]]:
            path = urlsplit(self.path).path
            if path == "/auth/exchange":
                return self._exchange()
            if path == API + "/logout":
                self._person()
                revoke_own_token(store, self._token())
                return 200, {}
            if path == API + "/tokens":
                return 200, new_token(store, self._person(), self._body().get("name"))
            revoke = _TOKEN_REVOKE.match(path)
            if revoke:
                # Another person's token counts as no token, so its ID tells the caller nothing.
                token_id = int(revoke.group(1))
                if not revoke_token(store, token_id, self._person()):
                    raise _Refused(404, "missing", f"no active token of yours has the ID {token_id}")
                return 200, {"revoked": token_id}
            if path == API + "/admin/tokens":
                self._admin()
                data = self._body()
                return 200, issue_token(store, data.get("person"), data.get("label"))
            revoke = _ADMIN_REVOKE.match(path)
            if revoke:
                self._admin()
                token_id = int(revoke.group(1))
                if not revoke_token(store, token_id):
                    raise _Refused(404, "missing", f"no active token has the ID {token_id}")
                return 200, {"revoked": token_id}
            prefix = API + "/operations/"
            if not path.startswith(prefix):
                raise _Refused(404, "missing", f"Not found: {path}")
            person = self._person()
            operation = OPERATIONS.get(path[len(prefix):])
            if operation is None:
                raise _Refused(404, "missing", f"Unknown operation: {path[len(prefix):]}")
            data = self._body()
            arguments = _arguments(operation, data.get("arguments", {}))
            # A comment names its author as an argument. That name is the agent, never the person.
            author = author_name(person, data.get("actor") or arguments.get("actor") or None)
            if "actor" in arguments:
                arguments["actor"] = author
            try:
                with store.lock():
                    store.actor = author
                    result = operation(store, **arguments)
            except lifecycle.NoChange as exc:
                return 200, {"no_change": exc.message}
            except lifecycle.LifecycleError as exc:
                raise _Refused(422, "lifecycle", exc.message, exc.usage) from None
            except StorageError as exc:
                raise _Refused(409, "storage", str(exc)) from None
            except ValueError as exc:
                raise _Refused(422, "value", str(exc)) from None
            if isinstance(result, Item):
                return 200, {"item": _public(result)}
            return 200, {} if result is None else {"order": result}

    return Handler


def make_server(host: str, port: int, store: SqlStore, log: bool = True,
                logins: Logins | None = None) -> ThreadingHTTPServer:
    """A server for ``store``, with browser login when ``logins`` is given. The caller runs ``serve_forever``."""
    server = ThreadingHTTPServer((host, port), make_handler(store, log, logins))
    server.daemon_threads = True
    return server
