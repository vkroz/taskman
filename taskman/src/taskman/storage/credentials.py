"""The login file of the CLI: a token for each server address.

The file is ``~/.config/taskman/credentials.json`` (``$XDG_CONFIG_HOME`` when
set). Only the user can read it: mode 0600 in a directory with mode 0700.
Its ``server`` key repeats the server of the current context of ``config.toml``
for earlier CLIs, which read the server from this file. This CLI never reads it
once ``config.toml`` exists.
"""
from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from taskman.storage.store import StorageConfigError


def config_dir(environ: Mapping[str, str] = os.environ) -> Path:
    """The Taskman configuration folder: ``$XDG_CONFIG_HOME/taskman`` or ``~/.config/taskman``."""
    base = environ.get("XDG_CONFIG_HOME", "").strip()
    return (Path(base) if base else Path.home() / ".config") / "taskman"


def credentials_path(environ: Mapping[str, str] = os.environ) -> Path:
    return config_dir(environ) / "credentials.json"


def load_credentials(environ: Mapping[str, str] = os.environ) -> dict[str, Any]:
    path = credentials_path(environ)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise StorageConfigError(f"Taskman cannot read {path}. Delete it and run: taskman auth login") from None
    return data if isinstance(data, dict) else {}


def write_private(path: Path, text: str) -> None:
    """Replace ``path`` at once with ``text``: mode 0600 in a folder with mode 0700."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    temporary = path.with_suffix(".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(temporary, path)


def _write(data: dict[str, Any], environ: Mapping[str, str]) -> None:
    write_private(credentials_path(environ), json.dumps(data, indent=2))


def _tokens(data: dict[str, Any]) -> dict[str, Any]:
    return data.get("tokens") if isinstance(data.get("tokens"), dict) else {}


def save_token(url: str, token: str, environ: Mapping[str, str] = os.environ) -> None:
    """Keep the token of ``url``. The ``server`` key stays as it is."""
    data = load_credentials(environ)
    _write(data | {"tokens": {**_tokens(data), url: token}}, environ)


def forget_token(url: str, environ: Mapping[str, str] = os.environ) -> bool:
    """Remove the token of ``url``. Returns ``False`` when there was none."""
    data = load_credentials(environ)
    tokens = _tokens(data)
    if url not in tokens:
        return False
    del tokens[url]
    _write(data | {"tokens": tokens}, environ)
    return True


def set_server(url: str | None, environ: Mapping[str, str] = os.environ) -> None:
    """Set the ``server`` key for earlier CLIs to ``url``, or remove it when ``url`` is ``None``."""
    data = load_credentials(environ)
    if data.get("server") == url or (url is None and "server" not in data):
        return
    data = {key: value for key, value in data.items() if key != "server"}
    _write(({"server": url} if url else {}) | data | {"tokens": _tokens(data)}, environ)


def saved_token(url: str, environ: Mapping[str, str] = os.environ) -> str:
    tokens = load_credentials(environ).get("tokens")
    return str(tokens.get(url, "")) if isinstance(tokens, dict) else ""
