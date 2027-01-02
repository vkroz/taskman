"""Persons and their access tokens, in the server's SQL database.

A token is a secret string that stands for one person. The database keeps
only a SHA-256 fingerprint of it, so a copy of the database holds no usable
token.

Each token has a kind. ``taskman auth login`` makes a machine login, which
does not expire. A person makes a personal access token on purpose, on the
Tokens page or with ``taskman auth token create``. A browser that signs in
to the workspace UI gets a browser session.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from taskman.storage.sql_store import SqlStore
from taskman.storage.store import StorageError

TOKEN_PREFIX = "tmn_"
MACHINE_LOGIN, PERSONAL_ACCESS_TOKEN, BROWSER_SESSION = "machine_login", "personal_access_token", "browser_session"
KINDS = (MACHINE_LOGIN, PERSONAL_ACCESS_TOKEN, BROWSER_SESSION)
# The kind of a token in text for people.
KIND_NAMES = {MACHINE_LOGIN: "machine login", PERSONAL_ACCESS_TOKEN: "personal access token",
              BROWSER_SESSION: "browser session"}
_TOUCH_AFTER = timedelta(minutes=1)


def person_name_fault(name: str) -> str | None:
    """Why ``name`` cannot name a person, or ``None``.

    Taskman stores the author of an agent's change as ``AGENT for PERSON``. The text after the last ``" for "`` is
    the person, so a name that holds ``" for "``, or starts with ``"for "``, would read as another person.
    """
    if not 1 <= len(name) <= 60:
        return "a person name has 1 to 60 characters"
    if " for " in f" {name}":
        return 'a person name cannot contain " for " or start with "for "'
    return None


def _fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _q(store: SqlStore, statement: str, params: tuple = ()) -> Any:
    return store.conn.execute(store.dialect.sql(statement), params)


def create_token(store: SqlStore, person: str, label: str = "", days: int | None = None,
                 kind: str = PERSONAL_ACCESS_TOKEN) -> tuple[int, str]:
    """Create a token for a person, adding the person when new. Returns the token ID and the token.

    Without ``days`` the token does not expire. The token is returned here only; it cannot be read back later.
    """
    person = person.strip()
    fault = person_name_fault(person)
    if fault:
        raise StorageError(fault)
    if kind not in KINDS:
        raise StorageError(f"unknown token kind: {kind}")
    if days is not None and days < 1:
        raise StorageError("a token is valid for 1 day or more")
    now = datetime.now(timezone.utc)
    expires = (now + timedelta(days=days)).isoformat() if days else None
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    with store.lock():
        _q(store, "INSERT INTO persons (name, created_at) VALUES (?, ?) ON CONFLICT (name) DO NOTHING",
           (person, now.isoformat()))
        person_id = _q(store, "SELECT id FROM persons WHERE name = ?", (person,)).fetchone()[0]
        token_id = _q(
            store,
            "INSERT INTO tokens (person_id, token_hash, label, kind, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?) "
            "RETURNING id",
            (person_id, _fingerprint(token), label.strip(), kind, now.isoformat(), expires),
        ).fetchone()[0]
    return token_id, token


def person_for_token(store: SqlStore, token: str) -> str | None:
    """The person a valid token stands for, or ``None`` for an unknown, expired or revoked token."""
    now = datetime.now(timezone.utc)
    with store.lock():
        row = _q(
            store,
            "SELECT t.id, p.name, t.expires_at, t.revoked_at, t.last_used_at FROM tokens t "
            "JOIN persons p ON p.id = t.person_id WHERE t.token_hash = ?",
            (_fingerprint(token),),
        ).fetchone()
        if row is None:
            return None
        token_id, person, expires_at, revoked_at, last_used_at = row
        if revoked_at or (expires_at and datetime.fromisoformat(expires_at) <= now):
            return None
        if not last_used_at or now - datetime.fromisoformat(last_used_at) >= _TOUCH_AFTER:
            _q(store, "UPDATE tokens SET last_used_at = ? WHERE id = ?", (now.isoformat(), token_id))
    return person


def list_tokens(store: SqlStore, person: str | None = None) -> list[dict[str, Any]]:
    """Every token without its secret, oldest first. With ``person``, only the tokens of that person."""
    where, params = (" WHERE p.name = ?", (person,)) if person is not None else ("", ())
    with store.lock():
        rows = _q(
            store,
            "SELECT t.id, p.name, t.label, t.kind, t.created_at, t.expires_at, t.last_used_at, t.revoked_at "
            f"FROM tokens t JOIN persons p ON p.id = t.person_id{where} ORDER BY t.id",
            params,
        ).fetchall()
    fields = ("id", "person", "label", "kind", "created_at", "expires_at", "last_used_at", "revoked_at")
    return [dict(zip(fields, row)) for row in rows]


def list_people(store: SqlStore) -> list[dict[str, Any]]:
    """Each person, by name, with each of their tokens without its secret, oldest first. Also a person with no token."""
    with store.lock():
        rows = _q(
            store,
            "SELECT p.name, t.id, t.label, t.kind, t.created_at, t.expires_at, t.last_used_at, t.revoked_at "
            "FROM persons p LEFT JOIN tokens t ON t.person_id = p.id ORDER BY p.name, t.id",
        ).fetchall()
    fields = ("id", "label", "kind", "created_at", "expires_at", "last_used_at", "revoked_at")
    people: dict[str, list[dict[str, Any]]] = {}
    for name, *token in rows:
        tokens = people.setdefault(name, [])
        if token[0] is not None:
            tokens.append(dict(zip(fields, token)))
    return [{"person": name, "tokens": tokens} for name, tokens in people.items()]


def token_info(store: SqlStore, token: str) -> dict[str, Any] | None:
    """The ID and the kind of a token, or ``None`` for an unknown token."""
    with store.lock():
        row = _q(store, "SELECT id, kind FROM tokens WHERE token_hash = ?", (_fingerprint(token),)).fetchone()
    return {"id": row[0], "kind": row[1]} if row else None


def revoke_own_token(store: SqlStore, token: str) -> None:
    """Revoke the token itself, for a logout."""
    with store.lock():
        _q(store, "UPDATE tokens SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
           (datetime.now(timezone.utc).isoformat(), _fingerprint(token)))


def revoke_token(store: SqlStore, token_id: int, person: str | None = None) -> bool:
    """Revoke a token. Returns ``False`` when no active token has this ID.

    With ``person``, only a token of that person: the token of another person counts as no token.
    """
    with store.lock():
        row = _q(store, "SELECT t.revoked_at, p.name FROM tokens t JOIN persons p ON p.id = t.person_id "
                 "WHERE t.id = ?", (token_id,)).fetchone()
        if row is None or row[0] or (person is not None and row[1] != person):
            return False
        _q(store, "UPDATE tokens SET revoked_at = ? WHERE id = ?",
           (datetime.now(timezone.utc).isoformat(), token_id))
    return True
