"""Install the shared Taskman plugin through host-specific CLI adapters."""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import typer

from taskman.storage.store import SETUP_HINT


@dataclass(frozen=True)
class Platform:
    executable: str
    install_args: tuple[str, ...]

    def source_registered(self, source: str) -> bool:
        args = [self.executable, "plugin", "marketplace", "list", "--json"]
        result = run(args)
        try:
            data = json.loads(result)
            entries = data.get("marketplaces", []) if isinstance(data, dict) else data
            existing = next((entry for entry in entries if entry.get("name") == "taskman"), None)
            if existing is None:
                return False
            if (existing.get("marketplaceSource") or {}).get("sourceType") == "git":
                # Codex does not report the branch. Its `add` accepts the same source again and refuses another.
                run([self.executable, "plugin", "marketplace", "add", source])
                return True
            current = (existing.get("marketplaceSource") or {}).get("source") or existing.get("path") or existing.get("repo")
            ref = existing.get("ref") or (existing.get("marketplaceSource") or {}).get("ref")
            if ref and isinstance(current, str) and "@" not in current:
                current = f"{current}@{ref}"
            if current != source:
                raise typer.BadParameter(f"{self.executable} already has a taskman marketplace from {current!r}; choose that source or remove that registration explicitly")
            return True
        except (ValueError, TypeError, AttributeError) as exc:
            if isinstance(exc, typer.BadParameter):
                raise
            raise typer.BadParameter(f"cannot read {self.executable} marketplace list: {exc}") from exc


PLATFORMS = {
    "claude-code": Platform("claude", ("plugin", "install", "tm@taskman", "--scope", "user")),
    "codex": Platform("codex", ("plugin", "add", "tm@taskman")),
}


def run(args: list[str]) -> str:
    try:
        result = subprocess.run(args, capture_output=True, text=True, check=False, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise typer.BadParameter(f"could not run {args[0]}: {exc}") from exc
    if result.returncode:
        raise typer.BadParameter(f"{' '.join(args[:3])} failed: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def _choices() -> str:
    """The supported tools, and which of them are on this computer."""
    width = max(len(name) for name in PLATFORMS)
    rows = [f"  {name.ljust(width)}   {'found on this computer' if shutil.which(tool.executable) else 'not found'}"
            for name, tool in PLATFORMS.items()]
    return "\n".join(["Choose where to install the tm plugin:", *rows, "",
                      f"Example: taskman install {next(iter(PLATFORMS))}"])


def install(
    tools: list[str] | None = typer.Argument(
        None, metavar="[TOOL]...", help="claude-code or codex. Without a tool, print the supported tools."
    ),
    source: str = typer.Option("vkroz/taskman@main", "--source", help="GitHub repository as OWNER/REPO@REF, or a local Taskman checkout."),
) -> None:
    """Install the tm plugin in Claude Code or Codex. Run it again to get the newest plugin.

    The plugin gives the agent the skills that use Taskman. Without a tool, the command installs nothing.
    """
    if not tools:
        typer.echo(_choices())
        return
    targets = list(dict.fromkeys(tools))
    for name in targets:
        if name not in PLATFORMS:
            raise typer.BadParameter(f"unsupported tool: {name}; supported: {', '.join(PLATFORMS)}")
        if not shutil.which(PLATFORMS[name].executable):
            raise typer.BadParameter(f"install {PLATFORMS[name].executable} before installing its Taskman plugin")
    local = Path(source).expanduser()
    if local.exists():
        local = local.resolve()
        manifest = local / ".claude-plugin/marketplace.json"
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            if data.get("name") != "taskman" or not any(p.get("name") == "tm" for p in data.get("plugins", [])):
                raise ValueError("expected the taskman marketplace with plugin tm")
        except (ValueError, OSError) as exc:
            raise typer.BadParameter(f"invalid local Taskman marketplace: {exc}") from exc
        source = str(local)
    elif source.startswith(("/", ".", "~")):
        raise typer.BadParameter(f"local source does not exist: {source}")
    elif source.startswith("-"):
        raise typer.BadParameter("source must be a repository or directory")

    # Resolve all target registrations before changing any host.
    registered = {name: PLATFORMS[name].source_registered(source) for name in targets}
    for name in targets:
        adapter = PLATFORMS[name]
        if not registered[name]:
            run([adapter.executable, "plugin", "marketplace", "add", source])
        elif name == "claude-code":
            run([adapter.executable, "plugin", "marketplace", "update", "taskman"])
        elif not local.exists():
            # Codex keeps a snapshot of a Git source and reads a local source on install.
            run([adapter.executable, "plugin", "marketplace", "upgrade", "taskman"])
        run([adapter.executable, *adapter.install_args])
        if name == "claude-code":
            # install is a no-op for an existing plugin; update is required.
            run([adapter.executable, "plugin", "update", "tm@taskman", "--scope", "user"])
        typer.echo(f"Installed Taskman plugin for {name}.")
    typer.echo(f"Use a fresh session to load the plugin. {SETUP_HINT}")
