"""`project` commands: create and list projects.

A project usually starts with its first top-level item (``taskman task new --project``).
``project create`` creates it without items, with a name, as the sidebar "+" of the UI does.
"""
from __future__ import annotations

import json

import typer

from taskman import lifecycle
from taskman.commands.outcome import reported
from taskman.commands.screens import HelpGroup
from taskman.storage.store import open_store

project_app = typer.Typer(help="Create, list and check projects.", cls=HelpGroup)


def create(
    key: str = typer.Argument(..., help="Project key: 2-10 uppercase letters and digits, starting with a letter."),
    name: str | None = typer.Option(None, "--name", help="Project name of 1-200 characters. Default: the key."),
) -> None:
    """Create a project without tasks. `taskman task new --project KEY` also creates it."""
    store = open_store()
    with reported(), store.lock():
        project = lifecycle.create_project(store, key, name)
    typer.echo(f"Created project {project['key']} · {project['name']}")


def list_projects(
    as_json: bool = typer.Option(False, "--json", help="Print a JSON list of key and name."),
) -> None:
    """List the projects in the order of the sidebar, also those without tasks."""
    projects = open_store().projects()
    if as_json:
        typer.echo(json.dumps(projects, indent=2))
        return
    for project in projects:
        typer.echo(f"{project['key']} · {project['name']}")
