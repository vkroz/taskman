"""`url` command: print the address of the workspace UI.

The Taskman server hosts the UI, so its address is the address of the server
of the login, or of ``TASKMAN_SERVER_URL``. The command needs no token.
"""
from __future__ import annotations

import typer

from taskman.storage.remote import check_server_url, server_url
from taskman.storage.store import StorageConfigError

NO_SERVER = ("No Taskman server is set. The Taskman server hosts the workspace UI. "
             "Run `taskman init` to start the local server, or `taskman auth login --server URL`.")


def url() -> None:
    """Print the address of the workspace UI: the Taskman server that the CLI uses."""
    try:
        address = server_url()
        if not address:
            typer.echo(f"Error: {NO_SERVER}", err=True)
            raise typer.Exit(2)
        typer.echo(check_server_url(address))
    except StorageConfigError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None
