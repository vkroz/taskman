"""`taskmanctl serve` and `taskmanctl token` — run the Taskman server and manage the tokens in its database.

``serve`` and ``token create|list|revoke`` open the database of the storage
settings directly. They run on the machine of the server, not on the machines
that call it. ``taskman`` never opens a database: a person manages their own
tokens through the server with ``taskman config token`` or on the Tokens page.
"""
from __future__ import annotations

import os
import signal
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import typer

from taskman.storage.settings import storage_settings
from taskman.storage.sql_store import SqlStore, open_sql_store
from taskman.storage.store import StorageConfigError, StorageError

token_app = typer.Typer(help="Create, list and revoke the tokens of every person in the database of the server.",
                        no_args_is_help=True)


@contextmanager
def _database() -> Iterator[SqlStore]:
    """The server's database. A settings or storage error ends the command."""
    try:
        store = open_sql_store(storage_settings())
    except StorageConfigError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None
    try:
        yield store
    except StorageError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from None
    finally:
        store.close()


def serve(
    host: str = typer.Option("127.0.0.1", "--host", help="Address to listen on. Use 0.0.0.0 in a container."),
    port: int | None = typer.Option(None, "--port", help="Port to listen on. Default: the PORT variable, or 8080."),
) -> None:
    """Run the Taskman server that the CLI calls."""
    from taskman.server import make_server

    if port is None:
        try:
            port = int(os.environ.get("PORT", "") or 8080)
        except ValueError:
            typer.echo("Error: PORT must be a number.", err=True)
            raise typer.Exit(2) from None
    from taskman.login import Logins, login_settings

    try:
        settings = login_settings()
    except StorageConfigError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None
    with _database() as store:
        try:
            server = make_server(host, port, store, logins=Logins(store, settings) if settings else None)
        except (OSError, OverflowError) as exc:  # OverflowError: a port out of the range 0-65535
            typer.echo(f"Error: Taskman cannot listen on {host}:{port}: {getattr(exc, 'strerror', None) or exc}", err=True)
            raise typer.Exit(2) from None
        if settings:
            typer.echo(f"Browser login with Google is on for {settings.public_url}.")
        else:
            typer.echo("Browser login is off: TASKMAN_GOOGLE_CLIENT_ID is not set. Tokens work.")
        # serve_forever must not be stopped from its own thread.
        signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown).start())
        typer.echo(f"Taskman server listens on http://{host}:{server.server_port}/  (Ctrl+C to stop)")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            typer.echo("\nShutting down.")
        finally:
            server.server_close()


@token_app.command("create")
def token_create(
    person: str = typer.Option(..., "--person", help="Name of the person the token stands for. A new name adds the person."),
    label: str = typer.Option("", "--label", help="Where the token is used, for example a machine name."),
    days: int = typer.Option(90, "--days", help="Days until the token expires."),
) -> None:
    """Create a personal access token for a person in the database. The token is shown one time."""
    from taskman.storage.accounts import create_token

    with _database() as store:
        token_id, token = create_token(store, person, label, days)
    typer.echo(f"Token {token_id} for {person.strip()}, valid for {days} days. Store it now; it is not shown again.", err=True)
    typer.echo(token)


@token_app.command("list")
def token_list() -> None:
    """List the tokens of every person in the database, oldest first. Never shows a token's value."""
    from taskman.storage.accounts import KIND_NAMES, list_tokens

    with _database() as store:
        rows = list_tokens(store)
    if not rows:
        typer.echo("(no tokens)")
    for row in rows:
        state = f"revoked {row['revoked_at']}" if row["revoked_at"] else "not revoked"
        typer.echo(f"{row['id']}  {row['person']}  {row['label'] or '-'}  {KIND_NAMES.get(row['kind'], row['kind'])}  "
                   f"created {row['created_at']}  last used {row['last_used_at'] or 'never'}  "
                   f"expires {row['expires_at'] or 'never'}  {state}")


@token_app.command("revoke")
def token_revoke(token_id: int = typer.Argument(..., help="Token ID from `taskmanctl token list`.")) -> None:
    """Revoke the token of any person in the database. The next call with it is refused."""
    from taskman.storage.accounts import revoke_token

    with _database() as store:
        revoked = revoke_token(store, token_id)
    if not revoked:
        typer.echo(f"Error: no active token has the ID {token_id}.", err=True)
        raise typer.Exit(1)
    typer.echo(f"Revoked token {token_id}.")
