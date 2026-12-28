# Taskman CLI

The `taskman` and `tm` commands share one Python implementation. See the [project README](../README.md) for installation, agent handoffs and the complete workflow.

```sh
uv sync --extra dev
uv run pytest
uv run taskman --help
uv run taskman guide
```

`taskman` is the CLI for agents and people. It works only through a Taskman server. `taskman task` shows the task commands. `taskmanctl` sets up and runs the server. All task mutations go through the server, from the CLI or the UI. Closed tasks are immutable.
