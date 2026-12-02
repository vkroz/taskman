"""Browser login with Google, on the Taskman server.

``taskman auth login`` opens ``/auth/cli`` in the browser. The server sends the
person to Google. Google sends the person back to ``/auth/callback`` with a
code. The server exchanges that code with Google for the person's verified
email address, then sends the browser to the CLI's listener on 127.0.0.1 with a
one-time exchange code. The CLI trades that code at ``/auth/exchange`` for a
token. The CLI proves with a secret of its own (PKCE) that it started the login,
so a stolen exchange code is useless.

``/auth/token`` signs a person in the same way and shows a personal access
token on the page, for a machine with no browser. The page also lists the
person's tokens. Its revoke buttons post a page key that only this page holds,
so another site cannot make the browser revoke a token.
"""
from __future__ import annotations

import base64
import hashlib
import html
import http.client
import json
import os
import re
import secrets
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

from taskman.storage.accounts import create_token, list_tokens, revoke_token
from taskman.storage.sql_store import SqlStore
from taskman.storage.store import StorageConfigError

TOKEN_DAYS = 90
# How long a browser session of the web UI lasts. Its cookie holds a token labeled "browser".
SESSION_DAYS = 30
LOGIN_TIME = timedelta(minutes=10)
EXCHANGE_TIME = timedelta(minutes=2)
# How long the logins table keeps a row without and with a signed-in person. Both are well
# above LOGIN_TIME + EXCHANGE_TIME, so the cleanup never removes a row that a running login still needs.
ANONYMOUS_KEPT = timedelta(hours=1)
SIGNED_IN_KEPT = timedelta(days=1)
PAGE_TIME = timedelta(minutes=10)
_STATE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_ERROR_CODE = re.compile(r"^[a-z_]{1,64}$")
_TOKEN_ID = re.compile(r"^\d{1,18}$")


@dataclass(frozen=True, slots=True)
class Provider:
    """The OpenID Connect endpoints of the sign-in provider. The defaults are Google's."""

    authorize_url: str = "https://accounts.google.com/o/oauth2/v2/auth"
    token_url: str = "https://oauth2.googleapis.com/token"
    issuers: tuple[str, ...] = ("https://accounts.google.com", "accounts.google.com")


@dataclass(frozen=True, slots=True)
class LoginSettings:
    client_id: str
    client_secret: str = ""
    public_url: str = ""
    emails: frozenset[str] = frozenset()
    domains: frozenset[str] = frozenset()
    provider: Provider = Provider()

    def allows(self, email: str, workspace_domain: str) -> bool:
        """A listed email address, or a member of a listed Google Workspace organization."""
        return email in self.emails or workspace_domain in self.domains


def _names(value: str) -> frozenset[str]:
    return frozenset(part.strip().lower() for part in value.split(",") if part.strip())


def login_settings(environ: Mapping[str, str] = os.environ) -> LoginSettings | None:
    """Browser login settings, or ``None`` when ``TASKMAN_GOOGLE_CLIENT_ID`` is not set."""
    client_id = environ.get("TASKMAN_GOOGLE_CLIENT_ID", "").strip()
    if not client_id:
        return None
    direct = environ.get("TASKMAN_GOOGLE_CLIENT_SECRET", "").strip()
    file_name = environ.get("TASKMAN_GOOGLE_CLIENT_SECRET_FILE", "").strip()
    if direct and file_name:
        raise StorageConfigError("Set TASKMAN_GOOGLE_CLIENT_SECRET or TASKMAN_GOOGLE_CLIENT_SECRET_FILE, not both.")
    secret = direct
    if file_name:
        try:
            secret = Path(file_name).expanduser().read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise StorageConfigError(
                f"Cannot read the file named by TASKMAN_GOOGLE_CLIENT_SECRET_FILE: {exc.strerror}."
            ) from None
    if not secret:
        raise StorageConfigError("Browser login needs TASKMAN_GOOGLE_CLIENT_SECRET or TASKMAN_GOOGLE_CLIENT_SECRET_FILE.")
    public_url = environ.get("TASKMAN_PUBLIC_URL", "").strip().rstrip("/")
    parts = urlsplit(public_url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise StorageConfigError(
            "Browser login needs TASKMAN_PUBLIC_URL: the address that people open, for example https://taskman.example.com."
        )
    emails, domains = _names(environ.get("TASKMAN_ALLOWED_EMAILS", "")), _names(environ.get("TASKMAN_ALLOWED_DOMAINS", ""))
    if not emails and not domains:
        raise StorageConfigError("Browser login needs TASKMAN_ALLOWED_EMAILS or TASKMAN_ALLOWED_DOMAINS.")
    return LoginSettings(client_id, secret, public_url, emails, domains)


def local_path(value: str) -> str:
    """``value`` when it is a path on this server, else ``/``: a sign-in never sends the browser to another site."""
    try:
        parts = urlsplit(value)
    except ValueError:  # for example "//[": not a valid address
        return "/"
    if (not value.startswith("/") or value.startswith("//") or "\\" in value or parts.scheme or parts.netloc
            or len(value) > 2000 or any(ord(char) < 32 for char in value)):
        return "/"
    return value


class LoginError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message


def challenge_for(verifier: str) -> str:
    """The PKCE S256 challenge of a verifier (RFC 7636)."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _claims(id_token: str) -> dict[str, Any]:
    """The claims of an ID token.

    The server receives the ID token straight from the provider's token
    endpoint over HTTPS, so the TLS connection proves the issuer and the
    signature check is not needed (OpenID Connect Core 1.0, section 3.1.3.7).
    """
    try:
        payload = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        raise LoginError(502, "Google returned an ID token that Taskman cannot read.") from None
    if not isinstance(claims, dict):
        raise LoginError(502, "Google returned an ID token that Taskman cannot read.")
    return claims


def _error_code(exc: urllib.error.HTTPError) -> str:
    """The OAuth error code of a refused request (RFC 6749, section 5.2), such as ``invalid_client``, or ``""``.

    Only the code: ``error_description`` is free text of the provider.
    """
    try:
        answer = json.loads(exc.read(4096))
    except (OSError, ValueError, http.client.HTTPException):
        return ""
    code = answer.get("error") if isinstance(answer, dict) else None
    return code if isinstance(code, str) and _ERROR_CODE.fullmatch(code) else ""


def _post_form(url: str, form: dict[str, str]) -> dict[str, Any]:
    request = urllib.request.Request(url, data=urlencode(form).encode("ascii"), method="POST")
    request.add_header("Content-Type", "application/x-www-form-urlencoded")
    request.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        code = _error_code(exc)
        detail = f"HTTP status {exc.code}, {code}" if code else f"HTTP status {exc.code}"
        raise LoginError(502, f"Google refused the sign-in ({detail}).") from None
    except (urllib.error.URLError, OSError, ValueError):
        raise LoginError(502, "Taskman cannot reach Google to finish the sign-in.") from None


class Logins:
    """The login steps. Each step keeps its state in the ``logins`` table, so any server instance can serve it."""

    def __init__(self, store: SqlStore, settings: LoginSettings,
                 post_form: Callable[[str, dict[str, str]], dict[str, Any]] = _post_form) -> None:
        self.store, self.settings, self._post_form = store, settings, post_form

    def _q(self, statement: str, params: tuple = ()) -> Any:
        return self.store.conn.execute(self.store.dialect.sql(statement), params)

    @property
    def _redirect_uri(self) -> str:
        return f"{self.settings.public_url}/auth/callback"

    def start(self, kind: str, query: dict[str, str]) -> str:
        """Record a new login and return the provider's sign-in address."""
        label = query.get("label", "").strip()
        if len(label) > 60:
            raise LoginError(400, "A label has 60 characters or fewer.")
        port = cli_state = challenge = None
        if kind == "web":
            # A web login keeps the page to return to where a CLI login keeps the CLI's state, and the
            # challenge of a key in a cookie of the browser that started it, as a CLI login keeps its PKCE challenge.
            cli_state = local_path(query.get("next", "/"))
            challenge = challenge_for(query.get("browser_key", ""))
        if kind == "cli":
            try:
                port = int(query.get("port", ""))
            except ValueError:
                port = 0
            if not 1024 <= port <= 65535:
                raise LoginError(400, "This login address is not valid: the port is missing or wrong.")
            cli_state, challenge = query.get("state", ""), query.get("challenge", "")
            if not _STATE.match(cli_state) or not _CHALLENGE.match(challenge):
                raise LoginError(400, "This login address is not valid. Run `taskman auth login` again.")
        state, nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        now = _now()
        with self.store.lock():
            # Anyone can start a login, and end it with an error, without a token. Only a row where
            # Google signed in a person who may use this server has a person; other rows go after 1 hour.
            self._q(
                "DELETE FROM logins WHERE created_at < ? AND (person IS NULL OR created_at < ?)",
                ((now - ANONYMOUS_KEPT).isoformat(), (now - SIGNED_IN_KEPT).isoformat()),
            )
            self._q(
                "INSERT INTO logins (state_hash, kind, cli_port, cli_state, code_challenge, label, nonce, verifier, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (_fingerprint(state), kind, port, cli_state, challenge, label, nonce, verifier, now.isoformat()),
            )
        return self.settings.provider.authorize_url + "?" + urlencode({
            "client_id": self.settings.client_id,
            "redirect_uri": self._redirect_uri,
            "response_type": "code",
            "scope": "openid email",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge_for(verifier),
            "code_challenge_method": "S256",
            "prompt": "select_account",
        })

    def finish(self, query: dict[str, str], browser_key: str = "") -> tuple[str, Any]:
        """Handle the provider's return. ``browser_key`` is the login cookie of the browser that returns.

        Gives ``("redirect", url)`` for the CLI, ``("token", html)`` for the token page, or
        ``("session", (token, page))`` for the web UI: a browser token and the page to return to.
        """
        state = query.get("state", "")
        now = _now()
        with self.store.lock():
            row = self._q(
                "SELECT id, kind, cli_port, cli_state, code_challenge, label, nonce, verifier, created_at FROM logins "
                "WHERE state_hash = ? AND finished_at IS NULL",
                (_fingerprint(state),),
            ).fetchone()
            if row is None:
                raise LoginError(400, "This sign-in is unknown or already used. Start the login again.")
            # One use only, also when a later check fails.
            self._q("UPDATE logins SET finished_at = ? WHERE id = ?", (now.isoformat(), row[0]))
        login_id, kind, port, cli_state, challenge, label, nonce, verifier, created_at = row
        if now - datetime.fromisoformat(created_at) > LOGIN_TIME:
            raise LoginError(400, "This sign-in took more than 10 minutes. Start the login again.")
        # A web sign-in ends only in the browser that started it, so nobody can give another person their session.
        if kind == "web" and not (browser_key and secrets.compare_digest(challenge_for(browser_key), challenge or "")):
            raise LoginError(400, "This sign-in was started in another browser. Open the page again to sign in.")
        if query.get("error"):
            raise LoginError(400, f"Google did not sign you in: {query['error']}.")
        if not query.get("code"):
            raise LoginError(400, "Google returned no sign-in code. Start the login again.")
        answer = self._post_form(self.settings.provider.token_url, {
            "grant_type": "authorization_code",
            "code": query["code"],
            "redirect_uri": self._redirect_uri,
            "client_id": self.settings.client_id,
            "client_secret": self.settings.client_secret,
            "code_verifier": verifier,
        })
        email = self._verified_email(_claims(str(answer.get("id_token", ""))), nonce)
        if kind == "token":
            # The page key lets this page, and no other, revoke the person's tokens for a short time.
            page_key = secrets.token_urlsafe(32)
            with self.store.lock():
                self._q("UPDATE logins SET person = ?, exchange_hash = ? WHERE id = ?",
                        (email, _fingerprint(page_key), login_id))
                _, token = create_token(self.store, email, label or "web page", TOKEN_DAYS)
            return "token", token_page(email, token, list_tokens(self.store, email), page_key)
        if kind == "web":
            _, token = create_token(self.store, email, "browser", SESSION_DAYS)
            return "session", (token, local_path(cli_state or "/"))
        code = secrets.token_urlsafe(32)
        with self.store.lock():
            self._q("UPDATE logins SET person = ?, exchange_hash = ? WHERE id = ?", (email, _fingerprint(code), login_id))
        return "redirect", f"http://127.0.0.1:{port}/callback?" + urlencode({"code": code, "state": cli_state})

    def _verified_email(self, claims: dict[str, Any], nonce: str) -> str:
        audience = claims.get("aud")
        audiences = audience if isinstance(audience, list) else [audience]
        expires = claims.get("exp")
        if (claims.get("iss") not in self.settings.provider.issuers or self.settings.client_id not in audiences
                or not isinstance(expires, (int, float)) or expires <= _now().timestamp()
                or claims.get("nonce") != nonce):
            raise LoginError(502, "Google returned an ID token that is not for this login.")
        email = str(claims.get("email") or "").strip().lower()
        if not email or claims.get("email_verified") not in (True, "true"):
            raise LoginError(403, "Google did not confirm an email address for this account.")
        # Google sets "hd" only for an account that a Google Workspace organization manages.
        # An email address alone does not prove membership: a personal Google account can use any address.
        workspace_domain = str(claims.get("hd") or "").strip().lower()
        if not self.settings.allows(email, workspace_domain):
            raise LoginError(403, f"{email} may not use this Taskman server. Ask its operator to add the address.")
        return email

    def exchange(self, data: dict[str, Any]) -> dict[str, str]:
        """Trade the one-time exchange code and the CLI's verifier for a token."""
        code, verifier = data.get("code"), data.get("verifier")
        if not isinstance(code, str) or not isinstance(verifier, str) or not code or not verifier:
            raise LoginError(400, "The exchange needs a code and a verifier.")
        now = _now()
        with self.store.lock():
            row = self._q(
                "SELECT id, code_challenge, label, person, finished_at FROM logins "
                "WHERE exchange_hash = ? AND kind = 'cli' AND exchanged_at IS NULL",
                (_fingerprint(code),),
            ).fetchone()
            if row is None:
                raise LoginError(400, "This login code is unknown or already used. Run `taskman auth login` again.")
            self._q("UPDATE logins SET exchanged_at = ? WHERE id = ?", (now.isoformat(), row[0]))
        _, challenge, label, person, finished_at = row
        if now - datetime.fromisoformat(finished_at) > EXCHANGE_TIME:
            raise LoginError(400, "This login code expired. Run `taskman auth login` again.")
        if not secrets.compare_digest(challenge_for(verifier), challenge):
            raise LoginError(400, "This login was started by another program. Run `taskman auth login` again.")
        _, token = create_token(self.store, person, label, TOKEN_DAYS)
        return {"token": token, "person": person}

    def revoke(self, form: dict[str, str]) -> tuple[int, str]:
        """Revoke a token of the person who signed in on the token page. Gives the status and the new page."""
        page_key = form.get("page", "")
        with self.store.lock():
            row = self._q(
                "SELECT person, finished_at FROM logins WHERE exchange_hash = ? AND kind = 'token' "
                "AND person IS NOT NULL",
                (_fingerprint(page_key),),
            ).fetchone() if page_key else None
        if row is None:
            raise LoginError(403, "This page is not from a sign-in on this server. Open /auth/token to sign in again.")
        person, finished_at = row
        if _now() - datetime.fromisoformat(finished_at) > PAGE_TIME:
            raise LoginError(403, "This page is more than 10 minutes old. Open /auth/token to sign in again.")
        token_id = form.get("token", "")
        if not _TOKEN_ID.match(token_id):
            raise LoginError(400, "The form names no token.")
        if revoke_token(self.store, int(token_id), person):
            status, message = 200, f"Revoked token {token_id}. The next request with it is refused."
        else:
            status, message = 404, f"No active token of yours has the ID {token_id}."
        return status, tokens_page(person, list_tokens(self.store, person), page_key, message)


def page(title: str, body: str) -> str:
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>{html.escape(title)}</title><style>"
        "body{font:16px/1.5 system-ui,sans-serif;max-width:40rem;margin:4rem auto;padding:0 1rem;color:#1f2328}"
        "code{display:block;padding:.75rem;background:#f6f8fa;border:1px solid #d0d7de;border-radius:6px;"
        "word-break:break-all;font-size:15px}"
        ".list{overflow-x:auto}table{border-collapse:collapse;font-size:14px}"
        "th,td{padding:.25rem .5rem;border-bottom:1px solid #d0d7de;text-align:left;white-space:nowrap}"
        "</style></head><body>" + body + "</body></html>"
    )


def _when(value: str | None, missing: str) -> str:
    return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M UTC") if value else missing


def _token_table(tokens: list[dict[str, Any]], page_key: str) -> str:
    """The person's tokens, with a revoke button for each token that is not revoked. Never a token value."""
    rows = []
    for row in tokens:
        # A screen reader names each button by its token, not only "Revoke".
        name = f"Revoke token {row['id']}" + (f" ({row['label']})" if row["label"] else "")
        action = "" if row["revoked_at"] else (
            "<form method=\"post\" action=\"/auth/token/revoke\">"
            f"<input type=\"hidden\" name=\"page\" value=\"{html.escape(page_key)}\">"
            f"<input type=\"hidden\" name=\"token\" value=\"{row['id']}\">"
            f"<button type=\"submit\" aria-label=\"{html.escape(name)}\">Revoke</button></form>"
        )
        cells = (str(row["id"]), row["label"] or "-", _when(row["created_at"], "-"), _when(row["expires_at"], "never"),
                 _when(row["last_used_at"], "never"), _when(row["revoked_at"], "no"))
        rows.append("<tr>" + "".join(f"<td>{html.escape(cell)}</td>" for cell in cells) + f"<td>{action}</td></tr>")
    return (
        "<h2>Your tokens</h2><div class=\"list\"><table><tr><th>ID</th><th>Label</th><th>Created</th>"
        "<th>Expires</th><th>Last used</th><th>Revoked</th><th></th></tr>" + "".join(rows) + "</table></div>"
        "<p>Revoke a token that you no longer use, or that someone else may have. "
        "The next request with a revoked token is refused. "
        "This page can revoke tokens for 10 minutes after you sign in.</p>"
    )


def token_page(email: str, token: str, tokens: list[dict[str, Any]], page_key: str) -> str:
    return page("Taskman token", (
        f"<h1>Your Taskman token</h1><p>Signed in as {html.escape(email)}.</p>"
        f"<code>{html.escape(token)}</code>"
        "<p>Copy it now. This page does not show it again. It expires in 90 days.</p>"
        "<p>On the machine without a browser, run <b>taskman auth login --with-token</b> and paste the token.</p>"
        + _token_table(tokens, page_key)
    ))


def tokens_page(email: str, tokens: list[dict[str, Any]], page_key: str, message: str) -> str:
    return page("Taskman tokens", (
        f"<h1>Your Taskman tokens</h1><p>Signed in as {html.escape(email)}.</p>"
        f"<p><b>{html.escape(message)}</b></p>" + _token_table(tokens, page_key)
    ))


def token_error_page(message: str) -> str:
    return page("Taskman tokens", f"<h1>No token revoked</h1><p>{html.escape(message)}</p>")


def error_page(message: str) -> str:
    # The CLI listens on 127.0.0.1 and gets no answer when the login fails on the server.
    return page("Taskman login failed", (
        f"<h1>Login failed</h1><p>{html.escape(message)}</p>"
        "<p>In the browser, <a href=\"/auth/web\">sign in again</a>. "
        "A <b>taskman auth login</b> command that waits in a terminal does not stop by itself. "
        "Press Ctrl+C in that terminal, then run the command again.</p>"
    ))


def sign_in_page(next_page: str, message: str = "") -> str:
    """The sign-in form of the web UI on a server without Google sign-in: a personal access token."""
    note = f"<p><b>{html.escape(message)}</b></p>" if message else ""
    return page("Sign in to Taskman", (
        "<h1>Sign in to Taskman</h1>" + note +
        "<p>Paste a personal access token. On the machine of the server, "
        "<b>taskman token create --person NAME</b> prints one.</p>"
        "<form method=\"post\" action=\"/auth/web\">"
        f"<input type=\"hidden\" name=\"next\" value=\"{html.escape(next_page)}\">"
        "<p><label>Token <input type=\"password\" name=\"token\" autocomplete=\"off\" required autofocus "
        "size=\"50\"></label></p><p><button type=\"submit\">Sign in</button></p></form>"
        "<p>The browser keeps a session token of its own for 30 days. Sign out revokes it.</p>"
    ))


def signed_out_page() -> str:
    return page("Signed out of Taskman", "<h1>Signed out</h1><p><a href=\"/auth/web\">Sign in again</a></p>")
