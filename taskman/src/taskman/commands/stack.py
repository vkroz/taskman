"""`start`, `stop`, `restart`, `status` and `logs`: control the local Taskman stack of `taskmanctl init`.

The stack is the Compose project in ``server_dir()``: Postgres (``db``), the
schema upgrade (``upgrade``) and the server (``server``). Docker keeps the
state and the logs of its containers, so these commands keep no files of their own.
``start`` never runs the ``upgrade`` service: it applies no schema version.
``stop`` keeps the volumes, so the next ``start`` sees the same database.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

import typer

from taskman.commands import init as setup
from taskman.commands.init import InitError
from taskman.storage.config import load_config, save_config
from taskman.storage.credentials import save_token, saved_token
from taskman.storage.store import StorageConfigError

NOT_SET_UP = "The local Taskman server is not set up. Run: taskmanctl init"


def _folder():
    """The folder of the set-up stack. Raises ``InitError`` before `taskmanctl init`."""
    folder = setup.server_dir()
    if not (folder / "compose.yaml").is_file() or not (folder / ".env").is_file():
        raise InitError(NOT_SET_UP)
    return folder


def _port(folder) -> int:
    return int(setup.read_env(folder / ".env").get("TASKMAN_PORT") or setup.DEFAULT_PORT)


def _address(port: int) -> str:
    return f"http://127.0.0.1:{port}"


def answers(port: int) -> bool:
    """True when the server on the port answers its readiness check."""
    try:
        with urllib.request.urlopen(f"{_address(port)}/readyz", timeout=3) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError, ValueError):
        return False


def _states(folder) -> dict[str, str]:
    """The state of each container of the stack, for example ``{"db": "running (healthy)"}``."""
    output = setup.docker(["compose", "ps", "--all", "--format", "json"], folder, capture=True).strip()
    if not output:
        return {}
    # Compose 2.21 and later print one JSON object per line; earlier versions print one array.
    rows = json.loads(output) if output.startswith("[") else [json.loads(line) for line in output.splitlines() if line.strip()]
    states = {}
    for row in rows:
        state = row.get("State", "")
        health = row.get("Health", "")
        states[row.get("Service", "")] = f"{state} ({health})" if health else state
    return states


def _set_port(folder, port: int) -> None:
    """Write the published port to the stack's .env. The next `docker compose up` uses it."""
    path = folder / ".env"
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if not line.startswith("TASKMAN_PORT=")]
    path.write_text("\n".join([*lines, f"TASKMAN_PORT={port}"]) + "\n", encoding="utf-8")


def _move_login(old: str, new: str) -> None:
    """Move each context of the local server, and its saved token, to the new address.

    The local server has no browser login, so the token moves with it.
    """
    try:
        config = load_config()
        names = [name for name, context in config.contexts.items() if context.server == old]
        if not names:
            return
        token = saved_token(old)
        if token:
            save_token(new, token)
        for name in names:
            config.contexts[name].server = new
        save_config(config)
    except StorageConfigError as exc:
        raise InitError(str(exc)) from None
    typer.echo(f"The CLI login moves to {new}: context {', '.join(names)}.")


def _fail(exc: InitError) -> None:
    typer.echo(f"Error: {exc}", err=True)
    raise typer.Exit(1) from None


def _start(foreground: bool, port: int | None) -> None:
    folder = _folder()
    setup.check_docker(folder)
    current = _port(folder)
    if port is not None and port != current:
        setup.check_port(port, folder)
        _set_port(folder, port)
        _move_login(_address(current), _address(port))
        current = port
    elif _states(folder).get("server", "").startswith("running") and not foreground:
        typer.echo(f"The local Taskman server already runs at {_address(current)}.")
        return
    else:
        setup.check_port(current, folder)
    # --no-deps: the server depends on the upgrade service, and start applies no schema version.
    setup.docker(["compose", "up", "--detach", "--wait", "db"], folder)
    if foreground:
        typer.echo(f"The Taskman server starts at {_address(current)}. Press Ctrl+C to stop it.")
        try:
            setup.docker(["compose", "up", "--no-deps", "server"], folder)
        except KeyboardInterrupt:
            typer.echo("\nThe Taskman server is stopped.")
        return
    setup.docker(["compose", "up", "--detach", "--wait", "--no-deps", "server"], folder)
    typer.echo(f"The local Taskman server runs at {_address(current)}.")


def _stop() -> None:
    folder = _folder()
    setup.check_docker(folder)
    # `stop`, not `down`: the containers and the volumes stay.
    setup.docker(["compose", "stop"], folder)
    typer.echo("The local Taskman server is stopped. Its database stays.")


def start(
    foreground: bool = typer.Option(False, "--foreground", help="Stay attached and show the server log. Ctrl+C stops the server."),
    port: int | None = typer.Option(None, "--port", help="Port of the server on 127.0.0.1. Default: the port of the last init or start."),
) -> None:
    """Start the local Taskman server and its database in Docker. Applies no schema upgrade."""
    try:
        _start(foreground, port)
    except InitError as exc:
        _fail(exc)


def stop() -> None:
    """Stop the local Taskman server and its database. The database volume stays."""
    try:
        _stop()
    except InitError as exc:
        _fail(exc)


def restart() -> None:
    """Stop the local Taskman server and its database, then start them on the same port."""
    try:
        _stop()
        _start(False, None)
    except InitError as exc:
        _fail(exc)


def status() -> None:
    """Show whether the local Taskman server runs, and the address of the workspace UI.

    Exits 0 when the server answers, else 1.
    """
    try:
        folder = _folder()
        setup.check_docker(folder)
        states = _states(folder)
    except InitError as exc:
        _fail(exc)
    port = _port(folder)
    for service in ("db", "server"):
        typer.echo(f"{service}: {states.get(service) or 'not created'}")
    running = answers(port)
    typer.echo(f"Server: {'answers' if running else 'does not answer'} at {_address(port)}/readyz")
    typer.echo(f"Workspace UI: {_address(port)}")
    if not running:
        raise typer.Exit(1)


def logs(
    follow: bool = typer.Option(False, "--follow", "-f", help="Keep printing new log lines."),
    tail: str = typer.Option("all", "--tail", help="Number of lines to show from the end, or all."),
) -> None:
    """Print the log of the local Taskman server."""
    try:
        folder = _folder()
        setup.check_docker(folder)
        setup.docker(["compose", "logs", "--tail", tail, *(["--follow"] if follow else []), "server"], folder)
    except InitError as exc:
        _fail(exc)
