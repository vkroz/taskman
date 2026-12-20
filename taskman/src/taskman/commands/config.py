"""`config` commands: name Taskman servers as contexts and choose the current one.

A context here is a server: a name, a backend kind and a server address, kept in
``config.toml`` beside the login file. It is not ``taskman task context KEY``, which
shows the shared state of a work item. The context commands follow ``kubectl
config``. They never log in and never contact a server.
"""
from __future__ import annotations

import typer

from taskman.storage.config import Config, Context, check_name, load_config, save_config
from taskman.storage.credentials import saved_token
from taskman.storage.remote import check_server_url
from taskman.storage.store import StorageConfigError

config_app = typer.Typer(
    help="Name Taskman servers as contexts and choose the current one. "
         "A context here is a server, not the item state of `taskman task context KEY`.",
    no_args_is_help=True,
)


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
