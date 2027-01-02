"""Install the shared Taskman plugin through host-specific CLI adapters."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import typer

from taskman.storage.store import SETUP_HINT


@dataclass(frozen=True)
class Platform:
    executable: str
    install_args: tuple[str, ...]

    def found(self) -> bool:
        return shutil.which(self.executable) is not None

    def marketplace_source(self, source: str) -> str:
        """The source in the form that the `marketplace add` of this tool accepts."""
        return source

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


class Copilot(Platform):
    def marketplace_source(self, source: str) -> str:
        # Copilot writes the branch after "#", not after "@".
        return re.sub(r"^([\w.-]+/[\w.-]+)@", r"\1#", source)

    def source_registered(self, source: str) -> bool:
        try:
            entries = json.loads(run([self.executable, "plugin", "marketplace", "list", "--json"]))
            existing = next((entry for entry in entries if entry.get("name") == "taskman"), None)
            if existing is None:
                return False
            # For example "GitHub: vkroz/taskman", "URL: https://..." or "Local: /path".
            kind, _, current = existing["source"].partition(": ")
        except (ValueError, TypeError, AttributeError, KeyError) as exc:
            raise typer.BadParameter(f"cannot read {self.executable} marketplace list: {exc}") from exc
        if kind != "Local" and (ref := self._registered_ref()):
            current = f"{current}#{ref}"
        if current != self.marketplace_source(source):
            raise typer.BadParameter(f"{self.executable} already has a taskman marketplace from {current!r}; choose that source or remove that registration explicitly")
        return True

    def _registered_ref(self) -> str | None:
        """The branch of the registered marketplace. Only the settings file of Copilot names it."""
        settings = Path(os.environ.get("COPILOT_HOME") or "~/.copilot").expanduser() / "settings.json"
        try:
            data = json.loads(settings.read_text(encoding="utf-8"))
            return data["extraKnownMarketplaces"]["taskman"]["source"].get("ref")
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
            raise typer.BadParameter(f"cannot read the branch of the taskman marketplace in {settings}: {exc!r}") from exc


class GrokBuild(Platform):
    """Grok Build, formerly Cursor. It has no install command, but it loads each folder in ~/.cursor/plugins/local."""

    MARKER = ".taskman-install"

    @property
    def folder(self) -> Path:
        return Path.home() / ".cursor/plugins/local/tm"

    def found(self) -> bool:
        return any(shutil.which(command) for command in ("grok-build", "cursor")) or any(app.exists() for app in GROK_BUILD_APPS)

    def source_registered(self, source: str) -> bool:
        if not self.folder.exists() and not self.folder.is_symlink():
            return False
        if self.folder.is_symlink() or not (self.folder / self.MARKER).is_file():
            raise typer.BadParameter(f"{self.folder} is not from `taskman install`; move it away, then run the command again")
        return True

    def install(self, source: str) -> str:
        """Copy the plugin, unless Grok Build gets it from Claude Code. Return the line for the person."""
        if claude_code_has_plugin():
            if self.source_registered(source):
                shutil.rmtree(self.folder)
            return ("Grok Build uses the plugin of Claude Code, so it needs no copy. Keep its setting "
                    "\"Include Third-Party Plugins, Skills, and Other Configs\" on.")
        with tempfile.TemporaryDirectory() as temporary:
            checkout = Path(source)
            if not checkout.is_absolute():
                checkout = Path(temporary) / "taskman"
                repository, _, ref = source.partition("@")
                run(["git", "clone", "--quiet", "--depth", "1", *(["--branch", ref] if ref else []), f"https://github.com/{repository}.git", str(checkout)])
            plugin = checkout / "plugins/tm"
            if not (plugin / ".cursor-plugin/plugin.json").is_file():
                raise typer.BadParameter(f"{source} has no tm plugin for Grok Build; choose a newer source")
            # Grok Build skips names that start with a dot, so it never loads half a copy.
            new = self.folder.with_name(".tm-new")
            try:
                shutil.rmtree(new, ignore_errors=True)
                shutil.copytree(plugin, new)
                (new / self.MARKER).write_text(f"`taskman install grok-build` made this folder from {source} and replaces it on the next run.\n", encoding="utf-8")
                if self.folder.exists():
                    shutil.rmtree(self.folder)
                new.rename(self.folder)
            except OSError as exc:
                raise typer.BadParameter(f"cannot copy the plugin to {self.folder}: {exc}") from exc
        return "Installed Taskman plugin for grok-build."


# The app has no command in the terminal until the person adds one.
GROK_BUILD_APPS = tuple(folder / f"{name}.app" for folder in (Path("/Applications"), Path.home() / "Applications") for name in ("Grok Build", "Cursor"))


def claude_code_has_plugin() -> bool:
    """Grok Build loads the plugins that Claude Code has installed and enabled for the person."""
    claude = Path.home() / ".claude"
    try:
        installed = json.loads((claude / "plugins/installed_plugins.json").read_text(encoding="utf-8"))["plugins"]["tm@taskman"]
        enabled = json.loads((claude / "settings.json").read_text(encoding="utf-8"))["enabledPlugins"]["tm@taskman"]
        return enabled is True and any(entry.get("scope") == "user" for entry in installed)
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return False


PLATFORMS = {
    "claude-code": Platform("claude", ("plugin", "install", "tm@taskman", "--scope", "user")),
    "codex": Platform("codex", ("plugin", "add", "tm@taskman")),
    "copilot": Copilot("copilot", ("plugin", "install", "tm@taskman")),
    "grok-build": GrokBuild("Grok Build", ()),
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
    rows = [f"  {name.ljust(width)}   {'found on this computer' if tool.found() else 'not found'}"
            for name, tool in PLATFORMS.items()]
    return "\n".join(["Choose where to install the tm plugin:", *rows, "",
                      f"Example: taskman install {next(iter(PLATFORMS))}"])


def install(
    tools: list[str] | None = typer.Argument(
        None, metavar="[TOOL]...", help="claude-code, codex, copilot or grok-build. Without a tool, print the supported tools."
    ),
    source: str = typer.Option("vkroz/taskman@main", "--source", help="GitHub repository as OWNER/REPO@REF, or a local Taskman checkout."),
) -> None:
    """Install the tm plugin in Claude Code, Codex, GitHub Copilot or Grok Build. Run it again to get the newest plugin.

    The plugin gives the agent the skills that use Taskman. Without a tool, the command installs nothing.
    """
    if not tools:
        typer.echo(_choices())
        return
    targets = list(dict.fromkeys(tools))
    for name in targets:
        if name not in PLATFORMS:
            raise typer.BadParameter(f"unsupported tool: {name}; supported: {', '.join(PLATFORMS)}")
        if not PLATFORMS[name].found():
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
    # Grok Build comes last, because its copy depends on the plugin in Claude Code.
    for name in sorted(targets, key=lambda name: name == "grok-build"):
        adapter = PLATFORMS[name]
        if isinstance(adapter, GrokBuild):
            typer.echo(adapter.install(source))
            continue
        if not registered[name]:
            run([adapter.executable, "plugin", "marketplace", "add", adapter.marketplace_source(source)])
        elif name in ("claude-code", "copilot"):
            run([adapter.executable, "plugin", "marketplace", "update", "taskman"])
        elif not local.exists():
            # Codex keeps a snapshot of a Git source and reads a local source on install.
            run([adapter.executable, "plugin", "marketplace", "upgrade", "taskman"])
        run([adapter.executable, *adapter.install_args])
        if name == "claude-code":
            # install is a no-op for an existing plugin; update is required.
            run([adapter.executable, "plugin", "update", "tm@taskman", "--scope", "user"])
        typer.echo(f"Installed Taskman plugin for {name}.")
    if "grok-build" not in targets and (PLATFORMS["grok-build"].folder / GrokBuild.MARKER).is_file() and claude_code_has_plugin():
        typer.echo("Grok Build now has the plugin two times. Run `taskman install grok-build` to remove its own copy.")
    typer.echo(f"Use a fresh session to load the plugin. {SETUP_HINT}")
