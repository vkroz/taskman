"""taskmanctl entry point: control the local Taskman server.

``taskman`` holds the commands that agents and people use for work items.
``taskmanctl`` holds the commands that set up, start, stop and upgrade the
Taskman server on this machine, and the commands that open its database
directly: ``serve``, ``db upgrade`` and ``token``.
"""
from __future__ import annotations

import typer

from taskman.commands.db import db_app
from taskman.commands.init import init
from taskman.commands.serve import serve, token_app
from taskman.commands.stack import logs, restart, start, status, stop
from taskman.storage.settings import load_env_file

app = typer.Typer(
    name="taskmanctl",
    help="Control the local Taskman server.",
    no_args_is_help=True,
)


@app.callback()
def _root() -> None:
    """Root callback. Forces typer multi-command mode and loads ``.env``."""
    load_env_file()


app.command("init")(init)
app.command("start")(start)
app.command("stop")(stop)
app.command("restart")(restart)
app.command("status")(status)
app.command("logs")(logs)
app.add_typer(db_app, name="db")
app.add_typer(token_app, name="token")
# The server process itself: the default command of the server image. People use `start`.
app.command("serve", hidden=True)(serve)


def main() -> None:
    """Console-script entry point."""
    app()


if __name__ == "__main__":
    main()
