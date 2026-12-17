"""The configuration file of the CLI: named contexts, each a backend and a server address.

The file is ``config.toml`` in the folder of the login file. It holds the name
of the current context and, for each context, its backend kind and its server.
It never holds a token: tokens stay in the login file, one for each server.

When ``config.toml`` does not exist and the login file names a server (the
format before contexts), the first read creates ``config.toml`` with one
current context for that server. Each write sets the login file's ``server``
key to the server of the current context, for earlier CLIs on this computer.
"""
from __future__ import annotations

import json
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from taskman.storage.credentials import config_dir, load_credentials, set_server, write_private
from taskman.storage.store import StorageConfigError

BACKENDS = ("taskman",)
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
NAME_PATTERN = re.compile(r"[A-Za-z0-9_.-]{1,63}")


@dataclass
class Context:
    backend: str
    server: str


@dataclass
class Config:
    current: str | None = None
    contexts: dict[str, Context] = field(default_factory=dict)

    def current_server(self) -> str:
        """The server of the current context, or an empty string with no current context."""
        if not self.current or self.current not in self.contexts:
            return ""
        context = self.contexts[self.current]
        if context.backend not in BACKENDS:
            raise StorageConfigError(
                f"The context {self.current} has the backend kind {context.backend!r}. "
                f"This Taskman knows only the kind 'taskman'.")
        return context.server

    def name_for_server(self, url: str) -> str | None:
        """The first context whose server is ``url``."""
        return next((name for name, context in self.contexts.items() if context.server == url), None)


def config_path(environ: Mapping[str, str] = os.environ) -> Path:
    return config_dir(environ) / "config.toml"


def check_name(name: str) -> str:
    if not NAME_PATTERN.fullmatch(name):
        raise ValueError(f"A context name has 1 to 63 characters: letters, digits, -, _ and . Not: {name!r}")
    return name


def name_for_address(url: str) -> str:
    """The address name rule: ``local`` on this computer, else the host name, plus ``-PORT`` with an explicit port."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if host in LOCAL_HOSTS:
        return "local"
    name = re.sub(r"[^A-Za-z0-9_.-]", "-", host)
    if parts.port is not None:
        name = f"{name}-{parts.port}"
    return name[:63] or "server"


def _read(path: Path) -> Config:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        current = data.get("current-context")
        contexts = {}
        for name, values in (data.get("contexts") or {}).items():
            contexts[str(name)] = Context(backend=str(values["backend"]), server=str(values["server"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise StorageConfigError(f"Taskman cannot read {path}: {exc}. Correct or delete it.") from None
    return Config(current=str(current) if current else None, contexts=contexts)


def load_config(environ: Mapping[str, str] = os.environ) -> Config:
    """The contexts. Creates ``config.toml`` from a login file of the earlier format, once."""
    path = config_path(environ)
    if path.is_file():
        return _read(path)
    server = str(load_credentials(environ).get("server") or "").strip().rstrip("/")
    if not server:
        return Config()
    name = name_for_address(server)
    config = Config(current=name, contexts={name: Context(backend="taskman", server=server)})
    _write(config, environ)
    return config


def _quote(text: str) -> str:
    # A JSON string is a valid TOML basic string: both escape " and \ the same way.
    return json.dumps(text)


def _write(config: Config, environ: Mapping[str, str]) -> None:
    lines = []
    if config.current:
        lines += [f"current-context = {_quote(config.current)}", ""]
    for name, context in config.contexts.items():
        lines += [f"[contexts.{_quote(name)}]", f"backend = {_quote(context.backend)}",
                  f"server = {_quote(context.server)}", ""]
    write_private(config_path(environ), "\n".join(lines))


def save_config(config: Config, environ: Mapping[str, str] = os.environ) -> None:
    """Write ``config.toml``, then set the login file's ``server`` key to the current server."""
    _write(config, environ)
    context = config.contexts.get(config.current or "")
    set_server(context.server if context else None, environ)
