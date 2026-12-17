"""`serve` and `token create` commands — run the Taskman server and create a token in its database.

``serve`` and ``token create`` open the database of the storage settings
directly. They run on the machine of the server, not on the machines that
call it. A person manages their own tokens on the server with ``taskman config
token`` or on the Tokens page.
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

token_app = typer.Typer(help="Create a token in the database of a Taskman server.", no_args_is_help=True)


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
    person: str = typer.Option(..., "--person", help="Name of the person the token stands for."),
    label: str = typer.Option("", "--label", help="Where the token is used, for example a machine name."),
    days: int = typer.Option(90, "--days", help="Days until the token expires."),
    database: bool = typer.Option(False, "--database", help="Create it in the database of the storage settings. "
                                  "Needed when a server is set."),
) -> None:
    """Create a personal access token for a person in the database. The token is shown one time.

    With a server set, a person makes a token on the server's Tokens page or with `taskman config token create`.
    """
    from taskman.storage.accounts import create_token
    from taskman.storage.remote import server_url

    try:
        server = "" if database else server_url()
    except StorageConfigError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None
    if server:
        # The server has no command to create a token: this would write to a local database, not to the server.
        typer.echo(f"Error: a server is set ({server}), and `token create` does not use it. Make your token on "
                   f"the Tokens page {server}/tokens, or run: taskman config token create NAME. "
                   "To create a token in the database of the storage settings, add --database.", err=True)
        raise typer.Exit(2)
    with _database() as store:
        token_id, token = create_token(store, person, label, days)
    typer.echo(f"Token {token_id} for {person.strip()}, valid for {days} days. Store it now; it is not shown again.", err=True)
    typer.echo(token)
