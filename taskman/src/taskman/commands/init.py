"""`init` command — start the local Taskman server in Docker and log the CLI in to it.

The stack is the Compose file of ``taskman.local``: Postgres, the schema upgrade
and the server. ``init`` builds the server image from the same source as the
installed CLI, so the CLI and the server always know the same schema. Run it
again to upgrade: it rebuilds the image, and the stack upgrades the schema.
"""
from __future__ import annotations

import getpass
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
from importlib import metadata, resources
from pathlib import Path
from urllib.parse import unquote, urlsplit

import typer

from taskman.storage.config import Context, load_config, name_for_address, save_config
from taskman.storage.credentials import save_token, saved_token
from taskman.storage.remote import RemoteStore
from taskman.storage.store import StorageConfigError, StorageError

DEFAULT_PORT = 8080
TOKEN_PATTERN = re.compile(r"\btmn_[A-Za-z0-9_-]+")


class InitError(Exception):
    """A check before or during the setup failed. The message tells the person what to do."""


def server_dir() -> Path:
    """The folder of the local stack: its Compose file, its settings and its database password."""
    return Path.home() / ".local" / "share" / "taskman" / "server"


def build_context() -> str:
    """The Docker build context of the installed CLI: a git URL at its commit, or its local folder."""
    try:
        raw = metadata.distribution("taskman").read_text("direct_url.json")
    except metadata.PackageNotFoundError:
        raw = None
    data = json.loads(raw) if raw else {}
    url, subdirectory = data.get("url", ""), data.get("subdirectory", "")
    commit = (data.get("vcs_info") or {}).get("commit_id")
    if commit and url.startswith("https://"):
        return f"{url}#{commit}:{subdirectory}" if subdirectory else f"{url}#{commit}"
    if "dir_info" in data and url.startswith("file://"):
        folder = Path(unquote(urlsplit(url).path)) / subdirectory
        if (folder / "Dockerfile").is_file():
            return str(folder)
    raise InitError(
        "Cannot find the source of this Taskman to build the server image. Install Taskman as the README shows: "
        "uv tool install 'git+https://github.com/vkroz/taskman.git@main#subdirectory=taskman'"
    )


def docker(args: list[str], cwd: Path, capture: bool = False) -> str:
    """Run a docker command. Raises ``InitError`` when it fails."""
    try:
        result = subprocess.run(["docker", *args], cwd=cwd, text=True, check=False,
                                capture_output=capture, stdin=subprocess.DEVNULL)
    except OSError as exc:
        raise InitError(f"Could not run docker: {exc}") from exc
    if result.returncode:
        detail = (result.stderr or result.stdout or "").strip() if capture else ""
        raise InitError(f"docker {' '.join(args[:2])} failed.{' ' + detail if detail else ''}")
    return result.stdout or ""


def port_free(port: int) -> bool:
    """True when no program listens on the port of 127.0.0.1."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        # Closed connections of a stopped server wait in TIME_WAIT; they do not hold the port.
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def read_env(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    pairs = (line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if "=" in line)
    return {key.strip(): value.strip() for key, value in pairs}


def person_name() -> str:
    """The person of the local token: the git email or name, else the login name."""
    for key in ("user.email", "user.name"):
        try:
            value = subprocess.run(["git", "config", key], capture_output=True, text=True, check=False).stdout.strip()
        except OSError:
            value = ""
        if value:
            return value
    return getpass.getuser()


def check_docker(folder: Path) -> None:
    if not shutil.which("docker"):
        raise InitError("Taskman runs its local server in Docker. Install Docker Desktop or Docker Engine, then run taskmanctl init again.")
    try:
        docker(["info", "--format", "{{.ServerVersion}}"], folder, capture=True)
    except InitError as exc:
        raise InitError("Docker is installed but does not answer. Start Docker, then run taskmanctl init again.") from exc
    try:
        docker(["compose", "version"], folder, capture=True)
    except InitError as exc:
        raise InitError("Docker Compose is missing. Install the Docker Compose plugin, then run taskmanctl init again.") from exc


def check_port(port: int, folder: Path) -> None:
    """Fail if another program holds the port. The running local server may hold it."""
    if port_free(port):
        return
    try:
        published = docker(["compose", "port", "server", "8080"], folder, capture=True).strip()
    except InitError:
        published = ""
    if published.endswith(f":{port}"):
        return
    raise InitError(f"Another program uses port {port}. Choose a free port, for example: taskmanctl init --port {port + 1}")


def check_no_old_database(folder: Path, password: Path) -> None:
    """Fail if a database volume exists without its password, for example from `docker compose up` in a checkout."""
    volume = f"{os.environ.get('COMPOSE_PROJECT_NAME', '').strip() or 'taskman'}_db-data"
    try:
        docker(["volume", "inspect", volume], folder, capture=True)
    except InitError:
        return
    raise InitError(
        f"The Docker volume {volume} holds a Taskman database from an earlier setup, and its password is not in {password}. "
        f"To keep that data, copy its password file there, for example taskman/.secrets/db_password from the checkout "
        f"where you ran docker compose, then run taskmanctl init again. To delete that data instead, run: "
        f"docker volume rm {volume}"
    )


def init(
    port: int | None = typer.Option(None, "--port", help=f"Port of the server on 127.0.0.1. Default: the port of the last init, or {DEFAULT_PORT}."),
    switch: bool = typer.Option(False, "--switch", help="Make the context local current when the current context names another server. The other context and its login stay saved."),
) -> None:
    """Start the local Taskman server in Docker and log the CLI in to it as the context local. Run again to upgrade."""
    folder = server_dir()
    try:
        settings = read_env(folder / ".env")
        port = port or int(settings.get("TASKMAN_PORT") or DEFAULT_PORT)
        url = f"http://127.0.0.1:{port}"
        config = load_config()
        current = config.current_server()
        # The context `local` names the one local server, also when its port changes.
        local_moves = config.current == "local" and name_for_address(current or "") == "local"
        if current and current != url and not local_moves and not switch:
            if config.current == "local":
                raise InitError(
                    f"The current context local names {current}. To change it to the local server, run: "
                    f"taskmanctl init --switch. The login of {current} stays saved."
                )
            raise InitError(
                f"The current context {config.current} names {current}. To make the context local current, run: "
                f"taskmanctl init --switch. The context {config.current} and its login stay saved."
            )
        context = build_context()
        folder.mkdir(parents=True, exist_ok=True)
        check_docker(folder)
        check_port(port, folder)

        (folder / "compose.yaml").write_text(
            resources.files("taskman.local").joinpath("compose.yaml").read_text(encoding="utf-8"), encoding="utf-8")
        # The administrator of the local server is the local person. A value that the person set in .env stays,
        # also an empty one.
        admins = settings["TASKMAN_ADMINS"] if "TASKMAN_ADMINS" in settings else person_name()
        (folder / ".env").write_text(
            f"TASKMAN_BUILD_CONTEXT={context}\nTASKMAN_PORT={port}\nTASKMAN_ADMINS={admins}\n", encoding="utf-8")
        password = folder / "secrets" / "db_password"
        if not password.is_file():
            check_no_old_database(folder, password)
            # Postgres reads this file only when it creates its volume: never replace it.
            password.parent.mkdir(mode=0o700, exist_ok=True)
            password.write_text(secrets.token_urlsafe(24) + "\n", encoding="utf-8")
        password.chmod(0o644)  # The server container runs as another user.

        typer.echo(f"Building the Taskman server from {context} and starting it. The first run takes a few minutes.")
        docker(["compose", "up", "--detach", "--build", "--wait"], folder)
        typer.echo(f"The Taskman server runs at {url}.")

        token = saved_token(url)
        person = ""
        if token:
            try:
                person = RemoteStore(url, token).whoami()
            except (StorageConfigError, StorageError):
                token = ""
        new_token = not token
        if new_token:
            output = docker(["compose", "run", "--rm", "--no-deps", "--entrypoint", "taskmanctl", "server", "token", "create",
                             "--person", person_name(), "--label", "taskmanctl init"], folder, capture=True)
            found = TOKEN_PATTERN.search(output)
            if not found:
                raise InitError("The server did not return a token.")
            token = found.group(0)
            person = RemoteStore(url, token).whoami()
        save_token(url, token)
        config.contexts["local"] = Context(backend="taskman", server=url)
        config.current = "local"
        save_config(config)
    except InitError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from None
    except (StorageConfigError, StorageError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from None

    typer.echo(f"The CLI is logged in to {url} as {person}. The current context is local.")
    if new_token:
        typer.echo(f"To open the workspace UI, open {url} and paste this token. It is shown only now:\n{token}")
    else:
        typer.echo(f"Open the workspace UI at {url}.")
    if os.environ.get("TASKMAN_SERVER_URL", "").strip() not in ("", url):
        typer.echo("Warning: TASKMAN_SERVER_URL is set in the environment and wins over this login.", err=True)
