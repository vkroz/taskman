#!/bin/sh
# Install the shared CLI, then plugins for explicitly selected hosts.
# curl -fsSL https://raw.githubusercontent.com/vkroz/taskman/main/install.sh | sh -s -- claude-code codex copilot
set -eu

if ! command -v uv >/dev/null 2>&1; then
  curl -fsSL https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"
uv tool install --force 'git+https://github.com/vkroz/taskman.git@main#subdirectory=taskman'
uv tool update-shell
if [ "$#" -gt 0 ]; then
  taskman install "$@"
else
  printf '%s\n' 'CLI installed. Install the plugin in your coding tools, for example: taskman install claude-code codex copilot'
fi
