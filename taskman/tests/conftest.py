"""Shared fixtures for SQL storage tests.

SQLite tests always run. Postgres tests run when ``TASKMAN_TEST_DATABASE_URL``
points at a database whose name ends in ``_test``; they drop and recreate its
``public`` schema, so a non-test database is refused. Without the variable,
Postgres tests are reported as skipped.
"""
from __future__ import annotations

import os

# Typer colors and frames its output when GITHUB_ACTIONS, FORCE_COLOR or PY_COLORS is set,
# and decides this when it is first imported. Tests compare plain text, so turn it off here.
os.environ["_TYPER_FORCE_DISABLE_TERMINAL"] = "1"

from urllib.parse import urlparse

import pytest

from taskman.storage.settings import StorageSettings

TEST_DATABASE_URL = os.environ.get("TASKMAN_TEST_DATABASE_URL", "").strip()


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path_factory, monkeypatch):
    """No test reaches the user's default database under ``~/.local/share/taskman``."""
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)


@pytest.fixture
def sqlite_db(tmp_path, monkeypatch) -> StorageSettings:
    """An upgraded SQLite database in ``tmp_path``, for tests of the store, the schema and the server.

    No ``TASKMAN_`` variable of the person running the tests stays set. The CLI does not use this database:
    use ``sqlite_env`` for CLI tests.
    """
    from taskman.storage.schema import upgrade
    from taskman.storage.sql import connect

    for key in list(os.environ):
        if key.startswith("TASKMAN_") and key != "TASKMAN_TEST_DATABASE_URL":
            monkeypatch.delenv(key)
    path = tmp_path / "taskman.db"
    monkeypatch.setenv("TASKMAN_BACKEND", "sqlite")
    monkeypatch.setenv("TASKMAN_DATABASE_URL", f"sqlite://{path}")
    settings = StorageSettings("sqlite", sqlite_path=path)
    conn, dialect = connect(settings)
    try:
        upgrade(conn, dialect)
    finally:
        conn.close()
    return settings


def postgres_test_settings() -> StorageSettings:
    if not TEST_DATABASE_URL:
        pytest.skip("Postgres tests need TASKMAN_TEST_DATABASE_URL")
    name = urlparse(TEST_DATABASE_URL).path.lstrip("/")
    if not name.endswith("_test"):
        pytest.fail(f"TASKMAN_TEST_DATABASE_URL must name a database ending in _test, not {name!r}")
    return StorageSettings("postgres", postgres={"url": TEST_DATABASE_URL})


def reset_postgres(settings: StorageSettings) -> None:
    import psycopg

    with psycopg.connect(settings.postgres["url"], autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")


def end_connection(store) -> None:
    """End the store's database connection as a database restart does.

    Postgres ends the server process of the connection; the store learns of it
    at its next statement. A SQLite connection ends only when it is closed.
    """
    if store.dialect.name == "sqlite":
        store.conn.close()
        return
    import psycopg

    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute("SELECT pg_terminate_backend(%s)", (store.conn.info.backend_pid,))


@pytest.fixture(params=["sqlite", "postgres"])
def sql_settings(request, tmp_path) -> StorageSettings:
    """Settings for an empty database of each SQL dialect."""
    if request.param == "sqlite":
        return StorageSettings("sqlite", sqlite_path=tmp_path / "taskman.db")
    settings = postgres_test_settings()
    reset_postgres(settings)
    return settings


class RunningServer:
    """A Taskman server on a free local port, for tests. ``token`` belongs to ``person``."""

    def __init__(self, settings: StorageSettings, person: str = "Vlad", login=None, post_form=None,
                 log: bool = False) -> None:
        import threading

        from taskman.server import make_server
        from taskman.storage.accounts import create_token
        from taskman.storage.sql_store import open_sql_store

        self.store = open_sql_store(settings, actor="server")
        self.token_id, self.token = create_token(self.store, person)
        logins = None
        if login is not None:
            from taskman.login import Logins

            logins = Logins(self.store, login, post_form) if post_form else Logins(self.store, login)
        self.logins = logins
        self._server = make_server("127.0.0.1", 0, self.store, log=log, logins=logins)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
        self.store.close()


@pytest.fixture
def server(sqlite_db):
    """A running server over the SQLite database of ``sqlite_db``."""
    running = RunningServer(sqlite_db)
    yield running
    running.stop()


@pytest.fixture
def remote_env(server, monkeypatch):
    """The CLI reaches work items through ``server``, with the token of the person Vlad."""
    monkeypatch.setenv("TASKMAN_SERVER_URL", server.url)
    monkeypatch.setenv("TASKMAN_TOKEN", server.token)
    return server


@pytest.fixture
def sqlite_env(sqlite_db, remote_env) -> StorageSettings:
    """The CLI works through an in-process server over an upgraded SQLite database, as the person Vlad.

    Returns the settings of the database, so a test can also read it directly.
    Use with the helpers in ``tests/sql_helpers.py``.
    """
    return sqlite_db


def write_old_login(url: str, token: str) -> None:
    """A login file of the format before contexts: one ``server`` key and a token for each server."""
    import json

    from taskman.storage.credentials import credentials_path

    path = credentials_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps({"server": url, "tokens": {url: token}}), encoding="utf-8")
