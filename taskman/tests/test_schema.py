"""Versioned SQL schema and the db upgrade command."""
from __future__ import annotations

import multiprocessing

import pytest
from typer.testing import CliRunner

from taskman.ctl import app
from taskman.storage.schema import CURRENT_VERSION, MIGRATIONS, Migration, database_version, upgrade
from taskman.storage.settings import StorageSettings
from taskman.storage.sql import connect, transaction
from taskman.storage.store import StorageConfigError

runner = CliRunner()
TABLES = {"projects", "items", "labels", "repositories", "pull_requests", "dependencies", "comments", "activity", "persons", "tokens", "logins",
          "schema_versions"}


def _tables(conn, dialect) -> set[str]:
    if dialect.name == "sqlite":
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    else:
        rows = conn.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
    return {row[0] for row in rows.fetchall()}


def _schema_snapshot(conn, dialect) -> list[tuple]:
    if dialect.name == "sqlite":
        rows = conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name")
    else:
        rows = conn.execute(
            "SELECT table_name, column_name, data_type, column_default FROM information_schema.columns "
            "WHERE table_schema = 'public' ORDER BY table_name, ordinal_position"
        )
    return [tuple(row) for row in rows.fetchall()] + [
        tuple(row) for row in conn.execute("SELECT version, name, applied_at FROM schema_versions").fetchall()
    ]


@pytest.fixture
def db(sql_settings):
    conn, dialect = connect(sql_settings)
    yield conn, dialect
    conn.close()


def test_upgrade_creates_the_current_schema_in_an_empty_database(db):
    conn, dialect = db
    assert upgrade(conn, dialect) == [migration.version for migration in MIGRATIONS]
    assert _tables(conn, dialect) == TABLES
    with transaction(conn, dialect):
        assert database_version(conn, dialect) == CURRENT_VERSION


def test_upgrade_on_a_current_database_changes_nothing(db):
    conn, dialect = db
    upgrade(conn, dialect)
    before = _schema_snapshot(conn, dialect)
    assert upgrade(conn, dialect) == []
    assert _schema_snapshot(conn, dialect) == before


def test_older_database_gets_only_the_missing_versions(db):
    conn, dialect = db
    upgrade(conn, dialect, MIGRATIONS)
    newer = MIGRATIONS + (Migration(CURRENT_VERSION + 1, "test addition", ("CREATE TABLE upgrade_probe (id INTEGER)",)),)
    assert upgrade(conn, dialect, newer) == [CURRENT_VERSION + 1]
    assert "upgrade_probe" in _tables(conn, dialect)
    versions = [row[0] for row in conn.execute("SELECT version FROM schema_versions ORDER BY version").fetchall()]
    assert versions == [m.version for m in newer]


def test_a_version_below_the_highest_is_applied_when_missing(db, sql_settings, monkeypatch):
    # As when a branch with a higher version merges and deploys before a branch with a lower one.
    import taskman.storage.sql_store as sql_store

    conn, dialect = db
    earlier = Migration(CURRENT_VERSION + 1, "earlier branch", ("CREATE TABLE earlier_probe (id INTEGER)",))
    later = Migration(CURRENT_VERSION + 2, "later branch", ("CREATE TABLE later_probe (id INTEGER)",))
    assert upgrade(conn, dialect, MIGRATIONS + (later,))[-1] == later.version
    merged = MIGRATIONS + (earlier, later)
    monkeypatch.setattr(sql_store, "MIGRATIONS", merged)
    monkeypatch.setattr(sql_store, "CURRENT_VERSION", later.version)
    with pytest.raises(StorageConfigError, match=f"lacks version {earlier.version}. Run: taskmanctl db upgrade"):
        sql_store.open_sql_store(sql_settings)
    assert upgrade(conn, dialect, merged) == [earlier.version]
    assert "earlier_probe" in _tables(conn, dialect)
    assert upgrade(conn, dialect, merged) == []
    sql_store.open_sql_store(sql_settings).close()


def _table_indexes(conn, dialect, table: str) -> set[str]:
    if dialect.name == "sqlite":
        rows = conn.execute(dialect.sql("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = ?"), (table,))
    else:
        rows = conn.execute(dialect.sql("SELECT indexname FROM pg_indexes WHERE tablename = ?"), (table,))
    return {row[0] for row in rows.fetchall()}


def test_a_database_at_version_3_gets_the_index_of_login_start_times(db):
    conn, dialect = db
    upgrade(conn, dialect, tuple(m for m in MIGRATIONS if m.version <= 3))
    with transaction(conn, dialect):
        conn.execute(
            dialect.sql("INSERT INTO logins (state_hash, kind, nonce, verifier, created_at) VALUES (?, ?, ?, ?, ?)"),
            ("kept", "token", "n", "v", "2026-11-16T12:00:00+00:00"),
        )
    assert "logins_created_at" not in _table_indexes(conn, dialect, "logins")
    assert upgrade(conn, dialect) == [m.version for m in MIGRATIONS if m.version > 3]
    assert "logins_created_at" in _table_indexes(conn, dialect, "logins")
    assert conn.execute("SELECT state_hash FROM logins").fetchall() == [("kept",)]


def test_the_login_cleanup_uses_the_index_of_login_start_times(tmp_path):
    # SQLite only: Postgres scans a small table in place of its index.
    conn, dialect = connect(StorageSettings("sqlite", sqlite_path=tmp_path / "plan.db"))
    upgrade(conn, dialect)
    plan = conn.execute(
        "EXPLAIN QUERY PLAN DELETE FROM logins WHERE created_at < ? AND (finished_at IS NULL OR created_at < ?)",
        ("a", "b"),
    ).fetchall()
    conn.close()
    assert any("logins_created_at" in row[-1] for row in plan), plan


def test_database_newer_than_taskman_is_refused(db):
    conn, dialect = db
    newer = MIGRATIONS + (Migration(CURRENT_VERSION + 1, "future", ("CREATE TABLE future_probe (id INTEGER)",)),)
    upgrade(conn, dialect, newer)
    with pytest.raises(StorageConfigError, match="Upgrade Taskman"):
        upgrade(conn, dialect)


def test_failed_migration_leaves_the_database_unchanged(db):
    conn, dialect = db
    upgrade(conn, dialect)
    before = _schema_snapshot(conn, dialect)
    broken = MIGRATIONS + (Migration(CURRENT_VERSION + 1, "broken", ("CREATE TABLE broken_probe (id INTEGER)", "NOT VALID SQL")),)
    with pytest.raises(Exception):
        upgrade(conn, dialect, broken)
    assert "broken_probe" not in _tables(conn, dialect)
    assert _schema_snapshot(conn, dialect) == before


def test_schema_enforces_model_rules(db):
    conn, dialect = db
    upgrade(conn, dialect)
    q = dialect.sql
    now = "2026-11-09T00:00:00+00:00"
    with transaction(conn, dialect):
        conn.execute(q("INSERT INTO projects (key, name, created_at) VALUES (?, ?, ?)"), ("TM", "TM", now))
        conn.execute(
            q(
                "INSERT INTO items (project, number, type, title, status, created_at, created_by, changed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
            ),
            ("TM", 1, "task", "First", "backlog", now, "pytest", now),
        )
    item_id = conn.execute("SELECT id FROM items").fetchone()[0]
    rejected = [
        # A second item with the same key number.
        ("INSERT INTO items (project, number, type, title, status, created_at, created_by, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
         ("TM", 1, "task", "Again", "backlog", now, "pytest", now)),
        # A verification comment without a result.
        ("INSERT INTO comments (item_id, kind, author, text, revision, created_at) VALUES (?, ?, ?, ?, ?, ?)",
         (item_id, "verification", "pytest", "ran checks", 0, now)),
        # A result on a comment that is not a verification.
        ("INSERT INTO comments (item_id, kind, result, author, text, revision, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
         (item_id, "decision", "pass", "pytest", "chose", 0, now)),
        # An unknown status.
        ("INSERT INTO items (project, number, type, title, status, created_at, created_by, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
         ("TM", 2, "task", "Bad", "review", now, "pytest", now)),
        # An item that depends on itself.
        ("INSERT INTO dependencies (item_id, depends_on) VALUES (?, ?)", (item_id, item_id)),
    ]
    for statement, values in rejected:
        with pytest.raises(Exception):
            with transaction(conn, dialect):
                conn.execute(q(statement), values)
    assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM comments").fetchone()[0] == 0


def _upgrade_in_process(settings, results):
    conn, dialect = connect(settings)
    try:
        results.put(upgrade(conn, dialect))
    finally:
        conn.close()


def test_concurrent_upgrades_apply_each_version_once(sql_settings):
    context = multiprocessing.get_context("spawn")
    results = context.Queue()
    workers = [context.Process(target=_upgrade_in_process, args=(sql_settings, results)) for _ in range(3)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(60)
        assert worker.exitcode == 0
    applied = sorted((results.get(timeout=5) for _ in workers), key=len)
    assert applied == [[], [], [migration.version for migration in MIGRATIONS]]
    conn, _ = connect(sql_settings)
    try:
        assert conn.execute("SELECT COUNT(*) FROM schema_versions").fetchone()[0] == len(MIGRATIONS)
    finally:
        conn.close()


def test_db_upgrade_command(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TASKMAN_BACKEND", "sqlite")
    monkeypatch.setenv("TASKMAN_DATABASE_URL", f"sqlite://{tmp_path / 'cli.db'}")
    first = runner.invoke(app, ["db", "upgrade"])
    assert first.exit_code == 0, first.output
    versions = ", ".join(str(migration.version) for migration in MIGRATIONS)
    assert f"Applied schema versions: {versions}." in first.output
    second = runner.invoke(app, ["db", "upgrade"])
    assert second.exit_code == 0
    assert "The database schema is current." in second.output


def test_db_upgrade_refuses_the_file_backend(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TASKMAN_BACKEND", "file")
    result = runner.invoke(app, ["db", "upgrade"])
    assert result.exit_code == 2
    assert "The file backend was removed" in result.output


_ITEM = ("INSERT INTO items (project, number, type, title, status, parent_id, created_at, created_by, changed_at) "
         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")
_DATA_TABLES = ("projects", "items", "labels", "dependencies", "comments", "activity")


def _version_3_database_with_items(conn, dialect) -> None:
    """A database at schema version 3 with items, labels, dependencies, comments and activity."""
    q = dialect.sql
    now = "2026-11-16T00:00:00+00:00"
    assert upgrade(conn, dialect, MIGRATIONS[:3]) == [1, 2, 3]
    with transaction(conn, dialect):
        conn.execute(q("INSERT INTO projects (key, name, next_number, created_at) VALUES (?, ?, ?, ?)"), ("TM", "TM", 4, now))
        conn.execute(q(_ITEM), ("TM", 1, "epic", "Epic", "active", None, now, "pytest", now))
        conn.execute(q(_ITEM), ("TM", 2, "task", "Child", "backlog", 1, now, "pytest", now))
        conn.execute(q(_ITEM), ("TM", 3, "feat", "Feature", "done", None, now, "pytest", now))
        conn.execute(q("INSERT INTO labels (item_id, label) VALUES (?, ?)"), (2, "ui"))
        conn.execute(q("INSERT INTO dependencies (item_id, depends_on) VALUES (?, ?)"), (2, 3))
        for text in ("first", "second", "third"):
            conn.execute(q("INSERT INTO comments (item_id, kind, author, text, revision, created_at) VALUES (?, ?, ?, ?, ?, ?)"),
                         (2, "decision", "pytest", text, 1, now))
        # The next comment id stays above a deleted one.
        conn.execute("DELETE FROM comments WHERE text = 'third'")
        conn.execute(q("INSERT INTO activity (item_id, field, old_value, new_value, author, created_at) VALUES (?, ?, ?, ?, ?, ?)"),
                     (2, "status", "backlog", "active", "pytest", now))


def _rows(conn) -> dict[str, list[tuple]]:
    return {table: sorted(tuple(row) for row in conn.execute(f"SELECT * FROM {table}").fetchall()) for table in _DATA_TABLES}


def _indexes(conn, dialect) -> set[str]:
    if dialect.name == "sqlite":
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
    else:
        rows = conn.execute("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")
    return {row[0] for row in rows.fetchall()}


def test_upgrade_from_version_3_allows_bugfix_and_keeps_every_row(db):
    conn, dialect = db
    q = dialect.sql
    now = "2026-11-16T00:00:00+00:00"
    _version_3_database_with_items(conn, dialect)
    rows, indexes = _rows(conn), _indexes(conn, dialect)
    with pytest.raises(Exception):
        with transaction(conn, dialect):
            conn.execute(q(_ITEM), ("TM", 4, "bugfix", "Too early", "backlog", None, now, "pytest", now))

    # Version 11 adds a comments column, so stop at version 10 to compare every row.
    assert upgrade(conn, dialect, MIGRATIONS[:10]) == [m.version for m in MIGRATIONS[:10] if m.version > 3]

    assert _rows(conn) == rows
    assert indexes <= _indexes(conn, dialect)  # version 4 keeps every index; later versions may add some
    with transaction(conn, dialect):
        conn.execute(q(_ITEM), ("TM", 4, "bugfix", "Fix crash", "backlog", 1, now, "pytest", now))
        bugfix = conn.execute("SELECT id FROM items WHERE type = 'bugfix'").fetchone()[0]
        conn.execute(q("INSERT INTO comments (item_id, kind, author, text, revision, created_at) VALUES (?, ?, ?, ?, ?, ?)"),
                     (bugfix, "progress", "pytest", "after", 1, now))
    # New ids continue after the existing ones.
    assert bugfix > 3
    assert conn.execute("SELECT id FROM comments WHERE text = 'after'").fetchone()[0] == 4
    rejected = [
        # A type that is still unknown.
        (_ITEM, ("TM", 5, "bug", "Bad", "backlog", None, now, "pytest", now)),
        # A comment of an item that does not exist: the foreign keys still hold.
        ("INSERT INTO comments (item_id, kind, author, text, revision, created_at) VALUES (?, ?, ?, ?, ?, ?)",
         (99, "decision", "pytest", "orphan", 0, now)),
        # A dependency on an item that does not exist.
        ("INSERT INTO dependencies (item_id, depends_on) VALUES (?, ?)", (2, 99)),
    ]
    for statement, values in rejected:
        with pytest.raises(Exception):
            with transaction(conn, dialect):
                conn.execute(q(statement), values)
    if dialect.name == "sqlite":
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_a_new_connection_reads_the_upgraded_type_rule(sql_settings):
    conn, dialect = connect(sql_settings)
    try:
        _version_3_database_with_items(conn, dialect)
    finally:
        conn.close()
    conn, dialect = connect(sql_settings)
    try:
        # The open connection read the version 3 schema before the upgrade.
        other, _ = connect(sql_settings)
        try:
            other.execute("SELECT COUNT(*) FROM items").fetchone()
            assert upgrade(conn, dialect) == [m.version for m in MIGRATIONS if m.version > 3]
            now = "2026-11-16T00:00:00+00:00"
            with transaction(other, dialect):
                other.execute(dialect.sql(_ITEM), ("TM", 4, "bugfix", "Fix", "backlog", None, now, "pytest", now))
        finally:
            other.close()
    finally:
        conn.close()


def test_a_failed_bugfix_migration_leaves_version_3(db, monkeypatch):
    conn, dialect = db
    _version_3_database_with_items(conn, dialect)
    if dialect.name == "sqlite":
        # An items table whose definition Taskman did not write.
        monkeypatch.setattr("taskman.storage.schema._OLD_TYPE_CHECK", "CHECK (type IN ('other'))")
    else:
        conn.execute("ALTER TABLE items RENAME CONSTRAINT items_type_check TO custom_type_check")
    rows, before = _rows(conn), _schema_snapshot(conn, dialect)
    with pytest.raises(Exception, match="unexpected definition" if dialect.name == "sqlite" else "items_type_check"):
        upgrade(conn, dialect)
    assert _rows(conn) == rows
    assert _schema_snapshot(conn, dialect) == before
    with transaction(conn, dialect):
        assert database_version(conn, dialect) == 3


_COMMENT = ("INSERT INTO comments (item_id, kind, result, author, text, revision, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)")


def test_upgrade_from_version_6_allows_review_comments_and_keeps_every_row(db):
    conn, dialect = db
    q = dialect.sql
    now = "2026-11-17T00:00:00+00:00"
    _version_3_database_with_items(conn, dialect)
    assert upgrade(conn, dialect, MIGRATIONS[:6]) == [4, 5, 6]
    with transaction(conn, dialect):
        conn.execute(q(_COMMENT), (2, "verification", "pass", "pytest", "checked", 1, now))
    rows, indexes = _rows(conn), _indexes(conn, dialect)
    with pytest.raises(Exception):
        with transaction(conn, dialect):
            conn.execute(q(_COMMENT), (2, "review", "pass", "pytest", "too early", 1, now))

    assert upgrade(conn, dialect, MIGRATIONS[:7]) == [7]

    assert _rows(conn) == rows
    assert indexes <= _indexes(conn, dialect)
    with transaction(conn, dialect):
        for result in ("pass", "fail"):
            conn.execute(q(_COMMENT), (2, "review", result, "pytest", f"review {result}", 1, now))
    rejected = [
        ("review", "blocked"), ("review", None), ("verification", None), ("decision", "pass"), ("note", None),
    ]
    for kind, result in rejected:
        with pytest.raises(Exception):
            with transaction(conn, dialect):
                conn.execute(q(_COMMENT), (2, kind, result, "pytest", "rejected", 1, now))
    if dialect.name == "sqlite":
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_a_failed_review_migration_leaves_version_6(db, monkeypatch):
    conn, dialect = db
    _version_3_database_with_items(conn, dialect)
    upgrade(conn, dialect, MIGRATIONS[:6])
    if dialect.name == "sqlite":
        # A comments table whose definition Taskman did not write.
        monkeypatch.setattr("taskman.storage.schema._OLD_RESULT_CHECK", "CHECK (result IN ('other'))")
    else:
        conn.execute("ALTER TABLE comments RENAME CONSTRAINT comments_check TO custom_result_check")
    rows, before = _rows(conn), _schema_snapshot(conn, dialect)
    with pytest.raises(Exception, match="unexpected definition" if dialect.name == "sqlite" else "comments_check"):
        upgrade(conn, dialect)
    assert _rows(conn) == rows
    assert _schema_snapshot(conn, dialect) == before
    with transaction(conn, dialect):
        assert database_version(conn, dialect) == 6


_LOGIN = "INSERT INTO logins (state_hash, kind, nonce, verifier, created_at) VALUES (?, ?, 'n', 'v', ?)"


def test_upgrade_from_version_7_allows_web_logins_and_keeps_every_row(db):
    conn, dialect = db
    q = dialect.sql
    now = "2026-12-02T00:00:00+00:00"
    _version_3_database_with_items(conn, dialect)
    assert upgrade(conn, dialect, MIGRATIONS[:7]) == [4, 5, 6, 7]
    with transaction(conn, dialect):
        conn.execute(q(_LOGIN), ("cli-state", "cli", now))
    rows = _rows(conn)
    with pytest.raises(Exception):
        with transaction(conn, dialect):
            conn.execute(q(_LOGIN), ("too-early", "web", now))

    assert upgrade(conn, dialect, MIGRATIONS[:8]) == [8]

    assert _rows(conn) == rows
    with transaction(conn, dialect):
        conn.execute(q(_LOGIN), ("web-state", "web", now))
        assert conn.execute("SELECT COUNT(*) FROM logins").fetchone()[0] == 2
    with pytest.raises(Exception):
        with transaction(conn, dialect):
            conn.execute(q(_LOGIN), ("other-state", "other", now))


def test_upgrade_from_version_8_adds_pull_requests_and_keeps_every_row(db):
    conn, dialect = db
    q = dialect.sql
    _version_3_database_with_items(conn, dialect)
    upgrade(conn, dialect, MIGRATIONS[:8])
    rows = _rows(conn)

    assert upgrade(conn, dialect, MIGRATIONS[:9]) == [9]

    assert _rows(conn) == rows
    with transaction(conn, dialect):
        item = conn.execute("SELECT MIN(id) FROM items").fetchone()[0]
        conn.execute(q("INSERT INTO pull_requests (item_id, url) VALUES (?, ?)"), (item, "https://github.com/o/r/pull/1"))
    with pytest.raises(Exception):
        with transaction(conn, dialect):
            conn.execute(q("INSERT INTO pull_requests (item_id, url) VALUES (?, ?)"), (item, "https://github.com/o/r/pull/1"))


def test_upgrade_from_version_9_gives_each_token_a_kind_and_keeps_its_expiry(db):
    conn, dialect = db
    q = dialect.sql
    now, later = "2026-12-01T00:00:00+00:00", "2027-03-01T00:00:00+00:00"
    assert upgrade(conn, dialect, MIGRATIONS[:9]) == list(range(1, 10))
    with transaction(conn, dialect):
        conn.execute(q("INSERT INTO persons (name, created_at) VALUES (?, ?)"), ("ada@example.com", now))
        person = conn.execute("SELECT id FROM persons").fetchone()[0]
        for label, expires in (("browser", later), ("web page", later), ("ada-laptop", later), ("", None)):
            conn.execute(q("INSERT INTO tokens (person_id, token_hash, label, created_at, expires_at) "
                           "VALUES (?, ?, ?, ?, ?)"), (person, f"hash-{label}", label, now, expires))

    assert upgrade(conn, dialect, MIGRATIONS[:10]) == [10]

    rows = conn.execute("SELECT label, kind, expires_at FROM tokens ORDER BY id").fetchall()
    assert [tuple(row) for row in rows] == [
        ("browser", "browser_session", later),
        ("web page", "personal_access_token", later),
        ("ada-laptop", "personal_access_token", later),
        ("", "personal_access_token", None),
    ]
    with pytest.raises(Exception):
        with transaction(conn, dialect):
            conn.execute(q("INSERT INTO tokens (person_id, token_hash, created_at, kind) VALUES (?, ?, ?, ?)"),
                         (person, "hash-other", now, "other"))


def _version_10_database_with_comments(conn, dialect) -> list[tuple]:
    """A database at version 10: a draft with a description, a repository and a passing review at its revision."""
    q = dialect.sql
    now = "2026-12-17T00:00:00+00:00"
    _version_3_database_with_items(conn, dialect)
    assert upgrade(conn, dialect, MIGRATIONS[:10]) == list(range(4, 11))
    with transaction(conn, dialect):
        conn.execute("UPDATE items SET description = '# Child' || char(10) || char(10) || 'The outcome.' WHERE id = 2"
                     if dialect.name == "sqlite" else
                     "UPDATE items SET description = '# Child' || chr(10) || chr(10) || 'The outcome.' WHERE id = 2")
        conn.execute(q("INSERT INTO repositories (item_id, address) VALUES (?, ?)"), (2, "github.com/o/r"))
        conn.execute(q(_COMMENT), (2, "review", "pass", "pytest", "checklist passes", 0, now))
    return [tuple(row) for row in conn.execute(
        "SELECT id, item_id, kind, result, author, text, revision, created_at FROM comments ORDER BY id").fetchall()]


def test_upgrade_from_version_10_allows_discussion_comments_and_keeps_every_comment(db, sql_settings):
    conn, dialect = db
    q = dialect.sql
    now = "2026-12-17T00:00:00+00:00"
    comments = _version_10_database_with_comments(conn, dialect)
    with pytest.raises(Exception):
        with transaction(conn, dialect):
            conn.execute(q(_COMMENT), (2, "comment", None, "pytest", "too early", 1, now))

    assert upgrade(conn, dialect, MIGRATIONS[:11]) == [11]

    rows = conn.execute("SELECT id, item_id, kind, result, author, text, revision, created_at, reply_to "
                        "FROM comments ORDER BY id").fetchall()
    assert [tuple(row) for row in rows] == [row + (None,) for row in comments]
    with transaction(conn, dialect):
        conn.execute(q(_COMMENT), (2, "comment", None, "pytest", "a question", 1, now))
    for kind, result in (("comment", "pass"), ("note", None)):
        with pytest.raises(Exception):
            with transaction(conn, dialect):
                conn.execute(q(_COMMENT), (2, kind, result, "pytest", "rejected", 1, now))
    if dialect.name == "sqlite":
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]

    assert upgrade(conn, dialect) == [12]
    from taskman import lifecycle
    from taskman.storage.sql_store import open_sql_store
    store = open_sql_store(sql_settings, actor="pytest")
    try:
        journal = store.get("TM-2").metadata["journal"]
        assert [(e["id"], e["kind"], e["actor"], e["text"], e["revision"]) for e in journal][:len(comments)] == [
            (row[0], row[2], row[4], row[5], row[6]) for row in comments
        ]
        # The review that passed before the upgrade still passes.
        assert lifecycle.finalize(store, "TM-2").draft is False
    finally:
        store.conn.close()


def test_a_failed_comment_kind_migration_leaves_version_10(db, monkeypatch):
    conn, dialect = db
    _version_10_database_with_comments(conn, dialect)
    if dialect.name == "sqlite":
        # A comments table whose definition Taskman did not write.
        monkeypatch.setattr("taskman.storage.schema._NEW_KIND_CHECK", "CHECK (kind IN ('other'))")
    else:
        conn.execute("ALTER TABLE comments RENAME CONSTRAINT comments_kind_check TO custom_kind_check")
    rows, before = _rows(conn), _schema_snapshot(conn, dialect)
    with pytest.raises(Exception, match="unexpected definition" if dialect.name == "sqlite" else "comments_kind_check"):
        upgrade(conn, dialect)
    assert _rows(conn) == rows
    assert _schema_snapshot(conn, dialect) == before
    with transaction(conn, dialect):
        assert database_version(conn, dialect) == 10


def test_db_upgrade_command_from_version_10(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TASKMAN_BACKEND", "sqlite")
    monkeypatch.setenv("TASKMAN_DATABASE_URL", f"sqlite://{tmp_path / 'cli.db'}")
    conn, dialect = connect(StorageSettings("sqlite", sqlite_path=tmp_path / "cli.db"))
    try:
        _version_10_database_with_comments(conn, dialect)
    finally:
        conn.close()
    result = runner.invoke(app, ["db", "upgrade"])
    assert result.exit_code == 0, result.output
    assert "Applied schema versions: 11, 12." in result.output


def _version_11_database_with_comments(conn, dialect) -> list[tuple]:
    """A database at version 11 with a review, a discussion comment and a reply."""
    q = dialect.sql
    now = "2026-12-17T00:00:00+00:00"
    _version_10_database_with_comments(conn, dialect)
    assert upgrade(conn, dialect, MIGRATIONS[:11]) == [11]
    with transaction(conn, dialect):
        root = conn.execute(q(_COMMENT + " RETURNING id"), (2, "comment", None, "Vlad", "a question", 0, now)).fetchone()[0]
        conn.execute(q("INSERT INTO comments (item_id, kind, author, text, revision, created_at, reply_to) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)"), (2, "comment", "claude for Vlad", "an answer", 0, now, root))
    return [tuple(row) for row in conn.execute(
        "SELECT id, item_id, kind, result, author, text, revision, created_at, reply_to FROM comments ORDER BY id"
    ).fetchall()]


def test_upgrade_from_version_11_keeps_every_comment_unmarked(db, sql_settings):
    conn, dialect = db
    q = dialect.sql
    now = "2026-12-17T00:00:00+00:00"
    comments = _version_11_database_with_comments(conn, dialect)
    with pytest.raises(Exception):
        with transaction(conn, dialect):
            conn.execute(q(_COMMENT), (2, "comment", None, "Vlad", "", 0, now))

    assert upgrade(conn, dialect) == [12]

    rows = conn.execute("SELECT id, item_id, kind, result, author, text, revision, created_at, reply_to, edited, deleted "
                        "FROM comments ORDER BY id").fetchall()
    assert [tuple(row) for row in rows] == [row + (0, 0) for row in comments]
    insert = ("INSERT INTO comments (item_id, kind, author, text, revision, created_at, edited, deleted) "
              "VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
    with transaction(conn, dialect):
        conn.execute(q(insert), (2, "comment", "Vlad", "", 0, now, 0, 1))
    # Only a deleted comment has an empty text, and each mark is 0 or 1.
    for text, edited, deleted in (("", 0, 0), ("", 1, 0), ("x", 2, 0), ("x", 0, 2)):
        with pytest.raises(Exception):
            with transaction(conn, dialect):
                conn.execute(q(insert), (2, "comment", "Vlad", text, 0, now, edited, deleted))
    if dialect.name == "sqlite":
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]

    from taskman.storage.sql_store import open_sql_store
    store = open_sql_store(sql_settings, actor="pytest")
    try:
        journal = store.get("TM-2").metadata["journal"]
        assert [(e["id"], e["text"], e.get("reply_to")) for e in journal[:len(comments)]] == [
            (row[0], row[5], row[8]) for row in comments
        ]
        assert not any("edited" in e or "deleted" in e for e in journal[:len(comments)])
        assert journal[-1]["deleted"] is True and "edited" not in journal[-1]
    finally:
        store.conn.close()


def test_a_failed_comment_mark_migration_leaves_version_11(db):
    conn, dialect = db
    _version_11_database_with_comments(conn, dialect)
    if dialect.name == "sqlite":
        # A comments table whose definition Taskman did not write.
        conn.execute("PRAGMA writable_schema = ON")
        conn.execute("UPDATE sqlite_master SET sql = replace(sql, 'CHECK (length(text) > 0)', "
                     "'CHECK (length(text) >= 1)') WHERE type = 'table' AND name = 'comments'")
        version = conn.execute("PRAGMA schema_version").fetchone()[0]
        conn.execute(f"PRAGMA schema_version = {int(version) + 1}")
        conn.execute("PRAGMA writable_schema = OFF")
    else:
        conn.execute("ALTER TABLE comments RENAME CONSTRAINT comments_text_check TO custom_text_check")
    rows, before = _rows(conn), _schema_snapshot(conn, dialect)
    with pytest.raises(Exception, match="unexpected definition" if dialect.name == "sqlite" else "comments_text_check"):
        upgrade(conn, dialect)
    assert _rows(conn) == rows
    assert _schema_snapshot(conn, dialect) == before
    with transaction(conn, dialect):
        assert database_version(conn, dialect) == 11


def test_db_upgrade_command_from_version_11(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TASKMAN_BACKEND", "sqlite")
    monkeypatch.setenv("TASKMAN_DATABASE_URL", f"sqlite://{tmp_path / 'cli.db'}")
    conn, dialect = connect(StorageSettings("sqlite", sqlite_path=tmp_path / "cli.db"))
    try:
        _version_11_database_with_comments(conn, dialect)
    finally:
        conn.close()
    result = runner.invoke(app, ["db", "upgrade"])
    assert result.exit_code == 0, result.output
    assert "Applied schema versions: 12." in result.output
