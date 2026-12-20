"""What `task context` checks before an agent works: the server of a copied link, and the git checkout it runs in."""
from __future__ import annotations

import re
import subprocess
from urllib.parse import urlsplit

import typer

from taskman import lifecycle
from taskman.storage.remote import server_url
from taskman.storage.store import NO_SERVER

_LINK = re.compile(r"^(?P<server>https?://[^/]+)/items/(?P<key>[^/?#]+)/?(?:[?#].*)?$", re.IGNORECASE)
_DEFAULT_PORTS = {"http": 80, "https": 443}


def _fail(message: str, code: int = 1) -> None:
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(code)


def _origin(url: str) -> str:
    """Scheme, host and port in lower case: the part of a server address that names the server.

    A default port is left out, so https://host:443 and https://host name the same server.
    """
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        _fail(f"the link has an invalid address or port: {url}")
    scheme = parts.scheme.lower()
    port_text = f":{port}" if port and port != _DEFAULT_PORTS.get(scheme) else ""
    return f"{scheme}://{(parts.hostname or '').lower()}{port_text}"


def key_of(target: str) -> str:
    """The key of ``target``: a key, or a link from Copy link. Refuses a link to another server."""
    target = target.strip()
    link = _LINK.match(target)
    if not link:
        return target
    server = server_url()
    if not server:
        _fail(f"{NO_SERVER} The link names the server {link['server']}.", 2)
    if _origin(link["server"]) != _origin(server):
        _fail(f"the link names the server {link['server']}, but this CLI works with {server}. "
              "Use a link of this server.")
    return link["key"]


def _remotes() -> list[str]:
    """The fetch addresses of the git remotes of the current directory, in Taskman's normal form."""
    try:
        output = subprocess.run(["git", "remote", "-v"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    addresses = []
    for line in output.splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[2] == "(fetch)":
            try:
                addresses.append(lifecycle.repository_address(fields[1]))
            except lifecycle.LifecycleError:
                continue  # a local remote is not an address
    return sorted(set(addresses))


def checkout(repositories: list[str]) -> dict:
    """The git remotes of the current directory, and the first that is a repository of the task, or None."""
    remotes = _remotes()
    return {"remotes": remotes, "match": next((address for address in remotes if address in repositories), None)}
