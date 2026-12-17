"""`auth` commands — log in to a Taskman server, log out, and show the login.

``login`` opens a browser by default and gets a machine login, a token that
does not expire. On a machine without a browser, ``login --with-token`` reads a
personal access token from standard input. A new login revokes the machine
login that it replaces.
The token goes to the CLI's login file; no command prints it. ``login`` logs
in to the server of the current context (``taskman config``), or to
``--server`` and the context of that address, which becomes current.
"""
from __future__ import annotations

import html
import os
import secrets
import socket
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qsl, urlencode, urlsplit

import typer

from taskman.login import challenge_for, page
from taskman.storage.config import Context, load_config, name_for_address, save_config
from taskman.storage.credentials import credentials_path, forget_token, save_token, saved_token
from taskman.storage.accounts import MACHINE_LOGIN
from taskman.storage.remote import RemoteStore, TokenRefused, check_server_url, remote_settings, server_url
from taskman.storage.settings import storage_settings
from taskman.storage.store import StorageConfigError, StorageError

auth_app = typer.Typer(help="Log in to a Taskman server.", no_args_is_help=True)

LOGIN_WAIT_SECONDS = 300


def _fail(message: str, code: int = 1) -> None:
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(code)


def browser_login(url: str, label: str, open_browser: bool = True) -> str:
    """Sign in through the browser and return a new token for this machine."""
    wait = LOGIN_WAIT_SECONDS
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    answer: dict[str, str] = {}
    done = threading.Event()

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            address = urlsplit(self.path)
            if address.path != "/callback" or done.is_set():
                self.send_error(404)
                return
            answer.update(parse_qsl(address.query))
            ok = answer.get("state") == state and bool(answer.get("code"))
            text = ("You are logged in to Taskman. You can close this tab." if ok
                    else "The login did not complete. Return to the terminal.")
            body = page("Taskman login", f"<h1>Taskman login</h1><p>{html.escape(text)}</p>").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            done.set()

        def log_message(self, *args) -> None:
            return

    listener = HTTPServer(("127.0.0.1", 0), Callback)
    thread = threading.Thread(target=listener.serve_forever, daemon=True)
    thread.start()
    try:
        start = f"{url}/auth/cli?" + urlencode({
            "port": listener.server_port, "state": state, "challenge": challenge_for(verifier), "label": label,
        })
        typer.echo(f"Open this address in a browser on this computer to log in:\n  {start}", err=True)
        if open_browser:
            webbrowser.open(start)
        if not done.wait(wait):
            _fail(f"No login within {wait:g} seconds. Run `taskman auth login` again.")
    finally:
        listener.shutdown()
        listener.server_close()
    if answer.get("state") != state or not answer.get("code"):
        _fail("The browser returned a login that this command did not start. Run `taskman auth login` again.")
    return RemoteStore(url, "").exchange(answer["code"], verifier)["token"]


def revoke_replaced(url: str, old: str, new: str) -> None:
    """Revoke ``old``, the saved token that ``new`` replaces, when it is a machine login.

    A personal access token stays valid: the person made it on purpose. A token that the server already
    refuses needs nothing. Any other failure leaves the login complete and prints a warning.
    """
    if not old or old == new:
        return
    try:
        replaced = RemoteStore(url, old)
        if (replaced.token_info() or {}).get("kind") == MACHINE_LOGIN:
            replaced.logout()
    except TokenRefused:
        return
    except (StorageConfigError, StorageError) as exc:
        typer.echo(f"Warning: the server did not revoke the machine login that this login replaces: {exc}", err=True)


@auth_app.command("login")
def login(
    server: str | None = typer.Option(None, "--server", help="Server address. Default: the server of the current context. The context of this address becomes current."),
    with_token: bool = typer.Option(False, "--with-token", help="Read a personal access token from standard input."),
    no_browser: bool = typer.Option(False, "--no-browser", help="Print the login address; do not open a browser."),
    label: str | None = typer.Option(None, "--label", help="Name of this machine on the server. Default: host name."),
) -> None:
    """Log in to the server of the current context, or to --server. Later commands use it."""
    try:
        config = load_config()
        if server:
            url = check_server_url(server)
            name = config.name_for_server(url) or name_for_address(url)
        elif os.environ.get("TASKMAN_SERVER_URL", "").strip():
            # The variable selects a server for this process only: no context changes.
            url, name = check_server_url(server_url()), None
        else:
            if not config.current_server():
                _fail("No current context. Name the server: taskman auth login --server https://taskman.example.com, "
                      "or add a context: taskman config set-context NAME --server URL", 2)
            url, name = check_server_url(config.current_server()), config.current
    except StorageConfigError as exc:
        _fail(str(exc), 2)
    try:
        if with_token:
            token = sys.stdin.readline().strip()
            if not token:
                _fail("Paste the token on standard input.", 2)
        else:
            token = browser_login(url, (label or socket.gethostname())[:60], open_browser=not no_browser)
        person = RemoteStore(url, token).whoami()
        replaced = saved_token(url)
        save_token(url, token)
        if name:
            config.contexts[name] = Context(backend="taskman", server=url)
            config.current = name
            save_config(config)
    except StorageConfigError as exc:
        _fail(str(exc), 2)
    except StorageError as exc:
        _fail(str(exc))
    revoke_replaced(url, replaced, token)
    typer.echo(f"Logged in to {url} as {person}." + (f" The current context is {name}." if name else ""))


@auth_app.command("logout")
def logout() -> None:
    """Revoke the saved token of the current server and remove it from this machine. The context stays."""
    try:
        url = server_url()
        token = saved_token(url) if url else ""
    except StorageConfigError as exc:
        _fail(str(exc), 2)
    if not token:
        typer.echo("Not logged in.")
        return
    try:
        RemoteStore(url, token).logout()
    except (StorageConfigError, StorageError) as exc:
        typer.echo(f"Warning: the server did not revoke the token: {exc}", err=True)
    forget_token(url)
    typer.echo(f"Logged out of {url}.")
    if os.environ.get("TASKMAN_TOKEN", "").strip():
        typer.echo("TASKMAN_TOKEN is still set in the environment.", err=True)


@auth_app.command("status")
def status() -> None:
    """Show the server and the person of the login. Never shows the token."""
    try:
        url = server_url()
    except StorageConfigError as exc:
        _fail(str(exc))
    if not url:
        try:
            settings = storage_settings()
        except StorageConfigError as exc:
            _fail(str(exc))
        if settings.backend == "sqlite":
            missing = "" if settings.sqlite_path.is_file() else " That file does not exist."
            typer.echo(f"No Taskman server is set. Taskman uses the SQLite database at {settings.sqlite_path}.{missing}")
        else:
            typer.echo("No Taskman server is set. Taskman uses the Postgres database of the storage settings.")
        raise typer.Exit(1)
    source = "TASKMAN_TOKEN" if os.environ.get("TASKMAN_TOKEN", "").strip() else str(credentials_path())
    try:
        url, token = remote_settings()
        person = RemoteStore(url, token).whoami()
        where = ("from TASKMAN_SERVER_URL" if os.environ.get("TASKMAN_SERVER_URL", "").strip()
                 else f"context {load_config().current}")
    except (StorageConfigError, StorageError) as exc:
        _fail(str(exc))
    typer.echo(f"Logged in to {url} as {person} ({where}). Token from {source}.")
