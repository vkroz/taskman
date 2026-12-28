"""`auth token` commands: list, create and revoke tokens through the server's API.

With ``--all``, ``--person`` and ``--any-person``, an administrator of the
server manages the tokens of all people.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

import typer

from taskman.commands.screens import HelpGroup
from taskman.storage.accounts import KIND_NAMES
from taskman.storage.remote import RemoteStore, open_remote_store, server_url
from taskman.storage.store import NO_SERVER, StorageConfigError, StorageError

token_app = typer.Typer(
    help="List, create and revoke your access tokens. An administrator also manages those of other people.",
    cls=HelpGroup,
)


def _fail(message: str, code: int = 1) -> None:
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(code)


def _remote() -> RemoteStore:
    """The server, with the saved token. No server or no login ends the command."""
    try:
        if not server_url():
            _fail(NO_SERVER, 2)
        return open_remote_store()
    except StorageConfigError as exc:
        _fail(str(exc), 2)


def _on_server(request: Callable[[], Any]) -> Any:
    """The answer of a request to the server. An error answer ends the command."""
    try:
        return request()
    except StorageConfigError as exc:
        _fail(str(exc), 2)
    except StorageError as exc:
        _fail(str(exc))
    except (KeyError, ValueError) as exc:
        _fail(f"{exc.args[0]}.")


def _when(value: str | None, missing: str) -> str:
    return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M UTC") if value else missing


def _token_line(row: dict[str, Any], person: str | None = None) -> str:
    revoked = f"revoked {_when(row['revoked_at'], '')}" if row["revoked_at"] else "not revoked"
    kind = KIND_NAMES.get(row.get("kind"), row.get("kind") or "-")
    owner = f"{person}  " if person is not None else ""
    return (f"{row['id']}  {owner}{row['label'] or '-'}  {kind}  created {_when(row['created_at'], '-')}  "
            f"last used {_when(row['last_used_at'], 'never')}  expires {_when(row['expires_at'], 'never')}  {revoked}")


@token_app.command("list")
def token_list(
    as_json: bool = typer.Option(False, "--json", help="Print the fields of the server API as JSON."),
    all_people: bool = typer.Option(False, "--all", help="Administrators only: each person and each of their tokens."),
) -> None:
    """List your tokens on the server. Never shows a token's value."""
    if all_people:
        people = _on_server(_remote().all_tokens)
        if as_json:
            typer.echo(json.dumps(people, indent=2))
            return
        for entry in people:
            if not entry["tokens"]:
                typer.echo(f"-  {entry['person']}  (no tokens)")
            for row in entry["tokens"]:
                typer.echo(_token_line(row, entry["person"]))
        if not people:
            typer.echo("(no people)")
        return
    tokens = _on_server(_remote().tokens)
    if as_json:
        typer.echo(json.dumps(tokens, indent=2))
        return
    if not tokens:
        typer.echo("(no tokens)")
    for row in tokens:
        typer.echo(_token_line(row))


@token_app.command("create")
def token_create(
    name: str | None = typer.Argument(None, help="Name of the token: 1 to 60 characters. Optional with --person."),
    person: str | None = typer.Option(None, "--person", help="Administrators only: make the token for this person. "
                                      "A new name adds the person."),
) -> None:
    """Create a personal access token that expires after 90 days. Prints only the token, one time."""
    if person is None:
        if name is None:
            _fail("Name the token, for example: taskman auth token create laptop", 2)
        created = _on_server(lambda: _remote().create_token(name))
        owner = ""
    else:
        created = _on_server(lambda: _remote().issue_token(person, name or ""))
        owner = f" for {created['person']}"
    typer.echo(f"Token {created['id']}{owner} ({created['label'] or '-'}) expires {_when(created['expires_at'], 'never')}. "
               "Store it now; it is not shown again. On another computer: taskman auth login --with-token", err=True)
    typer.echo(created["token"])


@token_app.command("revoke")
def token_revoke(
    token_id: int = typer.Argument(..., help="Token ID from `taskman auth token list`."),
    any_person: bool = typer.Option(False, "--any-person", help="Administrators only: revoke the token of any person."),
) -> None:
    """Revoke one of your tokens. The next call with it is refused."""
    remote = _remote()
    _on_server(lambda: remote.revoke_any_token(token_id) if any_person else remote.revoke_token(token_id))
    typer.echo(f"Revoked token {token_id}.")
