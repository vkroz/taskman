"""taskman CLI entry point.

The CLI is wired to a typer app. The commands are in ``taskman.commands``:
the groups ``task``, ``project`` and ``auth``, and the single commands. This
module exposes ``main`` as the console_scripts entry point declared in
pyproject.toml.
"""
from __future__ import annotations

from functools import wraps

import typer

from taskman import __version__
from taskman.commands.auth import auth_app
from taskman.commands.channel import channel
from taskman.commands.config import config_app
from taskman.commands.context import comment, context
from taskman.commands.edit import edit
from taskman.commands.guide import guide
from taskman.commands.install import install
from taskman.commands.list_cmd import list_items
from taskman.commands.new import finalize, new
from taskman.commands.project import create as project_create
from taskman.commands.project import list_projects, project_app
from taskman.commands.project_check import check_projects
from taskman.commands.screens import MainScreen, TaskScreen
from taskman.commands.show import show
from taskman.commands.status import done, status
from taskman.model.locking import mutating
from taskman.storage.settings import load_env_file
from taskman.storage.store import StorageConfigError, StorageError, begin_command, open_store

app = typer.Typer(name="taskman", cls=MainScreen)
task_app = typer.Typer(cls=TaskScreen)


def _print_version(value: bool) -> None:
    if value:
        typer.echo(__version__)
        raise typer.Exit()


@app.callback()
def _root(
    ctx: typer.Context,
    _version: bool = typer.Option(
        False, "--version", callback=_print_version, is_eager=True, help="Print the version and exit."
    ),
) -> None:
    """Root callback. Loads ``.env`` and lets the command and `mutating` share one store, opened on first use.

    The server and the login are checked at that first use, so every ``--help`` works without them.
    """
    load_env_file()
    ctx.call_on_close(begin_command())


def _storage_errors(command):
    """Report a settings error, for example no server set, as ``Error: ...``: exit 2.

    Report another storage error, for example an error answer of the server, as ``Error: ...``: exit 1.
    Report an unknown item key the same way in every command: ``Error: item not found: KEY``, exit 1.
    """

    @wraps(command)
    def wrapped(*args, **kwargs):
        try:
            item_id = kwargs.get("item_id")
            if item_id is not None and open_store().get(item_id) is None:
                typer.echo(f"Error: item not found: {item_id}", err=True)
                raise typer.Exit(1)
            return command(*args, **kwargs)
        except StorageConfigError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(2) from None
        except StorageError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(1) from None

    return wrapped


for name, command in (("new", new), ("finalize", finalize), ("status", status), ("done", done),
                      ("edit", edit), ("comment", comment)):
    task_app.command(name)(_storage_errors(mutating(command)))
for name, command in (("list", list_items), ("show", show), ("context", context)):
    task_app.command(name)(_storage_errors(command))
project_app.command("create")(_storage_errors(project_create))
project_app.command("list")(_storage_errors(list_projects))
project_app.command("check")(_storage_errors(check_projects))

app.add_typer(task_app, name="task")
app.add_typer(project_app, name="project")
app.add_typer(auth_app, name="auth")
app.command("install")(install)
app.command("channel")(channel)
app.command("guide")(guide)
app.add_typer(config_app, name="config", hidden=True)


def main() -> None:
    """Console-script entry point."""
    app()


if __name__ == "__main__":
    main()
