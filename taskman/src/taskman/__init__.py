"""taskman: uniform recursive work-item management."""

from importlib.metadata import PackageNotFoundError, version

# The version is set only in pyproject.toml; the installed package metadata carries it.
try:
    __version__ = version("taskman")
except PackageNotFoundError:  # source tree on the path without an install
    __version__ = "0+unknown"
