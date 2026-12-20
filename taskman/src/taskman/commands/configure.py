"""`configure`: set the Taskman server that this computer uses. It never logs in and never contacts a server."""
from __future__ import annotations

import os
import sys

import typer

from taskman.storage.config import Context, load_config, name_for_address, save_config
from taskman.storage.credentials import saved_token
from taskman.storage.remote import check_server_url
from taskman.storage.store import StorageConfigError


def _can_ask() -> bool:
    return sys.stdin.isatty()


def configure(
    server: str | None = typer.Option(
        None, "--server", metavar="URL", help="Server address, for example https://taskman.example.com. Without it, the command asks."
    ),
) -> None:
    """Set the server that this computer uses.

    The address must use https, except for a server on this computer. TASKMAN_SERVER_URL wins over the saved server. Next, run `taskman auth login`.
    """
    try:
        config = load_config()
        try:
            old = config.current_server()
        except StorageConfigError:
            old = ""  # The saved server cannot be used: this command replaces it.
        if server is None:
            if not _can_ask():
                raise StorageConfigError("There is no terminal to ask for the server. Run: taskman configure --server URL")
            server = typer.prompt("Server URL", default=old or None)
        url = check_server_url(server)
        name = config.name_for_server(url)
        if not name:  # Never replace the entry of another server.
            name = base = name_for_address(url)
            number = 2
            while name in config.contexts:
                name, number = f"{base}-{number}", number + 1
        config.contexts[name] = Context(backend="taskman", server=url)
        config.current = name
        save_config(config)
        logged_in = bool(saved_token(url))
        old_login = old not in ("", url) and bool(saved_token(old))
    except StorageConfigError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None

    typer.echo("Saved.")
    if os.environ.get("TASKMAN_SERVER_URL", "").strip():
        typer.echo("Warning: TASKMAN_SERVER_URL is set in the environment and wins over this server.", err=True)
    elif os.environ.get("TASKMAN_TOKEN", "").strip():
        typer.echo(f"Warning: TASKMAN_TOKEN is set in the environment. The CLI sends it to {url}.", err=True)
    if old_login:
        typer.echo(f"The login for {old} stays saved and valid. To revoke it, run:\n"
                   f"  TASKMAN_SERVER_URL={old} taskman auth logout")
    if logged_in:
        typer.echo(f"A login for {url} is already saved. To check it, run: taskman auth status")
    typer.echo("\nNext:" + ("" if logged_in else "\n  taskman auth login") + "\n  taskman install")
