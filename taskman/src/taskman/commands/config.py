"""`config` commands: name Taskman servers as contexts and choose the current one.

A context here is a server: a name, a backend kind and a server address, kept in
``config.toml`` beside the login file. It is not ``taskman context KEY``, which
shows the shared state of a work item. The context commands follow ``kubectl
config``. They never log in and never contact a server.

``config token`` lists, creates and revokes the person's own tokens on the
server of the current context, through the server's API. With ``--all``,
``--person`` and ``--any-person``, an administrator of the server manages the
tokens of all people.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

import typer

from taskman.storage.accounts import KIND_NAMES
from taskman.storage.config import Config, Context, check_name, load_config, save_config
from taskman.storage.credentials import saved_token
from taskman.storage.remote import RemoteStore, check_server_url, open_remote_store, server_url
from taskman.storage.store import StorageConfigError, StorageError

config_app = typer.Typer(
    help="Name Taskman servers as contexts and choose the current one. "
         "A context here is a server, not the item state of `taskman context KEY`.",
    no_args_is_help=True,
)
token_app = typer.Typer(
    help="List, create and revoke your own tokens on the server of the current context. "
         "An administrator of the server also manages the tokens of other people.",
    no_args_is_help=True,
)
config_app.add_typer(token_app, name="token")


def _fail(message: str, code: int = 1) -> None:
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(code)


def _load() -> Config:
    try:
        return load_config()
    except StorageConfigError as exc:
        _fail(str(exc), 2)


def _save(config: Config) -> None:
    try:
        save_config(config)
    except StorageConfigError as exc:
        _fail(str(exc), 2)


def _known(config: Config, name: str) -> None:
    if name not in config.contexts:
        known = ", ".join(config.contexts) or "none"
        _fail(f"No context {name}. Known contexts: {known}.")


@config_app.command("set-context")
def set_context(
    name: str = typer.Argument(..., help="Context name: 1 to 63 letters, digits, -, _ or ."),
    server: str = typer.Option(..., "--server", help="Server address: https://, or http:// on this computer."),
) -> None:
    """Add a context, or change the server of a context. Does not log in.

    The first context becomes the current one. Otherwise the current context stays.
    """
    try:
        check_name(name)
        url = check_server_url(server)
    except (ValueError, StorageConfigError) as exc:
        _fail(str(exc), 2)
    config = _load()
    config.contexts[name] = Context(backend="taskman", server=url)
    if not config.current:
        config.current = name
    _save(config)
    typer.echo(f"Context {name} uses {url}." + (" It is the current context." if config.current == name else ""))


@config_app.command("use-context")
def use_context(name: str = typer.Argument(..., help="Name of a known context.")) -> None:
    """Make NAME the current context. Later commands use its server."""
    config = _load()
    _known(config, name)
    config.current = name
    _save(config)
    typer.echo(f"The current context is {name} ({config.contexts[name].server}).")


@config_app.command("get-contexts")
def get_contexts() -> None:
    """List the contexts: * marks the current one. Shows whether a token is saved, never the token."""
    config = _load()
    if not config.contexts:
        typer.echo("No contexts. Add one: taskman config set-context NAME --server URL")
        return
    try:
        rows = [("*" if name == config.current else "", name, context.backend, context.server,
                 "saved" if saved_token(context.server) else "none") for name, context in config.contexts.items()]
    except StorageConfigError as exc:
        _fail(str(exc), 2)
    rows.insert(0, ("CURRENT", "NAME", "BACKEND", "SERVER", "TOKEN"))
    widths = [max(len(row[column]) for row in rows) for column in range(4)]
    for row in rows:
        typer.echo("  ".join(cell.ljust(width) for cell, width in zip(row, widths)) + "  " + row[4])


@config_app.command("current-context")
def current_context() -> None:
    """Print the name of the current context."""
    config = _load()
    if not config.current:
        _fail("No current context. Run: taskman config use-context NAME")
    typer.echo(config.current)


@config_app.command("delete-context")
def delete_context(name: str = typer.Argument(..., help="Name of a known context.")) -> None:
    """Remove a context. Its saved token stays: the output names how to revoke it."""
    config = _load()
    _known(config, name)
    url = config.contexts.pop(name).server
    if config.current == name:
        config.current = None
    _save(config)
    typer.echo(f"Context {name} is deleted." + ("" if config.current else " No context is current."))
    try:
        orphan = saved_token(url) and config.name_for_server(url) is None
    except StorageConfigError:
        orphan = False
    if orphan:
        typer.echo(f"Warning: the token of {url} stays saved on this computer and valid on the server. "
                   f"To revoke it now, run: taskman auth login --server {url}, then taskman auth logout", err=True)


# ---- your tokens on the server ----------------------------------------------


def _remote() -> RemoteStore:
    """The server of the current context, with the saved token. No server or no login ends the command."""
    try:
        if not server_url():
            _fail("No current context. Add one: taskman config set-context NAME --server URL, "
                  "then run: taskman auth login", 2)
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
    as_json: bool = typer.Option(False, "--json", help="Emit the fields of the server API as JSON."),
    all_people: bool = typer.Option(False, "--all", help="Administrators only: each person and each of their tokens."),
) -> None:
    """List your tokens on the server of the current context. Never shows a token's value."""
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
            _fail("Name the token, for example: taskman config token create laptop", 2)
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
    token_id: int = typer.Argument(..., help="Token ID from `taskman config token list`."),
    any_person: bool = typer.Option(False, "--any-person", help="Administrators only: revoke the token of any person."),
) -> None:
    """Revoke one of your tokens. The next call with it is refused."""
    remote = _remote()
    _on_server(lambda: remote.revoke_any_token(token_id) if any_person else remote.revoke_token(token_id))
    typer.echo(f"Revoked token {token_id}.")
