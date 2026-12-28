# Taskman SQL data model

This document defines how Taskman stores work items in SQLite and Postgres. It applies decisions D5 to D8 of epic 261108000. The lifecycle rules in [the specification](specification.md) do not change. This document shows how each rule applies to the SQL model.

Taskman has no other storage. Feature 261109005 removed the file backend. Markdown files under `tasks/` from earlier versions are historical text; Taskman does not read them.

## Entities

### Project

A project holds the work items of one product or repository. One database holds many projects.

| Field | Rule |
| --- | --- |
| key | 2 to 10 characters: uppercase letters and digits. The first character is a letter. Unique in the database. Example: `TM`. |
| name | 1 to 200 characters. The default is the key. |
| next number | The number for the next work item. It starts at 1. |

Work is centered on items, not on repositories (decision M5). A command that names an item key, such as `TM-42`, finds the item and its project from the key. No setting selects a project.

- A new top-level item needs `--project KEY`. A new child gets the project of its parent.
- Taskman creates a project the first time `task new --project` names an unknown key.
- A project can exist without items. `taskman project create KEY --name NAME` and the "+" at the Projects heading of the UI sidebar create a project with a name and no items. An existing key is refused.
- `task list` and the UI show the items of all projects. `--project KEY` limits them to one project. The UI has a project filter.

### Work item

| Field | Rule |
| --- | --- |
| key | `<project key>-<number>`, for example `TM-42`. Unique in the database. Taskman never gives a number to a second item, also after a discard. |
| type | `epic`, `feat`, `task` or `bugfix`. A `bugfix` is a task that fixes a bug. |
| title | 1 to 200 characters. |
| description | Markdown text. This is the requirements text. It replaces the file body. |
| status | `backlog`, `active` or `done`. `done` means the item is complete. Status is a field of the item: `task status` and `task done` change its value. |
| draft | True when the item is new. `task finalize` sets it to false. |
| parent | A work item in the same project, or none. A `task` or `bugfix` has no children. |
| rank | The position among siblings. Lower rank shows first. The top-level items of one project are siblings. |
| revision | An integer that starts at 0. See "Revision". |
| assignee | A person or an agent name, for example `claude-code`. Optional. 1 to 100 characters. |
| labels | A set of labels. Each label has 1 to 50 characters: lowercase letters, digits, `-` and `_`. |
| repositories | A set of git remote addresses: the code that the work is about. Taskman stores each address as host and path, without scheme, user, port or `.git`, for example `github.com/vkroz/taskman`. Taskman refuses a local path, a relative path and `localhost`, because they name a different place on each machine. An item without own repositories inherits the repositories of its nearest ancestor that has them. |
| pull requests | A list of https URLs of the pull requests that belong to the item, in the order they were added. Taskman makes no call to GitHub or another host and shows no pull request status. It shows a link of the form `https://github.com/OWNER/REPO/pull/N` as `OWNER/REPO#N`, and any other link in full. |
| created | Time and author of the creation. |
| changed | Time of the last change to any field, comment, link or label. |

### Comment

A comment replaces a journal entry.

| Field | Rule |
| --- | --- |
| id | An integer that Taskman gives the comment. It is unique across all items and does not change. |
| kind | `comment`, `decision`, `progress`, `handoff`, `summary`, `verification` or `review`. A `comment` is a discussion comment or a reply. |
| result | A `verification` comment has `pass`, `fail` or `blocked`. A `review` comment has `pass` or `fail`. Other comments have no result. |
| author | 1 to 100 characters: the `--actor` value. Without it, the person of the token (decision M1). |
| text | Markdown text. It must not be empty, except on a deleted comment, which has an empty text. |
| revision | The item revision when Taskman stored the comment. |
| created | The time of the comment. |
| reply_to | Only on a reply: the `id` of the first comment of its thread, on the same item. A reply has the kind `comment`. It can answer a comment of any kind. A reply to a reply joins the thread of the first comment, so threads have one level. |

Only a comment of kind `comment` can change, replies included. Its owner can edit or delete it while the item is not done. The owner is the person of the token that added it: the author is `<person>` or `NAME for <person>`. Only a request with that person's token can change it, with or without `--actor`. An edit replaces the text and marks the comment `edited`. A delete empties the text and marks the comment `deleted`; the comment keeps its ID, its place and its replies. A deleted comment does not change again. A reply to a deleted comment is allowed only while it has replies. An edit or a delete changes no revision of the item, of an ancestor or of the comment. Comments of the other kinds are evidence: nobody can change or delete them.

### Dependency link

A link says that one work item depends on another work item in the same project. A link can not make a cycle. Taskman includes parent completion when it checks for cycles: a parent closes after its children, so a child can not depend on its parent or on an ancestor.

### Activity entry

Taskman writes one activity entry for each change to a work item.

| Field | Rule |
| --- | --- |
| item | The work item. |
| field | The changed field: `created`, `title`, `description`, `status`, `draft`, `type`, `rank`, `assignee`, `labels`, `repositories`, `pull_requests`, `dependencies` or `comment`. |
| old value, new value | The values before and after the change. For `description`, Taskman stores the full old and new text. For `comment`, the old value is `#ID`, the ID of the comment, and the new value is `edited` or `deleted`; no activity entry holds comment text. |
| author | Who made the change: the `--actor` value. Without it, the person of the token (decision M1). |
| time | The time of the change. |

Adding a comment makes no activity entry: the comment itself is the record. An edit or a delete of a comment makes one, with field `comment`.

### Person and token

A Taskman server keeps these two entities. The CLI never opens the database; it sends a token with each call.

| Entity | Fields |
| --- | --- |
| Person | A name of 1 to 60 characters, unique, and the time of creation. |
| Token | The person, a SHA-256 fingerprint of the token, a label (the name), a kind, and the times of creation, expiry, last use and revocation. The token text is not stored. |

The kind is `machine_login` (from `taskman auth login`; no expiry), `personal_access_token` (made on purpose; 90 days by default) or `browser_session` (a sign-in of the web UI; 30 days).

A person who signs in with Google has the email address as the name. The server also keeps a short-lived `logins` record for each browser login: hashes of its state and of its one-time code, the checks of the login, and for a sign-in of the web UI the page to return to. It holds no token. Each new login deletes a record after 1 day when Google signed in a person who may use the server, and after 1 hour in all other cases, also when the sign-in returned with an error.

On a server, the author of a change is the person of the token. When the caller gives `--actor NAME`, the author is `NAME for <person>`.

## Lifecycle rules

Each rule of epic requirement R1 applies to the SQL model as follows.

| Rule | SQL model |
| --- | --- |
| Drafts | A new item has draft true. `task finalize` sets it to false when the item meets the definition of ready: a title, a description beyond a first heading that repeats the title, at least one repository on the item or an ancestor, and a latest `review` comment with result `pass` at the current revision. Otherwise `task finalize` names each check that fails. The review text gives the result of each check of the reviewer checklist: outcome, scope, observable acceptance criteria, local verification for each criterion, reproduction with expected and actual behavior for a bugfix, dependencies with their order, size, code context, and clarity. `taskman guide` and plugins/tm/rules/task-composition.md describe each check. A draft can not become active or done. An item can not become active when an ancestor is a draft. An edit accepts an empty description only while the item is a draft. Without a description, an edit keeps the current one. |
| Close gates | `task done` needs: no open descendant, no unfinished dependency on the item or an ancestor, a `summary` comment at the current revision, and the latest `verification` comment at the current revision with result `pass`. |
| Immutability | The change of status to `done` is the last change to an item. After it, the item accepts no change and no comment: no field, link, label, repository, assignee or rank changes (decision M2). |
| Revision | The revision increases by 1 when the description, type, dependencies or repositories change, and when a `decision` or `progress` comment is added. A `comment` comment does not change any revision, and an edit or a delete of a comment does not change any revision. When an item gets a new revision, a new child, a discarded child, or a status change, the revision of each ancestor increases by 1. Assignee, labels, pull requests and rank do not change the revision: a pull request link is evidence, not scope, so it does not make a review stale. |
| Cycles | `task edit` refuses a dependency that makes a cycle, with parent completion included. |
| Task is a leaf | A `task` or `bugfix` can not have children. A change of the type to `task` or `bugfix` is refused when the item has children. |
| Discard | Only a draft with no children and no item that depends on it can be discarded. Discard deletes the item with its comments, links, labels, repositories, pull requests and activity. The key number is not used again. |
| Rank | `task edit --position` moves an open item among its siblings. A top-level item moves only among the top-level items of its project. A done item keeps its rank. Moving one item does not change the rank of a done sibling. |
| Readiness | An item is ready when it is not done, and the item and all its ancestors are finalized, not done, and have no unfinished dependency. |

## Transactions and locking

Each lifecycle operation runs in one database transaction. An operation reads, checks the rules and writes in that transaction. Two operations on the same project can not interleave. If a check fails, the transaction stops and the database does not change.

Key numbers come from the project's next number in the same transaction. Two writers can not get the same key.

## Commands and UI

| Command | Meaning |
| --- | --- |
| `task new`, `task finalize`, `task status`, `task done` | The life cycle. Commands accept and print keys such as `TM-42`. `task new` without `--parent` needs `--project KEY`. `task done KEY` is short for `task status KEY done`. |
| `task edit` | Changes one or more parts of an open item in one transaction: title, description, type, position, assignee, labels, dependencies, repositories and pull requests. If one change is refused, nothing is saved. |
| `task list` | Lists items. The filters combine: `--project`, `--parent`, `--recursive`, `--status`, `--type`, `--assignee`, `--label`, `--ready` and `--search`. |
| `task show`, `task context` | One item. `task show --history` adds the activity; `--deps` adds the unfinished dependencies and the dependents. `task context` is for agents: the item and everything related to it. |
| `task comment` | Adds a comment (`--kind`, `--reply-to`, `--actor`, `--result`, and `--body` or `--body-file`). `--kind` is required without `--reply-to`. With `--reply-to ID`, the kind is `comment`, and another kind is refused. `--edit ID` with `--body` or `--body-file` edits an own comment of kind `comment`; `--delete ID` deletes it. Neither takes `--kind`, `--result` or `--reply-to`, and `--delete` takes no text. |
| `project check` | Checks dependency links for unknown keys and cycles. |
| `project create KEY [--name NAME]`, `project list [--json]` | Creates a project without items. Lists the projects in the order of the UI sidebar. |
| none | The CLI does not discard items. Only people do, in the UI. |

The UI shows comments, activity, assignee, labels, repositories and pull requests in the item details. The pull requests of an item show first, then those of its descendants as a tree that mirrors the item hierarchy: each descendant on the path to a pull request shows its key and title, with its pull requests and its own descendants indented under it. Done descendants are included. `task show` prints the same tree, and `task show --json` and `task context` give it as `descendant_pull_requests` (key, title, type, parent key, status, depth and links of each descendant). The UI can set the assignee, labels, repositories and pull requests, change the title, the description and the status of open work, and add comments.

### Output

The JSON output of `task show --json` and `task context` has these keys:

- `id` is the key.
- `path` is the location (see below).
- `frontmatter` has the fields of the work item. Its `journal` list has the comments in the journal entry form (`id`, `kind`, `actor`, `at`, `text`, `revision`, `result`, `reply_to` on a reply, `edited: true` on an edited comment and `deleted: true` on a deleted comment). Replies are in the same list, in time order.
- `body` is the description.

`task context` also gives `activity` for the item, `cursor`, and `checkout`: the git remotes of the current directory and the one that is a repository of the item. `task show --json --history` gives `history`; `--deps` gives `waiting_on` and `dependents`.

The location of an item in the CLI is `server:<key>`, for example `server:TM-42`. The `path` field of JSON output gives the location. The text output of a command gives the key. `task new` prints only the key. Error messages that list children list their keys.

`task show` without `--json` prints the item as Markdown: a frontmatter block with the fields, then the description.

### Last change

`Item.modified` is the time of the last change (the `changed` field). The UI uses it for the "recently done" panel.

## Inputs from feature 261108001

| Input | Answer |
| --- | --- |
| Locking across one lifecycle operation | One transaction for each operation. See "Transactions and locking". |
| Checks that assume 9-digit IDs | Removed in task 261109011. Keys follow the key rule above. |
| Location | `<backend>:<key>`. |
| `worktree-status` | Removed in feature 261109005. |
| Last change time | The `changed` field. The contract suite checks it. |
| `migrate` | Removed in feature 261109005. |

## Out of scope

- Custom workflow states, sprints, estimates and due dates.
- Permissions. Each person with a valid token reads and changes every project. Only administrators (`TASKMAN_ADMINS`) manage the tokens of other people.
- Attachments.
- Edits and deletes of decision, progress, handoff, summary, verification and review comments.
- Import from `tasks/` files. SQL storage starts empty (decision D4, confirmed on Nov 9, 2026).

## Decisions

- **M1 Author of a change (agreed Nov 9, 2026).** Every command that changes an item accepts an optional `--actor NAME`. Without it, the author is the person of the token. The author goes into the activity entry and into comments.
- **M2 Done items (agreed Nov 9, 2026).** The change of status to `done` is the last change to an item. After it, nothing changes: not fields, links, labels, assignee, rank or comments. Today the UI can still reorder done items; that stops.
- **M3 `record` becomes `comment` (agreed Nov 9, 2026).** The new name matches the model. Feature 261109005 moved the plugin skills to `comment` and kept `record` as an alias for older plugin installs.
- **M4 JSON shape (agreed Nov 9, 2026).** `show --json` and `context` keep today's keys, with comments in `frontmatter.journal`. A Jira-like shape (for example `fields` and `comments`) is not planned; feature 261109005 kept this shape.
- **M5 Project selection (agreed Nov 9, 2026).** A repository does not select a project. The item key identifies the item and its project. A new top-level item names its project with `--project KEY`; listings show all projects unless `--project` limits them.
