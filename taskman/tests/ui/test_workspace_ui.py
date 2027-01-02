"""Browser smoke tests of the workspace page against a seeded ``taskmanctl serve`` server.

Each test drives Chromium through Playwright. A session server serves read-only
checks; tests that change data get their own server on a copy of the seed. The
tests are marked ``ui`` and skip when Playwright or its browser is missing. With
``TASKMAN_TEST_REQUIRE_BROWSER=1``, as in CI, they fail instead.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import NoReturn

import pytest

from taskman import lifecycle
from taskman.server import SESSION_COOKIE
from taskman.storage.accounts import create_token
from taskman.storage.schema import upgrade
from taskman.storage.settings import StorageSettings
from taskman.storage.sql import connect
from taskman.storage.sql_store import open_sql_store
from tests.ui_seed import seed
from tests import ready

REQUIRE_BROWSER = os.environ.get("TASKMAN_TEST_REQUIRE_BROWSER", "").strip() == "1"


def _unavailable(reason: str) -> NoReturn:
    """Skips the tests, or fails them when ``TASKMAN_TEST_REQUIRE_BROWSER=1``."""
    if REQUIRE_BROWSER:
        # ``from None`` keeps the exception being handled out of the report; the reason already names it.
        raise pytest.fail.Exception(f"{reason} (TASKMAN_TEST_REQUIRE_BROWSER=1)", pytrace=False) from None
    pytest.skip(reason, allow_module_level=True)


try:
    import playwright.sync_api as sync_api
except ImportError as exc:
    _unavailable(f"could not import 'playwright.sync_api': {exc}")
expect = sync_api.expect

pytestmark = pytest.mark.ui

DESKTOP = {"viewport": {"width": 1440, "height": 900}}
NARROW = {"viewport": {"width": 800, "height": 900}}  # the properties show below the description
MOBILE = {"viewport": {"width": 390, "height": 844}, "has_touch": True}
KEY = re.compile(r"^[A-Z][A-Z0-9]*-\d+$")


# ---- server and browser fixtures ----


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Server:
    """``taskmanctl serve`` on a SQLite database file, in its own process. ``token`` signs a browser in."""

    def __init__(self, db: Path, home: Path, token: str) -> None:
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.token = token
        # A request from the page of this server, in the browser session of the token.
        self.headers = {"Content-Type": "application/json", "X-Taskman": "1", "Origin": self.base,
                        "Cookie": f"{SESSION_COOKIE}={token}"}
        env = {k: v for k, v in os.environ.items() if not k.startswith("TASKMAN_")}
        env.update(HOME=str(home), TASKMAN_BACKEND="sqlite", TASKMAN_DATABASE_URL=f"sqlite://{db}")
        command = [str(Path(sys.executable).with_name("taskmanctl")), "serve", "--port", str(self.port)]
        self.process = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 20
        while True:
            try:
                with urllib.request.urlopen(self.base + "/readyz", timeout=1):
                    break
            except OSError:
                if time.monotonic() > deadline or self.process.poll() is not None:
                    self.stop()
                    raise RuntimeError("taskmanctl serve did not start")
                time.sleep(0.1)

    def sign_in(self, page) -> None:
        """Give the browser of ``page`` the session cookie, as the sign-in page does."""
        page.context.add_cookies([{"name": SESSION_COOKIE, "value": self.token, "url": self.base}])

    def api(self, path: str, data: dict | None = None):
        body = None if data is None else json.dumps(data).encode()
        request = urllib.request.Request(self.base + path, data=body, headers=self.headers)
        with urllib.request.urlopen(request) as response:
            return json.load(response)

    def stop(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()


@pytest.fixture(scope="session")
def seed_db(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("seed") / "seed.db"
    settings = StorageSettings("sqlite", sqlite_path=path)
    conn, dialect = connect(settings)
    try:
        upgrade(conn, dialect)
    finally:
        conn.close()
    store = open_sql_store(settings, actor="Vlad")
    seed(store)
    store.close()
    return path


@pytest.fixture(scope="session")
def token(seed_db) -> str:
    """A token of Vlad in the seed, so in each copy: the browser session of the tests."""
    store = open_sql_store(StorageSettings("sqlite", sqlite_path=seed_db))
    try:
        return create_token(store, "Vlad", "browser", 1)[1]
    finally:
        store.close()


def _copy(seed_db: Path, folder: Path) -> Path:
    for suffix in ("", "-wal", "-shm"):
        source = Path(str(seed_db) + suffix)
        if source.exists():
            shutil.copy(source, folder / ("work.db" + suffix))
    return folder / "work.db"


@pytest.fixture(scope="session")
def ro(seed_db, token, tmp_path_factory):
    """A server for checks that change nothing."""
    folder = tmp_path_factory.mktemp("ro")
    server = Server(_copy(seed_db, folder), folder, token)
    yield server
    server.stop()


@pytest.fixture
def rw(seed_db, token, tmp_path):
    """A server on a fresh copy of the seed, for checks that change data."""
    server = Server(_copy(seed_db, tmp_path), tmp_path, token)
    yield server
    server.stop()


@pytest.fixture(scope="session")
def chromium():
    try:
        playwright = sync_api.sync_playwright().start()
    except Exception as exc:  # noqa: BLE001
        _unavailable(f"Playwright cannot start: {str(exc).splitlines()[0]}")
    try:
        browser = playwright.chromium.launch()
    except Exception as exc:  # noqa: BLE001
        playwright.stop()
        _unavailable(f"Chromium cannot launch: {str(exc).splitlines()[0]}")
    yield browser
    browser.close()
    playwright.stop()


def _page(chromium, options, scheme="light"):
    context = chromium.new_context(color_scheme=scheme, **options)
    page = context.new_page()
    page.errors = []
    page.on("pageerror", lambda error: page.errors.append(str(error)))
    return context, page


@pytest.fixture
def desktop(chromium):
    context, page = _page(chromium, DESKTOP)
    yield page
    errors = page.errors
    context.close()
    assert not errors


@pytest.fixture
def narrow(chromium):
    context, page = _page(chromium, NARROW)
    yield page
    errors = page.errors
    context.close()
    assert not errors


@pytest.fixture
def mobile(chromium):
    context, page = _page(chromium, MOBILE)
    yield page
    errors = page.errors
    context.close()
    assert not errors


# ---- helpers ----


def visit(page, server, path="/"):
    server.sign_in(page)
    page.goto(server.base + path)
    # Attached, not visible: an open item hides the list.
    page.wait_for_selector("#rows .row, #empty:not([hidden])", state="attached")


def row_ids(page, context=True):
    selector = "#rows .row" if context else "#rows .row:not(.context)"
    return page.eval_on_selector_all(selector, "rows => rows.map(r => r.dataset.id)")


def row(page, key):
    return page.locator(f'#rows .row[data-id="{key}"]')


def polls(page, count):
    """Run ``count`` 5s poll cycles on an installed fake clock."""
    for _ in range(count):
        page.clock.run_for(5100)
        page.wait_for_timeout(250)


def queries(page):
    found = []
    page.on("request", lambda request: found.append(request.url) if "/api/" in request.url else None)
    return found


def open_menu_item(page, label):
    page.click("#more-actions")
    page.get_by_role("menuitem", name=label).click()


def discard_changes(page):
    page.locator("dialog[open]").get_by_role("button", name="Discard", exact=True).click()
    expect(page.locator("dialog[open]")).to_have_count(0)


def detail_key(page):
    return page.locator("#preview .d-key")


def timeline_filter(page, label):
    return page.locator("#preview .tl-filters button", has_text=re.compile(f"^{label}$"))


def comment_box(page):
    return page.locator("#preview form.comment-form", has=page.locator("#comment-field"))


def comment_entry(page, text):
    """The timeline entry with ``text``; a thread is not an entry, so a reply is its own entry."""
    return page.locator("#preview .timeline article.entry", has_text=text)


def eventually(check, timeout=5.0):
    """Wait until ``check()`` is true; the in-place fields save in the background."""
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "the expected change did not happen"
        time.sleep(0.1)


def agent_store(folder: Path):
    """A second writer on the database of the ``rw`` server, for changes the UI cannot make."""
    return open_sql_store(StorageSettings("sqlite", sqlite_path=folder / "work.db"), actor="Codex")


# ---- 1. density (P0-4) ----


def test_density_and_chrome(rw, desktop):
    for n in range(25):
        rw.api("/api/items", {"title": f"Density filler {n}", "type": "task", "project": "DIV"})
    empty = rw.api("/api/items", {"title": "Empty epic", "type": "epic", "project": "DIV"})["id"]
    # One project: no group headers, so the first row sits right under the 28px list header.
    visit(desktop, rw, "/?view=drafts&project=DIV")
    boxes = desktop.eval_on_selector_all("#rows .row", "rows => rows.map(r => r.getBoundingClientRect().toJSON())")
    assert boxes[0]["top"] <= 130
    assert sum(box["bottom"] < 900 for box in boxes) >= 20
    assert all(box["height"] <= 37 for box in boxes)
    expect(row(desktop, empty).locator(".progress")).to_have_text("")
    # All projects: the first project's group header takes that place, and rows keep their height.
    visit(desktop, rw, "/?view=all")
    assert desktop.eval_on_selector(".group-header", "g => g.getBoundingClientRect().top") <= 130
    heights = desktop.eval_on_selector_all("#rows .row", "rows => rows.map(r => r.offsetHeight)")
    assert max(heights) <= 37
    text = desktop.inner_text("body")
    assert "Apply filters" not in text and "Plan, follow through" not in text
    assert desktop.locator("#apply-filters").count() == 0

    visit(desktop, rw, "/?view=done")
    row(desktop, "TM-3").hover()
    assert desktop.eval_on_selector('.row[data-id="TM-3"] .handle', "h => getComputedStyle(h).visibility") == "hidden"
    visit(desktop, rw, "/?view=all")
    row(desktop, "RES-5").hover()
    assert desktop.eval_on_selector('.row[data-id="RES-5"] .handle', "h => getComputedStyle(h).visibility") == "visible"

    # A narrow list (536px, as beside the old 420px panel at 1180px) keeps its row height.
    desktop.set_viewport_size({"width": 760, "height": 800})
    visit(desktop, rw, "/?view=all")
    heights = desktop.eval_on_selector_all("#rows .row", "rows => rows.map(r => r.offsetHeight)")
    assert max(heights) <= 37
    # Only owner avatars stay at this width; the header keeps a labelled icon.
    expect(desktop.locator(".columns .h-owner .h-owner-icon")).to_be_visible()
    expect(desktop.locator(".columns .h-owner")).to_have_attribute("title", "Owner")


# ---- 2. row content (P0-5) ----


def test_rows_show_keys_and_signals(ro, desktop):
    for view in ("all", "attention", "drafts", "ready", "active", "done", "blocked"):
        visit(desktop, ro, f"/?view={view}")
        pairs = desktop.eval_on_selector_all("#rows .row", "rows => rows.map(r => [r.dataset.id, r.querySelector('.key').textContent])")
        assert pairs and all(key == text for key, text in pairs)

    visit(desktop, ro, "/?view=active")
    res4 = row(desktop, "RES-4")
    text = res4.inner_text()
    for word in ("RES-4", "aws", "bug", "Vlad"):
        assert word in text
    assert res4.locator("[data-verification=fail]").count() == 1
    expect(row(desktop, "TM-1").locator(".progress")).to_have_text("3/8")
    expect(row(desktop, "TM-6").locator(".progress")).to_have_text("0/4")
    assert "Pri." not in desktop.inner_text(".columns")
    row(desktop, "TM-7").locator("[data-state]").click()
    expect(detail_key(desktop)).to_have_text("TM-7")

    visit(desktop, ro, "/?view=blocked")
    tm10 = row(desktop, "TM-10").locator("[data-state]").text_content()
    assert "Blocked" in tm10 and "TM-8" in tm10 and "TM-9" in tm10
    tm8 = row(desktop, "TM-8")
    assert "Blocked · TM-7" in tm8.locator("[data-state]").text_content()
    assert "Codex" in tm8.text_content()
    # Two blockers fit the State column at full width; the title wins space over the breadcrumb.
    assert row(desktop, "TM-10").locator(".state").evaluate("s => s.scrollWidth <= s.clientWidth")
    tm9 = row(desktop, "TM-9").locator(".title")
    assert tm9.evaluate("t => t.scrollWidth <= t.clientWidth")
    # Agents get a glyph, not the interaction colour.
    avatar = tm8.locator(".avatar[data-agent]")
    assert avatar.evaluate("a => getComputedStyle(a).backgroundColor") != desktop.evaluate(
        """() => { const p = document.createElement('span'); p.style.background = 'var(--accent-soft)';
        document.body.append(p); const c = getComputedStyle(p).backgroundColor; p.remove(); return c; }""")

    visit(desktop, ro, "/?view=drafts")
    # A draft says so one time, in the State column.
    draft = row(desktop, "TM-12")
    expect(draft.locator("[data-state=draft]")).to_have_text("Draft")
    expect(draft.locator("[data-state=draft]")).to_have_attribute("title", "Draft")
    assert draft.inner_text().count("Draft") == 1


# The boxes of the rendered text, not of the spans: a fixed-width key span can end before the title
# while its text overflows into the title.
KEY_AND_TITLE = """rows => rows.map(r => {
  const text = (el) => { const range = document.createRange(); range.selectNodeContents(el);
    return range.getBoundingClientRect().toJSON(); };
  return [r.dataset.id, text(r.querySelector('.key')), text(r.querySelector('.title'))];
})"""


@pytest.mark.parametrize("width", [1440, 1000, 390])
def test_space_between_key_and_title(rw, chromium, width):
    # A 9-character key and the longest key a project allows (10 letters) beside the seeded short keys.
    rw.api("/api/items", {"title": "Long key", "type": "task", "project": "TASKMAN"})
    rw.api("/api/items", {"title": "Longest key", "type": "task", "project": "LONGESTKEY"})
    context, page = _page(chromium, {**MOBILE, "viewport": {"width": width, "height": 844}} if width < 720 else
                          {"viewport": {"width": width, "height": 900}})
    try:
        visit(page, rw, "/?view=drafts")
        rows = page.eval_on_selector_all("#rows .row", KEY_AND_TITLE)
    finally:
        context.close()
    assert {"TASKMAN-1", "LONGESTKEY-1", "TM-12"} <= {key for key, _, _ in rows}
    for key, k, t in rows:
        assert k["width"] > 0 and t["width"] > 0, key
        if k["top"] < t["bottom"] and t["top"] < k["bottom"]:  # on one line: the title starts after the key
            assert t["left"] - k["right"] >= 4, (key, k, t)
        else:  # on two lines, as on a phone: the title starts below the key
            assert k["bottom"] <= t["top"], (key, k, t)


@pytest.mark.parametrize("width", [1440, 390])
def test_space_between_key_and_title_in_related_items(rw, chromium, tmp_path, width):
    # TASKMAN-38: keys of 12 and 13 characters in Sub-items, Depends on and Blocks keep 8px before the title.
    epic = rw.api("/api/items", {"title": "Parent", "type": "epic", "project": "LONGESTKEY"})["id"]
    kids = [rw.api("/api/items", {"title": f"Child {n}", "type": "task", "parent": epic})["id"] for n in range(11)]
    agent = agent_store(tmp_path)
    try:
        with agent.lock():
            lifecycle.set_dependencies(agent, kids[0], [kids[-1]])
            lifecycle.set_dependencies(agent, kids[1], [kids[0]])
    finally:
        agent.close()
    rel = KEY_AND_TITLE.replace("r.dataset.id", "r.dataset.ref")
    context, page = _page(chromium, {**MOBILE, "viewport": {"width": width, "height": 844}} if width < 720 else
                          {"viewport": {"width": width, "height": 900}})
    try:
        visit(page, rw, f"/?view=drafts&item={epic}")
        expect(page.locator(".rel-item").first).to_be_visible()
        rows = page.eval_on_selector_all(".rel-item", rel)
        visit(page, rw, f"/?view=drafts&item={kids[0]}")
        expect(page.locator("section[aria-label=Blocks] .rel-item")).to_be_visible()
        rows += page.eval_on_selector_all(".rel-item", rel)
    finally:
        context.close()
    assert {"LONGESTKEY-2", "LONGESTKEY-12", "LONGESTKEY-3"} <= {key for key, _, _ in rows}
    for key, k, t in rows:
        assert t["left"] - k["right"] >= 7.5, (key, k, t)


# ---- 3. views and counts (P0-7) ----


def test_views_and_counts(ro, desktop):
    visit(desktop, ro, "/?view=attention")
    expect(desktop.locator("#view-title")).to_have_text("Attention")
    expect(desktop.locator("[data-view=done] .n-count")).to_have_text("6")
    counts = [desktop.inner_text(f"[data-view={view}] .n-count")
              for view in ("all", "attention", "drafts", "ready", "active", "done", "blocked")]
    assert counts == ["28", "1", "6", "5", "7", "6", "4"]
    assert row_ids(desktop) == ["RES-4"]
    assert desktop.locator("#hide-done").count() == 0

    desktop.click("[data-view=ready]")
    expect(desktop.locator("#view-title")).to_have_text("Ready")
    expect(desktop.locator("#count")).to_have_text("5 work items")
    assert set(row_ids(desktop)) == {"RES-5", "RES-7", "RES-9", "RES-11", "RES-13"}

    visit(desktop, ro, "/?view=blocked")
    assert set(row_ids(desktop)) == {"TM-8", "TM-9", "TM-10", "TM-11"}
    headers = desktop.eval_on_selector_all(".group-header", "hs => hs.map(h => h.textContent)")
    assert "TM-7 · unblocks 2" in headers

    visit(desktop, ro, "/?view=drafts")
    assert set(row_ids(desktop, context=False)) == {"TM-12", "TM-13", "RES-6", "RES-8", "RES-10", "RES-12"}

    expect(desktop.locator("#sort option[value=manual]")).to_have_text("Manual")
    visit(desktop, ro, "/?view=done")
    rows = [r for r in ro.api("/api/query", {"view": "done"})["rows"] if not r["context"]]
    newest_first = [r["id"] for r in sorted(rows, key=lambda r: r["changed_at"], reverse=True)]
    assert row_ids(desktop) == newest_first
    expect(desktop.locator("#sort option[value=manual]")).to_have_text("Newest first")


# ---- 4. projects (P0-6) ----


def test_projects(rw, desktop):
    visit(desktop, rw, "/?view=active")
    counts = {key: desktop.inner_text(f"[data-project={key}] .n-count") for key in ("TM", "RES", "DIV")}
    assert counts == {"TM": "9", "RES": "12", "DIV": "1"}
    groups = desktop.eval_on_selector_all(".group-header", "hs => hs.map(h => h.dataset.group)")
    assert groups == ["TM", "RES", "DIV"]

    desktop.click("[data-project=RES]")
    expect(desktop.locator("#scope")).to_have_text("· RES")
    assert "project=RES" in desktop.url
    expect(desktop.locator(".group-header")).to_have_count(0)
    assert all(key.startswith("RES-") for key in row_ids(desktop))

    desktop.click("#new")
    select = desktop.locator("dialog[open] select[name=project]")
    expect(select).to_have_value("RES")
    values = select.evaluate("s => [...s.options].map(o => o.value)")
    assert set(values) <= {"TM", "RES", "DIV", "__new", ""}

    desktop.keyboard.press("Escape")
    expect(desktop.locator("dialog[open]")).to_have_count(0)

    # A drag onto another project's row is not a drop target and sends nothing.
    seen = queries(desktop)
    visit(desktop, rw, "/?view=all")
    before = rw.api("/api/query", {})["rows"]
    roots = {project: [r["id"] for r in before if r["project"] == project and r["parent_id"] is None
                       and r["status"] != "done" and row(desktop, r["id"]).count()] for project in ("TM", "RES")}
    source, top = roots["RES"][-1], roots["RES"][0]
    assert source != top
    handle = f'.row[data-id="{source}"] .handle'
    row(desktop, source).hover()
    desktop.drag_and_drop(handle, f'.row[data-id="{roots["TM"][0]}"]')
    desktop.wait_for_timeout(500)
    assert not [url for url in seen if url.endswith("/api/reorder")]
    assert [r["order"] for r in rw.api("/api/query", {})["rows"]] == [r["order"] for r in before]

    # A drag within the project reorders, and the API keeps the order per project.
    with desktop.expect_response(lambda r: r.url.endswith("/api/reorder")) as info:
        row(desktop, source).hover()
        desktop.drag_and_drop(handle, f'.row[data-id="{top}"]', target_position={"x": 40, "y": 2})
    assert info.value.status == 200
    order = info.value.json()["order"]
    # Rows outside the view (RES-1 is active) keep their place; the source lands just above the target.
    assert order.index(source) == order.index(top) - 1 and all(key.startswith("RES-") for key in order)
    with pytest.raises(urllib.error.HTTPError) as error:
        rw.api("/api/reorder", {"id": source, "position": len(order) + 1})
    assert error.value.code == 400


# ---- 5. URL state (P0-3) ----


def test_url_state(ro, desktop):
    visit(desktop, ro, "/?item=TM-7")
    expect(detail_key(desktop)).to_have_text("TM-7")
    visit(desktop, ro, "/TM-7")
    expect(detail_key(desktop)).to_have_text("TM-7")
    assert desktop.url.endswith("/?view=all&item=TM-7")

    visit(desktop, ro, "/")
    row(desktop, "RES-4").click()
    expect(detail_key(desktop)).to_have_text("RES-4")
    assert "item=RES-4" in desktop.url
    desktop.go_back()
    expect(desktop.locator("#preview")).to_be_hidden()

    visit(desktop, ro, "/?view=done")
    expect(desktop.locator("#view-title")).to_have_text("Done")
    assert len(row_ids(desktop)) == 6

    visit(desktop, ro, "/?view=active")
    row(desktop, "TM-1").locator(".chev").click()
    expect(row(desktop, "TM-1")).to_have_attribute("aria-expanded", "false")
    desktop.reload()
    expect(row(desktop, "TM-1")).to_have_attribute("aria-expanded", "false")
    assert row(desktop, "TM-7").count() == 0

    visit(desktop, ro, "/RES-99")
    expect(desktop.locator("#preview [role=alert]")).to_contain_text("RES-99 was not found")


# ---- 6. detail (P0-8) ----

RAW = re.compile(r"null|\[\]|\[\"|T\d\d:\d\d:\d\d\.\d{6}|revision")


def test_detail_panel(ro, desktop):
    visit(desktop, ro, "/?view=blocked&item=TM-10")
    expect(detail_key(desktop)).to_have_text("TM-10")
    crumbs = desktop.eval_on_selector_all("#preview .crumbs a", "as => as.map(a => a.dataset.ref)")
    assert crumbs == ["TM-1", "TM-6"]
    deps = desktop.eval_on_selector_all('#preview section[aria-label="Depends on"] [data-ref]', "es => es.map(e => e.dataset.ref)")
    assert deps == ["TM-8", "TM-9"]
    desktop.click('#preview section[aria-label="Depends on"] [data-ref="TM-8"]')
    expect(detail_key(desktop)).to_have_text("TM-8")

    visit(desktop, ro, "/?item=TM-7")
    expect(detail_key(desktop)).to_have_text("TM-7")
    blocks = desktop.eval_on_selector_all('#preview section[aria-label="Blocks"] [data-ref]', "es => es.map(e => e.dataset.ref)")
    assert blocks == ["TM-8", "TM-9"]
    # A finalized task has no menu entry, so it has no menu button.
    expect(desktop.locator("#more-actions")).to_have_count(0)

    visit(desktop, ro, "/?item=TM-11")
    expect(detail_key(desktop)).to_have_text("TM-11")
    desktop.click("#more-actions")
    expect(desktop.get_by_role("menuitem")).to_have_text(["Show only its sub-items"])
    desktop.keyboard.press("Escape")
    subs = desktop.eval_on_selector_all('#preview section[aria-label="Sub-items"] [data-ref]', "es => es.map(e => e.dataset.ref)")
    assert subs == ["TM-12"]
    deps = desktop.eval_on_selector_all('#preview section[aria-label="Depends on"] [data-ref]', "es => es.map(e => e.dataset.ref)")
    assert deps == ["TM-6"]

    for key in ("TM-6", "TM-7", "TM-10", "TM-12", "RES-4", "RES-5", "TM-3"):
        visit(desktop, ro, f"/?item={key}")
        expect(desktop.locator("#detail-title")).to_be_visible()
        text = desktop.inner_text("#preview")
        assert not RAW.search(text), (key, RAW.search(text))
        lines = desktop.eval_on_selector_all("#preview .description *", "es => es.map(e => e.textContent)")
        assert not any(line.lstrip().startswith("#") for line in lines)

    visit(desktop, ro, "/?item=RES-4")
    status = _step(desktop, "verification").locator('.step-note[data-status="fail"]')
    expect(status).to_have_text("Failed. Show the entry")
    fail = desktop.evaluate("""() => { const p = document.createElement('span'); p.style.color = 'var(--fail)';
        document.body.append(p); const c = getComputedStyle(p).color; p.remove(); return c; }""")
    assert status.evaluate("s => getComputedStyle(s).color") == fail
    expect(_step(desktop, "summary").locator(".step-label")).to_have_text("Write the summary")
    first = desktop.locator("#preview .timeline article.entry").first
    expect(first).to_have_attribute("data-result", "fail")
    entries = desktop.locator("#preview .timeline .entry")
    assert entries.count() > 2
    assert desktop.locator("#preview .timeline .entry time[datetime]").count() == entries.count()

    visit(desktop, ro, "/?item=TM-3")
    expect(desktop.locator("#preview .locked")).to_have_text("Closed with evidence")
    assert desktop.locator("#preview [contenteditable], #preview input, #preview select, #preview textarea").count() == 0


# ---- 6a. centered item view (TM-3) ----


def box(page, selector):
    return page.eval_on_selector(selector, "e => e.getBoundingClientRect().toJSON()")


@pytest.mark.parametrize("width", [1440, 800])
def test_an_item_opens_centered_in_place_of_the_list(ro, chromium, width):
    context, page = _page(chromium, {"viewport": {"width": width, "height": 900}})
    try:
        # A direct link shows the item in the centered view.
        visit(page, ro, "/?view=active&item=TM-6")
        expect(detail_key(page)).to_have_text("TM-6")
        expect(page.locator("#detail-title")).to_be_visible()
        expect(page.locator("#list")).to_be_hidden()
        expect(page.locator(".sidebar")).to_be_visible()
        main, lead, content = box(page, "#main"), box(page, "#preview .d-lead"), box(page, "#preview .d-rest")
        assert content["width"] <= 800 and lead["width"] == content["width"]
        assert abs(content["x"] + content["width"] / 2 - (main["x"] + main["width"] / 2)) <= 1
        # The properties: beside the content column on wide screens, below the description on narrow ones.
        side = box(page, '#preview [role=group][aria-label="Properties"]')
        description = box(page, '#preview section[aria-label="Description"]')
        expect(page.locator("#preview .d-side #status-field")).to_be_visible()
        if width >= 1150:
            assert side["x"] >= content["x"] + content["width"] and side["y"] <= lead["y"]
        else:
            assert description["y"] + description["height"] <= side["y"] and side["y"] + side["height"] <= content["y"]
        # Previous and next move between items and stay in the centered view.
        ids = row_ids(page)
        after = ids[ids.index("TM-6") + 1]
        page.locator("#preview .d-head").get_by_title("Next item (j)").click()
        expect(detail_key(page)).to_have_text(after)
        assert f"item={after}" in page.url
        page.keyboard.press("k")
        expect(detail_key(page)).to_have_text("TM-6")
        page.locator("#preview .d-head").get_by_title("Previous item (k)").click()
        expect(detail_key(page)).to_have_text(ids[ids.index("TM-6") - 1])
        page.keyboard.press("j")
        expect(detail_key(page)).to_have_text("TM-6")
        expect(page.locator("#detail-title")).to_be_visible()
        expect(page.locator("#list")).to_be_hidden()
        assert box(page, "#preview .d-rest")["width"] == content["width"]
        assert not page.errors
    finally:
        context.close()


@pytest.mark.parametrize("width", [1440, 800])
def test_esc_and_back_return_to_the_same_list_scroll_and_row(ro, chromium, width):
    context, page = _page(chromium, {"viewport": {"width": width, "height": 400}})
    try:
        visit(page, ro, "/?view=all&type=task")
        ids = row_ids(page)
        # Esc: the item opened from the keyboard closes to its focused row at the same scroll position.
        row(page, ids[-2]).focus()
        scroll = page.evaluate("scrollY")
        assert scroll > 0
        page.keyboard.press("Enter")
        expect(detail_key(page)).to_have_text(ids[-2])
        expect(page.locator("#list")).to_be_hidden()
        page.keyboard.press("Escape")
        expect(page.locator("#preview")).to_be_hidden()
        assert page.evaluate("scrollY") == scroll
        assert page.evaluate("document.activeElement.dataset.id") == ids[-2]
        assert page.url.endswith("/?view=all&type=task")
        expect(page.locator("#applied .fchip")).to_have_count(1)
        # Back: the same for an item opened by a click.
        page.evaluate("scrollTo(0, document.documentElement.scrollHeight)")
        scroll = page.evaluate("scrollY")
        row(page, ids[-1]).click()
        expect(detail_key(page)).to_have_text(ids[-1])
        page.go_back()
        expect(page.locator("#preview")).to_be_hidden()
        assert page.evaluate("scrollY") == scroll
        assert page.evaluate("document.activeElement.dataset.id") == ids[-1]
        assert page.url.endswith("/?view=all&type=task")
        assert row_ids(page) == ids
        # j in the item view moves the focus down the hidden list; Esc shows the focused row in the viewport.
        page.evaluate("scrollTo(0, 0)")
        row(page, ids[0]).focus()
        page.keyboard.press("Enter")
        expect(detail_key(page)).to_have_text(ids[0])
        for _ in range(len(ids) - 1):
            page.keyboard.press("j")
        expect(detail_key(page)).to_have_text(ids[-1])
        page.keyboard.press("Escape")
        expect(page.locator("#preview")).to_be_hidden()
        assert page.evaluate("document.activeElement.dataset.id") == ids[-1]
        assert page.evaluate("""() => { const r = document.activeElement.getBoundingClientRect();
            return r.top >= 0 && r.bottom <= innerHeight; }""")
        assert not page.errors
    finally:
        context.close()


VIEW_NAMES = ["All", "Attention", "Draft", "Ready", "Active", "Done", "Blocked"]


@pytest.mark.parametrize("viewport", ["desktop", "mobile"])
def test_the_menu_shows_all_then_the_stages_of_the_life_cycle(ro, request, viewport):
    page = request.getfixturevalue(viewport)
    visit(page, ro, "/")
    assert page.eval_on_selector_all("#view-nav .n-label", "ns => ns.map(n => n.textContent)") == VIEW_NAMES
    options = page.eval_on_selector_all("#view-select option", "os => os.map(o => o.textContent)")
    assert [option.split(" (")[0] for option in options] == VIEW_NAMES
    shown, hidden = ("#view-nav", "#view-select") if viewport == "desktop" else ("#view-select", "#view-nav")
    expect(page.locator(shown)).to_be_visible()
    expect(page.locator(hidden)).to_be_hidden()


def test_the_first_visit_opens_all_items_of_each_status(ro, desktop):
    visit(desktop, ro, "/")
    expect(desktop.locator("#view-title")).to_have_text("All")
    expect(desktop.locator("[data-view=all]")).to_have_attribute("aria-current", "true")
    expect(desktop).to_have_url(f"{ro.base}/?view=all")
    rows = ro.api("/api/query", {})["rows"]
    assert set(row_ids(desktop)) == {r["id"] for r in rows}
    assert {r["state"] for r in rows} == {"draft", "ready", "active", "blocked", "done"}
    expect(desktop.locator("[data-view=all] .n-count")).to_have_text(str(len(rows)))
    # A project: its items only, in the list and in the count.
    visit(desktop, ro, "/?project=TM")
    expect(desktop.locator("#view-title")).to_have_text("All")
    tm = {r["id"] for r in rows if r["project"] == "TM"}
    assert set(row_ids(desktop)) == tm
    expect(desktop.locator("[data-view=all] .n-count")).to_have_text(str(len(tm)))
    # An unknown view, and the former view Backlog of old links.
    for view in ("nope", "backlog"):
        visit(desktop, ro, f"/?view={view}")
        expect(desktop.locator("#view-title")).to_have_text("All")
        expect(desktop).to_have_url(f"{ro.base}/?view=all")


def test_an_address_without_a_view_opens_the_last_picked_view(ro, desktop):
    title = desktop.locator("#view-title")
    visit(desktop, ro, "/")
    desktop.click("[data-view=ready]")
    expect(title).to_have_text("Ready")
    assert "view=ready" in desktop.url
    # A new tab of the browser, without an address of a view.
    tab = desktop.context.new_page()
    visit(tab, ro, "/")
    expect(tab.locator("#view-title")).to_have_text("Ready")
    expect(tab).to_have_url(f"{ro.base}/?view=ready")
    tab.close()
    # A link names its own view, and does not change the remembered one. A project change is not a pick of a view.
    visit(desktop, ro, "/?view=done")
    expect(title).to_have_text("Done")
    desktop.click("[data-project=TM]")
    expect(desktop.locator("#scope")).to_have_text("· TM")
    visit(desktop, ro, "/?view=backlog")
    expect(title).to_have_text("All")
    visit(desktop, ro, "/")
    expect(title).to_have_text("Ready")
    # A click on the view that a link opened picks it.
    visit(desktop, ro, "/?view=done")
    desktop.click("[data-view=done]")
    visit(desktop, ro, "/")
    expect(title).to_have_text("Done")
    # An unknown remembered view, such as one of an older Taskman.
    desktop.evaluate("localStorage.setItem('taskman.view', 'backlog')")
    visit(desktop, ro, "/")
    expect(title).to_have_text("All")


def test_the_remembered_view_survives_a_browser_restart(ro, chromium):
    context, page = _page(chromium, {"viewport": {"width": 1440, "height": 900}})
    try:
        visit(page, ro, "/")
        page.click("[data-view=blocked]")
        expect(page.locator("#view-title")).to_have_text("Blocked")
        saved = context.storage_state()
    finally:
        context.close()
    context, page = _page(chromium, {"viewport": {"width": 1440, "height": 900}, "storage_state": saved})
    try:
        visit(page, ro, "/")
        expect(page.locator("#view-title")).to_have_text("Blocked")
    finally:
        context.close()


def test_a_cancelled_view_change_is_not_remembered(rw, desktop):
    visit(desktop, rw, "/?view=active&item=RES-5")
    desktop.route("**/api/edit", lambda route: route.fulfill(
        status=400, content_type="application/json", body=json.dumps({"error": "The database is not reachable"})))
    title = desktop.locator("#title-field")
    title.click()
    title.fill("Typed while offline")
    title.blur()
    expect(title).to_have_attribute("data-unsaved", "")
    desktop.click("[data-view=done]")
    desktop.locator("dialog[open]").get_by_role("button", name="Cancel").click()
    assert desktop.evaluate("localStorage.getItem('taskman.view')") is None
    desktop.click("[data-view=done]")
    desktop.locator("dialog[open]").get_by_role("button", name="Discard and show the list").click()
    expect(desktop.locator("#view-title")).to_have_text("Done")
    assert desktop.evaluate("localStorage.getItem('taskman.view')") == "done"


def test_the_page_works_without_browser_storage(ro, desktop):
    desktop.add_init_script("""Object.defineProperty(window, 'localStorage',
        { get() { throw new DOMException('denied', 'SecurityError'); } });""")
    visit(desktop, ro, "/")
    expect(desktop.locator("#view-title")).to_have_text("All")
    desktop.click("[data-view=ready]")
    expect(desktop.locator("#view-title")).to_have_text("Ready")
    eventually(lambda: set(row_ids(desktop)) == {"RES-5", "RES-7", "RES-9", "RES-11", "RES-13"})
    desktop.reload()
    expect(desktop.locator("#view-title")).to_have_text("Ready")
    visit(desktop, ro, "/")
    expect(desktop.locator("#view-title")).to_have_text("All")
    assert not desktop.errors


def test_back_returns_to_the_view_that_the_list_showed(ro, desktop):
    """The address of the first page names its view, so a later pick does not change what Back shows."""
    visit(desktop, ro, "/")
    row(desktop, "TM-7").click()
    expect(detail_key(desktop)).to_have_text("TM-7")
    desktop.evaluate("localStorage.setItem('taskman.view', 'done')")  # a pick in another tab
    desktop.go_back()
    expect(desktop.locator("#preview")).to_be_hidden()
    expect(desktop.locator("#view-title")).to_have_text("All")


def test_a_view_project_search_or_scope_change_closes_the_item_view(ro, desktop):
    def list_shows():
        expect(desktop.locator("#preview")).to_be_hidden()
        expect(desktop.locator("#list")).to_be_visible()
        assert "item=" not in desktop.url

    # A sidebar view.
    visit(desktop, ro, "/?view=active&item=TM-6")
    expect(detail_key(desktop)).to_have_text("TM-6")
    desktop.click("[data-view=all]")
    list_shows()
    expect(desktop.locator("#view-title")).to_have_text("All")
    # The project in the breadcrumb.
    visit(desktop, ro, "/?view=active&item=TM-6")
    desktop.locator("#preview .crumbs").get_by_role("button", name="TM", exact=True).click()
    list_shows()
    assert "project=TM" in desktop.url
    # Show only its sub-items.
    visit(desktop, ro, "/?view=active&item=TM-6")
    open_menu_item(desktop, "Show only its sub-items")
    list_shows()
    assert "epic=TM-6" in desktop.url
    # A search: the search field keeps its focus.
    visit(desktop, ro, "/?view=active&item=TM-6")
    expect(detail_key(desktop)).to_have_text("TM-6")
    desktop.click("#search")
    desktop.keyboard.type("zzzz")
    list_shows()
    assert "q=zzzz" in desktop.url
    expect(desktop.locator("#search")).to_be_focused()
    # A key typed in the search and Enter open that item, and the delayed search does not close it.
    desktop.fill("#search", "")
    desktop.keyboard.type("RES-5")
    desktop.keyboard.press("Enter")
    expect(detail_key(desktop)).to_have_text("RES-5")
    desktop.wait_for_timeout(500)
    expect(desktop.locator("#preview")).to_be_visible()
    assert "item=RES-5" in desktop.url
    # Unsaved text in the item asks before the list shows.
    desktop.route("**/api/edit", lambda route: route.fulfill(
        status=400, content_type="application/json", body=json.dumps({"error": "The database is not reachable"})))
    title = desktop.locator("#title-field")
    title.click()
    title.fill("Typed while offline")
    title.blur()
    expect(title).to_have_attribute("data-unsaved", "")
    desktop.click("[data-view=done]")
    dialog = desktop.locator("dialog[open]")
    expect(dialog).to_contain_text("Title of RES-5 was not saved. Showing the list discards your text.")
    dialog.get_by_role("button", name="Cancel").click()
    # Cancel keeps the text and the item, and undoes the view change.
    expect(title).to_have_text("Typed while offline")
    expect(desktop.locator("#view-title")).to_have_text("Active")
    assert "view=active" in desktop.url and "item=RES-5" in desktop.url
    desktop.click("[data-view=all]")
    dialog.get_by_role("button", name="Discard and show the list").click()
    list_shows()
    expect(desktop.locator("#view-title")).to_have_text("All")
    assert "view=all" in desktop.url


ITEM_WIDTHS = [1440, 800, 375]


@pytest.mark.parametrize("width", ITEM_WIDTHS)
def test_wide_content_stays_inside_the_content_column(rw, chromium, width):
    table = "| " + " | ".join(f"Column {n}" for n in range(30)) + " |\n|" + "---|" * 30 + "\n| " + " | ".join("x" * 8 for _ in range(30)) + " |"
    body = f"# Wide\n\n{table}\n\n```\n{'run --option ' * 10}\n```\n"
    key = rw.api("/api/items", {"title": "W" * 150, "type": "task", "project": "TM", "body": body})["id"]
    options = {**MOBILE, "viewport": {"width": width, "height": 844}} if width < 720 else {"viewport": {"width": width, "height": 900}}
    context, page = _page(chromium, options)
    try:
        visit(page, rw, f"/?view=drafts&item={key}")
        expect(page.locator("#preview .desc table")).to_be_visible()
        expect(page.locator("#preview .desc pre")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth") == width
        # The topbar keeps New inside its padding; wider fonts on Linux pushed it off the page at 800px.
        if width >= 720:
            new = box(page, "#new")
            assert new["x"] + new["width"] <= width - 16
        if width >= 1150:
            side = box(page, "#preview .d-side")
            rights = page.eval_on_selector_all("#preview .d-rest > *, #preview .d-lead > *",
                                               "nodes => nodes.map(n => n.getBoundingClientRect().right)")
            assert rights and max(rights) <= side["x"]
        assert not page.errors
    finally:
        context.close()


# ---- 7. poll safety (P0-1) ----


def test_polling_keeps_focus_selection_and_nodes(ro, desktop):
    desktop.clock.install()
    seen = queries(desktop)
    visit(desktop, ro, "/?view=active&item=TM-6")
    expect(desktop.locator("#preview .description")).to_be_visible()
    desktop.evaluate("""() => {
        window.__row = document.querySelector('.row[data-id="TM-7"]');
        window.__mutations = 0;
        const observer = new MutationObserver(records => { window.__mutations += records.length; });
        for (const el of document.querySelectorAll('[role=status],[role=alert]'))
            observer.observe(el, {subtree: true, childList: true, characterData: true, attributes: true});
    }""")
    desktop.focus("#more-actions")
    selected = desktop.evaluate("""() => { const range = document.createRange();
        range.selectNodeContents(document.querySelector('#preview .description'));
        getSelection().removeAllRanges(); getSelection().addRange(range); return getSelection().toString().length; }""")
    assert selected > 0
    start = len(seen)
    polls(desktop, 6)
    assert len([url for url in seen[start:] if url.endswith("/api/query")]) >= 5
    assert desktop.evaluate("document.activeElement.id") == "more-actions"
    assert desktop.evaluate("getSelection().toString().length") == selected
    assert desktop.evaluate("window.__row.isConnected")
    assert desktop.evaluate("window.__mutations") == 0
    # Detail polls send the rendered etag, so an unchanged item costs no payload.
    shows = [url for url in seen[start:] if "/api/show/" in url]
    assert shows and all("etag=" in url for url in shows)

    desktop.evaluate("""() => {
        Object.defineProperty(document, 'hidden', {configurable: true, get: () => true});
        Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'hidden'});
        document.dispatchEvent(new Event('visibilitychange'));
    }""")
    start = len(seen)
    polls(desktop, 3)
    assert seen[start:] == []


def test_slow_server_keeps_one_query_in_flight(ro, desktop):
    desktop.add_init_script("""(() => {
        const real = window.fetch;
        window.__inflight = 0; window.__max = 0; window.__queries = 0;
        window.fetch = async (url, init) => {
            if (!String(url).includes('/api/query')) return real(url, init);
            window.__queries++; window.__inflight++;
            window.__max = Math.max(window.__max, window.__inflight);
            try { await new Promise(r => setTimeout(r, 7000)); return await real(url, init); }
            finally { window.__inflight--; }
        };
    })()""")
    ro.sign_in(desktop)
    desktop.goto(ro.base + "/")
    expect(row(desktop, "RES-4")).to_be_visible(timeout=8000)
    desktop.wait_for_function("() => window.__queries >= 2", timeout=10000)
    assert desktop.evaluate("window.__max") == 1


# ---- 8. integrity (P0-2) ----


def test_integrity(rw, desktop):
    before = len(rw.api("/api/query", {})["rows"])
    visit(desktop, rw, "/")
    desktop.click("#new")
    desktop.fill("dialog[open] input[name=title]", "Only once")
    desktop.select_option("dialog[open] select[name=project]", "TM")
    desktop.evaluate("""() => { const form = document.querySelector('dialog[open] form');
        form.requestSubmit(); form.requestSubmit(); form.requestSubmit(); }""")
    expect(desktop.locator("dialog[open]")).to_have_count(0)
    desktop.wait_for_timeout(500)
    assert len(rw.api("/api/query", {})["rows"]) == before + 1

    seen = queries(desktop)
    visit(desktop, rw, "/?item=RES-5")
    expect(detail_key(desktop)).to_have_text("RES-5")
    desktop.fill("#assignee-field", "bob")
    desktop.fill("#label-field", "Bad Label")
    desktop.press("#label-field", "Tab")
    expect(desktop.locator("#preview .field-error:visible")).to_contain_text("not a valid label")
    expect(desktop.locator("#assignee-field")).to_have_value("bob")
    assert not [url for url in seen if url.endswith("/api/label")]
    shown = rw.api("/api/show/RES-5")["frontmatter"]
    assert shown["assignee"] == "bob" and shown["labels"] == ["bug", "ui"]
    desktop.press("#label-field", "Escape")

    desktop.click("#preview .description")
    desktop.request.post(rw.base + "/api/edit", headers=rw.headers, data=json.dumps(
        {"id": "RES-5", "title": "Show onboarding wizard validation errors", "body": "Other body\n", "reason": "Other edit"}))
    actor = rw.api("/api/query", {"view": "attention"})["actor"]
    desktop.fill("#description-field", "My body\n")
    desktop.fill("#description-reason", "Mine")
    desktop.press("#description-reason", "Tab")
    alert = desktop.locator("#preview .edit-extras", has=desktop.locator("#description-reason")).locator("[role=alert]")
    expect(alert).to_contain_text(f"Changed by {actor}")
    expect(desktop.locator("#description-field")).to_have_value("My body\n")
    assert rw.api("/api/show/RES-5")["body"] == "Other body\n"
    alert.get_by_role("button", name="Overwrite with mine").click()
    expect(alert).to_be_hidden()
    assert rw.api("/api/show/RES-5")["body"] == "My body\n"

    # A child's change bumps the parent's revision; the parent edit still saves.
    visit(desktop, rw, "/?item=TM-6")
    expect(detail_key(desktop)).to_have_text("TM-6")
    desktop.click("#title-field")
    rw.api("/api/comment", {"id": "TM-7", "kind": "progress", "text": "Child moved on"})
    desktop.locator("#title-field").fill("Serve Taskman over HTTP")
    desktop.press("#title-field", "Enter")
    expect(desktop.locator("#preview .field-error:visible")).to_have_count(0)
    desktop.wait_for_function("""async () => (await (await fetch('/api/show/TM-6')).json()).frontmatter.title
        === 'Serve Taskman over HTTP'""")


# ---- 8a. edit in place ----


def test_title_saves_when_it_loses_focus_and_esc_restores_it(rw, desktop):
    visit(desktop, rw, "/?view=ready&item=RES-5")
    expect(detail_key(desktop)).to_have_text("RES-5")
    assert desktop.get_by_role("button", name="Edit", exact=True).count() == 0
    journal = rw.api("/api/show/RES-5")["frontmatter"].get("journal") or []
    title = desktop.locator("#title-field")
    title.click()
    expect(desktop.locator("#title-reason")).to_be_visible()
    title.fill("Show wizard errors inline")
    desktop.click("#preview .meta")  # focus leaves the field
    eventually(lambda: rw.api("/api/show/RES-5")["frontmatter"]["title"] == "Show wizard errors inline")
    expect(row(desktop, "RES-5").locator(".title")).to_have_text("Show wizard errors inline")
    expect(desktop.locator("#title-reason")).to_be_hidden()
    # A person saves without a reason: no decision comment is added.
    assert (rw.api("/api/show/RES-5")["frontmatter"].get("journal") or []) == journal

    title.click()
    desktop.keyboard.press("End")
    desktop.keyboard.type(" later")
    desktop.keyboard.press("Escape")
    expect(title).to_have_text("Show wizard errors inline")
    expect(desktop.locator("#detail-title")).to_be_focused()
    expect(desktop.locator("#preview")).to_be_visible()
    desktop.wait_for_timeout(300)
    assert rw.api("/api/show/RES-5")["frontmatter"]["title"] == "Show wizard errors inline"

    # The reason stays available and becomes a decision comment.
    title.click()
    title.fill("Show wizard validation errors inline")
    desktop.fill("#title-reason", "Name the validation errors")
    desktop.press("#title-reason", "Enter")  # no effect in the reason field
    desktop.locator("#title-reason").blur()
    eventually(lambda: (rw.api("/api/show/RES-5")["frontmatter"].get("journal") or [{}])[-1].get("text")
               == "Name the validation errors")
    assert rw.api("/api/show/RES-5")["frontmatter"]["title"] == "Show wizard validation errors inline"


def test_description_edits_in_place(rw, desktop):
    visit(desktop, rw, "/?item=RES-5")
    expect(detail_key(desktop)).to_have_text("RES-5")
    body = rw.api("/api/show/RES-5")["body"]
    desktop.click("#title-field")
    # The title's reason field closes only after the click, so the click still lands on the description.
    desktop.click("#preview .description p")
    editor = desktop.locator("#description-field")
    expect(editor).to_be_focused()
    expect(editor).to_have_value(body)
    editor.fill("## Expected\nAn inline error under the role ARN field.\n")
    desktop.click("#preview .meta")
    eventually(lambda: rw.api("/api/show/RES-5")["body"] == "## Expected\nAn inline error under the role ARN field.\n")
    expect(editor).to_be_hidden()
    expect(desktop.locator("#preview .description h3")).to_have_text("Expected")
    expect(desktop.locator("#preview .description")).to_contain_text("An inline error under the role ARN field.")

    desktop.click("#preview .description p")
    editor.fill("Discard me")
    editor.press("Escape")
    expect(editor).to_be_hidden()
    expect(desktop.locator("#preview .description")).to_be_focused()
    expect(desktop.locator("#preview .description")).not_to_contain_text("Discard me")
    desktop.wait_for_timeout(300)
    assert rw.api("/api/show/RES-5")["body"] == "## Expected\nAn inline error under the role ARN field.\n"


@pytest.mark.parametrize("viewport", ["desktop", "narrow"])
def test_status_assignee_and_labels_save_in_place(rw, request, viewport):
    page = request.getfixturevalue(viewport)
    visit(page, rw, "/?view=drafts&item=TM-13")
    expect(detail_key(page)).to_have_text("TM-13")
    options = page.eval_on_selector_all("#status-field option", "os => os.map(o => [o.value, o.disabled, o.textContent])")
    assert options == [["backlog", False, "Backlog"], ["active", True, "Active (finalize first)"],
                       ["done", True, "Done (finalize first)"]]

    visit(page, rw, "/?item=RES-5")
    expect(detail_key(page)).to_have_text("RES-5")
    status = page.locator("#status-field")
    status.focus()
    status.select_option("active")
    page.keyboard.press("Tab")
    eventually(lambda: rw.api("/api/show/RES-5")["frontmatter"]["status"] == "active")

    assignee = page.locator("#assignee-field")
    assignee.fill("Codex")
    assignee.press("Enter")
    eventually(lambda: rw.api("/api/show/RES-5")["frontmatter"]["assignee"] == "Codex")
    expect(page.locator("#detail-title")).to_be_focused()
    assignee.fill("Nobody")
    assignee.press("Escape")
    expect(assignee).to_have_value("Codex")

    entry = page.locator("#label-field")
    entry.fill("Backend")
    entry.press("Enter")
    expect(page.locator("#preview .tokens .chip")).to_have_text(["backend", "bug", "ui"])
    page.get_by_role("button", name="Remove label bug").click()
    expect(entry).to_be_focused()
    entry.blur()
    eventually(lambda: rw.api("/api/show/RES-5")["frontmatter"]["labels"] == ["backend", "ui"])
    expect(page.locator("#preview .state")).to_contain_text("Active")


def test_repositories_save_in_place_and_a_child_shows_the_inherited_ones(rw, desktop, tmp_path):
    child = rw.api("/api/items", {"title": "Child of the billing epic", "type": "task", "parent": "RES-1"})["id"]
    visit(desktop, rw, "/?item=RES-1")
    expect(detail_key(desktop)).to_have_text("RES-1")
    field = desktop.locator("#repositories-field")
    field.fill("/Users/me/billing")
    field.press("Enter")
    expect(desktop.locator("#preview .field-error:not([hidden])")).to_contain_text("remote address")
    field.fill("git@github.com:acme/billing.git, https://github.com/acme/usage")
    field.press("Enter")
    eventually(lambda: rw.api("/api/show/RES-1")["frontmatter"]["repositories"]
               == ["github.com/acme/billing", "github.com/acme/usage"])
    expect(field).to_have_value("github.com/acme/billing, github.com/acme/usage")
    timeline_filter(desktop, "History").click()
    expect(desktop.locator("#preview .timeline")).to_contain_text("set the repositories to github.com/acme/billing")

    visit(desktop, rw, f"/?item={child}")
    expect(detail_key(desktop)).to_have_text(child)
    expect(desktop.locator("#repositories-field")).to_have_value("")
    expect(desktop.locator("#repositories-field")).to_have_attribute(
        "placeholder", "github.com/acme/billing, github.com/acme/usage (from RES-1)")

    # A closed child shows the repositories that it inherits, read-only.
    agent = agent_store(tmp_path)
    ready.finalize(agent, child)
    lifecycle.record(agent, child, "summary", "Codex", "Done.")
    lifecycle.record(agent, child, "verification", "Codex", "Passed.", "pass")
    lifecycle.close(agent, child)
    agent.close()
    visit(desktop, rw, f"/?item={child}")
    expect(desktop.locator("#preview [data-repositories]")).to_have_text(
        "Repositories: github.com/acme/billing, github.com/acme/usage (from RES-1)")
    expect(desktop.locator("#repositories-field")).to_have_count(0)


def test_pull_requests_show_as_a_tree_of_the_item_hierarchy(rw, desktop, tmp_path):
    epic = rw.api("/api/items", {"title": "Ship billing", "type": "epic", "project": "TM"})["id"]
    feat = rw.api("/api/items", {"title": "Invoice export", "type": "feat", "parent": epic})["id"]
    task = rw.api("/api/items", {"title": "Write the CSV writer", "type": "task", "parent": feat})["id"]
    quiet = rw.api("/api/items", {"title": "Task without pull requests", "type": "task", "parent": feat})["id"]
    rw.api("/api/pull_requests", {"id": feat, "add": ["https://github.com/acme/web/pull/2"]})
    # A done descendant still shows its pull requests. An agent adds the link before it closes the task.
    agent = agent_store(tmp_path)
    lifecycle.link_pull_requests(agent, task, ["https://gitlab.example.com/acme/web/-/merge_requests/3"], [])
    for key in (epic, feat, task):
        ready.finalize(agent, key)
    lifecycle.record(agent, task, "summary", "Codex", "Done.")
    lifecycle.record(agent, task, "verification", "Codex", "Passed.", "pass")
    lifecycle.close(agent, task)
    agent.close()

    visit(desktop, rw, f"/?item={epic}")
    expect(detail_key(desktop)).to_have_text(epic)
    section = desktop.locator('#preview section[aria-label="Pull requests"]')
    field = section.locator("#pr-field")
    field.fill("http://github.com/acme/web/pull/1")
    field.press("Enter")
    expect(section.locator(".field-error:not([hidden])")).to_contain_text("https URL")
    field.fill("https://github.com/acme/web/pull/1")
    field.press("Enter")
    eventually(lambda: rw.api(f"/api/show/{epic}")["frontmatter"]["pull_requests"] == ["https://github.com/acme/web/pull/1"])
    expect(field).to_have_value("")

    # The item's own link comes first, then each descendant with its key and title, indented by depth.
    own = section.locator(".pr-tree > li.pr")
    expect(own).to_have_text("acme/web#1")
    expect(own.locator("a")).to_have_attribute("href", "https://github.com/acme/web/pull/1")
    feat_node = section.locator(f'.pr-tree > li.pr-node[data-item="{feat}"][data-depth="1"]')
    expect(feat_node.locator("> .pr-head")).to_have_text(f"{feat}Invoice export")
    expect(feat_node.locator("> ul > li.pr")).to_have_text("acme/web#2")
    task_node = feat_node.locator(f'> ul > li.pr-node[data-item="{task}"][data-depth="2"]')
    expect(task_node.locator("> .pr-head")).to_have_text(f"{task}Write the CSV writer" + "Done")
    expect(task_node.locator("> ul > li.pr")).to_have_text("https://gitlab.example.com/acme/web/-/merge_requests/3")
    expect(section.locator(f'[data-item="{quiet}"]')).to_have_count(0)
    left = lambda locator: locator.bounding_box()["x"]  # noqa: E731
    assert left(own) == left(feat_node) < left(feat_node.locator("> ul > li.pr")) == left(task_node)
    assert left(task_node) < left(task_node.locator("> ul > li.pr"))
    timeline_filter(desktop, "History").click()
    expect(desktop.locator("#preview .timeline")).to_contain_text("added pull request acme/web#1")

    # A descendant's links are read-only here; the item's own link can be removed.
    expect(feat_node.get_by_role("button")).to_have_count(0)
    section.get_by_role("button", name="Remove acme/web#1").click()
    eventually(lambda: rw.api(f"/api/show/{epic}")["frontmatter"]["pull_requests"] == [])
    expect(section.locator(".pr-tree > li.pr")).to_have_count(0)

    # A closed item shows the tree and no field.
    visit(desktop, rw, f"/?item={task}")
    expect(detail_key(desktop)).to_have_text(task)
    expect(desktop.locator("#pr-field")).to_have_count(0)
    expect(desktop.locator('#preview section[aria-label="Pull requests"] .pr-tree > li.pr')).to_have_count(1)


def _copied(page) -> list[str]:
    """Record what the page copies, without the system clipboard."""
    page.evaluate("""() => { window.copied = [];
      Object.defineProperty(navigator, 'clipboard', { configurable: true,
        value: { writeText: async (text) => { window.copied.push(text); } } }); }""")
    return page


# ---- the checklist leads to the next state (TM-34) ----

CHECKLIST = "#preview .checklist"
REV_NUMBER = re.compile(r"rev\s*\d", re.I)


def _step(page, check):
    return page.locator(f'{CHECKLIST} .step[data-check="{check}"]')


def _steps(page, done=False):
    """The checks of the open steps, or of the completed ones."""
    group = ".steps-done .step" if done else ":scope > .step-list > .step"
    return page.locator(CHECKLIST).locator(group).evaluate_all("steps => steps.map(s => s.dataset.check)")


def _last(page):
    return page.locator("#last-step")


def _color(page, var):
    return page.evaluate(f"""() => {{ const p = document.createElement('span'); p.style.color = 'var({var})';
        document.body.append(p); const c = getComputedStyle(p).color; p.remove(); return c; }}""")


def _feature_with_task(agent):
    """An open feature with one open, finalized task."""
    feature = lifecycle.create(agent, "Guide the person", "feat", None, project="TM").id
    ready.finalize(agent, feature)
    task = lifecycle.create(agent, "Write the guidance lines", "task", feature).id
    ready.finalize(agent, task)
    return feature, task


def _complete_draft(folder, key="TM-13"):
    agent = agent_store(folder)
    lifecycle.update_body(agent, key, "# Rename the --kind option\n\nThe outcome.\n")
    lifecycle.set_repositories(agent, key, ["github.com/vkroz/taskman"])
    lifecycle.record(agent, key, "review", "Codex", "The checklist passes.", "pass")
    agent.close()


@pytest.mark.parametrize("viewport", ["desktop", "narrow", "mobile"])
def test_the_title_and_the_description_come_before_the_checklist_and_the_status(ro, request, viewport):
    page = request.getfixturevalue(viewport)
    for key in ("TM-12", "TM-10", "RES-5", "RES-4", "TM-1"):
        visit(page, ro, f"/?item={key}")
        expect(detail_key(page)).to_have_text(key)
        expect(page.locator(CHECKLIST)).to_have_count(1)
        order = page.evaluate("""() => [...document.querySelectorAll(
            '#detail-title, #preview .description, #preview .checklist, #status-field')].map(n => n.id || n.classList[1])""")
        assert order == ["detail-title", "description", "checklist", "status-field"], key
        assert box(page, CHECKLIST)["bottom"] <= box(page, "#status-field")["top"]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if viewport != "desktop":
            assert box(page, "#preview .description")["bottom"] <= box(page, CHECKLIST)["top"]
    visit(page, ro, "/?item=TM-3")
    expect(page.locator("#preview .locked")).to_be_visible()
    expect(page.locator(CHECKLIST)).to_have_count(0)


def test_the_checklist_follows_the_state(rw, desktop, tmp_path):
    region = desktop.locator(CHECKLIST)
    # Draft.
    visit(desktop, rw, "/?item=TM-13")
    expect(region).to_have_accessible_name("Steps to finalize")
    assert _steps(desktop) == ["description", "repositories", "review"]
    assert _steps(desktop, done=True) == ["title"]
    expect(region.locator("summary")).to_have_text("1 of 4 done")
    expect(region.locator("[data-last]")).to_have_text("Finalize: 3 steps left")
    expect(_last(desktop)).to_have_count(0)
    # Blocked: one link for each item to finish, and no last step.
    visit(desktop, rw, "/?item=TM-10")
    expect(region).to_have_accessible_name("Steps to unblock")
    assert region.locator("[data-ref]").evaluate_all("as => as.map(a => a.dataset.ref)") == ["TM-8", "TM-9"]
    expect(region.locator("button")).to_have_count(0)
    # Ready.
    visit(desktop, rw, "/?item=RES-5")
    expect(region).to_have_accessible_name("Next step")
    assert _steps(desktop) == []
    _last(desktop).click()
    eventually(lambda: rw.api("/api/show/RES-5")["frontmatter"]["status"] == "active")
    expect(desktop.locator("#toasts")).to_contain_text("RES-5 started")
    expect(desktop.locator("#detail-title")).to_be_focused()
    # Active.
    expect(region).to_have_accessible_name("Steps to finish")
    assert _steps(desktop) == ["summary", "verification"]
    expect(region.locator("[data-last]")).to_have_text("Mark done: 2 steps left")
    agent = agent_store(tmp_path)
    lifecycle.record(agent, "RES-5", "summary", "Codex", "Shows the errors.")
    lifecycle.record(agent, "RES-5", "verification", "Codex", "All pass.", "pass")
    agent.close()
    # The page shows the steps of the agent without a reload, while the title has the focus.
    expect(_last(desktop)).to_have_text("Mark done", timeout=12000)
    expect(region.locator("summary")).to_have_text("2 of 2 done")
    _last(desktop).click()
    eventually(lambda: rw.api("/api/show/RES-5")["frontmatter"]["status"] == "done")
    expect(region).to_have_count(0)


def test_a_parent_in_the_backlog_with_complete_steps_can_be_marked_done(rw, desktop, tmp_path):
    agent = agent_store(tmp_path)
    feature, task = _feature_with_task(agent)
    visit(desktop, rw, f"/?item={feature}")
    expect(_last(desktop)).to_have_text("Start")
    for key in (task, feature):
        lifecycle.record(agent, key, "summary", "Codex", "Done.")
        lifecycle.record(agent, key, "verification", "Codex", "All pass.", "pass")
        if key == task:
            lifecycle.close(agent, task)
    agent.close()
    visit(desktop, rw, f"/?item={feature}")
    expect(desktop.locator("#preview .props [data-state]")).to_have_text("Ready")
    expect(_last(desktop)).to_have_text("Mark done")


@pytest.mark.parametrize("viewport", ["desktop", "mobile"])
def test_each_open_step_of_a_draft_leads_to_its_place(rw, request, viewport):
    page = request.getfixturevalue(viewport)
    # The server refuses an empty title, so the answer of this item shows one.
    def no_title(route):
        answer = route.fetch()
        data = answer.json()
        if data.get("ready_gates"):
            data["ready_gates"][0] = {"check": "title", "ok": False, "detail": "Title is empty"}
        route.fulfill(response=answer, json=data)

    page.route("**/api/show/TM-13*", no_title)
    visit(page, rw, "/?item=TM-13")
    expect(detail_key(page)).to_have_text("TM-13")
    region = page.locator(CHECKLIST)
    region.get_by_role("button", name="Edit title").click()
    expect(page.locator("#title-field")).to_be_focused()
    region.get_by_role("button", name="Edit description").click()
    expect(page.locator("#description-field")).to_be_focused()
    region.get_by_role("button", name="Add repository").click()
    expect(page.locator("#repositories-field")).to_be_focused()
    _copied(page)
    region.get_by_role("button", name="Copy review command").click()
    assert page.evaluate("window.copied") == ["/tm:review TM-13"]
    expect(page.locator("#toasts")).to_contain_text("Copied /tm:review TM-13. Paste it in Claude Code or Codex.")


def test_each_open_step_of_active_work_leads_to_its_place(rw, desktop, tmp_path):
    agent = agent_store(tmp_path)
    feature, task = _feature_with_task(agent)
    for key in (feature, task):
        lifecycle.move(agent, key, "active")
    agent.close()
    visit(desktop, rw, f"/?item={feature}")
    assert _steps(desktop) == ["children", "summary", "verification"]
    for check in ("summary", "verification"):
        expect(_step(desktop, check).locator(".step-note")).to_have_text("Do this after the sub-items.")
    _step(desktop, "children").locator(f'[data-ref="{task}"]').click()
    expect(detail_key(desktop)).to_have_text(task)
    _copied(desktop)
    for name in ("implement", "validate"):
        desktop.locator(CHECKLIST).get_by_role("button", name=f"Copy {name} command").click()
    assert desktop.evaluate("window.copied") == [f"/tm:implement {task}", f"/tm:validate {task}"]
    assert not REV_NUMBER.search(desktop.inner_text(CHECKLIST))


@pytest.mark.parametrize("viewport", ["desktop", "narrow", "mobile"])
def test_finalize_shows_when_each_step_is_complete(rw, request, tmp_path, viewport):
    page = request.getfixturevalue(viewport)
    visit(page, rw, "/?view=drafts&item=TM-13")
    expect(page.locator(CHECKLIST)).to_be_visible()
    expect(page.locator("#preview button:disabled, #preview button[aria-disabled=true]")).to_have_count(0)
    _complete_draft(tmp_path)
    visit(page, rw, "/?view=drafts&item=TM-13")
    expect(_last(page)).to_have_text("Finalize")
    expect(row(page, "TM-13")).to_have_count(1)
    expect(page.locator("#preview .props [data-state]")).to_have_text("Draft")
    drafts = page.locator('button[data-view="drafts"] .n-count')
    before = int(drafts.inner_text())
    _last(page).click()
    expect(page.locator("#toasts")).to_contain_text("TM-13 finalized")
    eventually(lambda: rw.api("/api/show/TM-13")["frontmatter"]["draft"] is False)
    expect(page.locator("#preview .props [data-state]")).to_have_text("Ready")
    expect(_last(page)).to_have_text("Start")
    expect(row(page, "TM-13")).to_have_count(0)  # the Draft view no longer holds it
    expect(drafts).to_have_text(str(before - 1))
    expect(page.locator("#detail-title")).to_be_focused()


def test_a_refused_last_step_shows_the_reason_and_the_open_steps(rw, desktop, tmp_path):
    _complete_draft(tmp_path)
    visit(desktop, rw, "/?view=drafts&item=TM-13")
    expect(_last(desktop)).to_be_visible()
    # Another writer changes the description after the page showed it: the review is out of date.
    agent = agent_store(tmp_path)
    lifecycle.update_body(agent, "TM-13", "# Rename the --kind option\n\nThe outcome, changed.\n")
    _last(desktop).click()
    alert = desktop.locator(CHECKLIST).get_by_role("alert")
    expect(alert).to_contain_text("Taskman refused “Finalize”: cannot finalize TM-13")
    assert _steps(desktop) == ["review"]
    expect(_step(desktop, "review").locator(".step-note").first).to_have_text(
        "Out of date: the description changed. Show the entry")
    expect(desktop.locator(f"{CHECKLIST} [data-last]")).to_have_text("Finalize: 1 step left")
    expect(_last(desktop)).to_have_count(0)
    assert rw.api("/api/show/TM-13")["frontmatter"]["draft"] is True
    # A new review completes the step, and the old reason goes.
    lifecycle.record(agent, "TM-13", "review", "Codex", "The checklist passes.", "pass")
    agent.close()
    expect(_last(desktop)).to_be_visible(timeout=12000)
    expect(alert).to_have_count(0)
    # A reason that no step shows, such as a server error, stays beside the button.
    desktop.route("**/api/finalize", lambda route: route.fulfill(
        status=400, content_type="application/json", body=json.dumps({"error": "The database is not reachable"})))
    _last(desktop).click()
    expect(alert).to_have_text("Taskman refused “Finalize”: The database is not reachable.")
    expect(_last(desktop)).to_be_visible()


def test_a_blocked_item_names_the_item_to_act_on(rw, desktop, tmp_path):
    agent = agent_store(tmp_path)
    draft_parent = lifecycle.create(agent, "Unfinished plan", "feat", None, project="TM").id
    under_draft = lifecycle.create(agent, "Task under a draft", "task", draft_parent).id
    ready.finalize(agent, under_draft)
    closed_parent, under_closed = _feature_with_task(agent)
    first, second, third = (lifecycle.create(agent, f"Step {n}", "task", None, project="TM").id for n in range(3))
    for key in (first, second, third):
        ready.finalize(agent, key)
    lifecycle.set_dependencies(agent, third, [first, second])
    # The lifecycle refuses these closes; the test writes the state directly.
    agent.set_status(closed_parent, "done")
    agent.set_status(first, "done")
    agent.close()

    visit(desktop, rw, f"/?item={under_draft}")
    expect(_step(desktop, "finalized")).to_have_text(f"Finalize {draft_parent} · Unfinished plan")
    expect(_step(desktop, "finalized").locator("a")).to_have_attribute("data-ref", draft_parent)
    visit(desktop, rw, f"/?item={third}")
    expect(_step(desktop, "dependency").first).to_have_text(f"Finish {second} · Step 1")
    expect(desktop.locator(f"{CHECKLIST} summary")).to_have_text("1 of 2 done")
    visit(desktop, rw, f"/?item={under_closed}")
    expect(_step(desktop, "closed")).to_contain_text("is closed")
    expect(_step(desktop, "closed").locator("a")).to_have_attribute("data-ref", closed_parent)


def test_the_checklist_works_with_the_keyboard(rw, desktop):
    visit(desktop, rw, "/?item=TM-13")
    region = desktop.get_by_role("region", name="Steps to finalize")
    expect(region).to_be_visible()
    # The completed steps open with the keyboard, and stay open when the page shows new data.
    summary = region.locator("summary")
    summary.focus()
    desktop.keyboard.press("Enter")
    expect(region.get_by_text("Title present")).to_be_visible()
    rw.api("/api/repositories", {"id": "TM-13", "repositories": ["github.com/vkroz/taskman"]})
    expect(summary).to_have_text("2 of 4 done", timeout=12000)
    expect(summary).to_be_focused()
    expect(region.get_by_text("Title present")).to_be_visible()
    region.get_by_role("button", name="Edit description").focus()
    desktop.keyboard.press("Enter")
    expect(desktop.locator("#description-field")).to_be_focused()


def test_failed_and_out_of_date_evidence_link_to_their_entry(rw, desktop, tmp_path):
    agent = agent_store(tmp_path)
    _, task = _feature_with_task(agent)
    lifecycle.move(agent, task, "active")
    lifecycle.record(agent, task, "summary", "Codex", "Wrote the lines.")
    lifecycle.record(agent, task, "verification", "Codex", "pytest: 2 failed.", "fail")
    lifecycle.update_body(agent, task, "# Write the guidance lines\n\nThe changed outcome.\n")
    lifecycle.record(agent, task, "verification", "Codex", "pytest: 3 failed.", "fail")
    agent.close()

    visit(desktop, rw, f"/?item={task}")
    verification = _step(desktop, "verification")
    expect(verification.locator(".step-note").first).to_have_text("Failed. Show the entry")
    verification.get_by_role("link", name="Show the entry").click()
    focused = desktop.locator(".timeline .entry:focus")
    expect(focused).to_have_attribute("data-kind", "verification")
    # A mouse click shows no :focus-visible ring; the linked entry has its own outline.
    assert focused.evaluate("e => getComputedStyle(e).outlineStyle") == "solid"
    assert focused.evaluate("e => getComputedStyle(e).outlineColor") == _color(desktop, "--accent")
    expect(focused).to_contain_text("pytest: 3 failed.")

    summary = _step(desktop, "summary")
    expect(summary.locator(".step-note").first).to_have_text("Out of date: the description changed. Show the entry")
    desktop.locator(".tl-filters button").last.click()  # field changes only: a filter that hides the entry
    summary.get_by_role("link", name="Show the entry").click()
    focused = desktop.locator(".timeline .entry:focus")
    expect(focused).to_have_attribute("data-kind", "summary")
    assert focused.evaluate("e => getComputedStyle(e).outlineStyle") == "solid"
    expect(focused).to_contain_text("Wrote the lines.")


@pytest.mark.parametrize("width", [1160, 1440, 390])
def test_long_names_stay_inside_the_checklist(rw, chromium, tmp_path, width):
    agent = agent_store(tmp_path)
    lifecycle.set_repositories(agent, "TM-13", ["github.com/" + "organization" * 6 + "/repository"])
    lifecycle.update_body(agent, "TM-13", "# Rename the --kind option\n\nThe outcome.\n")
    _, task = _feature_with_task(agent)
    lifecycle.move(agent, task, "active")
    agent.close()
    context, page = _page(chromium, {"viewport": {"width": width, "height": 900}})
    try:
        for key in ("TM-13", task):
            visit(page, rw, f"/?item={key}")
            card = page.locator(CHECKLIST)
            expect(card).to_be_visible()
            for summary in card.locator("summary").all():
                summary.click()
            assert card.evaluate("""c => c.scrollWidth <= c.clientWidth && c.getBoundingClientRect().right <= innerWidth
                && [...c.querySelectorAll('.btn')].every(b => b.getBoundingClientRect().right <= c.getBoundingClientRect().right)""")
    finally:
        context.close()


@pytest.mark.parametrize("viewport", ["desktop", "mobile"])
def test_copy_link_copies_the_server_address_and_the_key(chromium, rw, request, viewport):
    page = request.getfixturevalue(viewport)
    visit(page, rw, "/?item=RES-5")
    expect(detail_key(page)).to_have_text("RES-5")
    _copied(page)
    page.get_by_role("button", name="Copy link").click()
    expect(page.locator("#toasts")).to_contain_text("Copied link")
    assert page.evaluate("window.copied") == [f"{rw.base}/items/RES-5"]


def test_text_typed_while_a_save_reloads_the_item_is_kept(rw, desktop):
    # TASKMAN-44: the reload after a save does not replace a field that the user started to type in.
    visit(desktop, rw, "/?item=RES-5")
    expect(detail_key(desktop)).to_have_text("RES-5")
    held, release = [], []
    assignee = desktop.locator("#assignee-field")
    assignee.fill("Codex")
    # A forced reload asks without an etag; a poll asks with one and passes.
    desktop.route("**/api/show/RES-5*", lambda route: route.continue_() if release or "etag=" in route.request.url
                  else held.append(route))
    assignee.press("Enter")
    eventually(lambda: rw.api("/api/show/RES-5")["frontmatter"]["assignee"] == "Codex")
    eventually(lambda: desktop.wait_for_timeout(50) or held)
    entry = desktop.locator("#label-field")
    entry.fill("Backend")
    release.append(True)
    with desktop.expect_response(lambda r: "/api/show/RES-5" in r.url and "etag=" not in r.url):
        for route in held:
            route.continue_()
    desktop.wait_for_timeout(100)  # the page renders after the response arrives
    desktop.unroute("**/api/show/RES-5*")
    expect(entry).to_have_value("Backend")
    entry.press("Enter")
    expect(desktop.locator("#preview .tokens .chip")).to_have_text(["backend", "bug", "ui"])


def test_a_reload_sent_before_a_save_does_not_render_over_it(rw, desktop):
    # A slow reload that left before the assignee save must not show the old assignee when it arrives after it.
    visit(desktop, rw, "/?item=RES-5")
    expect(detail_key(desktop)).to_have_text("RES-5")
    held = []
    desktop.route("**/api/show/RES-5*", lambda route: route.continue_() if held or "etag=" in route.request.url
                  else held.append((route, route.fetch())))
    status = desktop.locator("#status-field")
    status.focus()
    status.select_option("active")
    desktop.keyboard.press("Tab")
    eventually(lambda: desktop.wait_for_timeout(50) or held)
    assignee = desktop.locator("#assignee-field")
    assignee.fill("Codex")
    assignee.press("Enter")
    eventually(lambda: rw.api("/api/show/RES-5")["frontmatter"]["assignee"] == "Codex")
    desktop.wait_for_timeout(300)  # the page reloads the item after the save
    route, response = held[0]
    with desktop.expect_response(lambda r: r.request == route.request):
        route.fulfill(response=response)
    desktop.wait_for_timeout(100)  # the page renders after the response arrives
    desktop.unroute("**/api/show/RES-5*")
    expect(assignee).to_have_value("Codex")
    expect(desktop.locator("#status-field")).to_have_value("active")


def test_esc_during_a_running_save_keeps_the_value_that_is_saved(rw, desktop):
    # TASKMAN-43: Esc while a save is running restores the value being saved and does not send a second save.
    visit(desktop, rw, "/?item=RES-5")
    expect(detail_key(desktop)).to_have_text("RES-5")
    sent, held = [], []
    desktop.on("request", lambda request: sent.append(request.post_data) if request.url.endswith("/api/assign") else None)
    desktop.route("**/api/assign", lambda route: held.append(route))
    assignee = desktop.locator("#assignee-field")
    assignee.fill("Codex")
    assignee.press("Enter")
    eventually(lambda: desktop.wait_for_timeout(50) or held)
    assignee.fill("Nobody")
    assignee.press("Escape")
    expect(assignee).to_have_value("Codex")
    held[0].continue_()
    eventually(lambda: rw.api("/api/show/RES-5")["frontmatter"]["assignee"] == "Codex")
    desktop.wait_for_timeout(500)
    desktop.unroute("**/api/assign")
    assert len(sent) == 1 and len(held) == 1, sent
    assert rw.api("/api/show/RES-5")["frontmatter"]["assignee"] == "Codex"
    expect(assignee).to_have_value("Codex")


def test_labels_typed_in_a_row_keep_focus_and_esc_cancels_them(rw, desktop):
    visit(desktop, rw, "/?item=RES-5")
    expect(detail_key(desktop)).to_have_text("RES-5")
    labels = []
    desktop.on("request", lambda request: labels.append(request) if request.url.endswith("/api/label") else None)
    entry = desktop.locator("#label-field")
    chips = desktop.locator("#preview .tokens .chip")
    entry.click()
    # Real keystrokes: j and c are page shortcuts, so they must reach the field.
    desktop.keyboard.type("jobs,cost")
    desktop.keyboard.press("Enter")
    expect(chips).to_have_text(["bug", "cost", "jobs", "ui"])
    expect(entry).to_be_focused()
    expect(entry).to_have_value("")
    desktop.keyboard.press("Backspace")
    expect(chips).to_have_text(["bug", "cost", "jobs"])
    expect(entry).to_be_focused()
    expect(detail_key(desktop)).to_have_text("RES-5")
    expect(desktop.locator("dialog[open]")).to_have_count(0)
    desktop.keyboard.press("Escape")
    expect(chips).to_have_text(["bug", "ui"])
    desktop.wait_for_timeout(300)
    assert labels == []
    assert rw.api("/api/show/RES-5")["frontmatter"]["labels"] == ["bug", "ui"]

    entry.click()
    desktop.keyboard.type("docs,jobs")
    desktop.keyboard.press("Enter")
    desktop.keyboard.press("Tab")
    eventually(lambda: rw.api("/api/show/RES-5")["frontmatter"]["labels"] == ["bug", "docs", "jobs", "ui"])
    desktop.wait_for_timeout(300)  # the sync API delivers request events only during a Playwright call
    assert len(labels) == 1


def test_status_field_names_the_ancestor_that_refuses_the_move(rw, desktop, tmp_path):
    draft_parent = rw.api("/api/items", {"title": "Draft feature", "type": "feat", "project": "TM"})["id"]
    under_draft = rw.api("/api/items", {"title": "Under a draft", "type": "task", "parent": draft_parent, "body": "Spec."})["id"]
    under_blocked = rw.api("/api/items", {"title": "Under a blocked feature", "type": "task", "parent": "TM-11",
                                          "body": "Spec."})["id"]
    agent = agent_store(tmp_path)
    try:
        with agent.lock():
            ready.finalize(agent, under_draft)
            ready.finalize(agent, under_blocked)
    finally:
        agent.close()
    active = "#status-field option[value=active]"
    visit(desktop, rw, f"/?item={under_draft}")
    expect(detail_key(desktop)).to_have_text(under_draft)
    expect(desktop.locator(active)).to_be_disabled()
    expect(desktop.locator(active)).to_have_text(f"Active (finalize {draft_parent} first)")
    visit(desktop, rw, f"/?item={under_blocked}")
    expect(detail_key(desktop)).to_have_text(under_blocked)
    expect(desktop.locator(active)).to_be_disabled()
    expect(desktop.locator(active)).to_have_text("Active (blocked by TM-6)")


def test_failed_save_keeps_the_text_and_shows_the_error(rw, desktop, tmp_path):
    visit(desktop, rw, "/?item=RES-5")
    expect(detail_key(desktop)).to_have_text("RES-5")
    title = desktop.locator("#title-field")
    desktop.route("**/api/edit", lambda route: route.fulfill(
        status=400, content_type="application/json", body=json.dumps({"error": "The database is not reachable"})))
    title.click()
    title.fill("Typed while offline")
    title.blur()
    alert = desktop.locator("#preview .edit-extras", has=desktop.locator("#title-reason")).locator("[role=alert]")
    expect(alert).to_have_text("The database is not reachable")
    expect(title).to_have_text("Typed while offline")
    expect(title).to_have_attribute("data-unsaved", "")
    desktop.wait_for_timeout(5500)  # a poll does not render over the unsaved text
    expect(title).to_have_text("Typed while offline")
    desktop.unroute("**/api/edit")
    title.click()
    title.blur()
    eventually(lambda: rw.api("/api/show/RES-5")["frontmatter"]["title"] == "Typed while offline")
    expect(alert).to_be_hidden()

    # The server's own refusal shows the same way.
    title.click()
    title.fill("")
    title.blur()
    expect(alert).to_have_text("Enter a title of 1–200 characters")
    title.press("Escape")
    expect(title).to_have_text("Typed while offline")
    expect(alert).to_be_hidden()

    # A move the lifecycle refuses keeps the choice and shows why.
    status = desktop.locator("#status-field")
    status.focus()  # a poll does not render the panel again while a field is in use
    agent = agent_store(tmp_path)
    try:
        with agent.lock():
            lifecycle.set_dependencies(agent, "RES-5", ["RES-6"])
    finally:
        agent.close()
    status.select_option("active")
    status.blur()
    expect(desktop.locator("#preview .fields [role=alert]:visible")).to_have_text("dependency is not done: RES-6")
    expect(status).to_have_value("active")
    assert rw.api("/api/show/RES-5")["frontmatter"]["status"] == "backlog"


def test_status_choices_follow_a_title_save_while_the_status_field_has_focus(rw, desktop, tmp_path):
    # TASKMAN-40: a title change makes the evidence old, so Done stops being a choice at once, not after a poll.
    key = rw.api("/api/items", {"title": "Close me later", "type": "task", "project": "TM", "body": "Spec."})["id"]
    agent = agent_store(tmp_path)
    try:
        with agent.lock():
            ready.finalize(agent, key)
    finally:
        agent.close()
    rw.api("/api/comment", {"id": key, "kind": "summary", "text": "Done."})
    rw.api("/api/comment", {"id": key, "kind": "verification", "text": "Checked.", "result": "pass"})
    desktop.clock.install()  # no poll renders the panel during the test
    visit(desktop, rw, f"/?item={key}")
    expect(detail_key(desktop)).to_have_text(key)
    done = desktop.locator("#status-field option[value=done]")
    expect(done).to_be_enabled()
    title = desktop.locator("#title-field")
    title.click()
    title.fill("Renamed after the evidence")
    desktop.locator("#status-field").focus()  # the title saves; the panel is in use, so it is not rendered again
    eventually(lambda: rw.api(f"/api/show/{key}")["frontmatter"]["title"] == "Renamed after the evidence")
    assert any(not gate["ok"] for gate in rw.api(f"/api/show/{key}")["close_gates"])
    expect(done).to_be_disabled()
    expect(done).to_contain_text("left")
    expect(desktop.locator("#status-field")).to_be_focused()
    expect(desktop.locator("#status-field")).to_have_value("backlog")


def test_reload_theirs_in_the_description_also_shows_their_title(rw, desktop):
    # TASKMAN-40: the title heading follows the text that 'Reload theirs' takes from the server.
    visit(desktop, rw, "/?item=RES-5")
    expect(detail_key(desktop)).to_have_text("RES-5")
    desktop.click("#preview .description")
    desktop.request.post(rw.base + "/api/edit", headers=rw.headers, data=json.dumps(
        {"id": "RES-5", "title": "Their title", "body": "Their body\n", "reason": "Other edit"}))
    desktop.fill("#description-field", "My body\n")
    desktop.locator("#description-field").blur()
    alert = desktop.locator("#preview .edit-extras", has=desktop.locator("#description-reason")).locator("[role=alert]")
    alert.get_by_role("button", name="Reload theirs").click()
    expect(desktop.locator("#description-field")).to_have_value("Their body\n")
    expect(desktop.locator("#title-field")).to_have_text("Their title")
    # The title field now starts from their title: a later title edit saves with no conflict.
    title = desktop.locator("#title-field")
    title.click()
    title.fill("Mine after theirs")
    title.blur()
    eventually(lambda: rw.api("/api/show/RES-5")["frontmatter"]["title"] == "Mine after theirs")
    assert rw.api("/api/show/RES-5")["body"] == "Their body\n"


def test_opening_another_item_asks_before_it_drops_a_failed_save(rw, desktop):
    # TASKMAN-40: a field that shows a failed save keeps its text until the person chooses to discard it.
    visit(desktop, rw, "/?view=ready&item=RES-5")
    expect(detail_key(desktop)).to_have_text("RES-5")
    other = next(key for key in row_ids(desktop) if key != "RES-5")
    title = desktop.locator("#title-field")
    desktop.route("**/api/edit", lambda route: route.fulfill(
        status=400, content_type="application/json", body=json.dumps({"error": "The database is not reachable"})))
    title.click()
    title.fill("Typed while offline")
    title.blur()
    expect(title).to_have_attribute("data-unsaved", "")
    # The list is hidden while an item is open: open the other item by its key in search.
    desktop.fill("#search", other)
    desktop.press("#search", "Enter")
    dialog = desktop.locator("dialog[open]")
    expect(dialog).to_contain_text(f"Title of RES-5 was not saved. Opening {other} discards your text.")
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_have_count(0)
    expect(detail_key(desktop)).to_have_text("RES-5")
    expect(title).to_have_text("Typed while offline")
    # The panel's next and previous buttons, like j and k, ask the same way.
    desktop.locator("#preview .d-head").get_by_title("Next item (j)").click()
    expect(dialog).to_contain_text("Title of RES-5 was not saved.")
    dialog.get_by_role("button", name="Cancel").click()
    expect(detail_key(desktop)).to_have_text("RES-5")

    desktop.press("#search", "Enter")
    dialog.get_by_role("button", name=f"Discard and open {other}").click()
    expect(dialog).to_have_count(0)
    expect(detail_key(desktop)).to_have_text(other)
    assert f"item={other}" in desktop.url
    desktop.unroute("**/api/edit")
    assert rw.api("/api/show/RES-5")["frontmatter"]["title"] != "Typed while offline"


@pytest.mark.parametrize("viewport", ["desktop", "narrow"])
def test_closing_from_the_status_field_makes_the_item_read_only(rw, request, viewport, tmp_path):
    page = request.getfixturevalue(viewport)
    key = rw.api("/api/items", {"title": "Close me", "type": "task", "project": "TM", "body": "Spec."})["id"]
    agent = agent_store(tmp_path)
    try:
        with agent.lock():
            ready.finalize(agent, key)
    finally:
        agent.close()
    rw.api("/api/comment", {"id": key, "kind": "summary", "text": "Done."})
    rw.api("/api/comment", {"id": key, "kind": "verification", "text": "Checked.", "result": "pass"})
    visit(page, rw, f"/?item={key}")
    expect(detail_key(page)).to_have_text(key)
    status = page.locator("#status-field")
    expect(status.locator("option[value=done]")).to_be_enabled()
    status.focus()
    status.select_option("done")
    page.click("#preview .meta")
    expect(page.locator("#preview .locked")).to_have_text("Closed with evidence")
    assert rw.api(f"/api/show/{key}")["frontmatter"]["status"] == "done"
    assert page.locator("#preview [contenteditable], #preview input, #preview select, #preview textarea").count() == 0
    page.click("#preview .description")
    assert page.locator("#preview textarea").count() == 0


# ---- 9. filters and sort (P0-9) ----


def test_filters_and_sort(ro, desktop):
    desktop.clock.install()
    visit(desktop, ro, "/?view=active")
    desktop.click("[data-facet=label]")
    desktop.click(".popover label:has-text('backend')")
    expect(desktop.locator("#count")).to_have_text("1 work item")
    expect(desktop.locator("#applied")).to_contain_text("Label is backend")
    text = desktop.inner_text("body")
    assert "Apply filters" not in text and "comma" not in text.lower()
    labels = desktop.eval_on_selector_all("#sort option", "os => os.map(o => o.textContent)")
    assert not any("_" in label or "journal" in label or "revision" in label for label in labels)
    polls(desktop, 2)
    assert desktop.eval_on_selector_all("#sort option", "os => os.map(o => o.textContent)") == labels

    desktop.keyboard.press("Escape")
    desktop.fill("#search", "zzz")
    desktop.clock.run_for(400)
    expect(desktop.locator("#empty")).to_contain_text("No matching work")
    desktop.click("#empty [data-clear]")
    expect(desktop.locator("#rows .row").first).to_be_visible()
    expect(desktop.locator("#search")).to_have_value("")
    assert desktop.locator("#applied .fchip").count() == 0

    desktop.fill("#search", "TM-10")
    desktop.press("#search", "Enter")
    expect(detail_key(desktop)).to_have_text("TM-10")


def test_sort_by_type_follows_the_type_order_in_a_flat_view(rw, desktop, tmp_path):
    # TASKMAN-39: the Ready view sorts in the browser; Bugfix comes last, as in the type filter.
    keys = {kind: rw.api("/api/items", {"title": kind.title(), "type": kind, "project": "SORT", "body": "Spec."})["id"]
            for kind in ("bugfix", "task", "feat", "epic")}
    agent = agent_store(tmp_path)
    try:
        with agent.lock():
            for key in keys.values():
                ready.finalize(agent, key)
    finally:
        agent.close()
    visit(desktop, rw, "/?view=ready&project=SORT&sort=type")
    expect(desktop.locator("#rows .row")).to_have_count(4)
    assert row_ids(desktop) == [keys[k] for k in ("epic", "feat", "task", "bugfix")]
    visit(desktop, rw, "/?view=ready&project=SORT&sort=type&desc=1")
    expect(desktop.locator("#rows .row")).to_have_count(4)
    assert row_ids(desktop) == [keys[k] for k in ("bugfix", "task", "feat", "epic")]


# ---- 10. keyboard (P0-11) ----


def test_keyboard(ro, desktop):
    visit(desktop, ro, "/?view=active")
    assert desktop.get_attribute("#tree", "role") == "treegrid"
    desktop.focus("#search")
    desktop.keyboard.press("Tab")
    assert desktop.evaluate("document.activeElement.classList.contains('row')")
    third = row_ids(desktop)[2]
    desktop.keyboard.press("ArrowDown")
    desktop.keyboard.press("ArrowDown")
    desktop.keyboard.press("Enter")
    expect(detail_key(desktop)).to_have_text(third)
    expect(desktop.locator("#detail-title")).to_be_focused()
    fourth = row_ids(desktop)[3]
    desktop.keyboard.press("j")
    expect(detail_key(desktop)).to_have_text(fourth)
    desktop.keyboard.press("Escape")
    expect(desktop.locator("#preview")).to_be_hidden()
    assert desktop.evaluate("document.activeElement.dataset.id") == fourth
    desktop.keyboard.press("/")
    expect(desktop.locator("#search")).to_be_focused()
    desktop.keyboard.press("Escape")

    row(desktop, "TM-6").focus()
    desktop.keyboard.press("c")
    expect(desktop.locator("dialog[open] select[name=parent]")).to_have_value("TM-6")
    name = desktop.evaluate("""() => { const d = document.querySelector('dialog[open]');
        return document.getElementById(d.getAttribute('aria-labelledby')).textContent; }""")
    assert name == "Create task"
    desktop.keyboard.press("Escape")
    expect(desktop.locator("dialog[open]")).to_have_count(0)
    row(desktop, "TM-6").focus()
    desktop.keyboard.press("?")
    sheet = desktop.get_by_role("dialog", name="Keyboard shortcuts")
    expect(sheet).to_be_visible()
    expect(sheet.get_by_role("button", name="Cancel")).to_be_hidden()
    desktop.keyboard.press("Escape")

    # Every dialog the detail panel opens has an accessible name.
    visit(desktop, ro, "/?item=TM-13")
    expect(detail_key(desktop)).to_have_text("TM-13")
    open_menu_item(desktop, "Delete draft")
    expect(desktop.locator("dialog[open]")).to_have_accessible_name(re.compile(r"\S"))
    desktop.keyboard.press("Escape")
    expect(desktop.locator("dialog[open]")).to_have_count(0)


# ---- 11. create and comment (P0-14) ----


def test_create_and_comment(rw, desktop):
    visit(desktop, rw, "/?view=active&item=TM-6")
    desktop.click("#add-sub-item")
    expect(desktop.locator("dialog[open] input[name=title]")).to_be_focused()
    with desktop.expect_request(lambda r: r.url.endswith("/api/items") and r.method == "POST") as info:
        desktop.keyboard.type("X")
        desktop.keyboard.press("Enter")
    assert json.loads(info.value.post_data)["parent"] == "TM-6"
    new_id = info.value.response().json()["id"]
    expect(desktop.locator(f'#preview section[aria-label="Sub-items"] [data-ref="{new_id}"]')).to_be_visible()
    expect(desktop.locator("#toasts")).to_contain_text(f"{new_id} created as draft")
    # The new draft shows in the open item; the hidden list keeps its view for the return.
    desktop.keyboard.press("Escape")
    expect(desktop.locator("#preview")).to_be_hidden()
    expect(desktop.locator("#view-title")).to_have_text("Active")
    assert "view=drafts" not in desktop.url
    # An item created while another item is open: the item view closes and the list shows the new row.
    visit(desktop, rw, "/?view=active&item=RES-5")
    expect(detail_key(desktop)).to_have_text("RES-5")
    desktop.click("#new")
    desktop.fill("dialog[open] input[name=title]", "Unrelated probe")
    desktop.select_option("dialog[open] select[name=project]", "TM")
    with desktop.expect_request(lambda r: r.url.endswith("/api/items") and r.method == "POST") as info:
        desktop.keyboard.press("Control+Enter")
    assert json.loads(info.value.post_data)["parent"] is None
    other_id = info.value.response().json()["id"]
    expect(desktop.locator("#preview")).to_be_hidden()
    expect(row(desktop, other_id)).to_be_visible()
    assert "item=" not in desktop.url
    # Active does not hold the new draft, so the list shows Draft. The person did not pick that view.
    assert "view=drafts" in desktop.url
    assert desktop.evaluate("localStorage.getItem('taskman.view')") is None

    desktop.click("#new")
    parent = desktop.locator("dialog[open] select[name=parent]")
    expect(parent.locator("optgroup option").first).to_be_attached()
    options = parent.evaluate("s => [...s.options].filter(o => o.value).map(o => o.textContent)")
    assert options and all(re.match(r"^[A-Z][A-Z0-9]*-\d+ · ", text) for text in options)
    desktop.click("dialog[open] .pill:has-text('Epic')")
    expect(desktop.locator("dialog[open] h2")).to_have_text("Create epic")
    expect(desktop.locator("dialog[open] button[type=submit]")).to_have_text("Create epic")
    desktop.keyboard.press("Escape")
    discard_changes(desktop)

    seen = queries(desktop)
    visit(desktop, rw, "/?item=RES-5")
    box = comment_box(desktop)
    expect(box.locator("select[name=kind]")).to_have_value("comment")
    box.locator("select[name=kind]").select_option("verification")
    box.locator("textarea").fill("Checked by hand")
    desktop.keyboard.press("Control+Enter")
    expect(box.locator(".field-error:visible")).to_have_text("Choose the verification result")
    assert not [url for url in seen if url.endswith("/api/comment")]


def test_a_review_comment_takes_pass_or_fail(rw, desktop):
    visit(desktop, rw, "/?item=TM-13")
    box = comment_box(desktop)
    box.locator("select[name=kind]").select_option("review")
    expect(box.locator("fieldset.pills .pill:visible")).to_have_text(["Pass", "Fail"])
    box.locator("textarea").fill("Outcome, scope and criteria are clear.")
    desktop.keyboard.press("Control+Enter")
    expect(box.locator(".field-error:visible")).to_have_text("Choose the review result")
    box.locator(".pill", has_text="Pass").click()
    desktop.keyboard.press("Control+Enter")
    expect(box.locator("textarea")).to_have_value("")
    journal = rw.api("/api/show/TM-13")["frontmatter"]["journal"]
    assert (journal[-1]["kind"], journal[-1]["result"]) == ("review", "pass")
    entry = desktop.locator('#preview .entry[data-kind="review"]')
    expect(entry.locator(".kind")).to_have_text("Review")
    expect(entry.locator(".result")).to_have_text("Pass")


# ---- 12. errors and connection (P0-13) ----


def test_errors_and_recovery(rw, desktop):
    desktop.route("**/api/query", lambda route: route.abort())
    rw.sign_in(desktop)
    desktop.goto(rw.base + "/")
    retry = desktop.locator("#empty button", has_text="Retry")
    expect(retry).to_be_visible()
    expect(desktop.locator("#message")).to_contain_text("Taskman server is not reachable")
    desktop.unroute("**/api/query")
    retry.click()
    expect(row(desktop, "RES-4")).to_be_visible()
    expect(desktop.locator(".message.error").first).to_be_hidden()
    expect(desktop.locator(".brand [data-conn]")).to_have_attribute("data-status", "live")

    visit(desktop, rw, "/?view=drafts&item=TM-13")
    expect(detail_key(desktop)).to_have_text("TM-13")
    expect(desktop.locator("#title-field")).to_have_attribute("contenteditable", "plaintext-only")
    desktop.request.post(rw.base + "/api/discard", headers=rw.headers, data=json.dumps({"id": "TM-13"}))
    expect(desktop.locator("#preview .notice")).to_have_text("TM-13 was deleted or discarded", timeout=7000)
    expect(desktop.locator("#title-field")).not_to_have_attribute("contenteditable", re.compile(".*"))
    expect(desktop.locator("#status-field")).to_be_disabled()
    # Only the title and the disabled actions stay; gates and timeline no longer describe anything.
    expect(desktop.locator("#detail-title")).to_be_visible()
    for stale in (".checklist", 'section[aria-label="Timeline"]', 'section[aria-label="Description"]'):
        assert desktop.locator(f"#preview {stale}").count() == 0, stale

    # Deleting a draft from its menu moves focus to the next row.
    visit(desktop, rw, "/?view=drafts&item=RES-10")
    expect(detail_key(desktop)).to_have_text("RES-10")
    ids = row_ids(desktop)
    neighbour = ids[ids.index("RES-10") + 1]
    open_menu_item(desktop, "Delete draft")
    desktop.locator("dialog[open] button[type=submit]").click()
    expect(row(desktop, "RES-10")).to_have_count(0)
    expect(row(desktop, neighbour)).to_be_focused()


def test_offline_indicator_keeps_its_place(ro, desktop):
    desktop.clock.install()
    visit(desktop, ro, "/?view=active")
    nav = desktop.eval_on_selector(".sidebar nav", "n => n.getBoundingClientRect().top")
    desktop.route("**/api/**", lambda route: route.abort())
    for _ in range(12):
        desktop.clock.run_for(10000)
        desktop.wait_for_timeout(50)
    conn = desktop.locator(".brand [data-conn]")
    expect(conn).to_have_attribute("data-status", "offline")
    expect(conn).to_have_attribute("title", re.compile(r"^Taskman server is not reachable\. Offline since .* showing last data$"))
    assert conn.evaluate("c => c.getBoundingClientRect().height") <= 20
    assert desktop.eval_on_selector(".sidebar nav", "n => n.getBoundingClientRect().top") == nav
    # The banner names the cause once; Retry lives in the indicator.
    expect(desktop.locator("#message")).to_have_text("Taskman server is not reachable")
    assert desktop.locator("#message button").count() == 0
    desktop.unroute("**/api/**")
    conn.get_by_role("button", name="Retry").click()
    expect(conn).to_have_attribute("data-status", "live")
    expect(desktop.locator("#message")).to_be_hidden()


# ---- 13. mobile (P0-10) ----


def test_mobile_layout(ro, mobile):
    visit(mobile, ro, "/?view=all")
    first = mobile.eval_on_selector("#rows .row", "r => r.getBoundingClientRect().top")
    assert first <= 200
    assert set(mobile.eval_on_selector_all("#rows .row", "rs => rs.map(r => r.offsetHeight)")) == {52}
    assert mobile.eval_on_selector("#new-m", "b => innerWidth - b.getBoundingClientRect().right") <= 16
    assert mobile.evaluate("document.documentElement.scrollWidth") == 390
    expect(mobile.locator(".topbar [data-conn]")).to_be_visible()
    assert mobile.eval_on_selector_all("[data-drag]", "hs => hs.filter(h => h.offsetParent && getComputedStyle(h).visibility !== 'hidden').length") == 0
    target = row(mobile, "RES-11")
    target.scroll_into_view_if_needed()
    scroll = mobile.evaluate("scrollY")
    assert scroll > 0
    target.tap()
    expect(detail_key(mobile)).to_have_text("RES-11")
    # The item shows in place of the list, across the full width.
    expect(mobile.locator("#list")).to_be_hidden()
    assert mobile.eval_on_selector("#preview", "p => p.getBoundingClientRect().width") == 390
    expect(mobile.locator("#detail-title")).to_be_focused()
    mobile.go_back()
    expect(mobile.locator("#preview")).to_be_hidden()
    assert mobile.evaluate("scrollY") == scroll


# ---- 14. theme and contrast (P0-12) ----

CONTRAST = """() => {
  const parse = (c) => { const m = c.match(/rgba?\\(([^)]+)\\)/); if (!m) return null;
    const p = m[1].split(/[\\s,\\/]+/).filter(Boolean).map(Number);
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
  const channel = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
  const lum = (c) => 0.2126 * channel(c.r) + 0.7152 * channel(c.g) + 0.0722 * channel(c.b);
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const blend = (top, under) => ({ r: top.r * top.a + under.r * (1 - top.a), g: top.g * top.a + under.g * (1 - top.a),
    b: top.b * top.a + under.b * (1 - top.a), a: 1 });
  const background = (el) => {
    const layers = [];
    for (let n = el; n; n = n.parentElement) {
      const c = parse(getComputedStyle(n).backgroundColor);
      if (c && c.a > 0) { layers.push(c); if (c.a >= 1) break; }
    }
    let color = layers.length && layers[layers.length - 1].a >= 1 ? layers.pop() : parse(getComputedStyle(document.body).backgroundColor);
    while (layers.length) color = blend(layers.pop(), color);
    return color;
  };
  const failures = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const el = node.parentElement;
    if (!node.textContent.trim() || !el || el.closest("script,style,select,option,:disabled")) continue;
    const range = document.createRange(); range.selectNodeContents(node);
    const rect = range.getBoundingClientRect();
    if (!rect.width || !rect.height || rect.bottom < 0 || rect.top > innerHeight) continue;
    const style = getComputedStyle(el);
    if (style.visibility !== "visible") continue;
    const bg = background(el);
    let fg = parse(style.color); if (fg.a < 1) fg = blend(fg, bg);
    const value = ratio(fg, bg);
    if (value < 4.5) failures.push([node.textContent.trim().slice(0, 30), Math.round(value * 100) / 100]);
  }
  const probe = (name) => { const s = document.createElement("span"); s.style.color = `var(${name})`;
    document.body.append(s); const c = parse(getComputedStyle(s).color); s.remove(); return c; };
  return { failures, focus: ratio(probe("--accent"), probe("--surface")),
           input: ratio(probe("--border-input"), probe("--surface")) };
}"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_theme_and_contrast(ro, chromium, scheme):
    context, page = _page(chromium, DESKTOP, scheme)
    try:
        for path in ("/?view=active&item=RES-4", "/?view=all&item=TM-11", "/?view=done"):
            visit(page, ro, path)
            page.wait_for_timeout(300)
            result = page.evaluate(CONTRAST)
            assert result["failures"] == [], (path, result["failures"])
            assert result["focus"] >= 3 and result["input"] >= 3
        if scheme == "dark":
            assert page.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(15, 17, 21)"
            assert page.eval_on_selector("#sort", "s => getComputedStyle(s).colorScheme") == "dark"
        assert not page.errors
    finally:
        context.close()


# ---- 16. escaping ----


def test_item_text_never_becomes_markup(rw, desktop):
    evil = "<img src=x onerror=alert(1)>"
    key = rw.api("/api/items", {"title": evil, "type": "feat", "project": "TM", "body": evil})["id"]
    rw.api("/api/fields", {"id": key, "assignee": evil, "labels": []})
    dialogs = []
    desktop.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.dismiss()))
    visit(desktop, rw, f"/?view=drafts&item={key}")
    expect(row(desktop, key).locator(".title")).to_have_text(evil)
    expect(desktop.locator("#detail-title")).to_have_text(evil)
    expect(row(desktop, key).locator(".owner-name")).to_have_text(evil)
    desktop.click("#new")
    parent = desktop.locator(f"dialog[open] select[name=parent] option[value='{key}']")
    expect(parent).to_have_text(f"{key} · {evil}")
    desktop.fill("dialog[open] input[name=title]", evil)
    desktop.click("dialog[open] button[type=submit]")
    expect(desktop.locator("#toasts")).to_contain_text("created as draft")
    desktop.locator("#preview .d-head").get_by_title("Back to list (Esc)").click()  # the filters show with the list
    desktop.click("[data-facet=assignee]")
    expect(desktop.locator(".popover")).to_contain_text(evil)
    desktop.keyboard.press("Escape")
    assert desktop.locator("img").count() == 0
    assert dialogs == []


# ---- 16a. Markdown in the description ----

RICH = ("# Rich\n\nIntro with ~~old~~ text.\n\n- parent\n  - child\n    - grandchild\n- [ ] open task\n- [x] done task\n\n"
        "| Name | State |\n| --- | :-: |\n| a `x` | **b** |\n| c \\| d | |\n\n---\n\nAfter the rule.\n")
EVIL = "<script>window.hacked = 1</script> <img src=x onerror=alert(1)>"
EVIL_BODY = f"{EVIL}\n\n| Cell |\n| --- |\n| {EVIL} |\n\n- [ ] {EVIL}\n\n~~{EVIL}~~\n"


def description_tabs(page, scope):
    return page.locator(scope).get_by_role("button", name="Write", exact=True), \
        page.locator(scope).get_by_role("button", name="Preview", exact=True)


def assert_rich(box):
    """The elements of ``RICH``, formatted."""
    expect(box.locator("del")).to_have_text("old")
    expect(box.locator("ul ul > li").first).to_contain_text("child")
    expect(box.locator("ul ul ul > li")).to_have_text("grandchild")
    boxes = box.locator("li.task input[type=checkbox]")
    expect(boxes).to_have_count(2)
    expect(boxes.nth(0)).not_to_be_checked()
    expect(boxes.nth(1)).to_be_checked()
    expect(boxes.nth(0)).to_be_disabled()
    expect(boxes.nth(1)).to_be_disabled()
    expect(box.locator("li.task")).to_have_text(["open task", "done task"])
    expect(box.locator("table th")).to_have_text(["Name", "State"])
    expect(box.locator("table td")).to_have_text(["a x", "b", "c | d", ""])
    expect(box.locator("table td code")).to_have_text("x")
    expect(box.locator("table td strong")).to_have_text("b")
    expect(box.locator("hr")).to_have_count(1)
    expect(box.locator("p").last).to_have_text("After the rule.")
    assert "|" not in box.locator("p").first.inner_text() and "~~" not in box.inner_text()


def test_markdown_elements_show_in_the_item_view_and_its_preview(rw, desktop):
    key = rw.api("/api/items", {"title": "Rich", "type": "task", "project": "TM", "body": RICH})["id"]
    visit(desktop, rw, f"/?view=drafts&item={key}")
    saved = desktop.locator("#preview .description")
    assert_rich(saved)
    saved_html = saved.inner_html()

    desktop.click("#preview .description p")
    editor = desktop.locator("#description-field")
    expect(editor).to_be_focused()
    write, preview = description_tabs(desktop, "#preview section[aria-label=Description]")
    expect(write).to_have_attribute("aria-pressed", "true")
    preview.click()
    pane = desktop.locator("#preview [aria-label=Preview]")
    expect(pane).to_be_visible()
    expect(editor).to_be_hidden()
    expect(preview).to_have_attribute("aria-pressed", "true")
    assert pane.inner_html() == saved_html
    # A click in the preview keeps the editor open and saves nothing.
    pane.click()
    write.click()
    expect(editor).to_be_focused()
    expect(editor).to_have_value(RICH)

    editor.fill(RICH + "\n- [x] added\n")
    preview.click()
    expect(pane.locator("li.task")).to_have_text(["open task", "done task", "added"])
    desktop.wait_for_timeout(300)
    assert rw.api(f"/api/show/{key}")["body"] == RICH
    write.click()
    expect(editor).to_have_value(RICH + "\n- [x] added\n")
    preview.click()
    preview_html = pane.inner_html()
    desktop.click("#preview .meta")
    eventually(lambda: rw.api(f"/api/show/{key}")["body"] == RICH + "\n- [x] added\n")
    expect(pane).to_be_hidden()
    expect(write).to_be_hidden()
    expect(saved).to_be_visible()
    assert saved.inner_html() == preview_html

    # The editor opens again in Write mode.
    desktop.click("#preview .description p")
    expect(editor).to_be_visible()
    expect(pane).to_be_hidden()


def test_markdown_preview_in_the_create_dialog_matches_the_saved_view(rw, desktop):
    visit(desktop, rw, "/?view=drafts&project=TM")
    dialog = "dialog[open]"
    write, preview = description_tabs(desktop, dialog)
    # Switching modes changes nothing: Esc closes the dialog without the discard question.
    desktop.click("#new")
    preview.click()
    write.click()
    desktop.keyboard.press("Escape")
    expect(desktop.locator(dialog)).to_have_count(0)

    desktop.click("#new")
    desktop.fill(f"{dialog} input[name=title]", "Rich")
    body = desktop.locator(f"{dialog} textarea[name=body]")
    body.fill(RICH)
    preview.click()
    pane = desktop.locator(f"{dialog} [aria-label=Preview]")
    expect(body).to_be_hidden()
    assert_rich(pane)
    preview_html = pane.inner_html()
    write.click()
    expect(body).to_be_focused()
    expect(body).to_have_value(RICH)
    preview.click()
    with desktop.expect_request(lambda r: r.url.endswith("/api/items") and r.method == "POST") as info:
        desktop.click(f"{dialog} button[type=submit]")
    assert json.loads(info.value.post_data)["body"] == RICH
    key = info.value.response().json()["id"]
    visit(desktop, rw, f"/?view=drafts&item={key}")
    assert desktop.locator("#preview .description").inner_html() == preview_html


def test_a_conflict_saved_from_preview_shows_the_text_field_with_the_choices(rw, desktop):
    visit(desktop, rw, "/?item=RES-5")
    expect(detail_key(desktop)).to_have_text("RES-5")
    desktop.click("#preview .description")
    desktop.request.post(rw.base + "/api/edit", headers=rw.headers, data=json.dumps(
        {"id": "RES-5", "title": "Their title", "body": "Their body\n", "reason": "Other edit"}))
    editor = desktop.locator("#description-field")
    editor.fill("My body\n")
    _, preview = description_tabs(desktop, "#preview section[aria-label=Description]")
    preview.click()
    desktop.click("#preview .meta")
    alert = desktop.locator("#preview .edit-extras", has=desktop.locator("#description-reason")).locator("[role=alert]")
    expect(editor).to_be_visible()
    expect(editor).to_have_value("My body\n")
    expect(desktop.locator("#preview [aria-label=Preview]")).to_be_hidden()
    alert.get_by_role("button", name="Reload theirs").click()
    expect(editor).to_have_value("Their body\n")
    expect(editor).to_be_focused()


def test_html_in_a_description_shows_as_text(rw, desktop):
    dialogs = []
    desktop.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.dismiss()))
    key = rw.api("/api/items", {"title": "Evil", "type": "task", "project": "TM", "body": EVIL_BODY})["id"]
    visit(desktop, rw, f"/?view=drafts&item={key}")
    saved = desktop.locator("#preview .description")
    expect(saved.locator("p").first).to_have_text(EVIL)
    expect(saved.locator("td")).to_have_text(EVIL)
    expect(saved.locator("li.task")).to_have_text(EVIL)
    expect(saved.locator("del")).to_have_text(EVIL)
    assert saved.locator("script, img").count() == 0

    desktop.click("#preview .description p")
    _, preview = description_tabs(desktop, "#preview section[aria-label=Description]")
    preview.click()
    pane = desktop.locator("#preview [aria-label=Preview]")
    expect(pane.locator("td")).to_have_text(EVIL)
    assert pane.locator("script, img").count() == 0
    desktop.keyboard.press("Escape")

    desktop.click("#new")
    desktop.fill("dialog[open] textarea[name=body]", EVIL_BODY)
    _, preview = description_tabs(desktop, "dialog[open]")
    preview.click()
    pane = desktop.locator("dialog[open] [aria-label=Preview]")
    expect(pane.locator("del")).to_have_text(EVIL)
    assert pane.locator("script, img").count() == 0
    assert desktop.locator("img").count() == 0
    assert desktop.evaluate("window.hacked") is None
    assert dialogs == []


def test_descriptions_with_only_the_earlier_elements_show_as_before(rw, desktop):
    body = ("# Legacy\n\n## Outcome\nText with **bold**, *it*, _em_, `code`, [a link](https://example.com) and "
            "[bad](javascript:alert(1)).\nA row a | b with no separator.\n\n- one\n- two\n  continued\n1. first\n2. second\n\n"
            "> quoted\n\n### Code\n```\nx < y\n```\n")
    key = rw.api("/api/items", {"title": "Legacy", "type": "task", "project": "TM", "body": body})["id"]
    visit(desktop, rw, f"/?view=drafts&item={key}")
    # The output of the renderer before nested lists, task lists, tables, strikethrough and rules.
    assert desktop.inner_html("#preview .description") == (
        '<h3>Outcome</h3><p>Text with <strong>bold</strong>, <em>it</em>, <em>em</em>, <code>code</code>, '
        '<a href="https://example.com" rel="noopener noreferrer" target="_blank">a link</a> and bad). '
        'A row a | b with no separator.</p><ul><li>one</li><li>two continued</li></ul><ol><li>first</li><li>second</li></ol>'
        '<blockquote>quoted</blockquote><h4>Code</h4><pre><code>x &lt; y</code></pre>')



def render(page, source):
    """The HTML of ``markdown(source)``, attached to the page."""
    return page.evaluate("""(source) => {
        const box = document.createElement("div");
        box.className = "desc";
        box.append(...markdown(source));
        document.body.append(box);
        const html = box.innerHTML;
        box.remove();
        return html;
    }""", source)


def test_nested_lists_after_a_blank_line_or_a_smaller_indent_stay_nested(rw, desktop):
    visit(desktop, rw)
    assert render(desktop, "- a\n\n  - b after blank") == "<ul><li>a<ul><li>b after blank</li></ul></li></ul>"
    assert render(desktop, "- a\n    - b\n  - c") == "<ul><li>a<ul><li>b</li><li>c</li></ul></li></ul>"
    assert render(desktop, "1. one\n\n   - sub\n\n   more") == "<ol><li>one<ul><li>sub more</li></ul></li></ol>"
    # A list after a blank line and an unindented line still starts again, as before.
    assert render(desktop, "- a\n\n- b") == "<ul><li>a</li></ul><ul><li>b</li></ul>"
    assert render(desktop, "- a\n\nText") == "<ul><li>a</li></ul><p>Text</p>"


def test_task_items_keep_the_number_of_an_ordered_list_and_need_no_text(rw, desktop):
    visit(desktop, rw)
    html = render(desktop, "1. [ ] ordered task\n2. two\n\n- [ ]\n- [x]")
    assert html.startswith('<ol><li class="task"><input type="checkbox" disabled=""> ordered task</li><li>two</li></ol><ul>')
    assert html.endswith('<li class="task"><input type="checkbox" disabled=""> </li>'
                         '<li class="task"><input type="checkbox" checked="" disabled=""> </li></ul>')
    key = rw.api("/api/items", {"title": "Tasks", "type": "task", "project": "TM", "body": "1. [ ] ordered task\n2. two\n\n- [ ] plain\n"})["id"]
    visit(desktop, rw, f"/?view=drafts&item={key}")
    marker = "(li) => getComputedStyle(li).listStyleType"
    assert desktop.locator("#preview .description ol > li.task").evaluate(marker) == "decimal"
    assert desktop.locator("#preview .description ul > li.task").evaluate(marker) == "none"


def test_a_long_table_separator_line_renders_in_linear_time(rw, desktop):
    visit(desktop, rw)
    seconds = desktop.evaluate("""(source) => {
        const start = performance.now();
        markdown(source);
        return (performance.now() - start) / 1000;
    }""", "a|\n|-" + " " * 200_000 + "x")
    assert seconds < 1


def test_a_deeply_nested_list_stops_nesting_and_the_page_stays_alive(rw, desktop):
    # 2,000 levels crashed the renderer when each level nested; the API that stores items takes up to 1 MiB.
    visit(desktop, rw)
    source = "\n".join(" " * n + "- a" for n in range(2000))
    depth = desktop.evaluate("""(source) => {
        const box = document.createElement("div");
        box.className = "desc";
        box.append(...markdown(source));
        document.body.append(box);
        const items = [...box.querySelectorAll("li")];
        const depth = Math.max(...items.map((li) => { let n = 0; for (let e = li; e !== box; e = e.parentElement) n += e.tagName === "UL"; return n; }));
        box.getBoundingClientRect(); // lay it out
        box.remove();
        return [items.length, depth];
    }""", source)
    assert depth == [2000, 10]
    assert desktop.evaluate("1 + 1") == 2


def test_single_key_shortcuts_do_nothing_in_the_preview_of_the_description(rw, desktop):
    visit(desktop, rw, "/?item=RES-5")
    expect(detail_key(desktop)).to_have_text("RES-5")
    before = rw.api("/api/show/RES-5")["body"]
    desktop.click("#preview .description")
    editor = desktop.locator("#description-field")
    editor.fill("Half typed\n")
    write, preview = description_tabs(desktop, "#preview section[aria-label=Description]")
    pane = desktop.locator("#preview [aria-label=Preview]")
    for target in (preview, pane):
        if target == preview:
            preview.click()
            preview.focus()  # a keyboard user's focus on the tab
        else:
            pane.click()
        for key in ("j", "k", "c", "/", "?"):
            desktop.keyboard.press(key)
        expect(desktop.locator("dialog[open]")).to_have_count(0)
        expect(detail_key(desktop)).to_have_text("RES-5")
        assert "item=RES-5" in desktop.url
        expect(pane).to_be_visible()
    desktop.wait_for_timeout(300)
    assert rw.api("/api/show/RES-5")["body"] == before
    write.click()
    expect(editor).to_have_value("Half typed\n")


def test_a_press_on_write_or_preview_keeps_the_focus_where_buttons_take_no_focus(rw, desktop):
    # Safari and Firefox on macOS do not focus a clicked button: the focus leaves the field, unless the page stops it.
    desktop.add_init_script("""window.addEventListener("mousedown", (event) => {
        if (event.defaultPrevented || !event.target.closest("button")) return;
        event.preventDefault();
        document.activeElement.blur();
    });""")
    visit(desktop, rw, "/?item=RES-5")
    expect(detail_key(desktop)).to_have_text("RES-5")
    before = rw.api("/api/show/RES-5")["body"]
    desktop.click("#preview .description")
    editor = desktop.locator("#description-field")
    editor.fill("Hello typed\n")
    write, preview = description_tabs(desktop, "#preview section[aria-label=Description]")
    pane = desktop.locator("#preview [aria-label=Preview]")
    preview.click()
    expect(pane).to_be_visible()
    expect(pane).to_be_focused()
    expect(write).to_be_visible()
    write.click()
    expect(editor).to_be_focused()
    expect(editor).to_have_value("Hello typed\n")
    desktop.wait_for_timeout(300)
    assert rw.api("/api/show/RES-5")["body"] == before


def test_the_create_dialog_description_is_labelled_by_its_caption(rw, desktop):
    visit(desktop, rw, "/?view=drafts&project=TM")
    desktop.click("#new")
    body = desktop.get_by_label("Description (optional)", exact=True)
    expect(body).to_have_attribute("name", "body")
    desktop.locator("dialog[open]").get_by_role("button", name="Preview", exact=True).click()
    desktop.locator("dialog[open]").get_by_text("Description (optional)", exact=True).click()
    expect(body).to_be_visible()
    expect(body).to_be_focused()

# ---- create dialog like Linear (TM-4) ----


def create_box(page):
    return page.locator("dialog[open]").bounding_box()


def expand_button(page):
    return page.locator("dialog[open] .dlg-head").get_by_role("button", name=re.compile("^(Expand|Collapse)$"))


def create_values(page):
    return page.evaluate("""() => { const f = document.querySelector('dialog[open] form');
        return { title: f.title.value, body: f.body.value, type: f.querySelector('input[name=type]:checked').value,
          parent: f.parent.value, project: f.project.value, projectLocked: f.project.disabled }; }""")


def test_the_create_dialog_is_720px_wide_with_a_12_row_description_or_the_full_width(rw, chromium):
    context, page = _page(chromium, DESKTOP)
    visit(page, rw, "/?view=drafts&project=TM")
    page.click("#new")
    box = create_box(page)
    assert (box["x"], box["width"]) == (360, 720)
    body = page.locator("dialog[open] textarea[name=body]")
    rows = body.evaluate("b => b.clientHeight / parseFloat(getComputedStyle(b).lineHeight)")
    assert rows >= 12
    title = page.locator("dialog[open] input[name=title]")
    assert title.evaluate("t => [getComputedStyle(t).borderTopWidth, getComputedStyle(t).fontSize]") == ["0px", "20px"]
    # Type, parent and project are one row below the description, also with the long parent options loaded.
    expect(page.locator("dialog[open] select[name=parent] optgroup option").first).to_be_attached()
    tops = page.evaluate("""() => ['fieldset.pills', 'select[name=parent]', 'select[name=project]'].map((s) =>
        document.querySelector('dialog[open] ' + s).getBoundingClientRect())""")
    assert len({round(r["top"] + r["height"] / 2) for r in tops}) == 1
    assert tops[0]["top"] > body.bounding_box()["y"] + body.bounding_box()["height"]
    assert not page.errors
    context.close()

    context, page = _page(chromium, {"viewport": {"width": 600, "height": 900}})
    visit(page, rw, "/?view=drafts&project=TM")
    page.click("#new-m")
    box = create_box(page)
    assert (box["x"], box["width"]) == (0, 600)
    assert not page.errors
    context.close()


def test_the_create_description_grows_with_its_text(rw, desktop):
    visit(desktop, rw, "/?view=drafts&project=TM")
    desktop.click("#new")
    body = desktop.locator("dialog[open] textarea[name=body]")
    start = body.bounding_box()["height"]
    body.fill("\n".join(f"Line {n}" for n in range(20)))
    grown = body.bounding_box()["height"]
    assert grown > start
    assert body.evaluate("b => b.scrollHeight <= b.clientHeight + 1")
    # The height stays right after Preview and Write.
    write, preview = description_tabs(desktop, "dialog[open]")
    preview.click()
    write.click()
    assert body.bounding_box()["height"] == grown


def test_the_create_description_grows_again_after_the_window_gets_narrower(rw, desktop):
    visit(desktop, rw, "/?view=drafts&project=TM")
    desktop.click("#new")
    body = desktop.locator("dialog[open] textarea[name=body]")
    body.fill(" ".join(f"word{n}" for n in range(600)))
    assert body.evaluate("b => b.scrollHeight <= b.clientHeight + 1")
    desktop.locator("dialog[open] .dlg-body").evaluate("s => { s.scrollTop = 0; }")
    desktop.set_viewport_size({"width": 420, "height": 900})
    desktop.wait_for_function("""() => { const b = document.querySelector('dialog[open] textarea[name=body]');
        return b.getBoundingClientRect().width < 420 && b.scrollHeight <= b.clientHeight + 1; }""")
    # A resize does not jump the form to the end of the text.
    assert desktop.locator("dialog[open] .dlg-body").evaluate("s => s.scrollTop") == 0


@pytest.mark.parametrize("expanded", [False, True], ids=["dialog", "expanded"])
def test_only_the_create_form_body_scrolls_with_a_long_description(rw, desktop, expanded):
    visit(desktop, rw, "/?view=drafts&project=TM")
    desktop.click("#new")
    if expanded:
        expand_button(desktop).click()
    desktop.fill("dialog[open] textarea[name=body]", "\n".join(f"Line {n}" for n in range(80)))
    desktop.mouse.move(720, 450)
    for _ in range(30):
        desktop.mouse.wheel(0, 400)
    state = desktop.evaluate("""() => { const d = document.querySelector('dialog[open]');
        return { top: d.scrollTop, overflow: d.scrollHeight - d.clientHeight,
          head: d.querySelector('.dlg-head').getBoundingClientRect().top,
          foot: d.querySelector('.dlg-foot').getBoundingClientRect().bottom }; }""")
    assert state["top"] == 0
    assert state["overflow"] <= 0
    assert state["head"] >= 0
    assert state["foot"] <= 900


@pytest.mark.parametrize("expanded", [False, True], ids=["dialog", "expanded"])
def test_wide_preview_content_keeps_the_create_properties_inside_the_form(rw, desktop, expanded):
    visit(desktop, rw, "/?view=drafts&project=TM")
    desktop.click("#new")
    if expanded:
        expand_button(desktop).click()
    table = "| " + " | ".join(f"Column {n}" for n in range(20)) + " |\n|" + "---|" * 20
    desktop.fill("dialog[open] textarea[name=body]", "x" * 400 + "\n\n" + table + "\n\n```\n" + "y" * 300 + "\n```")
    write, preview = description_tabs(desktop, "dialog[open]")
    preview.click()
    expect(desktop.locator("dialog[open] .md-preview table")).to_be_visible()
    state = desktop.evaluate("""() => { const d = document.querySelector('dialog[open]');
        const s = d.querySelector('.dlg-body');
        return { body: s.scrollWidth - s.clientWidth, dialog: d.getBoundingClientRect().right,
          project: d.querySelector('select[name=project]').getBoundingClientRect().right }; }""")
    assert state["body"] <= 1
    assert state["project"] <= state["dialog"]


@pytest.mark.parametrize("expanded", [False, True], ids=["dialog", "expanded"])
def test_typing_past_the_bottom_of_the_create_form_keeps_the_last_line_in_view(rw, desktop, expanded):
    visit(desktop, rw, "/?view=drafts&project=TM")
    desktop.click("#new")
    if expanded:
        expand_button(desktop).click()
    desktop.click("dialog[open] textarea[name=body]")
    for n in range(45):
        desktop.keyboard.type(f"Line {n}")
        desktop.keyboard.press("Enter")
    hidden = desktop.evaluate("""() => { const b = document.querySelector('dialog[open] textarea[name=body]');
        return b.getBoundingClientRect().bottom - b.closest('.dlg-body').getBoundingClientRect().bottom; }""")
    assert hidden <= 0


def test_expand_moves_the_create_form_to_the_full_height_view_and_back(rw, desktop):
    visit(desktop, rw, "/?item=RES-5")
    expect(detail_key(desktop)).to_have_text("RES-5")
    desktop.click("#new")
    parent = desktop.locator("dialog[open] select[name=parent]")
    expect(parent.locator('option[value="TM-6"]')).to_be_attached()
    desktop.fill("dialog[open] input[name=title]", "Expanded probe")
    desktop.fill("dialog[open] textarea[name=body]", "Line one\n\n- item")
    desktop.click("dialog[open] .pill:has-text('Bugfix')")
    parent.select_option("TM-6")
    typed = create_values(desktop)
    assert typed == {"title": "Expanded probe", "body": "Line one\n\n- item", "type": "bugfix", "parent": "TM-6",
                     "project": "TM", "projectLocked": True}

    expand_button(desktop).click()
    expect(expand_button(desktop)).to_have_accessible_name("Collapse")
    # The form fills the item view area below the top bar; its content column is 800px wide and centered in it.
    topbar = desktop.locator("#topbar").bounding_box()
    box = create_box(desktop)
    assert (box["x"], box["y"], box["width"], box["height"]) == (224, 48, 1440 - 224, 900 - 48)
    assert topbar["y"] + topbar["height"] == box["y"]
    title = desktop.locator("dialog[open] input[name=title]").bounding_box()
    assert title["width"] == 800
    assert abs(title["x"] + 400 - (224 + 1440) / 2) <= 1
    assert create_values(desktop) == typed

    expand_button(desktop).click()
    expect(expand_button(desktop)).to_have_accessible_name("Expand")
    assert create_box(desktop)["width"] == 720
    assert create_values(desktop) == typed

    # Closing from the expanded form shows the open item again.
    expand_button(desktop).click()
    desktop.keyboard.press("Escape")
    discard_changes(desktop)
    expect(detail_key(desktop)).to_have_text("RES-5")
    assert "item=RES-5" in desktop.url


def test_the_expanded_create_form_lines_up_with_the_main_area_when_the_page_scrolls_sideways(rw, chromium):
    context, page = _page(chromium, {"viewport": {"width": 800, "height": 900}})
    try:
        visit(page, rw, "/?view=drafts&project=TM")
        page.click("#new")
        # The page is wider than 800px, so it can scroll sideways; the form follows the main area.
        page.evaluate("scrollTo(15, 0)")
        expand_button(page).click()
        expect(expand_button(page)).to_have_accessible_name("Collapse")
        for x in (None, 30, 0):
            if x is not None:
                page.evaluate(f"scrollTo({x}, 0)")
                page.wait_for_timeout(100)
            main, form = box(page, "#main"), box(page, "dialog[open]")
            assert abs(form["x"] - main["x"]) <= 1, (x, form["x"], main["x"])
            assert abs(form["y"] - (box(page, "#topbar")["bottom"])) <= 1
        assert not page.errors
    finally:
        context.close()


@pytest.mark.parametrize("expanded", [False, True], ids=["dialog", "expanded"])
def test_create_rules_work_in_the_dialog_and_in_the_expanded_form(rw, desktop, expanded):
    visit(desktop, rw, "/?view=drafts")
    dialog = desktop.locator("dialog[open]")

    def open_create():
        desktop.click("#new")
        if expanded:
            expand_button(desktop).click()
            expect(dialog).to_have_class(re.compile(r"\bexpanded\b"))

    posts = []
    desktop.on("request", lambda r: posts.append(r) if r.url.endswith("/api/items") and r.method == "POST" else None)
    # Validation: an empty title, then a project to choose.
    open_create()
    desktop.keyboard.press("Control+Enter")
    expect(dialog.locator(".field-error:visible")).to_have_text("Enter a title")
    desktop.fill("dialog[open] input[name=title]", "Rule probe")
    desktop.keyboard.press("Control+Enter")
    expect(dialog.locator(".field-error:visible")).to_have_text("Choose a project")
    # A new project needs a second submit.
    desktop.select_option("dialog[open] select[name=project]", "__new")
    desktop.fill("dialog[open] input[name=new_project]", "NEWP")
    desktop.click("dialog[open] button[type=submit]")
    expect(dialog.locator(".dlg-error")).to_have_text("Create the new project NEWP? Submit again to confirm.")
    assert not posts
    with desktop.expect_request(lambda r: r.url.endswith("/api/items") and r.method == "POST") as info:
        desktop.click("dialog[open] button[type=submit]")
    assert json.loads(info.value.post_data)["project"] == "NEWP"
    expect(dialog).to_have_count(0)
    expect(desktop.locator("#toasts")).to_contain_text("created as draft")

    # The discard question on Esc, a click outside and Cancel; Keep editing keeps the text.
    open_create()
    desktop.fill("dialog[open] input[name=title]", "Unsaved")
    for dismiss in ("Escape", "outside", "Cancel"):
        if dismiss == "Escape":
            desktop.keyboard.press("Escape")
        elif dismiss == "outside":
            desktop.mouse.click(8, 450)
        else:
            dialog.get_by_role("button", name="Cancel", exact=True).click()
        expect(dialog.locator(".confirm-text")).to_be_visible()
        dialog.get_by_role("button", name="Keep editing").click()
        expect(dialog.locator("input[name=title]")).to_have_value("Unsaved")
    desktop.keyboard.press("Escape")
    discard_changes(desktop)

    # Ctrl+Enter creates; a parent sets and locks the project.
    open_create()
    parent = desktop.locator("dialog[open] select[name=parent]")
    expect(parent.locator('option[value="TM-6"]')).to_be_attached()
    parent.select_option("TM-6")
    expect(desktop.locator("dialog[open] select[name=project]")).to_be_disabled()
    expect(desktop.locator("dialog[open] select[name=project]")).to_have_value("TM")
    desktop.fill("dialog[open] input[name=title]", "Keyboard probe")
    with desktop.expect_request(lambda r: r.url.endswith("/api/items") and r.method == "POST") as info:
        desktop.keyboard.press("Control+Enter")
    assert json.loads(info.value.post_data)["parent"] == "TM-6"
    expect(dialog).to_have_count(0)


# ---- 16c. create more, the unsaved draft and link paste (TM-5) ----


def create_more(page):
    return page.locator("dialog[open] .dlg-foot").get_by_role("switch", name="Create more")


@pytest.mark.parametrize("expanded", [False, True], ids=["dialog", "expanded"])
def test_create_more_keeps_the_form_open_with_type_parent_and_project(rw, desktop, expanded):
    visit(desktop, rw, "/?view=drafts")
    dialog = desktop.locator("dialog[open]")
    desktop.click("#new")
    if expanded:
        expand_button(desktop).click()
    expect(create_more(desktop)).not_to_be_checked()
    # Turning the switch on is not a change to discard.
    create_more(desktop).check()
    desktop.keyboard.press("Escape")
    expect(dialog).to_have_count(0)

    desktop.click("#new")
    if expanded:
        expand_button(desktop).click()
    create_more(desktop).check()
    desktop.click("dialog[open] .pill:has-text('Bugfix')")
    desktop.select_option("dialog[open] select[name=project]", "RES")
    desktop.fill("dialog[open] input[name=title]", "More probe one")
    desktop.fill("dialog[open] textarea[name=body]", "First body")
    with desktop.expect_request(lambda r: r.url.endswith("/api/items") and r.method == "POST") as info:
        desktop.keyboard.press("Control+Enter")
    first = info.value.response().json()["id"]
    expect(row(desktop, first)).to_be_attached()
    expect(dialog).to_have_count(1)
    expect(dialog.locator("input[name=title]")).to_be_focused()
    # The toast shows above the modal backdrop, and its copy action can be clicked.
    _copied(desktop)
    toast_box = dialog.locator(".toasts")
    expect(toast_box).to_contain_text(f"{first} created as draft")
    toast_box.get_by_role("button", name=f"Copy /tm:plan {first}").click(timeout=2000)
    assert desktop.evaluate("window.copied") == [f"/tm:plan {first}"]
    expect(toast_box).to_contain_text("Copied command")
    assert create_values(desktop) == {"title": "", "body": "", "type": "bugfix", "parent": "", "project": "RES",
                                      "projectLocked": False}
    expect(create_more(desktop)).to_be_checked()
    assert ("expanded" in (dialog.get_attribute("class") or "")) == expanded

    # A second create with a parent keeps the parent and its project.
    parent = desktop.locator("dialog[open] select[name=parent]")
    expect(parent.locator('option[value="TM-6"]')).to_be_attached()
    parent.select_option("TM-6")
    desktop.fill("dialog[open] input[name=title]", "More probe two")
    with desktop.expect_request(lambda r: r.url.endswith("/api/items") and r.method == "POST") as info:
        desktop.keyboard.press("Control+Enter")
    sent = json.loads(info.value.post_data)
    assert (sent["title"], sent["type"], sent["parent"]) == ("More probe two", "bugfix", "TM-6")
    second = info.value.response().json()["id"]
    expect(dialog.locator(".toasts")).to_contain_text(f"{second} created as draft")
    expect(row(desktop, second)).to_be_attached()
    expect(dialog.locator("input[name=title]")).to_be_focused()
    assert create_values(desktop) == {"title": "", "body": "", "type": "bugfix", "parent": "TM-6", "project": "TM",
                                      "projectLocked": True}
    # The cleared form has no changes: Esc closes it without the discard question.
    desktop.keyboard.press("Escape")
    expect(dialog).to_have_count(0)

    # With the switch off, a create closes the dialog as before.
    desktop.click("#new")
    if expanded:
        expand_button(desktop).click()
    desktop.select_option("dialog[open] select[name=project]", "RES")
    desktop.fill("dialog[open] input[name=title]", "More probe three")
    with desktop.expect_request(lambda r: r.url.endswith("/api/items") and r.method == "POST"):
        desktop.keyboard.press("Control+Enter")
    expect(dialog).to_have_count(0)
    expect(desktop.locator("#toasts")).to_contain_text("created as draft")

    # A create in a new project selects that project: the next create is a plain create in it.
    desktop.click("#new")
    if expanded:
        expand_button(desktop).click()
    create_more(desktop).check()
    expect(desktop.locator("dialog[open] select[name=parent] optgroup").first).to_be_attached()
    desktop.select_option("dialog[open] select[name=project]", "__new")
    desktop.fill("dialog[open] input[name=new_project]", "NEWP")
    desktop.fill("dialog[open] input[name=title]", "More probe four")
    desktop.keyboard.press("Control+Enter")
    submit = dialog.locator(".dlg-foot button[type=submit]")
    expect(submit).to_have_text("Create project NEWP")
    with desktop.expect_request(lambda r: r.url.endswith("/api/items") and r.method == "POST") as info:
        desktop.keyboard.press("Control+Enter")
    assert info.value.response().json()["id"] == "NEWP-1"
    expect(dialog.locator(".toasts")).to_contain_text("NEWP-1 created as draft")
    expect(dialog.locator("input[name=title]")).to_be_focused()
    expect(submit).to_have_text("Create task")
    expect(dialog.locator("input[name=new_project]")).to_be_hidden()
    assert create_values(desktop)["project"] == "NEWP"
    desktop.fill("dialog[open] input[name=title]", "More probe five")
    with desktop.expect_request(lambda r: r.url.endswith("/api/items") and r.method == "POST") as info:
        desktop.keyboard.press("Control+Enter")
    assert info.value.response().json()["id"] == "NEWP-2"
    expect(dialog.locator(".confirm-text")).to_be_hidden()
    expect(submit).to_have_text("Create task")


def test_create_more_takes_a_fast_second_submit_while_the_list_refreshes(rw, desktop):
    visit(desktop, rw, "/?view=drafts")
    desktop.click("#new")
    create_more(desktop).check()
    desktop.select_option("dialog[open] select[name=project]", "RES")
    desktop.fill("dialog[open] input[name=title]", "Fast probe one")
    # A slow list refresh after the create keeps the dialog busy for 1.5s.
    desktop.evaluate("""() => { const fetch = window.fetch;
        window.fetch = async (url, ...rest) => {
          if (String(url).includes('/api/query')) await new Promise((done) => setTimeout(done, 1500));
          return fetch(url, ...rest);
        }; }""")
    with desktop.expect_request(lambda r: r.url.endswith("/api/items") and r.method == "POST"):
        desktop.keyboard.press("Control+Enter")
    # The next title typed at once and submitted at once is created, not dropped.
    desktop.fill("dialog[open] input[name=title]", "Fast probe two")
    with desktop.expect_request(lambda r: r.url.endswith("/api/items") and r.method == "POST", timeout=5000) as info:
        desktop.keyboard.press("Control+Enter")
    assert json.loads(info.value.post_data)["title"] == "Fast probe two"
    second = info.value.response().json()["id"]
    expect(desktop.locator("dialog[open] .toasts")).to_contain_text(f"{second} created as draft", timeout=5000)
    expect(row(desktop, second)).to_be_attached(timeout=5000)


def draft_offer(page):
    return page.locator("dialog[open] .draft-offer")


def stored_draft(page):
    return page.evaluate("() => sessionStorage.getItem('taskman.createDraft')")


def test_a_discarded_create_draft_is_offered_at_the_next_create_in_the_same_tab(rw, desktop):
    visit(desktop, rw, "/?view=drafts&project=TM")
    dialog = desktop.locator("dialog[open]")
    desktop.click("#new")
    expect(draft_offer(desktop)).to_be_hidden()
    # Keep editing stores nothing; a confirmed discard stores the title and description.
    desktop.fill("dialog[open] input[name=title]", "Draft probe")
    desktop.fill("dialog[open] textarea[name=body]", "Draft body\n\n- item")
    desktop.keyboard.press("Escape")
    dialog.get_by_role("button", name="Keep editing").click()
    assert stored_draft(desktop) is None
    desktop.keyboard.press("Escape")
    discard_changes(desktop)
    assert json.loads(stored_draft(desktop)) == {"title": "Draft probe", "body": "Draft body\n\n- item"}

    # The next create offers it; Restore fills title and description.
    desktop.click("#new")
    expect(draft_offer(desktop)).to_be_visible()
    expect(draft_offer(desktop)).to_contain_text("Draft probe")
    expect(dialog.locator("input[name=title]")).to_have_value("")
    draft_offer(desktop).get_by_role("button", name="Restore").click()
    expect(draft_offer(desktop)).to_be_hidden()
    expect(dialog.locator("input[name=title]")).to_have_value("Draft probe")
    expect(dialog.locator("textarea[name=body]")).to_have_value("Draft body\n\n- item")
    assert stored_draft(desktop) is None
    # Restored text is a change: closing asks first, and the discard stores it again.
    desktop.keyboard.press("Escape")
    expect(dialog.locator(".confirm-text")).to_be_visible()
    discard_changes(desktop)
    assert stored_draft(desktop) is not None

    # Typing first hides the offer, so Restore cannot replace the typed text; the draft stays kept.
    desktop.click("#new")
    expect(draft_offer(desktop)).to_be_visible()
    desktop.fill("dialog[open] input[name=title]", "New typed title")
    expect(draft_offer(desktop)).to_be_hidden()
    expect(dialog.locator("input[name=title]")).to_have_value("New typed title")
    assert json.loads(stored_draft(desktop)) == {"title": "Draft probe", "body": "Draft body\n\n- item"}
    desktop.fill("dialog[open] input[name=title]", "")
    desktop.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    desktop.click("#new")
    expect(draft_offer(desktop)).to_be_visible()
    desktop.fill("dialog[open] textarea[name=body]", "New typed body")
    expect(draft_offer(desktop)).to_be_hidden()
    desktop.fill("dialog[open] textarea[name=body]", "")
    desktop.keyboard.press("Escape")
    expect(dialog).to_have_count(0)

    # Another tab does not see the draft.
    other = desktop.context.new_page()
    visit(other, rw, "/?view=drafts&project=TM")
    other.click("#new")
    expect(other.locator("dialog[open] input[name=title]")).to_be_focused()
    expect(draft_offer(other)).to_be_hidden()
    other.close()

    # Dismiss clears the stored draft, and the next create offers nothing.
    desktop.click("#new")
    draft_offer(desktop).get_by_role("button", name="Dismiss").click()
    expect(draft_offer(desktop)).to_be_hidden()
    expect(dialog.locator("input[name=title]")).to_have_value("")
    assert stored_draft(desktop) is None
    desktop.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    desktop.click("#new")
    expect(draft_offer(desktop)).to_be_hidden()
    # A discard without text stores nothing.
    desktop.click("dialog[open] .pill:has-text('Epic')")
    desktop.keyboard.press("Escape")
    discard_changes(desktop)
    assert stored_draft(desktop) is None


def test_the_create_footer_fits_a_320px_screen_during_the_new_project_question(rw, chromium):
    context, page = _page(chromium, {**MOBILE, "viewport": {"width": 320, "height": 800}})
    visit(page, rw, "/?view=drafts")
    page.click("#new-m")
    # The parent list loads late and runs sync(); wait for it so it cannot reset the confirm label.
    expect(page.locator("dialog[open] select[name=parent] optgroup").first).to_be_attached()
    page.select_option("dialog[open] select[name=project]", "__new")
    page.fill("dialog[open] input[name=new_project]", "ABCDEFGHIJ")
    page.fill("dialog[open] input[name=title]", "Narrow probe")
    foot = page.locator("dialog[open] .dlg-foot")
    foot.locator("button[type=submit]").click()
    expect(foot.locator("button[type=submit]")).to_have_text("Create project ABCDEFGHIJ")
    dialog_box = page.locator("dialog[open]").bounding_box()
    for control in [foot.locator(".create-more"), foot.get_by_role("button", name="Cancel"), foot.locator("button[type=submit]")]:
        b = control.bounding_box()
        assert dialog_box["x"] <= b["x"] and b["x"] + b["width"] <= dialog_box["x"] + dialog_box["width"], b
    create_more(page).check()
    # The toast of a Create more create leaves the submit button free for the next item, also in the
    # expanded form, whose footer is at the bottom of the screen.
    expand_button(page).click()
    submit = foot.locator("button[type=submit]")
    submit.click()
    expect(page.locator("dialog[open] .toasts")).to_contain_text("ABCDEFGHIJ-1 created as draft")
    page.fill("dialog[open] input[name=title]", "Narrow probe two")
    with page.expect_request(lambda r: r.url.endswith("/api/items") and r.method == "POST") as info:
        submit.click(timeout=1000)
    assert info.value.response().json()["id"] == "ABCDEFGHIJ-2"
    context.close()


def paste(page, selector, text, start, end):
    """Paste ``text`` over the range; returns False when the page replaced the browser's paste."""
    return page.evaluate("""([selector, text, start, end]) => {
        const field = document.querySelector(selector);
        field.focus();
        field.setSelectionRange(start, end);
        const data = new DataTransfer();
        data.setData('text/plain', text);
        return field.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
    }""", [selector, text, start, end])


@pytest.mark.parametrize("editor", ["create", "item"])
def test_pasting_a_url_over_selected_text_makes_a_markdown_link(rw, desktop, editor):
    if editor == "create":
        visit(desktop, rw, "/?view=drafts&project=TM")
        desktop.click("#new")
        field = "dialog[open] textarea[name=body]"
    else:
        visit(desktop, rw, "/?item=RES-5")
        expect(detail_key(desktop)).to_have_text("RES-5")
        desktop.click("#preview .description p")
        field = "#description-field"
    text = "See the docs"
    desktop.fill(field, text)
    # No selection, other text, two URLs or another scheme: the browser's paste runs.
    for clip_text, start, end in [("https://example.com/a", 4, 4), ("plain words", 8, 12),
                                  ("https://a.example https://b.example", 8, 12), ("ftp://example.com/a", 8, 12),
                                  ("javascript:alert(1)", 8, 12)]:
        assert paste(desktop, field, clip_text, start, end) is True
        expect(desktop.locator(field)).to_have_value(text)
    assert paste(desktop, field, " https://example.com/a?b=1 \n", 8, 12) is False
    expect(desktop.locator(field)).to_have_value("See the [docs](https://example.com/a?b=1)")
    desktop.keyboard.press("ControlOrMeta+z")
    expect(desktop.locator(field)).to_have_value(text)
    desktop.keyboard.press("ControlOrMeta+Shift+z")
    expect(desktop.locator(field)).to_have_value("See the [docs](https://example.com/a?b=1)")
    if editor == "item":
        # The paste is a change: leaving the field saves it.
        desktop.click("#preview .meta")
        eventually(lambda: rw.api("/api/show/RES-5")["body"] == "See the [docs](https://example.com/a?b=1)")
        expect(desktop.locator('#preview .description a[href="https://example.com/a?b=1"]')).to_have_text("docs")


# ---- 17. bugfix type ----


def test_bugfix_is_created_filtered_and_takes_no_sub_items(rw, desktop):
    visit(desktop, rw, "/?view=drafts&project=TM")
    desktop.click("#new")
    pills = desktop.eval_on_selector_all("dialog[open] .pill", "ps => ps.map(p => p.textContent)")
    assert pills == ["Task", "Bugfix", "Feature", "Epic"]
    desktop.fill("dialog[open] input[name=title]", "Fix the crash on save")
    desktop.click("dialog[open] .pill:has-text('Bugfix')")
    expect(desktop.locator("dialog[open] button[type=submit]")).to_have_text("Create bugfix")
    with desktop.expect_request(lambda r: r.url.endswith("/api/items") and r.method == "POST") as info:
        desktop.click("dialog[open] button[type=submit]")
    assert json.loads(info.value.post_data)["type"] == "bugfix"
    key = info.value.response().json()["id"]
    expect(row(desktop, key).locator(".type-icon.type-bugfix")).to_have_attribute("title", "Bugfix")

    desktop.click("[data-facet=type]")
    desktop.click(".popover label:has-text('Bugfix')")
    expect(desktop.locator("#applied")).to_contain_text("Type is Bugfix")
    expect(desktop.locator("#rows .row:not(.context)")).to_have_count(1)
    assert row_ids(desktop, context=False) == [key]
    desktop.keyboard.press("Escape")

    visit(desktop, rw, f"/?view=drafts&item={key}")
    expect(detail_key(desktop)).to_have_text(key)
    expect(desktop.locator("#add-sub-item")).to_have_count(0)
    expect(desktop.locator("#more-actions")).to_be_visible()  # a draft: the menu has Delete draft
    expect(comment_box(desktop)).to_be_visible()


# ---- 18. account menu and Tokens page ----
# These tests run the server in this process, so they can read its database.


def _sign_in_with_token(page, server, path):
    """Open ``path`` without a session; the sign-in form takes the server's token and returns to ``path``."""
    page.goto(f"{server.url}{path}")
    page.fill("input[name=token]", server.token)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(f"{server.url}{'/?view=all' if path == '/' else path}")


def _status(server, token: str) -> int:
    request = urllib.request.Request(f"{server.url}/api/v1/whoami", headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


@pytest.fixture
def token_server(sqlite_db):
    from tests.conftest import RunningServer

    server = RunningServer(sqlite_db)
    yield server
    server.stop()


def _token_row(page, name):
    return page.locator("#tokens-page tbody tr", has=page.locator("td", has_text=name))


@pytest.mark.parametrize("viewport", ["desktop", "mobile"])
def test_the_account_menu_shows_the_person_tokens_and_sign_out(chromium, token_server, viewport):
    from taskman.storage.accounts import list_tokens

    context, page = _page(chromium, DESKTOP if viewport == "desktop" else MOBILE)
    try:
        _sign_in_with_token(page, token_server, "/")
        account = page.locator("#account" if viewport == "desktop" else "#account-m")
        expect(account).to_be_visible()
        expect(page.locator("#account" if viewport == "mobile" else "#account-m")).to_be_hidden()
        if viewport == "desktop":
            expect(account).to_contain_text("Vlad")
        account.click()
        menu = page.get_by_role("menu", name="Account")
        expect(menu).to_contain_text("Signed in as Vlad")
        expect(menu.get_by_role("menuitem")).to_have_text(["Tokens", "Sign out"])
        menu.get_by_role("menuitem", name="Tokens").click()
        expect(page).to_have_url(f"{token_server.url}/tokens")
        expect(page.locator("#view-title")).to_have_text("Tokens")
        expect(page.locator("#tokens-page table")).to_be_visible()
        page.click("#back-to-list")
        expect(page).to_have_url(f"{token_server.url}/?view=all")
        account.click()
        page.get_by_role("menu", name="Account").get_by_role("menuitem", name="Tokens").click()
        expect(page).to_have_url(f"{token_server.url}/tokens")
        account.click()
        page.get_by_role("menu", name="Account").get_by_role("menuitem", name="Sign out").click()
        expect(page.get_by_role("heading", name="Signed out")).to_be_visible()
        sessions = [row for row in list_tokens(token_server.store) if row["kind"] == "browser_session"]
        assert len(sessions) == 1 and sessions[0]["revoked_at"]
        page.goto(f"{token_server.url}/tokens")
        expect(page.locator("input[name=token]")).to_be_visible()
        assert not page.errors
    finally:
        context.close()


def test_the_tokens_page_lists_only_your_tokens_and_marks_this_browser(chromium, token_server):
    from taskman.storage.accounts import create_token

    _, laptop = create_token(token_server.store, "Vlad", "laptop", kind="machine_login")
    _, other = create_token(token_server.store, "Ada", "build-vm", days=90)
    context, page = _page(chromium, DESKTOP)
    try:
        _sign_in_with_token(page, token_server, "/tokens")
        rows = page.locator("#tokens-page tbody tr")
        expect(rows).to_have_count(3)
        expect(page.locator("#tokens-page thead th")).to_have_text(
            ["Name", "Kind", "Created", "Last used", "Expires", "Revoked", ""])
        expect(_token_row(page, "laptop").locator("td").nth(1)).to_have_text("Machine login")
        expect(_token_row(page, "laptop").locator("td").nth(3)).to_have_text("never")
        expect(_token_row(page, "laptop").locator("td").nth(4)).to_have_text("never")
        session = _token_row(page, "This browser")
        expect(session.locator("td").nth(0)).to_have_text("browserThis browser")
        expect(session.locator("td").nth(1)).to_have_text("Browser session")
        expect(rows.nth(0).locator("td").nth(1)).to_have_text("Personal access token")
        content = page.content()
        for secret in (token_server.token, laptop, other, "build-vm", "Ada"):
            assert secret not in content
        # The view of a sidebar entry opens the list.
        page.locator('#view-nav [data-view="done"]').click()
        expect(page).to_have_url(f"{token_server.url}/?view=done")
        assert not page.errors
    finally:
        context.close()


def test_a_new_token_shows_its_value_one_time_with_a_copy_button(chromium, token_server):
    from datetime import datetime, timedelta

    from taskman.storage.accounts import list_tokens

    context, page = _page(chromium, DESKTOP)
    try:
        _sign_in_with_token(page, token_server, "/tokens")
        _copied(page)
        page.click("#new-token")
        dialog = page.locator("dialog[open]")
        dialog.locator("input[name=name]").fill("ci runner")
        dialog.get_by_role("button", name="Create token").click()
        value = page.locator("#new-token-value")
        expect(value).to_have_text(re.compile(r"^tmn_"))
        token = value.inner_text()
        expect(page.locator("dialog[open]")).to_contain_text("taskman auth login --with-token")
        page.locator("#copy-token").click()
        expect(page.locator("dialog[open]")).to_contain_text("Copied the token")
        assert page.evaluate("window.copied") == [token]
        assert _status(token_server, token) == 200
        row = list_tokens(token_server.store, "Vlad")[-1]
        assert (row["label"], row["kind"]) == ("ci runner", "personal_access_token")
        life = datetime.fromisoformat(row["expires_at"]) - datetime.fromisoformat(row["created_at"])
        assert life == timedelta(days=90)
        page.locator("dialog[open]").get_by_role("button", name="Done").click()
        # The dialog, and the value in it, leave the page when it closes.
        expect(page.locator("#new-token-value")).to_have_count(0)
        expect(_token_row(page, "ci runner")).to_be_visible()
        assert token not in page.content()
        page.reload()
        expect(_token_row(page, "ci runner")).to_be_visible()
        assert token not in page.content()
        assert not page.errors
    finally:
        context.close()


def test_a_name_of_1_to_60_characters_is_needed_for_a_new_token(chromium, token_server):
    from taskman.storage.accounts import list_tokens

    context, page = _page(chromium, DESKTOP)
    try:
        _sign_in_with_token(page, token_server, "/tokens")
        page.click("#new-token")
        page.locator("dialog[open]").get_by_role("button", name="Create token").click()
        expect(page.locator("dialog[open] .dlg-error")).to_have_text("Enter a name of 1–60 characters")
        assert [row["kind"] for row in list_tokens(token_server.store, "Vlad")] == [
            "personal_access_token", "browser_session"]
    finally:
        context.close()


def test_revoke_works_more_than_ten_minutes_after_the_sign_in(chromium, token_server):
    from taskman.storage.accounts import create_token

    _, laptop = create_token(token_server.store, "Vlad", "laptop", kind="machine_login")
    context, page = _page(chromium, DESKTOP)
    try:
        page.clock.install()
        _sign_in_with_token(page, token_server, "/tokens")
        page.clock.fast_forward("11:00")
        _token_row(page, "laptop").get_by_role("button", name="Revoke laptop").click()
        page.locator("dialog[open]").get_by_role("button", name="Revoke").click()
        expect(_token_row(page, "laptop").get_by_role("button")).to_have_count(0)
        expect(_token_row(page, "laptop").locator("td").nth(5)).not_to_have_text("—")
        assert _status(token_server, laptop) == 401
        # The token of this browser session: revoking it signs the browser out.
        _token_row(page, "This browser").get_by_role("button", name="Revoke browser").click()
        expect(page.locator("dialog[open]")).to_contain_text("signs this browser out")
        page.locator("dialog[open]").get_by_role("button", name="Revoke").click()
        expect(page.get_by_role("heading", name="Signed out")).to_be_visible()
        page.goto(f"{token_server.url}/tokens")
        expect(page.locator("input[name=token]")).to_be_visible()
        assert _status(token_server, token_server.token) == 200
        assert not page.errors
    finally:
        context.close()


def test_the_tokens_page_signs_in_with_google_and_returns(chromium, sqlite_db):
    """On a server with Google sign-in, /auth/token and /tokens go through Google and back to the Tokens page."""
    import threading
    from dataclasses import replace
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from taskman.login import Logins
    from taskman.server import make_server
    from taskman.storage.sql_store import open_sql_store
    from tests.test_login import PROVIDER, FakeGoogle, settings

    google = FakeGoogle()
    # Google returns to the public address, so the server listens on the port of that address.
    base = f"http://127.0.0.1:{_free_port()}"

    class SignIn(BaseHTTPRequestHandler):
        """The sign-in page of the fake Google: it signs the person in at once and returns to the server."""

        def do_GET(self) -> None:  # noqa: N802
            query = google.sign_in(base_google + self.path)
            self.send_response(302)
            self.send_header("Location", f"{base}/auth/callback?" + "&".join(f"{k}={v}" for k, v in query.items()))
            self.end_headers()

        def log_message(self, *args) -> None:
            return

    fake = ThreadingHTTPServer(("127.0.0.1", 0), SignIn)
    base_google = f"http://127.0.0.1:{fake.server_port}"
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    store = open_sql_store(sqlite_db, actor="server")
    login = settings(base, provider=replace(PROVIDER, authorize_url=f"{base_google}/auth"))
    http = make_server("127.0.0.1", int(base.rsplit(":", 1)[1]), store, log=False,
                       logins=Logins(store, login, google.post_form))
    threading.Thread(target=http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    context, page = _page(chromium, DESKTOP)
    try:
        page.goto(f"{base}/auth/token")
        expect(page).to_have_url(f"{base}/tokens")
        expect(page.locator("#tokens-page table")).to_be_visible()
        expect(page.locator("#account")).to_contain_text("ada@example.com")
        expect(_token_row(page, "This browser").locator("td").nth(1)).to_have_text("Browser session")
        assert not page.errors
    finally:
        context.close()
        for running in (http, fake):
            running.shutdown()
            running.server_close()
        store.close()


def test_the_server_hosts_the_page_behind_a_token_sign_in(chromium, sqlite_db):
    """Copy link opens the item on the server; the browser signs in with a token, works and signs out."""
    from taskman.storage.accounts import list_tokens, revoke_token
    from tests.conftest import RunningServer

    server = RunningServer(sqlite_db)
    context, page = _page(chromium, DESKTOP)
    try:
        messages: list[str] = []
        page.on("console", lambda message: messages.append(message.text))
        with server.store.lock():
            server.store.actor = "Vlad"
            key = lifecycle.create(server.store, "Hosted item", "task", None, None, project="TM").id
        page.goto(f"{server.url}/items/{key}")
        page.fill("input[name=token]", server.token)
        page.get_by_role("button", name="Sign in").click()
        expect(page.locator("#preview")).to_contain_text("Hosted item")
        expect(page.locator("#account")).to_be_visible()
        # An ended session shows a message and keeps the page, so no open editor loses its text.
        browser_token = next(row["id"] for row in list_tokens(server.store) if row["label"] == "browser")
        revoke_token(server.store, browser_token)
        expect(page.locator("#message")).to_contain_text("Reload the page to sign in again", timeout=15000)
        page.reload()
        page.fill("input[name=token]", server.token)
        page.get_by_role("button", name="Sign in").click()
        expect(page.locator("#preview")).to_contain_text("Hosted item")
        # Phones see the account menu in the bar below the top bar, with the list; the sidebar is hidden there.
        page.keyboard.press("Escape")
        page.set_viewport_size(MOBILE["viewport"])
        expect(page.locator("#account-m")).to_be_visible()
        page.set_viewport_size(DESKTOP["viewport"])
        # Sign out removes a kept create draft, so the next person on this tab is not offered it.
        page.click("#new")
        page.fill("dialog[open] input[name=title]", "Private draft")
        page.keyboard.press("Escape")
        discard_changes(page)
        assert stored_draft(page) is not None
        page.click("#account")
        page.get_by_role("menuitem", name="Sign out").click()
        expect(page.get_by_role("heading", name="Signed out")).to_be_visible()
        assert stored_draft(page) is None
        page.goto(f"{server.url}/")
        expect(page.locator("input[name=token]")).to_be_visible()
        assert not page.errors
        assert not [text for text in messages if "Content Security Policy" in text]
    finally:
        context.close()
        server.stop()


# ---- 19. Admin page ----


@pytest.fixture
def admin_server(sqlite_db, monkeypatch):
    """A server whose administrator is Vlad. Ada, who is no administrator, has a token."""
    from taskman.storage.accounts import create_token
    from tests.conftest import RunningServer

    monkeypatch.setenv("TASKMAN_ADMINS", "vlad")
    server = RunningServer(sqlite_db)
    server.ada_id, server.ada = create_token(server.store, "Ada", "build-vm", days=90)
    yield server
    server.stop()


def _admin_row(page, text):
    return page.locator("#tokens-page tbody tr", has=page.locator("td", has_text=text))


@pytest.mark.parametrize("viewport", ["desktop", "mobile"])
def test_an_administrator_opens_the_admin_page_from_the_account_menu(chromium, admin_server, viewport):
    context, page = _page(chromium, DESKTOP if viewport == "desktop" else MOBILE)
    try:
        _sign_in_with_token(page, admin_server, "/")
        page.locator("#account" if viewport == "desktop" else "#account-m").click()
        menu = page.get_by_role("menu", name="Account")
        expect(menu.get_by_role("menuitem")).to_have_text(["Tokens", "Admin", "Sign out"])
        menu.get_by_role("menuitem", name="Admin").click()
        expect(page).to_have_url(f"{admin_server.url}/admin")
        expect(page.locator("#view-title")).to_have_text("Admin")
        expect(page.locator("#tokens-page thead th")).to_have_text(
            ["Person", "Name", "Kind", "Created", "Last used", "Expires", "Revoked", ""])
        expect(_admin_row(page, "build-vm").locator("td").nth(0)).to_have_text("Ada")
        expect(_admin_row(page, "This browser").locator("td").nth(0)).to_have_text("Vlad")
        content = page.content()
        for secret in (admin_server.token, admin_server.ada):
            assert secret not in content
        assert not page.errors
    finally:
        context.close()


def test_an_administrator_issues_a_token_and_sees_it_one_time(chromium, admin_server):
    from datetime import datetime, timedelta

    from taskman.storage.accounts import list_tokens

    context, page = _page(chromium, DESKTOP)
    try:
        _sign_in_with_token(page, admin_server, "/admin")
        _copied(page)
        page.click("#issue-token")
        dialog = page.locator("dialog[open]")
        dialog.get_by_role("button", name="Issue token").click()
        expect(dialog.locator(".dlg-error")).to_have_text("Enter a person name of 1–60 characters")
        dialog.locator("input[name=person]").fill("ben@example.com")
        dialog.locator("input[name=label]").fill("ci")
        dialog.get_by_role("button", name="Issue token").click()
        value = page.locator("#new-token-value")
        expect(value).to_have_text(re.compile(r"^tmn_"))
        token = value.inner_text()
        expect(page.locator("dialog[open]")).to_contain_text("Copy the token for ben@example.com")
        expect(page.locator("dialog[open]")).to_contain_text("Taskman does not show it again")
        page.locator("#copy-token").click()
        assert page.evaluate("window.copied") == [token]
        assert _status(admin_server, token) == 200
        row = list_tokens(admin_server.store, "ben@example.com")[-1]
        assert (row["label"], row["kind"]) == ("ci", "personal_access_token")
        assert datetime.fromisoformat(row["expires_at"]) - datetime.fromisoformat(row["created_at"]) == timedelta(days=90)
        page.locator("dialog[open]").get_by_role("button", name="Done").click()
        expect(page.locator("#new-token-value")).to_have_count(0)
        expect(_admin_row(page, "ben@example.com")).to_be_visible()
        page.reload()
        expect(_admin_row(page, "ben@example.com")).to_be_visible()
        assert token not in page.content()
        assert not page.errors
    finally:
        context.close()


def test_an_administrator_revokes_the_token_of_another_person(chromium, admin_server):
    context, page = _page(chromium, DESKTOP)
    try:
        _sign_in_with_token(page, admin_server, "/admin")
        _admin_row(page, "build-vm").get_by_role("button", name="Revoke build-vm of Ada").click()
        page.locator("dialog[open]").get_by_role("button", name="Revoke").click()
        expect(_admin_row(page, "build-vm").get_by_role("button")).to_have_count(0)
        expect(_admin_row(page, "build-vm").locator("td").nth(6)).not_to_have_text("—")
        assert _status(admin_server, admin_server.ada) == 401
        assert _status(admin_server, admin_server.token) == 200
        assert not page.errors
    finally:
        context.close()


def test_a_person_who_is_no_administrator_sees_no_admin_link_and_no_data(chromium, admin_server):
    context, page = _page(chromium, DESKTOP)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    try:
        page.goto(f"{admin_server.url}/admin")
        page.fill("input[name=token]", admin_server.ada)
        page.get_by_role("button", name="Sign in").click()
        expect(page).to_have_url(f"{admin_server.url}/admin")
        expect(page.locator("#admin-only")).to_have_text(re.compile("The Admin page is for administrators"))
        expect(page.locator("#tokens-page table")).to_have_count(0)
        assert "Vlad" not in page.locator("#tokens-page").inner_text()
        assert not [url for url in requests if "/api/admin/" in url]
        page.click("#account")
        expect(page.get_by_role("menu", name="Account").get_by_role("menuitem")).to_have_text(["Tokens", "Sign out"])
        assert not page.errors
    finally:
        context.close()


# ---- timeline: comments, not audit detail (TM-7) ----


def test_the_timeline_opens_on_comments_and_history_holds_the_field_changes(rw, desktop, tmp_path):
    key = rw.api("/api/items", {"title": "Timeline of comments", "type": "task", "project": "TM"})["id"]
    agent = agent_store(tmp_path)
    ready.finalize(agent, key)  # a review at revision 1, then field changes
    lifecycle.assign(agent, key, "Codex")
    lifecycle.record(agent, key, "verification", "Codex", "Old check.", "pass")
    lifecycle.record(agent, key, "summary", "Codex", "Old summary.")
    lifecycle.record(agent, key, "decision", "Codex", "Split the parser.")  # starts the next revision
    lifecycle.record(agent, key, "summary", "Codex", "Current summary.")
    lifecycle.record(agent, key, "handoff", "Codex", "Next: the writer.")
    agent.close()
    shown = rw.api(f"/api/show/{key}")
    journal, current = shown["frontmatter"]["journal"], shown["frontmatter"]["revision"]
    assert current > 1 and len(shown["activity"]) >= 2

    visit(desktop, rw, f"/?item={key}")
    expect(detail_key(desktop)).to_have_text(key)
    timeline = desktop.locator("#preview .timeline")
    # The filters, and Comments by default: every comment and no field change.
    chips = desktop.locator("#preview .tl-filters button")
    expect(chips).to_have_text(["Comments", "Evidence", "Decisions", "Handoffs", "History"])
    expect(timeline_filter(desktop, "Comments")).to_have_attribute("aria-pressed", "true")
    expect(timeline.locator("article.entry")).to_have_count(len(journal))
    expect(timeline.locator(".entry.change")).to_have_count(0)

    # Outside History: no revision tag, no "Earlier rev" and no divider.
    counts = {"Comments": len(journal), "Evidence": 4, "Decisions": 1, "Handoffs": 1}
    for label, count in counts.items():
        timeline_filter(desktop, label).click()
        expect(timeline.locator("article.entry")).to_have_count(count)
        expect(timeline.locator(".divider, .entry.change")).to_have_count(0)
        heads = timeline.locator(".entry-head").all_inner_texts()
        assert not any(re.search(r"rev \d+|Earlier rev", head) for head in heads), (label, heads)

    # Out of date: a review, summary or verification of an earlier revision, with that revision in its tooltip.
    timeline_filter(desktop, "Comments").click()
    for entry in journal:
        article = timeline.locator(f'article.entry[data-kind="{entry["kind"]}"]', has_text=entry["text"].splitlines()[0])
        stale = article.locator(".stale")
        if entry["kind"] in ("review", "summary", "verification") and entry["revision"] < current:
            expect(stale).to_have_text("Out of date")
            expect(stale).to_have_attribute("title", re.compile(f"revision {entry['revision']}\\b"))
        else:
            expect(stale).to_have_count(0)

    # History: each field change and each revision divider, newest first, and no comment.
    timeline_filter(desktop, "History").click()
    revisions = [e["revision"] for e in sorted(journal, key=lambda e: e["at"])]
    starts = sum(1 for a, b in zip(revisions, revisions[1:]) if b > a)
    assert starts >= 1
    expect(timeline.locator(".entry.change")).to_have_count(len(shown["activity"]))
    expect(timeline.locator(".divider")).to_have_count(starts)
    expect(timeline.locator("article.entry")).to_have_count(0)
    times = timeline.locator(".entry.change time").evaluate_all("ts => ts.map(t => t.getAttribute('datetime'))")
    assert times == sorted(times, reverse=True)


# The rendered lines of text in an element, relative to its top: a fragment that overlaps a line is on it.
TEXT_LINES = """el => {
    const top = el.getBoundingClientRect().top, rects = [], range = document.createRange();
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
        if (!n.textContent.trim()) continue;
        range.selectNodeContents(n);
        for (const r of range.getClientRects()) if (r.height) rects.push([r.top - top, r.bottom - top]);
    }
    return { height: el.clientHeight, full: el.scrollHeight, rects: rects.sort((a, b) => a[0] - b[0]) };
}"""


def shown_lines(body):
    """The number of lines of ``body`` that show whole. A line that shows in part fails the test."""
    box = body.evaluate(TEXT_LINES)
    lines = []
    for top, bottom in box["rects"]:
        if lines and top < lines[-1][1] - 2:
            lines[-1][1] = max(lines[-1][1], bottom)
        else:
            lines.append([top, bottom])
    cut = [line for line in lines if line[0] < box["height"] < line[1]]
    assert not cut, (box["height"], cut)
    return sum(1 for _, bottom in lines if bottom <= box["height"]), len(lines)


def test_a_long_comment_collapses_to_four_lines_and_comment_text_renders_as_markdown(rw, desktop, tmp_path):
    key = rw.api("/api/items", {"title": "Long comments", "type": "task", "project": "TM"})["id"]
    agent = agent_store(tmp_path)
    ready.finalize(agent, key)
    texts = {
        "list": "\n".join(f"- List entry {n}" for n in range(1, 11)),
        "paragraph": "Wrapped paragraph " + "of many words " * 120,
        "four": "Four lines in all.\n\n- first\n- second\n- third",
        "five": "Five lines in all.\n\n- alpha\n- beta\n- gamma\n- delta",
        "code": "Code comes fifth.\n\n- one\n- two\n- three\n\n```\nprint('fifth')\n```",
        "short": "Short note.",
        "markdown": "Steps:\n\n- **bold step**\n- read [the docs](https://example.com/docs)",
        "html": "Raw <script>window.pwned = 1</script> and <img src=x onerror=\"window.pwned = 2\">",
    }
    for text in texts.values():
        lifecycle.record(agent, key, "handoff", "Codex", text)

    # A window error, such as a ResizeObserver loop, fails the test.
    desktop.add_init_script("window.errors = []; addEventListener('error', (e) => window.errors.push(String(e.message)));")
    visit(desktop, rw, f"/?item={key}")
    expect(detail_key(desktop)).to_have_text(key)
    shown = {"list": "List entry 10", "paragraph": "Wrapped paragraph", "four": "Four lines", "five": "Five lines",
             "code": "Code comes fifth", "short": "Short note.", "markdown": "Steps:", "html": "Raw <script>"}
    entry = lambda name: desktop.locator("#preview .timeline article.entry", has_text=shown[name])  # noqa: E731

    # A redraw paints a collapsed comment clamped in its first frame: the height read at the start of each
    # frame after a filter change is the height that the frame before painted.
    clamped = entry("list").locator(".entry-text").evaluate("b => b.getBoundingClientRect().height")
    frames = desktop.evaluate("""async () => {
        document.querySelector('#preview .tl-filters button[data-filter="handoffs"]').click();
        const heights = [];
        for (let i = 0; i < 4; i++) {
            await new Promise((resolve) => requestAnimationFrame(resolve));
            const entry = [...document.querySelectorAll('#preview .timeline article.entry')]
                .find((e) => e.textContent.includes('List entry 10'));
            heights.push(entry.querySelector('.entry-text').getBoundingClientRect().height);
        }
        return heights;
    }""")
    assert frames[1:] == [clamped] * 3, (clamped, frames)
    timeline_filter(desktop, "Comments").click()

    for name in ("list", "paragraph", "five", "code"):
        body, more = entry(name).locator(".entry-text"), entry(name).locator("button.more")
        expect(more).to_be_visible()  # the control shows once the comment is measured
        expect(more).to_have_text("Show more")
        expect(more).to_have_attribute("aria-expanded", "false")
        whole, total = shown_lines(body)
        assert (whole, total > 4) == (4, True), (name, whole, total)
        if name == "code":  # no band of the code block background shows below the fourth line
            assert body.evaluate("b => b.querySelector('pre').getBoundingClientRect().top >= b.getBoundingClientRect().bottom")
        if name == "list":
            inside = body.evaluate("""b => { const box = b.getBoundingClientRect();
                return [...b.querySelectorAll('li')].filter((li) => { const r = li.getBoundingClientRect();
                    return r.top >= box.top && r.bottom <= box.bottom; }).length; }""")
            assert inside == 4
        more.click()
        expect(more).to_have_text("Show less")
        expect(more).to_have_attribute("aria-expanded", "true")
        assert shown_lines(body) == (total, total), name
        more.click()
        expect(more).to_have_text("Show more")
        assert shown_lines(body) == (4, total), name
    for name in ("four", "short"):
        expect(entry(name).locator("button.more")).to_be_hidden()
        assert shown_lines(entry(name).locator(".entry-text"))[0] == len(texts[name].split("\n")) - texts[name].count("\n\n")

    # An expanded comment stays expanded when the filter changes and when a poll redraws the item.
    entry("list").locator("button.more").click()
    expect(entry("list").locator("button.more")).to_have_text("Show less")
    timeline_filter(desktop, "Handoffs").click()
    timeline_filter(desktop, "Comments").click()
    expect(entry("list").locator("button.more")).to_have_text("Show less")
    lifecycle.record(agent, key, "handoff", "Codex", "Recorded while the page is open.")
    agent.close()
    desktop.evaluate("() => document.activeElement.blur()")  # a focused panel waits for the reader before it redraws
    expect(desktop.locator("#preview .timeline")).to_contain_text("Recorded while the page is open.", timeout=15000)
    expect(entry("list").locator("button.more")).to_have_text("Show less")
    assert shown_lines(entry("list").locator(".entry-text"))[0] == 10
    assert desktop.evaluate("() => window.errors") == []

    formatted = entry("markdown").locator(".entry-text")
    expect(formatted.locator("ul > li")).to_have_count(2)
    expect(formatted.locator("li strong")).to_have_text("bold step")
    expect(formatted.locator("a")).to_have_attribute("href", "https://example.com/docs")
    expect(formatted.locator("a")).to_have_text("the docs")

    raw = entry("html").locator(".entry-text")
    expect(raw).to_contain_text("<script>window.pwned = 1</script>")
    expect(raw).to_contain_text("<img src=x onerror=")
    assert desktop.locator("#preview .timeline script, #preview .timeline img").count() == 0
    assert desktop.evaluate("() => window.pwned") is None


# ---- New project from the sidebar (TM-19) ----


def new_project_dialog(page):
    return page.locator("dialog[open]", has=page.get_by_role("heading", name="New project"))


def open_new_project(page):
    """Open the dialog from the sidebar "+", or below 720px from the last option of the project select."""
    if page.viewport_size["width"] < 720:
        page.locator("#project-select").select_option("__new")
    else:
        page.get_by_role("button", name="New project", exact=True).click()
    dialog = new_project_dialog(page)
    expect(dialog).to_be_visible()
    return dialog


def test_the_projects_heading_has_a_new_project_button(ro, desktop):
    visit(desktop, ro)
    button = desktop.locator(".sidebar .nav-title #new-project")
    expect(button).to_be_visible()
    expect(button).to_have_accessible_name("New project")
    expect(button).to_have_attribute("title", "New project")
    # In the Tab order after the heading and before the first project entry.
    order = desktop.eval_on_selector_all(
        "#new-project, #project-nav button", "nodes => nodes.map((n) => n.id || n.dataset.project)")
    assert order[0] == "new-project" and order[1] == ""
    dialog = open_new_project(desktop)
    expect(dialog.get_by_label("Name", exact=True)).to_be_focused()
    expect(dialog.get_by_label("Key", exact=True)).to_have_attribute("aria-describedby", "new-project-key-help")
    expect(dialog.locator("#new-project-key-help")).to_have_text(
        "Starts every item key, for example KEY-1. You cannot change it later.")

    # Esc with empty fields closes; Cancel returns the focus to "+".
    desktop.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    dialog = open_new_project(desktop)
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_have_count(0)
    expect(desktop.locator("#new-project")).to_be_focused()

    # Typed text asks first.
    dialog = open_new_project(desktop)
    dialog.get_by_label("Name", exact=True).fill("Ops")
    desktop.keyboard.press("Escape")
    expect(dialog.get_by_text("Discard changes?")).to_be_visible()
    discard_changes(desktop)
    expect(desktop.locator("#new-project")).to_be_focused()
    assert [p["key"] for p in ro.api("/api/query", {})["projects"]] == ["TM", "RES", "DIV"]


@pytest.mark.parametrize("viewport", ["desktop", "mobile"])
def test_the_name_suggests_a_key_until_the_person_types_one(chromium, ro, request, viewport):
    page = request.getfixturevalue(viewport)
    visit(page, ro)
    dialog = open_new_project(page)
    name, key = dialog.get_by_label("Name", exact=True), dialog.get_by_label("Key", exact=True)
    examples = {"Reservoir Ops": "RO", "Taskman": "TAS", "ops-tools api": "OTA", "R&D": "RD", "Q4 Roadmap": "QR",
                "2026 Plan": "PLA", "X": "", "Проект": ""}
    for text, suggested in examples.items():
        name.fill(text)
        expect(key).to_have_value(suggested)
    key.fill("")
    key.press_sequentially("ZZ")
    name.fill("Reservoir Ops")
    expect(key).to_have_value("ZZ")

    # The key field takes capitals without spaces, and at most 10 characters.
    key.fill("")
    key.press_sequentially("a1")
    expect(key).to_have_value("A1")
    key.press_sequentially("b c")
    expect(key).to_have_value("A1BC")
    key.fill("")
    key.press_sequentially("ABCDEFGHIJK")
    expect(key).to_have_value("ABCDEFGHIJ")

    # A lowercase letter or a space typed in the middle keeps the caret after it.
    key.fill("AC")
    key.press("ArrowLeft")
    key.press_sequentially("b")
    expect(key).to_have_value("ABC")
    assert key.evaluate("(el) => [el.selectionStart, el.selectionEnd]") == [2, 2]
    key.press_sequentially(" d")
    expect(key).to_have_value("ABDC")
    assert key.evaluate("(el) => [el.selectionStart, el.selectionEnd]") == [3, 3]


@pytest.mark.parametrize("viewport", ["desktop", "mobile"])
def test_a_refused_project_shows_the_error_under_its_field(chromium, rw, request, viewport):
    page = request.getfixturevalue(viewport)
    visit(page, rw)
    dialog = open_new_project(page)
    name, key = dialog.get_by_label("Name", exact=True), dialog.get_by_label("Key", exact=True)
    cases = [("Ops", "1AB", key, "A key starts with a letter."),
             ("Ops", "A", key, "A key has 2 to 10 letters or digits."),
             ("Ops", "TM", key, "Project TM exists."),
             ("", "OPS", name, "Enter a name."),
             ("   ", "OPS", name, "Enter a name.")]
    for name_text, key_text, field, text in cases:
        name.fill(name_text)
        key.fill(key_text)
        dialog.get_by_role("button", name="Create project").click()
        error = dialog.locator(f"#{field.get_attribute('id')}-error")
        expect(error).to_have_text(text)
        expect(field).to_have_attribute("aria-invalid", "true")
        assert error.get_attribute("id") in field.get_attribute("aria-describedby").split()
        expect(field).to_be_focused()
    # Both fields wrong: the first one gets the focus.
    name.fill("")
    key.fill("1")
    dialog.get_by_role("button", name="Create project").click()
    expect(name).to_be_focused()
    expect(dialog.locator("#new-project-key-error")).to_have_text("A key starts with a letter.")

    # A network failure shows in the dialog's error area and keeps the typed values.
    name.fill("Ops tools")
    key.fill("OPS")
    page.route("**/api/projects", lambda route: route.abort())
    dialog.get_by_role("button", name="Create project").click()
    expect(dialog.locator(".dlg-error")).to_have_text("Taskman server is not reachable")
    expect(name).to_have_value("Ops tools")
    expect(key).to_have_value("OPS")
    expect(name).not_to_have_attribute("aria-invalid", "true")
    page.unroute("**/api/projects")
    assert [p["key"] for p in rw.api("/api/query", {})["projects"]] == ["TM", "RES", "DIV"]


def test_create_scopes_the_list_to_the_new_project(rw, desktop):
    visit(desktop, rw, "/?view=all")
    dialog = open_new_project(desktop)
    dialog.get_by_label("Name", exact=True).fill("Ops tools")
    dialog.get_by_label("Key", exact=True).press("Enter")
    expect(dialog).to_have_count(0)
    expect(desktop.locator("#toasts")).to_contain_text("Project OT created")
    last = desktop.locator("#project-nav button").last
    expect(last).to_have_attribute("data-project", "OT")
    expect(last.locator(".n-label")).to_have_text("OT · Ops tools")
    expect(last.locator(".n-count")).to_have_text("0")
    expect(last).to_have_attribute("aria-current", "true")
    expect(desktop).to_have_url(re.compile(r"[?&]project=OT(&|$)"))
    assert "view=all" in desktop.url
    empty = desktop.locator("#empty")
    expect(empty.get_by_role("heading")).to_have_text("No work yet")
    expect(empty.get_by_role("button", name="Create first epic")).to_be_visible()

    # The New dialog lists the project, and its first item is OT-1.
    desktop.click("#new")
    create = desktop.locator("dialog[open]")
    expect(create.locator("select[name=project]")).to_have_value("OT")
    create.get_by_label("Title").fill("First plan")
    create.locator("button[type=submit]").click()
    expect(desktop.locator("#toasts")).to_contain_text("OT-1 created as draft")
    assert [r["id"] for r in rw.api("/api/query", {"project": "OT"})["rows"]] == ["OT-1"]


@pytest.mark.parametrize("viewport", ["desktop", "mobile"])
def test_create_with_a_search_keeps_the_view_and_the_search(chromium, rw, request, viewport):
    page = request.getfixturevalue(viewport)
    visit(page, rw, "/?view=active&q=zzz")
    dialog = open_new_project(page)
    dialog.get_by_label("Name", exact=True).fill("Ops tools")
    dialog.get_by_role("button", name="Create project").click()
    expect(page.locator("#toasts")).to_contain_text("Project OT created")
    expect(page).to_have_url(re.compile(r"[?&]project=OT(&|$)"))
    assert "q=zzz" in page.url and "view=active" in page.url
    expect(page.locator("#search")).to_have_value("zzz")
    expect(page.locator("#empty").get_by_role("heading")).to_have_text("No matching work")


def test_create_from_the_tokens_page_opens_the_list_of_the_project(rw, desktop):
    rw.sign_in(desktop)
    desktop.goto(rw.base + "/tokens")
    dialog = open_new_project(desktop)
    dialog.get_by_label("Name", exact=True).fill("Ops tools")
    dialog.get_by_role("button", name="Create project").click()
    expect(desktop).to_have_url(re.compile(r"/\?project=OT&view=all$"))
    expect(desktop.locator("#toasts")).to_contain_text("Project OT created")
    expect(desktop.locator("#project-nav [data-project=OT]")).to_have_attribute("aria-current", "true")


def test_the_phone_project_select_opens_the_new_project_dialog(rw, mobile):
    visit(mobile, rw, "/?project=RES")
    select = mobile.locator("#project-select")
    expect(select.locator("option").last).to_have_text("New project…")
    url = mobile.url
    select.select_option("__new")
    dialog = new_project_dialog(mobile)
    expect(dialog).to_be_visible()
    expect(dialog.get_by_label("Name", exact=True)).to_be_focused()
    assert mobile.url == url
    expect(select).to_have_value("RES")
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_have_count(0)
    expect(select).to_have_value("RES")
    expect(select).to_be_focused()
    assert mobile.url == url

    # Esc with empty fields closes; Esc after typing asks first.
    dialog = open_new_project(mobile)
    mobile.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    dialog = open_new_project(mobile)
    dialog.get_by_label("Name", exact=True).fill("Ops")
    mobile.keyboard.press("Escape")
    expect(dialog.get_by_text("Discard changes?")).to_be_visible()
    discard_changes(mobile)
    expect(select).to_have_value("RES")

    select.select_option("__new")
    dialog = new_project_dialog(mobile)
    dialog.get_by_label("Name", exact=True).fill("Ops tools")
    dialog.get_by_role("button", name="Create project").click()
    expect(dialog).to_have_count(0)
    expect(mobile.locator("#toasts")).to_contain_text("Project OT created")
    expect(select).to_have_value("OT")
    expect(select.locator("option:checked")).to_have_text("OT · Ops tools")
    expect(select.locator("option").last).to_have_text("New project…")
    expect(mobile).to_have_url(re.compile(r"[?&]project=OT(&|$)"))
    expect(mobile.locator("#empty").get_by_role("heading")).to_have_text("No work yet")

    # The New dialog lists the project, and its first item is OT-1.
    mobile.click("#new-m")
    create = mobile.locator("dialog[open]")
    expect(create.locator("select[name=project]")).to_have_value("OT")
    create.get_by_label("Title").fill("First plan")
    create.locator("button[type=submit]").click()
    expect(mobile.locator("#toasts")).to_contain_text("OT-1 created as draft")
    assert [r["id"] for r in rw.api("/api/query", {"project": "OT"})["rows"]] == ["OT-1"]


# ---- comment box, replies, edit and delete (TM-11) ----


def _open_task(rw, title="Discussed task", final=True):
    key = rw.api("/api/items", {"title": title, "type": "task", "project": "TM"})["id"]
    if final:
        rw.api("/api/edit", {"id": key, "title": title, "body": "An outcome to discuss."})
        rw.api("/api/repositories", {"id": key, "repositories": ["github.com/vkroz/taskman"]})
        rw.api("/api/comment", {"id": key, "kind": "review", "text": "Ready as written.", "result": "pass"})
        rw.api("/api/finalize", {"id": key})
    return key


def _say(rw, key, text, kind="comment", **extra):
    """Add a comment through the page API as Vlad; returns its ID."""
    rw.api("/api/comment", {"id": key, "kind": kind, "text": text, **extra})
    return _journal(rw, key)[-1]["id"]


def _journal(rw, key):
    return rw.api(f"/api/show/{key}")["frontmatter"]["journal"]


def _close(rw, key):
    rw.api("/api/comment", {"id": key, "kind": "summary", "text": "Done."})
    rw.api("/api/comment", {"id": key, "kind": "verification", "text": "Checked.", "result": "pass"})
    rw.api("/api/move", {"id": key, "status": "done"})


def _reply_button(entry):
    return entry.get_by_role("button", name="Reply", exact=True)


def test_the_comment_box_adds_a_comment_in_one_click(rw, desktop):
    key = _open_task(rw)
    revision = rw.api(f"/api/show/{key}")["frontmatter"]["revision"]
    visit(desktop, rw, f"/?item={key}")
    box = comment_box(desktop)
    field = box.get_by_placeholder("Leave a comment…")
    expect(field).to_be_visible()
    expect(desktop.locator("#more-actions")).to_have_count(0)
    assert "cannot change" not in desktop.locator("#preview").inner_text()
    # The box stays visible in each filter. A comment added in a filter that hides it shows in Comments.
    timeline_filter(desktop, "History").click()
    field.click()
    desktop.keyboard.type("Is **this** in scope?")
    expect(desktop.locator("dialog[open], .popover:visible")).to_have_count(0)
    # Preview renders the text and keeps it.
    box.get_by_role("button", name="Preview").click()
    expect(box.locator(".md-preview strong")).to_have_text("this")
    box.get_by_role("button", name="Write").click()
    desktop.keyboard.press("Control+Enter")
    entry = comment_entry(desktop, "Is this in scope?")
    expect(entry).to_be_visible()
    expect(entry.locator(".kind")).to_have_text("Comment")
    expect(timeline_filter(desktop, "Comments")).to_have_attribute("aria-pressed", "true")
    expect(field).to_have_value("")
    expect(field).to_be_focused()
    expect(desktop.locator("dialog[open]")).to_have_count(0)
    assert rw.api(f"/api/show/{key}")["frontmatter"]["revision"] == revision
    # Cmd+Enter and the button do the same. Empty text is refused in the field.
    desktop.keyboard.type("Second note")
    desktop.keyboard.press("Meta+Enter")
    expect(comment_entry(desktop, "Second note")).to_be_visible()
    box.get_by_role("button", name="Comment", exact=True).click()
    expect(box.locator(".field-error")).to_have_text("Enter the comment text")
    assert [e["kind"] for e in _journal(rw, key)] == ["review", "comment", "comment"]


def test_the_kind_selector_adds_agent_kinds_with_a_result(rw, desktop):
    key = _open_task(rw)
    rw.api("/api/move", {"id": key, "status": "active"})
    visit(desktop, rw, f"/?item={key}")
    box = comment_box(desktop)
    kind = box.locator("select[name=kind]")
    expect(kind.locator("option")).to_have_text(
        ["Comment", "Progress", "Decision", "Handoff", "Summary", "Verification", "Review"])
    expect(box.locator("fieldset.pills")).to_be_hidden()
    kind.select_option("verification")
    expect(box.locator("fieldset.pills .pill:visible")).to_have_text(["Pass", "Fail", "Blocked"])
    box.locator(".pill", has_text="Blocked").click()
    box.locator("textarea").fill("No sample file.")
    desktop.keyboard.press("Control+Enter")
    expect(comment_entry(desktop, "No sample file.").locator(".result")).to_have_text("Blocked")
    # The next comment starts as a Comment, and the checklist follows the verification.
    expect(kind).to_have_value("comment")
    expect(box.locator("fieldset.pills")).to_be_hidden()
    expect(_step(desktop, "verification").locator(".step-note").first).to_have_text("Blocked. Show the entry")
    assert (_journal(rw, key)[-1]["kind"], _journal(rw, key)[-1]["result"]) == ("verification", "blocked")


def test_replies_form_a_thread_under_a_comment_of_any_kind(rw, desktop, tmp_path):
    key = _open_task(rw)
    rw.api("/api/move", {"id": key, "status": "active"})
    agent = agent_store(tmp_path)
    lifecycle.record(agent, key, "decision", "Codex", "Split the parser.")
    lifecycle.record(agent, key, "verification", "Codex", "2 checks failed.", "fail")
    agent.close()
    _say(rw, key, "A later question")
    visit(desktop, rw, f"/?item={key}")
    entries = desktop.locator("#preview .timeline article.entry")
    expect(entries).to_have_count(4)
    for n in range(4):
        expect(_reply_button(entries.nth(n))).to_be_visible()

    decision = comment_entry(desktop, "Split the parser.")
    _reply_button(decision).click()
    field = desktop.get_by_role("textbox", name="Reply")
    expect(field).to_be_focused()
    desktop.keyboard.type("Why split it?")
    desktop.keyboard.press("Control+Enter")
    first = comment_entry(desktop, "Why split it?")
    expect(first).to_be_visible()
    expect(field).to_have_count(0)
    expect(_reply_button(decision)).to_be_focused()
    assert first.bounding_box()["x"] > decision.bounding_box()["x"]
    assert first.bounding_box()["y"] > decision.bounding_box()["y"]
    # A reply to the reply joins the same thread, after it.
    _reply_button(first).click()
    desktop.keyboard.type("It has two grammars.")
    desktop.get_by_role("form", name="Reply").get_by_role("button", name="Reply").click()
    thread = desktop.locator("#preview .thread", has_text="Split the parser.")
    expect(thread.locator(".replies article.entry .entry-text")).to_have_text(["Why split it?", "It has two grammars."])
    top = next(e["id"] for e in _journal(rw, key) if e["kind"] == "decision")
    assert [e.get("reply_to") for e in _journal(rw, key)[-2:]] == [top, top]

    toggle = thread.locator(".thread-toggle")
    expect(toggle).to_have_text("Hide 2 replies")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    toggle.click()
    expect(toggle).to_have_text("Show 2 replies")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(toggle).to_be_focused()
    expect(first).to_be_hidden()
    toggle.click()
    expect(first).to_be_visible()

    # A thread shows whole in each filter that keeps its first comment, and in no other.
    timeline_filter(desktop, "Decisions").click()
    expect(entries).to_have_count(3)
    expect(first).to_be_visible()
    timeline_filter(desktop, "Evidence").click()
    expect(first).to_have_count(0)

    # Esc and Cancel close the reply field without a change, and the item stays open.
    timeline_filter(desktop, "Comments").click()
    for leave in (lambda: desktop.keyboard.press("Escape"),
                  lambda: desktop.get_by_role("button", name="Cancel").click()):
        _reply_button(decision).click()
        desktop.keyboard.type("Never sent")
        leave()
        expect(field).to_have_count(0)
        expect(detail_key(desktop)).to_have_text(key)
    assert len(_journal(rw, key)) == 6

    # The link of the checklist reaches an entry that has replies.
    failed = comment_entry(desktop, "2 checks failed.")
    _reply_button(failed).click()
    desktop.keyboard.type("Which ones?")
    desktop.keyboard.press("Control+Enter")
    expect(comment_entry(desktop, "Which ones?")).to_be_visible()
    timeline_filter(desktop, "History").click()
    _step(desktop, "verification").get_by_role("link", name="Show the entry").click()
    focused = desktop.locator(".timeline .entry:focus")
    expect(focused).to_have_attribute("data-kind", "verification")
    expect(focused).to_contain_text("2 checks failed.")


def test_a_checklist_link_reaches_a_review_that_has_replies(rw, desktop):
    key = _open_task(rw, final=False)
    review = _say(rw, key, "The scope is open.", "review", result="fail")
    _say(rw, key, "Which part?", reply_to=review)
    visit(desktop, rw, f"/?item={key}")
    expect(comment_entry(desktop, "Which part?")).to_be_visible()
    desktop.locator("#preview a.entry-link").first.click()
    focused = desktop.locator(".timeline .entry:focus")
    expect(focused).to_have_attribute("data-kind", "review")
    expect(focused).to_contain_text("The scope is open.")


def test_edit_and_delete_show_only_on_own_comments(rw, desktop, tmp_path):
    key = _open_task(rw)
    agent = agent_store(tmp_path)
    for actor, text in (("claude for Vlad", "Asked by my agent"), ("Codex", "Asked by Codex"),
                        ("claude for Ann", "Asked by another agent"), ("NotVlad", "Asked by a near name")):
        lifecycle.record(agent, key, "comment", actor, text)
    agent.close()
    _say(rw, key, "My question")
    _say(rw, key, "My decision", "decision")

    def check():
        for text, own in (("My question", 1), ("Asked by my agent", 1), ("Asked by Codex", 0), ("Asked by another agent", 0),
                          ("Asked by a near name", 0), ("My decision", 0), ("Ready as written.", 0)):
            entry = comment_entry(desktop, text)
            expect(_reply_button(entry)).to_be_visible()
            for name in ("Edit", "Delete"):
                expect(entry.get_by_role("button", name=name, exact=True)).to_have_count(own)

    visit(desktop, rw, f"/?item={key}")
    check()
    # The item can show before the list names the person: the controls come with the list.
    desktop.route("**/api/query", lambda route: (time.sleep(0.5), route.continue_()))
    desktop.goto(f"{rw.base}/?item={key}")
    check()


def test_edit_and_delete_change_the_comment_in_place(rw, desktop):
    key = _open_task(rw)
    top = _say(rw, key, "Frist draft")
    _say(rw, key, "An answer", reply_to=top)
    _say(rw, key, "Alone here")
    visit(desktop, rw, f"/?item={key}")
    comment_entry(desktop, "Frist draft").get_by_role("button", name="Edit", exact=True).click()
    field = desktop.get_by_role("textbox", name="Comment text")
    expect(field).to_be_focused()
    expect(field).to_have_value("Frist draft")
    field.fill("Not saved")
    desktop.keyboard.press("Escape")
    expect(comment_entry(desktop, "Frist draft").get_by_role("button", name="Edit", exact=True)).to_be_focused()
    expect(desktop.locator("#preview .edited")).to_have_count(0)

    desktop.keyboard.press("Enter")
    field.fill("First `draft`")
    form = desktop.get_by_role("form", name="Comment text")
    form.get_by_role("button", name="Preview").click()
    expect(form.locator(".md-preview code")).to_have_text("draft")
    desktop.keyboard.press("Control+Enter")
    edited = comment_entry(desktop, "First draft")
    expect(edited.locator(".edited")).to_have_text("edited")
    expect(field).to_have_count(0)

    # Delete asks first. Cancel keeps the comment.
    edited.get_by_role("button", name="Delete", exact=True).click()
    dialog = desktop.get_by_role("dialog", name="Delete this comment?")
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_have_count(0)
    expect(edited).to_be_visible()
    edited.get_by_role("button", name="Delete", exact=True).click()
    dialog.get_by_role("button", name="Delete comment").click()
    gone = comment_entry(desktop, "Comment deleted")
    expect(gone).to_be_visible()
    expect(gone.get_by_role("button")).to_have_text(["Reply"])
    expect(comment_entry(desktop, "An answer")).to_be_visible()
    expect(edited).to_have_count(0)
    # The placeholder takes a reply.
    _reply_button(gone).click()
    desktop.keyboard.type("Still valid")
    desktop.keyboard.press("Control+Enter")
    expect(comment_entry(desktop, "Still valid")).to_be_visible()

    # Without replies, a deleted comment does not show. Nor does a deleted reply.
    for text in ("Alone here", "An answer"):
        comment_entry(desktop, text).get_by_role("button", name="Delete", exact=True).click()
        dialog.get_by_role("button", name="Delete comment").click()
        expect(comment_entry(desktop, text)).to_have_count(0)
    expect(comment_entry(desktop, "Comment deleted")).to_have_count(1)
    # The last reply goes. The placeholder stays, because the server still takes a reply to it.
    comment_entry(desktop, "Still valid").get_by_role("button", name="Delete", exact=True).click()
    dialog.get_by_role("button", name="Delete comment").click()
    expect(comment_entry(desktop, "Still valid")).to_have_count(0)
    expect(desktop.locator("#preview .thread-toggle")).to_have_count(0)
    expect(gone.get_by_role("button")).to_have_text(["Reply"])
    _reply_button(gone).click()
    desktop.keyboard.type("Once more")
    desktop.keyboard.press("Control+Enter")
    expect(comment_entry(desktop, "Once more")).to_be_visible()

    timeline_filter(desktop, "History").click()
    history = desktop.locator("#preview .timeline")
    expect(history.get_by_text("Vlad edited a comment", exact=True)).to_have_count(1)
    expect(history.get_by_text("Vlad deleted a comment", exact=True)).to_have_count(4)
    expect(history).not_to_contain_text("changed the comment")


def test_a_done_item_takes_no_comment_change(rw, desktop):
    key = _open_task(rw)
    top = _say(rw, key, "A settled question")
    _say(rw, key, "A settled answer", reply_to=top)
    _close(rw, key)
    visit(desktop, rw, f"/?item={key}")
    expect(comment_entry(desktop, "A settled answer")).to_be_visible()
    expect(desktop.locator("#preview .comment-form")).to_have_count(0)
    for name in ("Reply", "Edit", "Delete"):
        expect(desktop.locator("#preview").get_by_role("button", name=name, exact=True)).to_have_count(0)


def test_a_refused_comment_reply_or_edit_keeps_the_text_and_shows_the_cause(rw, desktop):
    key = _open_task(rw)
    _say(rw, key, "My question")
    desktop.clock.install()
    visit(desktop, rw, f"/?item={key}")
    entry = comment_entry(desktop, "My question")
    entry.get_by_role("button", name="Edit", exact=True).click()
    desktop.get_by_role("textbox", name="Comment text").fill("My better question")
    _reply_button(comment_entry(desktop, "Ready as written.")).click()
    desktop.get_by_role("textbox", name="Reply").fill("A late reply")
    comment_box(desktop).locator("textarea").fill("A late comment")
    _close(rw, key)  # another session
    for name, text in (("Comment", "A late comment"), ("Reply", "A late reply"), ("Comment text", "My better question")):
        form = desktop.get_by_role("form", name=name, exact=True)
        form.locator("textarea").press("Control+Enter")
        expect(form.locator(".field-error")).to_contain_text("closed items are immutable")
        expect(form.locator("textarea")).to_have_value(text)
    # Polls keep the text and the cause, also without the focus.
    desktop.evaluate("document.activeElement.blur()")
    polls(desktop, 2)
    for name, text in (("Comment", "A late comment"), ("Reply", "A late reply"), ("Comment text", "My better question")):
        form = desktop.get_by_role("form", name=name, exact=True)
        expect(form.locator("textarea")).to_have_value(text)
        expect(form.locator(".field-error")).to_contain_text("closed items are immutable")
    assert [e["text"] for e in _journal(rw, key)] == ["Ready as written.", "My question", "Done.", "Checked."]


def test_a_refused_delete_keeps_the_comment_and_shows_the_cause(rw, desktop):
    key = _open_task(rw)
    _say(rw, key, "My question")
    visit(desktop, rw, f"/?item={key}")
    comment_entry(desktop, "My question").get_by_role("button", name="Delete", exact=True).click()
    _close(rw, key)  # another session
    dialog = desktop.get_by_role("dialog", name="Delete this comment?")
    dialog.get_by_role("button", name="Delete comment").click()
    expect(dialog.get_by_role("alert")).to_contain_text("closed items are immutable")
    expect(comment_entry(desktop, "My question")).to_be_attached()
    assert not any(e.get("deleted") for e in _journal(rw, key))


def test_typed_comments_stay_through_other_changes_and_ask_before_they_go(rw, desktop, tmp_path):
    key = _open_task(rw)
    _say(rw, key, "My question")
    desktop.clock.install()
    visit(desktop, rw, f"/?item={key}")
    box = comment_box(desktop).locator("textarea")
    box.fill("Half a comment")
    # A reply redraws the item; the text in the comment box stays.
    _reply_button(comment_entry(desktop, "My question")).click()
    desktop.keyboard.type("Quick reply")
    desktop.keyboard.press("Control+Enter")
    expect(comment_entry(desktop, "Quick reply")).to_be_visible()
    expect(box).to_have_value("Half a comment")
    # So does a poll, which shows the comment of another session.
    desktop.evaluate("document.activeElement.blur()")
    agent = agent_store(tmp_path)
    lifecycle.record(agent, key, "comment", "Codex", "From another session")
    agent.close()
    polls(desktop, 2)
    expect(comment_entry(desktop, "From another session")).to_be_visible()
    expect(box).to_have_value("Half a comment")
    # An open description with typed text stays when a comment is added.
    desktop.locator("#preview .description").click()
    description = desktop.locator("#description-field")
    description.fill("A new outcome, half typed")
    desktop.route("**/api/edit", lambda route: route.abort())  # the save fails, so the text stays unsaved
    box.press("Control+Enter")
    expect(comment_entry(desktop, "Half a comment")).to_be_visible()
    expect(description).to_have_value("A new outcome, half typed")
    description.press("Escape")

    # A reply that a filter hides still asks before the item closes.
    _reply_button(comment_entry(desktop, "My question")).click()
    desktop.keyboard.type("Half a reply")
    timeline_filter(desktop, "Decisions").click()
    desktop.get_by_role("button", name="Back to list (Esc)").click()
    dialog = desktop.get_by_role("dialog", name="Discard the unsaved change?")
    expect(dialog).to_contain_text(f"Reply of {key} was not saved")
    dialog.get_by_role("button", name="Cancel").click()
    timeline_filter(desktop, "Comments").click()
    expect(desktop.get_by_role("textbox", name="Reply")).to_have_value("Half a reply")


def test_the_comment_box_and_threads_fit_a_phone(rw, mobile):
    key = _open_task(rw)
    top = _say(rw, key, "A question with a long address https://example.com/" + "segment/" * 20)
    _say(rw, key, "An answer", reply_to=top)
    visit(mobile, rw, f"/?item={key}")
    _reply_button(comment_entry(mobile, "An answer")).click()
    expect(mobile.get_by_role("textbox", name="Reply")).to_be_focused()
    assert mobile.evaluate("document.documentElement.scrollWidth") <= 390


def _typed_draft(rw, page, text="Half a comment"):
    """Open a task from the list, so Back closes it, and type in the comment box."""
    key = _open_task(rw)
    visit(page, rw, "/?view=all")
    row(page, key).click()
    expect(detail_key(page)).to_have_text(key)
    comment_box(page).locator("textarea").click()
    page.keyboard.type(text)
    return key


def test_back_and_forward_ask_before_typed_comments_go(rw, desktop):
    key = _typed_draft(rw, desktop)
    field = comment_box(desktop).locator("textarea")
    url, length = desktop.url, desktop.evaluate("history.length")
    dialog = desktop.get_by_role("dialog", name="Discard the unsaved change?")
    for _ in range(2):  # Cancel leaves the history as it was, so the next Back asks again
        desktop.evaluate("history.back()")
        expect(dialog).to_contain_text(f"Comment of {key} was not saved. Showing the list discards your text.")
        expect(desktop).to_have_url(url)
        dialog.get_by_role("button", name="Cancel").click()
        expect(field).to_have_value("Half a comment")
        expect(detail_key(desktop)).to_have_text(key)
        assert desktop.evaluate("history.length") == length
        assert desktop.url == url
    desktop.evaluate("history.back()")
    dialog.get_by_role("button", name="Discard and show the list").click()
    expect(desktop.locator("#preview")).to_be_hidden()
    assert "item=" not in desktop.url
    # Forward opens the item again, with an empty field: the person chose to discard the text.
    desktop.evaluate("history.forward()")
    expect(detail_key(desktop)).to_have_text(key)
    expect(field).to_have_value("")
    # Without typed text, Back does not ask.
    desktop.evaluate("history.back()")
    expect(desktop.locator("#preview")).to_be_hidden()
    expect(dialog).to_have_count(0)

    # Forward from an item to another one asks too.
    desktop.evaluate("""key => {
        const state = (place) => ({ panel: true, place });
        history.replaceState(state(0), "", `/?item=${key}`);
        history.pushState(state(1), "", "/?item=RES-5");
    }""", key)
    desktop.evaluate("history.back()")
    expect(detail_key(desktop)).to_have_text(key)
    field.click()
    desktop.keyboard.type("Another half")
    desktop.evaluate("history.forward()")
    expect(dialog).to_contain_text("Opening RES-5 discards your text.")
    expect(desktop).to_have_url(re.compile(f"item={key}$"))
    dialog.get_by_role("button", name="Cancel").click()
    expect(field).to_have_value("Another half")
    desktop.evaluate("history.forward()")
    dialog.get_by_role("button", name="Discard and open RES-5").click()
    expect(detail_key(desktop)).to_have_text("RES-5")
    expect(desktop).to_have_url(re.compile("item=RES-5$"))


def test_a_reload_and_the_account_links_ask_before_typed_comments_go(rw, desktop):
    key = _typed_draft(rw, desktop)
    field = comment_box(desktop).locator("textarea")
    asked = []

    def stay(dialog):
        asked.append(dialog.type)
        dialog.dismiss()

    desktop.on("dialog", stay)
    desktop.evaluate("setTimeout(() => location.reload())")
    eventually(lambda: desktop.evaluate("1") and asked == ["beforeunload"])
    desktop.locator("#sidebar, .sidebar").get_by_role("button", name="Vlad").click()
    desktop.get_by_role("menuitem", name="Tokens").click()
    eventually(lambda: desktop.evaluate("1") and asked == ["beforeunload"] * 2)
    expect(detail_key(desktop)).to_have_text(key)
    expect(field).to_have_value("Half a comment")
    # Without typed text, the link opens the page.
    field.fill("")
    desktop.locator("#sidebar, .sidebar").get_by_role("button", name="Vlad").click()
    desktop.get_by_role("menuitem", name="Tokens").click()
    expect(desktop).to_have_url(re.compile("/tokens$"))
    assert len(asked) == 2


def test_saving_an_unchanged_edit_sends_nothing(rw, desktop):
    key = _open_task(rw)
    _say(rw, key, "My question")
    seen = queries(desktop)
    visit(desktop, rw, f"/?item={key}")
    entry = comment_entry(desktop, "My question")
    entry.get_by_role("button", name="Edit", exact=True).click()
    desktop.keyboard.press("Control+Enter")
    expect(desktop.get_by_role("textbox", name="Comment text")).to_have_count(0)
    expect(entry.get_by_role("button", name="Edit", exact=True)).to_be_focused()
    expect(entry.locator(".edited")).to_have_count(0)
    assert not [url for url in seen if url.endswith("/api/comment/edit")]


@pytest.mark.parametrize("typed", [False, True])
def test_untouched_fields_go_when_another_session_closes_the_item(rw, desktop, typed):
    key = _open_task(rw)
    _say(rw, key, "My question")
    desktop.clock.install()
    visit(desktop, rw, f"/?item={key}")
    if typed:  # a field with text holds the redraw of the panel back
        comment_box(desktop).locator("textarea").fill("A late comment")
    _reply_button(comment_entry(desktop, "Ready as written.")).click()
    comment_entry(desktop, "My question").get_by_role("button", name="Edit", exact=True).click()
    _close(rw, key)
    polls(desktop, 2)
    expect(desktop.get_by_role("textbox", name="Comment text")).to_be_focused()  # a field in use stays
    desktop.evaluate("document.activeElement.blur()")
    polls(desktop, 2)
    for name in ("Reply", "Comment text"):
        expect(desktop.get_by_role("textbox", name=name, exact=True)).to_have_count(0)
    for name in ("Reply", "Edit", "Delete"):
        expect(desktop.locator("#preview").get_by_role("button", name=name, exact=True)).to_have_count(0)
    expect(desktop.locator("#preview .comment-form")).to_have_count(1 if typed else 0)
    if typed:
        expect(comment_box(desktop).locator("textarea")).to_have_value("A late comment")


def test_a_redraw_keeps_the_scroll_position_of_a_long_draft(rw, desktop, tmp_path):
    key = _open_task(rw)
    _say(rw, key, "My question")
    desktop.clock.install()
    visit(desktop, rw, f"/?item={key}")
    box = comment_box(desktop).locator("textarea")
    long = "\n".join(f"Line {n}" for n in range(60))
    box.fill(long)
    _reply_button(comment_entry(desktop, "Ready as written.")).click()
    reply = desktop.get_by_role("textbox", name="Reply")
    reply.fill(long)
    for field in (box, reply):
        field.evaluate("f => { f.scrollTop = 300; }")
    desktop.evaluate("document.activeElement.blur()")
    agent = agent_store(tmp_path)
    lifecycle.record(agent, key, "comment", "Codex", "From another session")
    agent.close()
    polls(desktop, 2)
    expect(comment_entry(desktop, "From another session")).to_be_visible()
    assert [field.evaluate("f => f.scrollTop") for field in (box, reply)] == [300, 300]
    # A submitted reply redraws the item too.
    reply.fill("Short")
    reply.press("Control+Enter")
    expect(comment_entry(desktop, "Short")).to_be_visible()
    expect(reply).to_have_count(0)
    assert box.evaluate("f => f.scrollTop") == 300


def test_focus_stays_near_a_deleted_comment(rw, desktop):
    key = _open_task(rw)
    _say(rw, key, "Older question")
    top = _say(rw, key, "With an answer")
    _say(rw, key, "An answer", reply_to=top)
    _say(rw, key, "Alone here")
    visit(desktop, rw, f"/?item={key}")

    def delete(text):
        comment_entry(desktop, text).get_by_role("button", name="Delete", exact=True).click()
        desktop.get_by_role("dialog").get_by_role("button", name="Delete comment").click()
        expect(comment_entry(desktop, text)).to_have_count(0)

    delete("Alone here")  # the next entry
    expect(_reply_button(comment_entry(desktop, "With an answer"))).to_be_focused()
    delete("With an answer")  # its placeholder
    expect(_reply_button(comment_entry(desktop, "Comment deleted"))).to_be_focused()
    expect(_reply_button(comment_entry(desktop, "Comment deleted"))).to_be_in_viewport()


def test_typed_text_stays_visible_when_another_session_discards_the_draft(rw, desktop):
    key = _open_task(rw, final=False)
    _say(rw, key, "My question")
    desktop.clock.install()
    visit(desktop, rw, f"/?item={key}")
    comment_box(desktop).locator("textarea").fill("Half a comment")
    _reply_button(comment_entry(desktop, "My question")).click()
    desktop.get_by_role("textbox", name="Reply").fill("Half a reply")
    rw.api("/api/discard", {"id": key})
    polls(desktop, 2)
    expect(desktop.locator("#preview .notice")).to_have_text(f"{key} was deleted or discarded")
    kept = desktop.get_by_role("region", name="Unsaved text")
    expect(kept.locator("textarea")).to_have_count(2)
    expect(comment_box(desktop).locator("textarea")).to_be_visible()
    expect(comment_box(desktop).locator("textarea")).to_have_value("Half a comment")
    # Cancel removes one field and keeps the other.
    kept.get_by_role("button", name="Cancel").click()
    expect(kept.locator("textarea")).to_have_count(1)
    expect(comment_box(desktop).locator("textarea")).to_have_value("Half a comment")
    polls(desktop, 1)
    expect(comment_box(desktop).locator("textarea")).to_be_visible()


@pytest.mark.parametrize("field", ["Comment", "Reply", "Comment text"])
@pytest.mark.parametrize("change", ["close", "discard"])
def test_a_poll_leaves_an_empty_focused_field_in_place(rw, desktop, field, change):
    key = _open_task(rw, final=change == "close")
    _say(rw, key, "My question")
    desktop.clock.install()
    visit(desktop, rw, f"/?project=TM&item={key}")
    entry = comment_entry(desktop, "My question")
    if field == "Comment":
        comment_box(desktop).locator("textarea").click()
    else:
        entry.get_by_role("button", name={"Reply": "Reply", "Comment text": "Edit"}[field], exact=True).click()
    box = desktop.get_by_role("textbox", name=field, exact=True)
    expect(box).to_be_focused()
    if change == "close":
        _close(rw, key)
    else:
        rw.api("/api/discard", {"id": key})
    polls(desktop, 2)
    expect(box).to_be_focused()
    seen = queries(desktop)
    desktop.keyboard.type("nice comment / ?")  # c, / and ? are page shortcuts
    desktop.keyboard.press("Control+Enter")
    expect(box).to_have_value(re.compile("nice comment / [?]"))
    expect(desktop.locator("#preview form.comment-form", has=box).locator(".field-error")).to_have_text(re.compile(r"\S"))
    expect(desktop.locator("dialog[open]")).to_have_count(0)
    assert not [url for url in seen if url.endswith("/api/items")]


@pytest.mark.parametrize("focus", ["row", "url", "filter"])
def test_a_closed_item_shows_its_state_while_the_focus_is_outside_the_comments(rw, desktop, focus):
    key = _open_task(rw)
    _say(rw, key, "My question")
    desktop.clock.install()
    if focus == "row":
        visit(desktop, rw, "/?view=all")
        row(desktop, key).click()
    else:
        visit(desktop, rw, f"/?item={key}")
    expect(comment_box(desktop)).to_be_visible()
    if focus == "filter":
        timeline_filter(desktop, "Comments").click()
        focused = timeline_filter(desktop, "Comments")
    else:  # the page itself puts the focus on the title
        focused = desktop.locator("#detail-title")
    expect(focused).to_be_focused()
    _close(rw, key)
    polls(desktop, 2)
    expect(desktop.locator("#preview .comment-form")).to_have_count(0)
    for name in ("Reply", "Edit", "Delete"):
        expect(desktop.locator("#preview").get_by_role("button", name=name, exact=True)).to_have_count(0)
    expect(comment_entry(desktop, "Checked.")).to_be_visible()  # the closing comment
    expect(focused).to_be_focused()


def test_an_empty_field_of_a_discarded_item_goes_when_it_loses_the_focus(rw, desktop):
    key = _open_task(rw, final=False)
    _say(rw, key, "My question")
    desktop.clock.install()
    visit(desktop, rw, f"/?item={key}")
    box = comment_box(desktop).locator("textarea")
    box.click()
    rw.api("/api/discard", {"id": key})
    polls(desktop, 2)
    kept = desktop.get_by_role("region", name="Unsaved text")
    expect(box).to_be_focused()
    desktop.keyboard.press("Tab")  # to the kind selector of the same field
    expect(kept).to_be_visible()
    desktop.locator("#detail-title").focus()
    expect(desktop.locator("#preview .comment-form")).to_have_count(0)
    expect(kept).to_have_count(0)


def test_a_poll_of_a_closed_item_keeps_a_selection_then_removes_the_comment_actions(rw, desktop):
    key = _open_task(rw)
    _say(rw, key, "My question")
    desktop.clock.install()
    visit(desktop, rw, f"/?item={key}")
    box = comment_box(desktop).locator("textarea")
    box.fill("A late comment")
    desktop.evaluate("""() => { document.activeElement.blur();
        const range = document.createRange();
        range.selectNodeContents(document.querySelector('#preview .timeline .entry-text'));
        getSelection().removeAllRanges(); getSelection().addRange(range); }""")
    _close(rw, key)
    polls(desktop, 2)
    assert desktop.evaluate("getSelection().toString().trim()") == "My question"
    desktop.evaluate("getSelection().removeAllRanges()")
    polls(desktop, 2)
    for name in ("Reply", "Edit", "Delete"):
        expect(desktop.locator("#preview").get_by_role("button", name=name, exact=True)).to_have_count(0)
    expect(comment_entry(desktop, "My question")).to_be_visible()
    expect(box).to_have_value("A late comment")


def test_focus_after_a_delete_skips_a_collapsed_thread(rw, desktop):
    key = _open_task(rw, final=False)
    _say(rw, key, "The last entry")
    top = _say(rw, key, "With an answer")
    _say(rw, key, "A hidden answer", reply_to=top)
    visit(desktop, rw, f"/?item={key}")
    desktop.locator("#preview .thread-toggle").click()
    expect(comment_entry(desktop, "A hidden answer")).to_be_hidden()
    comment_entry(desktop, "The last entry").get_by_role("button", name="Delete", exact=True).click()
    desktop.get_by_role("dialog").get_by_role("button", name="Delete comment").click()
    expect(comment_entry(desktop, "The last entry")).to_have_count(0)
    expect(_reply_button(comment_entry(desktop, "With an answer"))).to_be_focused()


@pytest.mark.parametrize("field", ["Comment", "Reply"])
def test_the_question_closes_when_a_running_save_succeeds(rw, desktop, field):
    key = _typed_draft(rw, desktop, "")
    if field == "Reply":
        _reply_button(comment_entry(desktop, "Ready as written.")).click()
    held = []
    desktop.route("**/api/comment", lambda route: held.append(route))
    desktop.keyboard.type("Sent already")
    desktop.keyboard.press("Control+Enter")
    eventually(lambda: desktop.evaluate("1") and held)
    url = desktop.url
    desktop.evaluate("history.back()")
    dialog = desktop.get_by_role("dialog", name="Discard the unsaved change?")
    expect(dialog).to_be_visible()
    held[0].continue_()
    expect(comment_entry(desktop, "Sent already")).to_be_visible()
    expect(dialog).to_have_count(0)
    expect(desktop).to_have_url(url)
    assert desktop.evaluate("document.activeElement !== document.body")
    # Nothing is unsaved now: Back shows the list without a question.
    desktop.evaluate("history.back()")
    expect(desktop.locator("#preview")).to_be_hidden()
    expect(dialog).to_have_count(0)
    expect(row(desktop, key)).to_be_visible()


@pytest.mark.parametrize("control", ["Back to list (Esc)", "Next item (j)", "Previous item (k)"])
def test_back_does_not_stack_a_second_question(rw, desktop, control):
    key = _typed_draft(rw, desktop)
    url = desktop.url
    desktop.get_by_role("button", name=control).click()
    dialog = desktop.locator("dialog[open]")
    expect(dialog).to_have_count(1)
    text = dialog.inner_text()
    desktop.evaluate("""() => new Promise((resolve) => {
        let steps = 0; // Back, and the return to the item
        addEventListener('popstate', () => { if (++steps === 2) resolve(); });
        history.back();
    })""")
    expect(dialog).to_have_count(1)
    assert dialog.inner_text() == text
    expect(desktop).to_have_url(url)
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_have_count(0)
    expect(detail_key(desktop)).to_have_text(key)
    expect(comment_box(desktop).locator("textarea")).to_have_value("Half a comment")
