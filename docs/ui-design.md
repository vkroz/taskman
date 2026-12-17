# Taskman workspace design

The workspace is one HTML file with no build step and no external files. It works offline. It shows what Taskman derives, not raw fields: state, blockers, leaf progress, latest verification, readiness and close readiness. People finalize drafts from the item view when the definition of ready is met. People and agents move and close open items from the status field of the item view, or through the CLI. The page shows whether an item can close and why not.

## Layout

- A sidebar holds the connection indicator, the views, the projects and the shortcut list. Each view and project shows its count.
- A 48px top bar shows the view title, the project scope, the match count, the search field and **New**.
- A toolbar holds facet filters (Project, State, Type, Assignee, Label, Draft), an advanced filter, the sort order and the Display menu.
- The list is a tree grid with 36px rows. A row shows the type icon, the key, the title, up to two labels, a Draft chip, the verification mark, leaf progress for epics and features that have tasks, the state, the owner and the last update. A blocked row names its blockers as links. An agent owner has a glyph avatar.
- An open item shows in the item view, in place of the list. The sidebar and the top bar stay.
- Below 720px, a 48px app bar has a view select, search, the connection indicator and a **New item** button. All filters move to one sheet. Rows have two lines.
- As the list narrows, its columns drop in this order: last update, owner name, labels, progress. Without owner names, the Owner header shows a person icon.

## Views

The views are Attention (the default), Active, Ready, Blocked, Drafts, Backlog and Done. Attention, Ready, Blocked and Done are flat lists with a parent breadcrumb on each row. Attention rows show the reason. Blocked groups items by their first blocker. Done shows the newest first, grouped as Today, This week and Earlier. In Done, the default sort is named "Newest first". Active, Backlog and Drafts are trees with dimmed context ancestors. When more than one project is visible, a header separates the projects.

## Filters, search and sort

A facet opens a checklist of the values in the current view, with counts. A click applies the filter at once. Values of one facet combine with OR, and facets combine with AND. Each applied filter shows as a chip that removes it. **Clear** removes the search, the facets, the advanced conditions and the epic scope. The advanced filter offers item fields with display names and applies 300ms after the last change. Search matches text in the item and its metadata. A key such as `TM-10` followed by Enter opens that item. In tree views, sort applies among siblings. Flat views sort the whole list. Manual order changes by drag within one parent and one project. Done items cannot move. An empty result names each active filter and can remove it.

## Item view

The item view replaces the toolbar, the applied filters and the list. The sidebar and the top bar stay. The content column is at most 800px wide and centered in the main area. At 1150px and wider, the properties show beside the content column. Below 1150px, they show above the description. The item view starts at the top of the page. Esc, Back to list and the browser's Back show the list again with the same view, filters, scroll position and focused row. If j or k moved the focus to a row outside that scroll position, the list scrolls to show the row. A change of the view, the project, the search or the filters closes the item view and shows the changed list. When a field of the item has unsaved text, six actions ask before they close the item view. They are a change of the view, the project, the search, the filters or the epic scope, and a create that shows the new row in the list. Esc, Back to list and the browser's Back close the item view without a question.

From top to bottom, the item view shows:

1. Back to list, the type, the key (a click copies it), Copy link, and previous and next. Previous and next open the item above or below in the list. Copy link copies the link for a coding session: the server address and the key (`https://taskman.example.com/items/TM-42`), or the key alone when the UI uses a local database.
2. The project and the ancestors as links.
3. The title.
4. The properties: the state, the status, the owner, the labels, the repositories, and the creation and update times. In open work, the title, the status, the owner, the labels and the repositories are fields that you edit in place.
5. A menu with Add comment, Show only its sub-items, and Delete draft. Delete draft shows only for a draft that can be discarded. Otherwise the menu gives the reason, for example "has 1 child". A done item shows "Closed with evidence" and no actions.
6. For a draft, the definition of ready: title, description, repositories and the readiness review for the current revision, each with pass or fail. The verdict is "Ready to finalize" or "Not ready" with the number of open checks. **Finalize** is disabled while a check fails, and a line below the checks names each cause. A failed or missing review adds how to record one.
7. Close readiness for open items: finalized ("Not finalized (draft)" for a draft), dependencies, sub-items, summary and verification for the current revision. The verdict is "Ready to close" with the `taskman close` command, or "Not closable" with the number of open checks.
8. The description as Markdown: headings, paragraphs, bold, italic, inline code, links, code blocks, quotes, and ordered and unordered lists. It also shows nested lists, task lists (`- [ ]` and `- [x]`, as read-only check boxes), tables, strikethrough (`~~text~~`) and horizontal rules (`---`). The page builds every node with DOM text, so item text never becomes markup. A first heading equal to the title is not repeated. In open work, a click or Enter on the description changes it to a text field with Write and Preview modes.
9. Sub-items with a segmented progress bar, blocked items first. **Add sub-item** shows on open epics and features.
10. Pull requests: the item's own pull requests first, then those of its descendants as a tree that mirrors the item hierarchy. Each descendant on the path to a pull request shows its type, key and title, with its pull requests and its own descendants indented under it and a guide line. A done descendant shows "Done". A GitHub link shows as `OWNER/REPO#N`; another link shows in full. Open work has a field that adds a link on Enter or **Add**, and a remove button on each own link. Descendants' links are read-only here.
11. Depends on and Blocks.
12. One timeline of comments and field changes, newest first. Filters are All, Evidence, Decisions, Handoffs and Changes. Each comment shows its kind, actor, revision and time. A verification shows its result. A divider marks the start of each revision.

## Edit in place

Open work has no Edit button. A click on a field starts the edit, and the field saves when focus leaves it. Esc restores the saved value. Enter saves the title, the owner, the labels and the repositories; Ctrl+Enter or Cmd+Enter saves the description.

- **Title and description**: while you edit one of them, an optional "Reason for the change" field shows below it. A reason becomes a decision comment by the store actor. Without a reason, the change has no comment; the timeline still shows the change. A draft can have an empty description. The description editor in the item view and in the create dialog has Write and Preview modes. Preview shows the text with the same renderer as the saved view. A switch between the modes keeps the typed text and does not save it. In both editors, a paste of one `http` or `https` URL over selected text writes `[selected text](URL)`. Ctrl+Z or Cmd+Z undoes it. Any other paste inserts the clipboard text unchanged. If someone changed the title or description after the page showed it, the field keeps the typed text and offers Reload theirs or Overwrite with mine.
- **Status**: Backlog, Active or Done. A move that the lifecycle refuses now is disabled and gives the cause, for example "Active (finalize first)", "Active (finalize TM-4 first)" for a draft ancestor, "Active (blocked by TM-7)" or "Done (2 checks open)". Done closes the item.
- **Assignee**: a text field that suggests known people and agents. An empty field removes the assignee.
- **Labels**: Enter or a comma adds a label, and the remove button or Backspace removes one. The page lowercases labels and rejects labels that do not match `^[a-z0-9_-]{1,50}$`.
- **Repositories**: git remote addresses, separated by spaces or commas. The server stores each one as host and path and refuses a local path. An empty field removes the own repositories. Then the placeholder shows the inherited repositories and the ancestor that names them.

A failed save keeps the typed value in the field and shows the error below it. A poll does not render over a field that has an unsaved value. Opening another item while a field shows a failed save asks first: Discard and open, or Cancel. Esc during a running save keeps the value that is being saved. Completed work shows read-only fields.

## Dialogs and changes

All dialogs share one component with a title, a close button and a footer. The read-only shortcut sheet has only **Done**. Ctrl+Enter or Cmd+Enter submits. When a form has changes, Esc, Cancel or a click outside asks before it discards them. A submit disables its button until the server answers, so a second submit does nothing.

- **Create** is a centered dialog, 720px wide, or the full width on screens narrower than 720px. It has a large title field without a border. Below the title, the description editor starts at 12 rows and grows with its text. It has Write and Preview modes. Below the description, one compact row holds the type pills, a parent picker grouped by project and a project select. A parent sets and locks the project. A new project needs a second submit to confirm. The description is optional. After create, the page expands the parent, shows and flashes the new row, and offers to copy `/tm:plan KEY`. When the open item is the parent, the new item shows in its sub-items, and the item view stays open. When another item is open, the item view closes and the list shows the new row. The expand button shows the same form in the item view area, below the top bar and at full height, with a centered content column at most 800px wide. A second click returns it to the dialog. The typed values stay. The item view or list under the form does not change, so collapse or close shows it again. The **Create more** switch in the footer is off each time the dialog opens. When it is on, a create keeps the dialog open: the title and description clear, the type, parent and project stay, and the focus goes to the title. The toast and the new row or sub-item show as for a normal create. While a dialog is open, a toast shows inside it at the top of the screen, above the backdrop, so its action can be clicked and the footer stays free. After a create in a new project, the project select shows that project, so the next create is a normal create in it. When someone discards a create form with a title or description, the page keeps the title and description for this browser tab (session storage). The next create in that tab offers the draft with **Restore** and **Dismiss**. Restore fills the title and description; both remove the kept draft. Typing in the title or description hides the offer, so Restore cannot replace typed text. If the person ignores the offer or types, the draft stays for the next create. Sign out removes the kept draft.
- **Add comment** defaults to Progress and explains each kind. A verification requires Pass, Fail or Blocked.
- **Delete draft** asks for confirmation. Focus then moves to the next row, or to the previous row at the end of the list.

Completed records remain read-only. Delete is limited to unreferenced draft leaves.

## Live updates and URL

The page polls every 5 seconds after the previous poll completes. It sends the last etag, so an unchanged workspace returns no rows. A poll never moves focus, clears a text selection or rebuilds a control in use. Rows are patched in place by key. A changed row flashes for 2 seconds. The open item renders again only when it changed and the user is not reading or typing in it. Its poll sends the etag of the rendered item, so an unchanged item returns no data. When the open item is deleted, the item view keeps the title and disabled actions under a notice and removes the rest. Polling stops while the page is hidden. After a network error, the page retries after 10, 30 and 60 seconds. The connection indicator shows Live, Reconnecting with Retry, or Offline since a time with the last data still visible. It has one line under the product name; its tooltip has the full text. While data shows, the error banner names the cause, "Taskman server is not reachable", and Retry stays in the indicator. A failed first load shows Retry in the banner and in the empty list. Messages after a change are toasts that disappear after 4 seconds.

The URL holds the view, the project, the search, the filters, the sort and the open item, for example `/?view=ready&project=RES&label=bug&item=RES-5`. Filter changes replace the history entry. Opening an item adds one, so Back returns to the list. Collapse state and the theme choice stay in browser storage.

## Keyboard

The list is one tab stop. Tab from search goes to the list. ↑ and ↓ or j and k move. In the item view, j and k open the next and previous item. ← and → collapse and expand. Home and End go to the first and last item. Enter or o opens the item and moves focus to its title. Esc closes the innermost layer and returns focus to the row. / focuses search. c creates an item under the focused epic or feature. ? shows the shortcuts.

## Visual system

Colours are tokens for a light and a dark theme. The theme follows the system. The Display menu can set light or dark. Colour shows meaning only: state, verification and blocked. Violet marks interaction: the primary button, focus, selection and links. Text has a contrast of at least 4.5:1, and focus rings and input borders at least 3:1. Type sizes are 12, 13, 14, 16 and 20px, with weights 400, 500 and 600. Spacing uses a 4px grid. Radii are 4, 6 and 8px. Icons are inline SVG and always have a text or label next to them.

## Checks

`tests/ui/test_workspace_ui.py` drives Chromium through Playwright against a seeded `taskmanctl serve` server at 1440x900 and 390x844. It checks density, row content, views and counts, projects, URL state, the item view at 1440px and 800px, polling safety, data integrity, edit in place, filters, the keyboard, create and comment, errors, the offline indicator, the mobile layout, contrast in both themes and escaping. The browser has the session cookie of a token in the seed. Each test that changes data gets its own server on a copy of the seed. `tests/ui/test_workspace_css.py` checks without a browser that styles use only the tokens and the type, weight and radius scales. All these tests are marked `ui`: `uv run pytest -m ui` runs only them. The browser tests need the `ui` extra (`uv sync --extra ui`). They skip when Playwright is not installed or Chromium cannot start. With `TASKMAN_TEST_REQUIRE_BROWSER=1`, as in CI, they fail instead.

## Query service

Implementation uses a shared Python query service for CLI and UI. `taskman browse` accepts `--where FIELD=VALUE`, `--contains FIELD=TEXT`, `--exists FIELD`, `--missing FIELD`, `--keyword`, `--epic`, `--project`, `--sort` and `--descending`. Exact matches support comma-separated alternatives; nested structures use contains. JSON rows mark contextual ancestors explicitly.

## Workspace server

The Taskman server (`taskmanctl serve`) serves the page and its API to a signed-in browser, at `/`, at an item path such as `/TM-7`, and at `/items/KEY`. The page reads its state from the query string. Responses are compact JSON. Every API error is JSON with an `error` text. A request needs the session cookie, and a mutation needs the `X-Taskman: 1` header and an `Origin` of the server. The page shows **Sign out**. When the session ends, the next API call answers 401, and the page shows "Your sign-in ended. Reload the page to sign in again." It does not reload by itself, so open editors and dialogs keep their text.

- `POST /api/query` returns the projects with open counts, the item count of each view, facet counts, and the rows of one view. A row has no description, journal or internal fields. It has derived signals: state, blockers, leaf progress, latest verification, attention reason and last update. The response has an `etag`. When the request sends the same `etag`, the response is only `{etag, unchanged: true}`.
- The views are Attention, Active, Ready, Blocked, Drafts, Backlog and Done. Attention holds open items with a failed or blocked current verification, a handoff as the latest comment, or all close gates passed. Ready holds backlog items that can start. Blocked holds finalized open items that are not ready.
- `GET /api/show/KEY` adds ancestors, children, dependencies, dependents, the close gates and whether the item can be discarded, with the reason when it cannot. `taskman close` uses the same close gates. The response has an `etag`. `GET /api/show/KEY?etag=ETAG` with the current `etag` returns only `{etag, unchanged: true}`.
- `POST /api/edit` with `base_title` and `base_body` returns 409 with the current text when another actor changed the title or description after the editor opened. Comments, assignee and label changes do not cause a conflict. Without `body`, `POST /api/edit` keeps the description. The `reason` is optional; a reason that is not empty becomes a decision comment.
- `POST /api/fields` sets the assignee and the labels in one transaction.
- `POST /api/finalize` finalizes a draft that meets the definition of ready; it answers 400 with the failed checks otherwise. `GET /api/show/KEY` gives `ready_gates` for a draft and `link` for every item.
- `POST /api/repositories` replaces the repositories of an open item. `GET /api/show/KEY` gives `inherited_repositories`.
- `POST /api/pull_requests` with `add` and `remove` lists of URLs changes the pull request links of an open item, as `taskman pr` does. `GET /api/show/KEY` gives `pull_requests`: `own` and `descendants`, each link with its `url` and the `label` that the page shows.
- `POST /api/move` with `status` `backlog`, `active` or `done` moves the item, as `taskman move` does. A move to `done` closes the item through the close gates.
- `POST /api/reorder` moves an item to a one-based `position` among its siblings, as `taskman reorder --position` does. The top-level items of each project have their own order.
