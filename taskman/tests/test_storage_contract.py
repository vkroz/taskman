"""Contract every SQL backend must satisfy: the work-item model of ``docs/specification.md``.

Each backend supplies one function that returns settings for an empty
database. Every case uses ``taskman.lifecycle`` and the store, so a new
backend adds an entry to ``BACKENDS``, not new cases. The file backend has its
own cases in ``test_file_store.py`` until feature 261109005 removes it.
"""
from __future__ import annotations

import multiprocessing
import time

import pytest

from taskman import lifecycle
from taskman.lifecycle import LifecycleError, NoChange
from taskman.model.ordering import ordered_siblings, reorder_item
from taskman.storage.accounts import create_token, list_people
from taskman.storage.schema import upgrade
from taskman.storage.settings import StorageSettings
from taskman.storage.sql import connect, transaction
from taskman.storage.sql_store import SqlStore, open_sql_store
from taskman.storage.store import StorageConfigError, StorageError
from taskman.storage.remote import RemoteStore
from tests.conftest import RunningServer, postgres_test_settings, reset_postgres
from tests import ready


def _empty_postgres(tmp_path) -> StorageSettings:
    """Skipped without TASKMAN_TEST_DATABASE_URL; see conftest.py."""
    settings = postgres_test_settings()
    reset_postgres(settings)
    return settings


BACKENDS = {
    "sqlite": lambda tmp_path: StorageSettings("sqlite", sqlite_path=tmp_path / "taskman.db"),
    "postgres": _empty_postgres,
    # The CLI's remote store, in front of a server that keeps its items in SQLite.
    "remote": lambda tmp_path: StorageSettings("sqlite", sqlite_path=tmp_path / "taskman.db"),
}


def _upgraded(settings: StorageSettings) -> StorageSettings:
    conn, dialect = connect(settings)
    try:
        upgrade(conn, dialect)
    finally:
        conn.close()
    return settings


@pytest.fixture(params=sorted(BACKENDS))
def backend(request) -> str:
    return request.param


@pytest.fixture
def sql_only(backend) -> None:
    """For a case that reads the database directly: a remote store has no database of its own."""
    if backend == "remote":
        pytest.skip("this case checks the database directly")


@pytest.fixture
def empty_settings(backend, tmp_path) -> StorageSettings:
    """Settings for an empty database without a schema."""
    return BACKENDS[backend](tmp_path)


@pytest.fixture
def settings(empty_settings) -> StorageSettings:
    return _upgraded(empty_settings)


@pytest.fixture
def store(settings, backend):
    if backend == "remote":
        running = RunningServer(settings, person="pytest")
        yield RemoteStore(running.url, running.token)
        running.stop()
        return
    store = open_sql_store(settings, actor="pytest")
    yield store
    store.conn.close()


def _new(store, title, item_type="task", parent=None, project="TM") -> str:
    return lifecycle.create(store, title, item_type, parent, project=None if parent else project).id


def _ready_to_close(store, item_id) -> None:
    for kind, result in (("summary", None), ("verification", "pass")):
        lifecycle.record(store, item_id, kind, "pytest", f"{kind} text", result)


def _closed(store, item_id) -> None:
    ready.finalize(store, item_id)
    _ready_to_close(store, item_id)
    lifecycle.close(store, item_id)


def _fields(store, item_id) -> list[str]:
    return [entry["field"] for entry in store.activity(item_id)]


# ---- items, keys and projects -------------------------------------------


def test_create_starts_as_a_backlog_draft_with_a_key(store, settings, backend):
    item = lifecycle.create(store, "Write docs", "task", None, project="TM")
    assert (item.id, item.status, item.draft, item.type, item.title) == ("TM-1", "backlog", True, "task", "Write docs")
    assert item.body == "# Write docs\n"
    assert item.location == ("server:TM-1" if backend == "remote" else f"{settings.backend}:TM-1")
    assert item.parent_id is None
    assert (item.metadata["project"], item.metadata["revision"], item.metadata["created_by"]) == ("TM", 0, "pytest")


def test_child_belongs_to_the_parent_project(store):
    epic = _new(store, "Epic", "epic")
    child = lifecycle.create(store, "Child", "task", epic)
    assert (child.id, child.parent_id, child.metadata["project"]) == ("TM-2", epic, "TM")
    with pytest.raises(LifecycleError, match="project of its parent"):
        lifecycle.create(store, "Elsewhere", "task", epic, project="AB")


def test_top_level_item_needs_a_valid_project_key(store):
    with pytest.raises(StorageError, match="needs a project key"):
        lifecycle.create(store, "Orphan", "task", None)
    for key in ("tm", "T", "1TM", "TOOLONGPROJ"):
        with pytest.raises(LifecycleError, match="project key"):
            lifecycle.create(store, "Bad", "task", None, project=key)


def test_get_unknown_or_malformed_key_returns_none(store):
    _new(store, "Only")
    for key in ("TM-999", "AB-1", "tm-1", "TM-01", "261109009", ""):
        assert store.get(key) is None


def test_projects_number_independently_in_one_database(store):
    keys = [_new(store, "A", project="TM"), _new(store, "B", project="AB"), _new(store, "C", project="TM")]
    assert keys == ["TM-1", "AB-1", "TM-2"]
    by_project = {}
    for item in store.items():
        by_project.setdefault(item.metadata["project"], set()).add(item.id)
    assert by_project == {"TM": {"TM-1", "TM-2"}, "AB": {"AB-1"}}


def test_create_project_without_items(store):
    _new(store, "First", project="TM")
    assert lifecycle.create_project(store, "OPS", "  Ops tools  ") == {"key": "OPS", "name": "Ops tools"}
    assert lifecycle.create_project(store, "AB") == {"key": "AB", "name": "AB"}
    assert store.projects() == [{"key": "TM", "name": "TM"}, {"key": "OPS", "name": "Ops tools"},
                                {"key": "AB", "name": "AB"}]
    assert [item.id for item in store.items()] == ["TM-1"]
    assert lifecycle.create(store, "First ops item", "task", None, project="OPS").id == "OPS-1"
    assert store.projects()[1] == {"key": "OPS", "name": "Ops tools"}


def test_create_project_refuses_an_existing_key(store):
    _new(store, "First", project="TM")
    lifecycle.create_project(store, "OPS", "Ops")
    for key in ("TM", "OPS"):
        with pytest.raises(LifecycleError) as refused:
            lifecycle.create_project(store, key, "Another")
        assert (refused.value.message, refused.value.usage) == (f"Project {key} exists.", False)
    assert store.projects() == [{"key": "TM", "name": "TM"}, {"key": "OPS", "name": "Ops"}]


@pytest.mark.parametrize("key", ["a1", "tm", "1AB", "A", "ABCDEFGHIJK", "A-B", "AB\n", ""])
def test_create_project_refuses_an_invalid_key(store, key):
    with pytest.raises(LifecycleError, match="project key") as refused:
        lifecycle.create_project(store, key, "Name")
    assert refused.value.usage
    assert store.projects() == []


@pytest.mark.parametrize("name", ["", "   ", "x" * 201])
def test_create_project_refuses_an_invalid_name(store, name):
    with pytest.raises(LifecycleError, match="project name") as refused:
        lifecycle.create_project(store, "OPS", name)
    assert refused.value.usage
    assert store.projects() == []


def test_dependencies_stay_inside_one_project(store):
    mine = _new(store, "Mine", project="TM")
    theirs = _new(store, "Theirs", project="AB")
    with pytest.raises(LifecycleError, match="inside one project"):
        lifecycle.set_dependencies(store, mine, [theirs])
    assert store.get(mine).depends_on == ()


def test_items_include_every_item_with_parent_links(store):
    epic = _new(store, "Epic", "epic")
    feat = _new(store, "Feature", "feat", epic)
    task = _new(store, "Task", "task", feat)
    other = _new(store, "Other")
    assert {item.id: item.parent_id for item in store.items()} == {epic: None, feat: epic, task: feat, other: None}


def test_metadata_keeps_the_journal_shape(store, backend):
    dep = _new(store, "Dep")
    task = _new(store, "Task")
    lifecycle.set_dependencies(store, task, [dep])
    lifecycle.update_body(store, task, "Contract body text.\n")
    lifecycle.record(store, task, "decision", "Codex", "Chose X.")
    lifecycle.record(store, task, "verification", "pytest", "ran checks", "fail")
    item = store.get(task)
    assert item.body == "Contract body text.\n"
    assert item.depends_on == (dep,)
    journal = item.metadata["journal"]
    assert [(e["kind"], e["actor"], e["text"], e["revision"]) for e in journal] == [
        # A server records the person of the token beside the agent name.
        ("decision", "Codex for pytest" if backend == "remote" else "Codex", "Chose X.", 3),
        ("verification", "pytest", "ran checks", 3),
    ]
    assert "result" not in journal[0] and journal[1]["result"] == "fail"
    text = store.document(task)
    assert "title: Task" in text and "Contract body text." in text


# ---- structure ------------------------------------------------------------


def test_task_cannot_have_children(store):
    task = _new(store, "Leaf")
    with pytest.raises(LifecycleError, match="task = leaf invariant"):
        lifecycle.create(store, "Child", "task", task)


def test_bugfix_is_a_leaf_type(store):
    bugfix = _new(store, "Fix crash", "bugfix")
    assert store.get(bugfix).type == "bugfix"
    with pytest.raises(LifecycleError, match="bugfix = leaf invariant"):
        lifecycle.create(store, "Child", "task", bugfix)
    feat = _new(store, "Feature", "feat")
    lifecycle.create(store, "Child", "bugfix", feat)
    with pytest.raises(LifecycleError, match="has children"):
        lifecycle.convert(store, feat, "bugfix")
    with pytest.raises(LifecycleError, match="the type must be one of epic, feat, task, bugfix"):
        lifecycle.create(store, "Bug", "bug", None, project="TM")
    assert [item.type for item in store.items()] == ["bugfix", "feat", "bugfix"]


def test_closed_parent_rejects_new_children(store):
    feat = _new(store, "Feature", "feat")
    _closed(store, feat)
    with pytest.raises(LifecycleError, match="closed parents are immutable"):
        lifecycle.create(store, "Child", "task", feat)


def test_convert_to_task_requires_no_children(store):
    feat = _new(store, "Feature", "feat")
    _new(store, "Child", "task", feat)
    with pytest.raises(LifecycleError, match="has children"):
        lifecycle.convert(store, feat, "task")
    leaf = _new(store, "Leaf")
    assert lifecycle.convert(store, leaf, "feat").type == "feat"


# ---- dependencies and readiness -------------------------------------------


def test_dependencies_reject_unknown_keys_and_cycles(store):
    a = _new(store, "A")
    b = _new(store, "B")
    lifecycle.set_dependencies(store, a, [b])
    with pytest.raises(LifecycleError, match="cycle"):
        lifecycle.set_dependencies(store, b, [a])
    with pytest.raises(LifecycleError, match="not found"):
        lifecycle.set_dependencies(store, a, ["TM-999"])


def test_child_cannot_depend_on_its_parent(store):
    feat = _new(store, "Feature", "feat")
    child = _new(store, "Child", "task", feat)
    with pytest.raises(LifecycleError, match="cycle"):
        lifecycle.set_dependencies(store, child, [feat])


def test_activation_requires_finalized_items_and_done_dependencies(store):
    dep = _new(store, "Dep")
    work = _new(store, "Work")
    lifecycle.set_dependencies(store, work, [dep])
    with pytest.raises(LifecycleError, match="finalize"):
        lifecycle.move(store, work, "active")
    ready.finalize(store, work)
    with pytest.raises(LifecycleError, match="dependency is not done"):
        lifecycle.move(store, work, "active")
    _closed(store, dep)
    assert lifecycle.move(store, work, "active").status == "active"
    with pytest.raises(NoChange):
        lifecycle.move(store, work, "active")


def test_ready_needs_finalized_unblocked_ancestors(store):
    def ready_ids():
        items = {item.id: item for item in store.items()}
        return {item_id for item_id, item in items.items() if lifecycle.is_ready(item, items)}

    feat = _new(store, "Feature", "feat")
    child = _new(store, "Child", "task", feat)
    dep = _new(store, "Dep")
    lifecycle.set_dependencies(store, feat, [dep])
    ready.finalize(store, child)
    assert child not in ready_ids()  # parent is still a draft
    ready.finalize(store, feat)
    assert child not in ready_ids()  # parent waits on dep
    ready.finalize(store, dep)
    assert ready_ids() == {dep}
    _ready_to_close(store, dep)
    lifecycle.close(store, dep)
    assert ready_ids() == {feat, child}


# ---- comments, revisions and closure --------------------------------------


def test_verification_comments_require_a_result(store):
    item = _new(store, "Item")
    with pytest.raises(LifecycleError, match="verification requires"):
        lifecycle.record(store, item, "verification", "pytest", "ran checks")
    with pytest.raises(LifecycleError, match="unknown entry kind"):
        lifecycle.record(store, item, "note", "pytest", "text")
    assert store.get(item).metadata["journal"] == []


def test_close_requires_summary_and_passing_verification(store):
    item = _new(store, "Item")
    ready.finalize(store, item)
    with pytest.raises(LifecycleError, match="Verification for rev"):
        lifecycle.close(store, item)
    lifecycle.record(store, item, "verification", "pytest", "failed", "fail")
    with pytest.raises(LifecycleError, match="Verification for rev"):
        lifecycle.close(store, item)
    lifecycle.record(store, item, "verification", "pytest", "passed", "pass")
    with pytest.raises(LifecycleError, match="summary"):
        lifecycle.close(store, item)
    lifecycle.record(store, item, "summary", "pytest", "done")
    assert lifecycle.close(store, item).status == "done"
    with pytest.raises(NoChange):
        lifecycle.close(store, item)


def test_close_requires_finished_descendants(store):
    feat = _new(store, "Feature", "feat")
    _new(store, "Child", "task", feat)
    ready.finalize(store, feat)
    _ready_to_close(store, feat)
    with pytest.raises(LifecycleError, match="not done"):
        lifecycle.close(store, feat)


def test_body_change_invalidates_earlier_evidence(store):
    item = _new(store, "Item")
    ready.finalize(store, item)
    _ready_to_close(store, item)
    lifecycle.update_body(store, item, "Changed requirements.\n")
    with pytest.raises(LifecycleError, match="stale"):
        lifecycle.close(store, item)


def test_child_change_invalidates_parent_evidence(store):
    feat = _new(store, "Feature", "feat")
    child = _new(store, "Child", "task", feat)
    ready.finalize(store, feat)
    _closed(store, child)
    _ready_to_close(store, feat)
    before = store.get(feat).metadata["revision"]
    _new(store, "Late child", "task", feat)
    assert store.get(feat).metadata["revision"] == before + 1


def test_revision_counts_requirement_changes_only(store):
    item = _new(store, "Item")
    dep = _new(store, "Dep")

    def revision():
        return store.get(item).metadata["revision"]

    for change in (
        lambda: lifecycle.record(store, item, "decision", "pytest", "why"),
        lambda: lifecycle.record(store, item, "progress", "pytest", "how far"),
        lambda: lifecycle.update_body(store, item, "New body"),
        lambda: lifecycle.set_dependencies(store, item, [dep]),
        lambda: lifecycle.convert(store, item, "feat"),
        lambda: lifecycle.set_repositories(store, item, ["github.com/o/r"]),
    ):
        before = revision()
        change()
        assert revision() == before + 1
    lifecycle.create(store, "Sibling", "task", None, project="TM")
    # The rest of the definition of ready, so that finalize below succeeds.
    lifecycle.record(store, item, "review", "pytest", "checklist passes", "pass")
    before = revision()
    for change in (
        lambda: lifecycle.record(store, item, "handoff", "pytest", "next"),
        lambda: lifecycle.record(store, item, "summary", "pytest", "what"),
        lambda: lifecycle.record(store, item, "verification", "pytest", "ok", "pass"),
        lambda: lifecycle.assign(store, item, "codex"),
        lambda: lifecycle.label(store, item, ["backend"], []),
        lambda: reorder_item(store, item, 3),
        lambda: lifecycle.finalize(store, item),
    ):
        change()
        assert revision() == before
    assert "rank" in _fields(store, item)


# ---- definition of ready ----------------------------------------------------


def test_a_review_passes_or_fails(store):
    item = _new(store, "Item")
    for result in (None, "blocked"):
        with pytest.raises(LifecycleError, match="review requires --result pass|fail"):
            lifecycle.record(store, item, "review", "pytest", "checked", result)
    lifecycle.record(store, item, "review", "pytest", "outcome unclear", "fail")
    lifecycle.record(store, item, "review", "pytest", "checklist passes", "pass")
    assert [(e["kind"], e["result"]) for e in store.get(item).metadata["journal"]] == [("review", "fail"), ("review", "pass")]
    # A review does not change the revision: it judges the current one.
    assert store.get(item).metadata["revision"] == 0


def test_finalize_names_each_check_that_fails(store):
    item = _new(store, "Item")
    with pytest.raises(LifecycleError) as refused:
        lifecycle.finalize(store, item)
    message = str(refused.value)
    assert message.startswith(f"cannot finalize {item}")
    for text in ("Description is empty", "No repository on the item or an ancestor",
                 "Readiness review for rev 0: missing", "Review the item against the checklist",
                 f"taskman task comment {item} --kind review --result pass|fail"):
        assert text in message
    assert store.get(item).draft


def test_finalize_needs_a_passing_review_for_the_current_revision(store):
    parent = _new(store, "Parent", "feat")
    item = lifecycle.create(store, "Item", "task", parent, "# Item\n\nThe outcome.\n").id
    lifecycle.set_repositories(store, parent, ["github.com/o/r"])
    lifecycle.record(store, item, "review", "pytest", "checklist passes", "pass")
    lifecycle.record(store, item, "review", "pytest", "scope unclear", "fail")
    # The latest review counts: a fail after a pass at the same revision refuses.
    with pytest.raises(LifecycleError, match="Readiness review for rev 0: fail") as refused:
        lifecycle.finalize(store, item)
    assert "Fix the failed checks of the latest review" in str(refused.value)
    lifecycle.record(store, item, "review", "pytest", "checklist passes", "pass")
    lifecycle.update_body(store, item, "# Item\n\nThe outcome, refined.\n")
    with pytest.raises(LifecycleError, match="Readiness review for rev 1: stale at rev 0"):
        lifecycle.finalize(store, item)
    lifecycle.record(store, item, "review", "pytest", "checklist passes", "pass")
    # The repository comes from the parent.
    assert lifecycle.finalize(store, item).draft is False
    with pytest.raises(NoChange, match="not a draft"):
        lifecycle.finalize(store, item)


# ---- discussion comments and replies (TM-9) -------------------------------


def test_a_discussion_comment_keeps_every_revision_and_a_passing_review(store):
    parent = _new(store, "Parent", "feat")
    lifecycle.set_repositories(store, parent, ["github.com/o/r"])
    item = lifecycle.create(store, "Item", "task", parent, "# Item\n\nThe outcome.\n").id
    lifecycle.record(store, item, "review", "pytest", "checklist passes", "pass")
    before = {key: store.get(key).metadata["revision"] for key in (parent, item)}
    lifecycle.record(store, item, "comment", "pytest", "Question")
    assert {key: store.get(key).metadata["revision"] for key in (parent, item)} == before
    entry = store.get(item).metadata["journal"][-1]
    assert (entry["kind"], entry["text"], "result" in entry, "reply_to" in entry) == ("comment", "Question", False, False)
    assert lifecycle.finalize(store, item).draft is False


def test_a_comment_takes_no_result(store):
    item = _new(store, "Item")
    with pytest.raises(LifecycleError, match="other entries omit it"):
        lifecycle.record(store, item, "comment", "pytest", "x", "pass")
    assert store.get(item).metadata["journal"] == []


def test_each_comment_has_a_stable_id(store):
    first, second = _new(store, "First"), _new(store, "Second")
    lifecycle.record(store, first, "decision", "pytest", "one")
    lifecycle.record(store, second, "progress", "pytest", "two")
    lifecycle.record(store, first, "comment", "pytest", "three")
    ids = [e["id"] for key in (first, second) for e in store.get(key).metadata["journal"]]
    assert all(isinstance(i, int) for i in ids) and len(set(ids)) == 3
    lifecycle.record(store, first, "comment", "pytest", "four")
    assert [e["id"] for e in store.get(first).metadata["journal"]][:2] == ids[:2]


def test_a_reply_has_the_kind_comment_and_joins_the_first_comment_thread(store):
    item = _new(store, "Item")
    lifecycle.record(store, item, "decision", "pytest", "Chose X.")
    root = store.get(item).metadata["journal"][0]["id"]
    revision = store.get(item).metadata["revision"]
    lifecycle.record(store, item, None, "pytest", "Why X?", reply_to=root)
    reply = store.get(item).metadata["journal"][-1]
    assert (reply["kind"], reply["reply_to"], reply["text"]) == ("comment", root, "Why X?")
    lifecycle.record(store, item, "comment", "pytest", "Because Y.", reply_to=reply["id"])
    journal = store.get(item).metadata["journal"]
    assert [(e["text"], e.get("reply_to")) for e in journal] == [("Chose X.", None), ("Why X?", root),
                                                                 ("Because Y.", root)]
    assert store.get(item).metadata["revision"] == revision


def test_a_reply_to_an_unknown_or_foreign_comment_or_of_another_kind_is_refused(store):
    item, other = _new(store, "Item"), _new(store, "Other")
    lifecycle.record(store, item, "decision", "pytest", "here")
    lifecycle.record(store, other, "decision", "pytest", "there")
    own = store.get(item).metadata["journal"][0]["id"]
    foreign = store.get(other).metadata["journal"][0]["id"]
    with pytest.raises(LifecycleError, match=f"comment {foreign} is not a comment of {item}"):
        lifecycle.record(store, item, None, "pytest", "x", reply_to=foreign)
    with pytest.raises(LifecycleError, match=f"comment 999999 is not a comment of {item}"):
        lifecycle.record(store, item, None, "pytest", "x", reply_to=999999)
    with pytest.raises(LifecycleError, match="a reply has the kind comment"):
        lifecycle.record(store, item, "decision", "pytest", "x", reply_to=own)
    with pytest.raises(LifecycleError, match="unknown entry kind"):
        lifecycle.record(store, item, None, "pytest", "x")
    assert [e["text"] for e in store.get(item).metadata["journal"]] == ["here"]


def test_a_comment_or_reply_on_a_done_item_is_refused(store):
    item = _new(store, "Item")
    lifecycle.set_repositories(store, item, ["github.com/o/r"])
    lifecycle.record(store, item, "decision", "pytest", "Chose X.")
    root = store.get(item).metadata["journal"][0]["id"]
    _closed(store, item)
    journal = store.get(item).metadata["journal"]
    with pytest.raises(LifecycleError, match="immutable"):
        lifecycle.record(store, item, "comment", "pytest", "late")
    with pytest.raises(LifecycleError, match="immutable"):
        lifecycle.record(store, item, None, "pytest", "late", reply_to=root)
    assert store.get(item).metadata["journal"] == journal


def test_ready_gates_report_each_check(store):
    item = lifecycle.create(store, "Item", "task", None, "Requirements.\n", project="TM").id
    lifecycle.set_repositories(store, item, ["github.com/o/r"])
    items = {other.id: other for other in store.items()}
    gates = {gate["check"]: gate for gate in lifecycle.ready_gates(items[item], items)}
    assert [(g["check"], g["ok"]) for g in gates.values()] == [("title", True), ("description", True),
                                                               ("repositories", True), ("review", False)]
    assert gates["repositories"]["detail"] == "Repositories: github.com/o/r"
    assert gates["review"]["detail"] == "Readiness review for rev 1: missing"


@pytest.mark.parametrize("body", ["", "  \n", "# Item\n", "## Item\n\n", "#  Item  \n", "### Item"])
def test_a_title_heading_alone_is_no_description(store, body):
    item = lifecycle.create(store, "Item", "task", None, body or " ", project="TM").id
    items = {other.id: other for other in store.items()}
    assert lifecycle.ready_gates(items[item], items)[1] == {"check": "description", "ok": False,
                                                            "detail": "Description is empty"}


def test_a_blank_title_fails_the_gate(store):
    with pytest.raises(LifecycleError, match="a title has 1-200 characters"):
        lifecycle.create(store, "   ", "task", None, "The outcome.\n", project="TM")
    if isinstance(store, RemoteStore):
        return  # A client cannot write a record directly.
    # A record from before the check of the title.
    item = store.create(item_type="task", title="   ", body="The outcome.\n", parent_id=None, status="backlog",
                        draft=True, project="TM").id
    lifecycle.set_repositories(store, item, ["github.com/o/r"])
    lifecycle.record(store, item, "review", "pytest", "checklist passes", "pass")
    with pytest.raises(LifecycleError, match="Title is empty"):
        lifecycle.finalize(store, item)


def test_closed_items_are_immutable(store):
    item = _new(store, "Item")
    sibling = _new(store, "Sibling")
    _closed(store, item)
    before = store.get(item)
    for change in (
        lambda: lifecycle.update_body(store, item, "new"),
        lambda: lifecycle.record(store, item, "decision", "pytest", "late"),
        lambda: lifecycle.record(store, item, "summary", "pytest", "late"),
        lambda: lifecycle.set_dependencies(store, item, []),
        lambda: lifecycle.edit(store, item, "T", "B", "why"),
        lambda: lifecycle.move(store, item, "backlog"),
        lambda: lifecycle.convert(store, item, "feat"),
        lambda: lifecycle.assign(store, item, "codex"),
        lambda: lifecycle.label(store, item, ["late"], []),
        lambda: reorder_item(store, item, 2),
    ):
        with pytest.raises((LifecycleError, StorageError), match="immutable"):
            change()
    assert store.get(item) == before
    assert store.sibling_order()["root:TM"] == [item, sibling]


def test_edit_comments_the_reason(store):
    item = _new(store, "Item")
    edited = lifecycle.edit(store, item, "Renamed", "New body", "Clarify scope")
    assert (edited.title, edited.body) == ("Renamed", "New body")
    assert edited.metadata["journal"][-1]["text"] == "Clarify scope"
    with pytest.raises(LifecycleError, match="reason for the change is text"):
        lifecycle.edit(store, item, "Renamed", "New body", ["Clarify"])


def test_edit_without_a_reason_adds_no_comment(store):
    item = _new(store, "Item")
    journal = store.get(item).metadata.get("journal") or []
    revision = store.get(item).metadata.get("revision", 0)
    for reason in (None, "", " "):
        edited = lifecycle.edit(store, item, f"Renamed {reason!r}", None, reason)
        assert edited.title == f"Renamed {reason!r}"
        assert (edited.metadata.get("journal") or []) == journal
    assert store.get(item).metadata["revision"] == revision + 3


def test_edit_without_a_description_keeps_it(store):
    draft = lifecycle.create(store, "Draft", "task", None, "Draft spec.\n", project="TM").id
    finalized = lifecycle.create(store, "Item", "task", None, "Item spec.\n", project="TM").id
    ready.finalize(store, finalized)
    for key, body in ((draft, "Draft spec.\n"), (finalized, "Item spec.\n")):
        edited = lifecycle.edit(store, key, "Renamed", None, "Rename only")
        assert (edited.title, edited.body) == ("Renamed", body)
        assert store.get(key).body == body
    with pytest.raises(LifecycleError, match="Description must not be empty"):
        lifecycle.edit(store, finalized, "Renamed", "", "Clear it")
    assert store.get(finalized).body == "Item spec.\n"


def test_the_store_allows_only_an_edit_or_a_delete_of_a_discussion_comment(store, sql_only):
    item = store.get(_new(store, "Item"))
    lifecycle.record(store, item.id, "decision", "pytest", "first")
    lifecycle.record(store, item.id, "comment", "pytest", "second")
    stored = store.get(item.id)
    decision, discussion = stored.metadata["journal"]

    def save(*entries):
        store.save(item.id, {**stored.metadata, "journal": list(entries)}, stored.body)

    refused = [
        [{**decision, "text": "rewritten", "edited": True}, discussion],  # another kind
        [decision, {**discussion, "text": "rewritten"}],  # no edited mark
        [decision, {**discussion, "text": " ", "edited": True}],  # empty text
        [decision, {**discussion, "text": "x", "deleted": True}],  # a delete keeps text
        [decision, {**discussion, "actor": "mallory", "text": "x", "edited": True}],  # another field
        [decision, {**discussion, "revision": 9, "text": "x", "edited": True}],
        [decision],  # removed
        [],
    ]
    for journal in refused:
        with pytest.raises(StorageError, match="comment"):
            save(*journal)
    assert store.get(item.id).metadata["journal"] == stored.metadata["journal"]
    save(decision, {**discussion, "text": "", "deleted": True})
    stored = store.get(item.id)
    deleted = stored.metadata["journal"][1]
    with pytest.raises(StorageError, match="until it is deleted"):
        save(decision, {**deleted, "text": "back", "edited": True})


def _discussion(store, item_id, text="A question", actor="pytest", reply_to=None) -> int:
    lifecycle.record(store, item_id, "comment", actor, text, reply_to=reply_to)
    return store.get(item_id).metadata["journal"][-1]["id"]


def test_the_owner_edits_and_deletes_a_comment_without_a_new_revision(store, backend):
    item = _new(store, "Item")
    root = _discussion(store, item)
    reply = _discussion(store, item, "An answer", reply_to=root)
    revision = store.get(item).metadata["revision"]

    edited = lifecycle.edit_comment(store, item, root, "  A better question  ")
    entry = edited.metadata["journal"][0]
    assert (entry["text"], entry["edited"], "deleted" in entry, entry["revision"]) == (
        "A better question", True, False, revision)
    assert "edited" not in edited.metadata["journal"][1]
    lifecycle.delete_comment(store, item, root)
    journal = store.get(item).metadata["journal"]
    assert [e["id"] for e in journal] == [root, reply]
    assert (journal[0]["text"], journal[0]["deleted"], journal[0]["edited"]) == ("", True, True)
    assert (journal[1]["text"], journal[1]["reply_to"]) == ("An answer", root)
    assert store.get(item).metadata["revision"] == revision

    author = "pytest"
    changes = [(e["field"], e["old"], e["new"], e["author"]) for e in store.activity(item) if e["field"] == "comment"]
    assert changes == [("comment", f"#{root}", "edited", author), ("comment", f"#{root}", "deleted", author)]
    # Neither the earlier nor the edited text stays readable.
    for text in ("A question", "A better question"):
        assert text not in str(store.activity(item)) and text not in str(store.get(item).metadata)


@pytest.mark.parametrize("kind", ["review", "summary", "verification", "decision", "progress", "handoff"])
def test_only_a_comment_of_kind_comment_changes(store, kind):
    item = _new(store, "Item")
    lifecycle.record(store, item, kind, "pytest", "evidence", lifecycle.KIND_RESULTS.get(kind, (None,))[0])
    entry = store.get(item).metadata["journal"][-1]
    for change in (lambda: lifecycle.edit_comment(store, item, entry["id"], "new"),
                   lambda: lifecycle.delete_comment(store, item, entry["id"])):
        with pytest.raises(LifecycleError, match=f"has the kind {kind}; only a comment of kind comment can change"):
            change()
    assert store.get(item).metadata["journal"][-1] == entry


def test_a_comment_of_a_done_item_or_of_another_item_does_not_change(store):
    item, other = _new(store, "Item"), _new(store, "Other")
    comment = _discussion(store, item)
    with pytest.raises(LifecycleError, match=f"comment {comment} is not a comment of {other}"):
        lifecycle.edit_comment(store, other, comment, "new")
    with pytest.raises(LifecycleError, match="must not be empty"):
        lifecycle.edit_comment(store, item, comment, "  ")
    _closed(store, item)
    for change in (lambda: lifecycle.edit_comment(store, item, comment, "new"),
                   lambda: lifecycle.delete_comment(store, item, comment)):
        with pytest.raises(LifecycleError, match="closed items are immutable"):
            change()
    assert store.get(item).metadata["journal"][0]["text"] == "A question"


def test_a_deleted_comment_does_not_change_and_takes_replies_only_while_it_has_some(store):
    item = _new(store, "Item")
    root = _discussion(store, item)
    _discussion(store, item, "An answer", reply_to=root)
    alone = _discussion(store, item, "Alone")
    for comment in (root, alone):
        lifecycle.delete_comment(store, item, comment)
        with pytest.raises(LifecycleError, match=f"comment {comment} is deleted"):
            lifecycle.edit_comment(store, item, comment, "new")
        with pytest.raises(LifecycleError, match=f"comment {comment} is deleted"):
            lifecycle.delete_comment(store, item, comment)
    joined = _discussion(store, item, "Another answer", reply_to=root)
    assert store.get(item).metadata["journal"][-1]["reply_to"] == root and joined
    with pytest.raises(LifecycleError, match=f"comment {alone} is deleted and has no replies"):
        _discussion(store, item, "Too late", reply_to=alone)


def test_only_the_person_of_the_comment_changes_it(store, sql_only):
    item = _new(store, "Item")
    own = _discussion(store, item, actor="claude for pytest")
    foreign = _discussion(store, item, actor="alice")
    acting = _discussion(store, item, actor="claude for alice")
    lifecycle.edit_comment(store, item, own, "the person edits what an agent added for them")
    store.actor = "codex for pytest"
    lifecycle.delete_comment(store, item, own)
    for comment in (foreign, acting):
        with pytest.raises(LifecycleError, match="belongs to alice; only its owner can change it"):
            lifecycle.edit_comment(store, item, comment, "new")
        with pytest.raises(LifecycleError, match="belongs to alice"):
            lifecycle.delete_comment(store, item, comment)


def test_a_comment_change_keeps_the_review_gate_of_a_draft_and_its_parent(store):
    parent = _new(store, "Parent", "feat")
    child = _new(store, "Child", parent=parent)
    ready.make_ready(store, child)
    ready.make_ready(store, parent)
    revisions = {key: store.get(key).metadata["revision"] for key in (parent, child)}
    comment = _discussion(store, child)
    lifecycle.edit_comment(store, child, comment, "changed")
    lifecycle.delete_comment(store, child, comment)
    assert {key: store.get(key).metadata["revision"] for key in (parent, child)} == revisions
    assert lifecycle.finalize(store, child).draft is False
    assert lifecycle.finalize(store, parent).draft is False


# ---- assignee, labels, activity and last change ---------------------------


def test_assignee_and_labels(store):
    item = _new(store, "Item")
    assert lifecycle.assign(store, item, " claude-code ").metadata["assignee"] == "claude-code"
    with pytest.raises(NoChange):
        lifecycle.assign(store, item, "claude-code")
    assert lifecycle.assign(store, item, None).metadata["assignee"] is None
    with pytest.raises(LifecycleError, match="1-100"):
        lifecycle.assign(store, item, "x" * 101)
    assert lifecycle.label(store, item, ["ui", "backend"], []).metadata["labels"] == ["backend", "ui"]
    assert lifecycle.label(store, item, ["db"], ["ui"]).metadata["labels"] == ["backend", "db"]
    with pytest.raises(NoChange):
        lifecycle.label(store, item, ["db"], [])
    with pytest.raises(LifecycleError, match="label"):
        lifecycle.label(store, item, ["Bad Label"], [])
    # Labels keep code-point order whatever the database collation is.
    expected = ["a-c", "a_b", "ab", "backend", "db"]
    assert lifecycle.label(store, item, ["ab", "a_b", "a-c"], []).metadata["labels"] == expected
    assert store.get(item).metadata["labels"] == expected
    with pytest.raises(NoChange):
        lifecycle.label(store, item, ["a_b"], [])


def test_repositories_are_stored_as_remote_addresses(store):
    parent = _new(store, "Parent", "feat")
    item = _new(store, "Item", parent=parent)
    revision, parent_revision = (store.get(key).metadata["revision"] for key in (item, parent))
    forms = ["git@github.com:vkroz/taskman.git", "https://github.com/vkroz/taskman", "github.com/vkroz/taskman",
             "ssh://git@GitHub.com:22/vkroz/taskman/", "https://user@github.com/vkroz/taskman.git"]
    for form in forms:
        assert lifecycle.repository_address(form) == "github.com/vkroz/taskman"
    saved = lifecycle.set_repositories(store, item, [*forms, "gitlab.com/group/sub/app"])
    assert saved.metadata["repositories"] == ["github.com/vkroz/taskman", "gitlab.com/group/sub/app"]
    assert store.get(item).metadata["repositories"] == ["github.com/vkroz/taskman", "gitlab.com/group/sub/app"]
    # A change of scope: the revision of the item and of its ancestors advances.
    assert store.get(item).metadata["revision"] == revision + 1
    assert store.get(parent).metadata["revision"] == parent_revision + 1
    entry = [e for e in store.activity(item) if e["field"] == "repositories"]
    assert [(e["old"], e["new"]) for e in entry] == [("", "github.com/vkroz/taskman, gitlab.com/group/sub/app")]
    with pytest.raises(NoChange):
        lifecycle.set_repositories(store, item, ["gitlab.com/group/sub/app.git", "github.com/vkroz/taskman"])
    assert lifecycle.set_repositories(store, item, []).metadata["repositories"] == []
    assert store.get(item).metadata["revision"] == revision + 2


@pytest.mark.parametrize("text", ["/Users/me/repo", "~/repo", "file:///Users/me/repo", "C:\\repo", "github.com",
                                  "repo", "", "github.com/" + "x" * 200, "./taskman", "../x", "../../src/app",
                                  "github.com/o/../r", "github.com/./r", "localhost/srv/repo",
                                  "file://localhost/srv/repo", "-x.com/o/r", "github..com/o/r"])
def test_a_local_path_or_a_partial_address_is_not_a_repository(store, text):
    item = _new(store, "Item")
    with pytest.raises(LifecycleError, match="remote address"):
        lifecycle.set_repositories(store, item, [text])
    assert store.get(item).metadata["repositories"] == []


def test_an_item_inherits_the_repositories_of_its_nearest_ancestor(store):
    epic = _new(store, "Epic", "epic")
    feat = _new(store, "Feat", "feat", parent=epic)
    task = _new(store, "Task", parent=feat)
    lifecycle.set_repositories(store, epic, ["github.com/o/a"])
    items = {item.id: item for item in store.items()}
    assert lifecycle.inherited_repositories(items[task], items) == {"from": epic, "addresses": ["github.com/o/a"]}
    assert lifecycle.inherited_repositories(items[epic], items) is None
    lifecycle.set_repositories(store, feat, ["github.com/o/b"])
    items = {item.id: item for item in store.items()}
    assert lifecycle.inherited_repositories(items[task], items) == {"from": feat, "addresses": ["github.com/o/b"]}
    lifecycle.set_repositories(store, task, ["github.com/o/c"])
    items = {item.id: item for item in store.items()}
    assert lifecycle.inherited_repositories(items[task], items) is None


PR1, PR2, PR3 = (f"https://github.com/o/r/pull/{n}" for n in (1, 2, 3))


def test_pull_requests_are_added_and_removed_without_a_new_revision(store):
    parent = _new(store, "Parent", "feat")
    item = _new(store, "Item", parent=parent)
    ready.make_ready(store, item)
    revision, parent_revision = (store.get(key).metadata["revision"] for key in (item, parent))
    saved = lifecycle.link_pull_requests(store, item, [PR2, " " + PR1], [])
    # Links keep the order in which they were added.
    assert saved.metadata["pull_requests"] == [PR2, PR1]
    assert store.get(item).metadata["pull_requests"] == [PR2, PR1]
    lifecycle.link_pull_requests(store, item, [PR3], [PR2])
    assert store.get(item).metadata["pull_requests"] == [PR1, PR3]
    # A link is evidence, not scope: no revision advances and the passing review stays current.
    assert store.get(item).metadata["revision"] == revision
    assert store.get(parent).metadata["revision"] == parent_revision
    items = {other.id: other for other in store.items()}
    assert all(gate["ok"] for gate in lifecycle.ready_gates(items[item], items))
    entries = [(e["old"], e["new"]) for e in store.activity(item) if e["field"] == "pull_requests"]
    assert entries == [("", f"{PR2}, {PR1}"), (f"{PR2}, {PR1}", f"{PR1}, {PR3}")]
    for add, remove in (([PR1], []), ([], [PR2]), ([], [])):
        with pytest.raises(NoChange):
            lifecycle.link_pull_requests(store, item, add, remove)
    assert lifecycle.link_pull_requests(store, item, [], [PR1, PR3]).metadata["pull_requests"] == []


@pytest.mark.parametrize("text", ["http://github.com/o/r/pull/1", "github.com/o/r/pull/1", "https://", "https:///x",
                                  "ftp://example.com/x", "https://github.com/o/r/pull/1 x", "https://a.com/x,y",
                                  "https://user:secret@github.com/o/r/pull/1", "https://x.com/" + "x" * 500, ""])
def test_a_pull_request_link_is_an_https_url(store, text):
    item = _new(store, "Item")
    with pytest.raises(LifecycleError, match="https URL"):
        lifecycle.link_pull_requests(store, item, [PR1, text], [])
    assert store.get(item).metadata["pull_requests"] == []


def test_a_done_item_accepts_no_pull_request_change(store):
    item = _new(store, "Item")
    lifecycle.link_pull_requests(store, item, [PR1], [])
    _closed(store, item)
    for add, remove in (([PR2], []), ([], [PR1])):
        with pytest.raises(LifecycleError, match="immutable"):
            lifecycle.link_pull_requests(store, item, add, remove)
    assert store.get(item).metadata["pull_requests"] == [PR1]


def test_the_pull_request_tree_follows_the_item_hierarchy(store):
    epic = _new(store, "Epic", "epic")
    feat = _new(store, "Feat", "feat", parent=epic)
    task = _new(store, "Task", parent=feat)
    _new(store, "Task without links", parent=feat)
    quiet = _new(store, "Feat without links", "feat", parent=epic)
    deep = _new(store, "Deep task", parent=quiet)
    lifecycle.link_pull_requests(store, epic, [PR1], [])
    lifecycle.link_pull_requests(store, task, [PR2], [])
    lifecycle.link_pull_requests(store, deep, [PR3], [])
    for key in (epic, feat, quiet):
        ready.finalize(store, key)
    _closed(store, task)
    items = {item.id: item for item in store.items()}
    tree = lifecycle.pull_request_tree(epic, items)
    # A descendant without links shows only when it leads to one with links; a done descendant is included.
    assert [(e["id"], e["parent_id"], e["depth"], e["status"], e["pull_requests"]) for e in tree] == [
        (feat, epic, 1, "backlog", []), (task, feat, 2, "done", [PR2]),
        (quiet, epic, 1, "backlog", []), (deep, quiet, 2, "backlog", [PR3])]
    assert (tree[1]["title"], tree[1]["type"]) == ("Task", "task")
    assert lifecycle.pull_request_tree(task, items) == []
    assert lifecycle.pull_request_label(PR2) == "o/r#2"
    assert lifecycle.pull_request_label("https://github.com/o/r/pull/2/files") == "o/r#2"
    assert lifecycle.pull_request_label("https://gitlab.com/o/r/-/merge_requests/2") == "https://gitlab.com/o/r/-/merge_requests/2"
    assert lifecycle.pull_request_label("https://github.com/o/r/issues/2") == "https://github.com/o/r/issues/2"


def test_closed_items_keep_their_repositories(store):
    item = _new(store, "Item")
    lifecycle.set_repositories(store, item, ["github.com/o/a"])
    _closed(store, item)
    with pytest.raises(LifecycleError, match="immutable"):
        lifecycle.set_repositories(store, item, ["github.com/o/b"])
    assert store.get(item).metadata["repositories"] == ["github.com/o/a"]


def test_dependency_order_is_not_a_dependency_change(store):
    item, first, second = (_new(store, title) for title in ("Item", "First", "Second"))
    assert lifecycle.set_dependencies(store, item, [second, first]).depends_on == (first, second)
    lifecycle.set_dependencies(store, item, [second, first])
    assert _fields(store, item).count("dependencies") == 1


def test_each_field_change_writes_activity_and_comments_do_not(store):
    dep = _new(store, "Dep")
    item = _new(store, "Item")
    _new(store, "Sibling")
    lifecycle.edit(store, item, "Renamed", "New body", "why")
    lifecycle.set_repositories(store, item, ["github.com/o/r"])
    ready.finalize(store, item)
    lifecycle.set_dependencies(store, item, [dep])
    lifecycle.convert(store, item, "feat")
    lifecycle.assign(store, item, "codex")
    lifecycle.label(store, item, ["db"], [])
    reorder_item(store, item, 3)
    lifecycle.record(store, item, "progress", "pytest", "half")
    lifecycle.record(store, item, "handoff", "pytest", "next")
    _closed(store, dep)
    lifecycle.move(store, item, "active")
    assert _fields(store, item) == [
        "created", "title", "description", "repositories", "draft", "dependencies", "type", "assignee", "labels", "rank",
        "status",
    ]
    entries = {entry["field"]: entry for entry in store.activity(item)}
    assert all(entry["author"] == "pytest" for entry in entries.values())
    assert (entries["title"]["old"], entries["title"]["new"]) == ("Item", "Renamed")
    assert (entries["description"]["old"], entries["description"]["new"]) == ("# Item\n", "New body")
    assert (entries["dependencies"]["old"], entries["dependencies"]["new"]) == ("", dep)
    assert (entries["status"]["old"], entries["status"]["new"]) == ("backlog", "active")


def test_last_change_time_follows_every_change(store):
    item = _new(store, "Item")
    dep = _new(store, "Dep")
    ready.make_ready(store, item)
    for change in (
        lambda: lifecycle.record(store, item, "handoff", "pytest", "next"),
        lambda: lifecycle.set_dependencies(store, item, [dep]),
        lambda: lifecycle.label(store, item, ["db"], []),
        lambda: lifecycle.record(store, item, "review", "pytest", "checklist passes", "pass"),
        lambda: lifecycle.finalize(store, item),
    ):
        before = store.get(item).modified
        time.sleep(0.01)
        change()
        assert store.get(item).modified > before
    before = store.get(item).modified
    store.items()
    store.document(item)
    assert store.get(item).modified == before


# ---- discard and order ---------------------------------------------------


def test_discard_only_unreferenced_draft_leaves_and_keys_are_not_reused(store, sql_only):
    feat = _new(store, "Feature", "feat")
    child = _new(store, "Child", "task", feat)
    other = _new(store, "Other")
    lifecycle.set_dependencies(store, other, [child])
    lifecycle.label(store, child, ["db"], [])
    lifecycle.link_pull_requests(store, child, ["https://github.com/o/r/pull/1"], [])
    lifecycle.record(store, child, "decision", "pytest", "kept?")
    with pytest.raises(LifecycleError, match="only draft leaves"):
        lifecycle.discard(store, feat)
    with pytest.raises(LifecycleError, match="depends on this draft"):
        lifecycle.discard(store, child)
    lifecycle.set_dependencies(store, other, [])
    lifecycle.discard(store, child)
    assert store.get(child) is None
    for table in ("comments", "labels", "pull_requests", "activity", "dependencies"):
        column = "depends_on" if table == "dependencies" else "item_id"
        assert store.conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {column} NOT IN (SELECT id FROM items)").fetchone()[0] == 0
    assert _new(store, "Next") == "TM-4"


def test_reorder_moves_only_the_open_item(store, sql_only):
    ids = [_new(store, f"Item {n}") for n in range(4)]
    _closed(store, ids[1])
    ranks = {r[0]: r[1] for r in store.conn.execute("SELECT number, rank FROM items").fetchall()}
    assert reorder_item(store, ids[3], 1) == [ids[3], ids[0], ids[1], ids[2]]
    assert store.sibling_order()["root:TM"] == [ids[3], ids[0], ids[1], ids[2]]
    assert reorder_item(store, ids[0], 4) == [ids[3], ids[1], ids[2], ids[0]]
    assert store.sibling_order()["root:TM"] == [ids[3], ids[1], ids[2], ids[0]]
    after = {r[0]: r[1] for r in store.conn.execute("SELECT number, rank FROM items").fetchall()}
    assert [n for n in ranks if ranks[n] != after[n]] == [1, 4]  # TM-1 and TM-4 moved; done TM-2 kept its rank
    with pytest.raises(ValueError, match="between 1 and 4"):
        reorder_item(store, ids[0], 5)


def test_new_items_rank_after_their_siblings(store):
    ids = [_new(store, f"Item {n}") for n in range(11)]
    assert store.sibling_order()["root:TM"] == ids  # TM-10 and TM-11 follow TM-9


# ---- transactions, schema and concurrency ---------------------------------


def test_failed_operation_leaves_the_database_unchanged(store, sql_only):
    feat = _new(store, "Feature", "feat")
    before = (store.items(), store.activity(feat))
    with pytest.raises(RuntimeError):
        with store.lock():
            lifecycle.create(store, "Child", "task", feat)
            lifecycle.record(store, feat, "decision", "pytest", "half done")
            raise RuntimeError("stop")
    assert (store.items(), store.activity(feat)) == before
    assert _new(store, "After") == "TM-2"


def test_store_refuses_a_database_without_the_current_schema(empty_settings, sql_only):
    with pytest.raises(StorageConfigError, match="taskmanctl db upgrade"):
        open_sql_store(empty_settings, actor="pytest")
    conn, dialect = connect(empty_settings)
    try:
        if dialect.name == "sqlite":
            tables = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        else:
            tables = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall()
    finally:
        conn.close()
    assert tables == []  # opening a store only reads


def test_opening_a_store_does_not_wait_for_a_writer(settings, sql_only):
    conn, dialect = connect(settings)
    try:
        with transaction(conn, dialect):
            conn.execute("UPDATE projects SET name = name")
            started = time.monotonic()
            store = open_sql_store(settings, actor="pytest")
            try:
                assert store.items() == []
            finally:
                store.close()
            assert time.monotonic() - started < 5  # a writer waits up to 30 s for the lock
    finally:
        conn.close()


# Each worker connects first and then waits at the barrier, so the writes overlap.


def _create_many(settings: StorageSettings, prefix: str, count: int, barrier) -> None:
    store = open_sql_store(settings, actor=prefix)
    barrier.wait(30)
    for n in range(count):
        with store.lock():
            lifecycle.create(store, f"{prefix} {n}", "task", None, project="TM")


def _comment_many(settings: StorageSettings, item_id: str, prefix: str, count: int, barrier) -> None:
    store = open_sql_store(settings, actor=prefix)
    barrier.wait(30)
    for n in range(count):
        with store.lock():
            lifecycle.record(store, item_id, "decision", prefix, f"{prefix} {n}")


def _create_project(settings: StorageSettings, prefix: str, barrier, results) -> None:
    store = open_sql_store(settings, actor=prefix)
    barrier.wait(30)
    try:
        with store.lock():
            lifecycle.create_project(store, "OPS", prefix)
        results.put("created")
    except LifecycleError as exc:
        results.put(exc.message)


def _run(workers) -> None:
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(60)
        assert worker.exitcode == 0


def test_concurrent_writers_get_distinct_keys(store, settings, sql_only):
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    _run([context.Process(target=_create_many, args=(settings, name, 15, barrier)) for name in ("left", "right")])
    keys = [item.id for item in store.items()]
    assert sorted(keys, key=lambda key: int(key.split("-")[1])) == [f"TM-{n}" for n in range(1, 31)]


def test_concurrent_creates_of_one_project_give_one_project_and_one_refusal(store, settings, sql_only):
    context = multiprocessing.get_context("spawn")
    barrier, results = context.Barrier(2), context.Queue()
    _run([context.Process(target=_create_project, args=(settings, name, barrier, results))
          for name in ("left", "right")])
    assert sorted(results.get(timeout=5) for _ in range(2)) == ["Project OPS exists.", "created"]
    assert [project["key"] for project in store.projects()] == ["OPS"]


def test_concurrent_comments_lose_no_updates(store, settings, sql_only):
    item = _new(store, "Shared")
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    _run([context.Process(target=_comment_many, args=(settings, item, name, 15, barrier)) for name in ("left", "right")])
    stored = store.get(item)
    journal = stored.metadata["journal"]
    assert len(journal) == 30
    assert stored.metadata["revision"] == 30
    assert sorted(entry["revision"] for entry in journal) == list(range(1, 31))


# ---- lost connections -----------------------------------------------------


def test_a_lost_connection_is_reopened_for_the_next_transaction(store, sql_only):
    from tests.conftest import end_connection

    first = _new(store, "First")
    end_connection(store)
    assert [item.id for item in store.items()] == [first]
    end_connection(store)
    second = _new(store, "Second")
    assert [item.id for item in store.items()] == [first, second]


def test_a_transaction_that_loses_its_connection_is_not_tried_again(store, sql_only):
    """Only the start of a transaction is tried again: a change cannot be written twice."""
    from tests.conftest import end_connection

    with pytest.raises(Exception):
        with store.lock():
            lifecycle.create(store, "Lost", "task", None, project="TM")
            end_connection(store)
            store.get("TM-1")
    assert store.items() == []
    assert _new(store, "Kept") == "TM-1"


def test_the_start_of_a_transaction_is_tried_again_with_backoff(store, settings, sql_only, monkeypatch):
    """When the start fails on each new connection, the error goes to the caller after the last delay."""
    from types import SimpleNamespace

    from taskman.storage import sql_store
    from tests.conftest import end_connection

    opened, waits = [], []
    monkeypatch.setattr(sql_store, "time", SimpleNamespace(sleep=waits.append))

    def reopen_lost():
        store.conn, _ = connect(settings)
        opened.append(store.conn)
        end_connection(store)
        return store.conn

    end_connection(store)
    monkeypatch.setattr(store, "_reopen", reopen_lost)
    with pytest.raises(Exception):
        store.items()
    # SQLite knows that a closed connection is lost and replaces it before the start.
    # Postgres learns it only when the start fails. Either way each delay comes before one more try.
    assert waits == list(sql_store.RETRY_DELAYS)
    assert len(opened) == len(sql_store.RETRY_DELAYS) + (1 if store.dialect.name == "sqlite" else 0)


# ---- one edit with several changes ------------------------------------------


def _state(store, *items) -> list:
    return [(store.get(item), store.activity(item)) for item in items]


def test_a_change_with_one_wrong_part_saves_nothing(store):
    parent = _new(store, "Parent", "feat")
    item = _new(store, "Item", parent=parent)
    _new(store, "Sibling", parent=parent)
    good = {"title": "New", "body": "Text", "item_type": "bugfix", "assignee": "codex", "add_labels": ["ui"],
            "position": 2}
    before = _state(store, parent, item), store.sibling_order()
    for wrong in (
        {"add_dependencies": ["TM-99"]},
        {"add_dependencies": [parent]},
        {"add_repositories": ["/local/path"]},
        {"add_pull_requests": ["http://example.com"]},
        {"add_labels": ["Not A Label"]},
        {"add_labels": ["ui"], "remove_labels": ["ui"]},
        {"add_repositories": ["github.com/o/r"], "remove_repositories": ["git@github.com:o/r.git"]},
        {"clear_assignee": True},
        {"title": " "},
        {"title": "x" * 201},
        {"body": " \n"},
        {"item_type": "story"},
        {"assignee": " "},
        {"position": 3},
        {"position": 0},
    ):
        with pytest.raises(lifecycle.LifecycleError):
            lifecycle.change(store, item, **(good | wrong))
        assert (_state(store, parent, item), store.sibling_order()) == before, wrong
    with pytest.raises(lifecycle.LifecycleError, match="has children"):
        lifecycle.change(store, parent, title="New", item_type="task")
    assert _state(store, parent, item) == before[0]


def test_a_change_saves_all_parts_and_advances_the_revision_one_time(store):
    parent = _new(store, "Parent", "feat")
    item = _new(store, "Item", parent=parent)
    other = _new(store, "Other", parent=parent)
    revisions = [store.get(key).metadata["revision"] for key in (item, parent)]
    lifecycle.change(store, item, title=" New ", body="Text", item_type="bugfix", position=2, assignee="codex",
                     add_labels=["ui"], add_dependencies=[other], add_repositories=["git@github.com:o/r.git"],
                     add_pull_requests=["https://github.com/o/r/pull/1"])
    saved = store.get(item)
    assert (saved.title, saved.body, saved.type) == ("New", "Text", "bugfix")
    assert {field: saved.metadata[field] for field in
            ("assignee", "labels", "depends_on", "repositories", "pull_requests")} == {
        "assignee": "codex", "labels": ["ui"], "depends_on": [other], "repositories": ["github.com/o/r"],
        "pull_requests": ["https://github.com/o/r/pull/1"]}
    assert [row["id"] for row in ordered_siblings(store, item)] == [other, item]
    assert [store.get(key).metadata["revision"] for key in (item, parent)] == [n + 1 for n in revisions]
    changes = len(store.activity(item))
    with pytest.raises(lifecycle.NoChange, match="No change"):
        lifecycle.change(store, item, title="New", body="Text", item_type="bugfix", position=2, assignee="codex",
                         add_labels=["ui"], add_dependencies=[other], remove_labels=["absent"])
    assert store.get(item) == saved and len(store.activity(item)) == changes


def test_a_change_adds_and_removes_single_entries(store):
    item, one, two = _new(store, "Item"), _new(store, "One"), _new(store, "Two")
    links = ["https://example.com/2", "https://example.com/1"]
    lifecycle.change(store, item, add_dependencies=[one], add_repositories=["github.com/o/a"],
                     add_labels=["a"], add_pull_requests=links[:1])
    lifecycle.change(store, item, add_dependencies=[two], add_repositories=["github.com/o/b"],
                     add_labels=["b"], add_pull_requests=links[1:])
    metadata = store.get(item).metadata
    assert (metadata["depends_on"], metadata["repositories"], metadata["labels"], metadata["pull_requests"]) == (
        [one, two], ["github.com/o/a", "github.com/o/b"], ["a", "b"], links)
    lifecycle.change(store, item, remove_dependencies=[one], remove_repositories=["https://github.com/o/a.git"],
                     remove_labels=["a"], remove_pull_requests=links[:1])
    metadata = store.get(item).metadata
    assert (metadata["depends_on"], metadata["repositories"], metadata["labels"], metadata["pull_requests"]) == (
        [two], ["github.com/o/b"], ["b"], links[1:])


def test_a_change_of_text_parts_is_independent_and_tracking_parts_keep_the_revision(store):
    item, _ = _new(store, "Item"), _new(store, "Other")
    lifecycle.change(store, item, body="Text")
    lifecycle.change(store, item, title="New")
    assert (store.get(item).title, store.get(item).body) == ("New", "Text")
    revision = store.get(item).metadata["revision"]
    for part in ({"assignee": "codex"}, {"clear_assignee": True}, {"add_labels": ["ui"]}, {"position": 2},
                 {"add_pull_requests": ["https://example.com/1"]}):
        lifecycle.change(store, item, **part)
        assert store.get(item).metadata["revision"] == revision
    assert store.get(item).metadata["assignee"] is None


def test_a_closed_item_accepts_no_change(store):
    item = _new(store, "Item")
    _closed(store, item)
    with pytest.raises(lifecycle.LifecycleError, match="immutable"):
        lifecycle.change(store, item, add_labels=["ui"])


@pytest.mark.parametrize("name", ["Mallory for Vlad", "for Vlad"])
def test_a_person_name_that_reads_as_another_person_gets_no_token(sql_only, store, name):
    create_token(store, "Mallory")
    people = list_people(store)
    with pytest.raises(StorageError, match="a person name cannot contain"):
        create_token(store, name)
    assert list_people(store) == people
