"""Smoke tests: package imports, CLI scaffolding works."""
from __future__ import annotations

from typer.testing import CliRunner

from taskman import __version__
from taskman.cli import app

runner = CliRunner()


def test_version_is_nonempty_string() -> None:
    """Package exposes a non-empty version string."""
    assert isinstance(__version__, str)
    assert __version__


def test_cli_help_exits_zero() -> None:
    """`taskman --help` exits 0 and prints typer's usage text."""
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0, f"output:\n{result.output}"
    assert "Usage" in result.output


def test_cli_no_args_shows_help() -> None:
    """`taskman` and `taskman task` without arguments print their help."""
    for args in ([], ["task"]):
        result = runner.invoke(app, args)
        assert result.exit_code == 0
        assert result.output == runner.invoke(app, [*args, "--help"]).output
