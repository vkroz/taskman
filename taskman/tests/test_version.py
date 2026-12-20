"""The reported version comes from pyproject.toml, the only place that sets it."""
from __future__ import annotations

import os
import tomllib
from pathlib import Path

from typer.testing import CliRunner

from taskman import __version__
from taskman.cli import app

runner = CliRunner()
PYPROJECT_VERSION = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())["project"]["version"]


def test_package_version_equals_pyproject_version() -> None:
    assert __version__ == PYPROJECT_VERSION


def test_version_option_and_command_print_pyproject_version() -> None:
    for args in (["--version"], ["version"]):
        result = runner.invoke(app, args)
        assert result.exit_code == 0, (args, result.output)
        assert result.output.strip() == PYPROJECT_VERSION, args


def test_version_option_works_without_a_server(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith("TASKMAN_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("TASKMAN_SERVER_URL", "not a url")
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0, result.output
    assert result.output.strip() == PYPROJECT_VERSION
