# Taskman specification

This document defines what Taskman does and the rules that it enforces. The [architecture](architecture.md) explains how it does so. The [user guide](user-guide.md) gives the steps for daily work.

## Purpose

Taskman keeps the work items of software projects on one server, for people and coding agents. It has two aims:

- Each item is clear enough to execute before work starts.
- Any agent can continue the work of another agent from the records, without the earlier conversation.

Taskman does not do these things:

- It does not start agents and does not give work to them. A person does.
- It does not run tests. It records the checks and results that an agent or a person reports.
- It does not deploy the applications that you develop with it.
- It has no custom statuses, sprints, estimates, due dates or attachments.
- It does not hold goals yet. A project is the highest level.

## People, agents and authors

Each request to the server has a token, and each token belongs to one person. An agent uses the token of its person.

Taskman records the author of each change and each comment:

- The author is the person of the token, for example `ada@example.com`.
- An agent gives its name with `--actor`. The author is then `Claude Code for ada@example.com`. The name has 1 to 35 characters.

Every person with a valid token can read and change all projects. Only administrators can see, create and revoke the tokens of other people.

## Projects

A project holds the items of one product. One server holds many projects.

| Field | Rule |
| --- | --- |
| Key | 2 to 10 uppercase letters or digits. The first character is a letter. Example: `TM`. The key cannot change. |
| Name | 1 to 200 characters. The default is the key. |

A project exists when a person creates it, or when its first item is created.

## Work items

A work item, or item, is one unit of work.

| Field | Rule |
| --- | --- |
| Key | The project key and a number, for example `TM-42`. Taskman never uses a number again, also after a person deletes the item. |
| Type | `epic`, `feat` (feature), `task` or `bugfix`. |
| Title | 1 to 200 characters. |
| Description | Markdown text with the requirements. |
| Status | `backlog`, `active` or `done`. |
| Draft | Yes for each new item, until someone finalizes the item. |
| Parent | One item of the same project, or none. The parent cannot change. |
| Dependencies | Items of the same project that must be done first. |
| Position | The place among the items with the same parent. |
| Assignee | One person or agent, 1 to 100 characters. Optional. |
| Labels | Each label has 1 to 50 characters: lowercase letters, digits, `-` and `_`. |
| Repositories | Addresses of the git repositories that the work changes, for example `github.com/OWNER/NAME`. |
| Pull requests | `https` links to the pull requests of the item. |
| Revision | A number that Taskman increases when the content changes. See [Revision](#revision). |

**Hierarchy.** An `epic` or a `feat` can have children of every type. A `task` or a `bugfix` cannot have children.

**Dependencies.** Taskman refuses a dependency that makes a cycle. A parent closes after its children, so an item cannot depend on its own ancestor.

**Repositories.** Taskman stores the host and the path, without the scheme, the user, the port or `.git`. It refuses local paths and `localhost`, because they name a different place on each computer. An item without repositories inherits those of its nearest ancestor that has them.

**Pull requests.** Taskman shows a GitHub link as `OWNER/REPO#N`. It does not contact GitHub and does not show the state of a pull request. An item also shows the pull requests of its descendants.

## Life cycle

A new item is a draft in the status `backlog`. Work on it goes through these steps:

1. A person or an agent refines the draft and reviews it.
2. Someone finalizes the draft. The scope is then agreed.
3. An agent or a person sets the status to `active` and does the work.
4. They record a summary and a verification.
5. They set the status to `done`. The item is then closed.

An open item can also move from `active` back to `backlog`.

### Definition of ready

Taskman finalizes a draft only when all these conditions are true:

- The title is not empty.
- The description has more than a heading that repeats the title.
- The item or an ancestor has a repository.
- The latest review comment has the result `pass` and is current.

The review comment gives the result of each check of the reviewer checklist. `taskman guide` prints that checklist. Taskman checks that a review passed. It does not judge the text.

The `tm` plugin instructs agents to finalize an item only after a person says yes. The server does not enforce this rule.

### Start conditions

An item can become `active` only when all these conditions are true:

- The item and its ancestors are finalized.
- No ancestor is done.
- The dependencies of the item and of its ancestors are done.

An open item that meets these conditions is **ready**. A finalized open item that does not meet them is **blocked**.

### Close conditions

An item can become `done` only when all these conditions are true:

- The item meets the start conditions.
- All its descendants are done.
- It has a current summary comment.
- Its latest verification comment has the result `pass` and is current.

A done item never changes. Taskman refuses new comments, field changes and a new position. A later change needs a new item that refers to the closed one.

### Revision

A review, summary or verification comment applies to one revision of the item. It is current while that revision is the current one. After the revision increases, the comment is out of date and does not count.

These changes increase the revision of the item:

- a change of the title, description, type, dependencies or repositories
- a new decision or progress comment

These changes increase the revision of each ancestor:

- each change that increases the revision of a descendant
- a change of the status of a descendant
- a new or a deleted descendant

All other changes keep the revision, for example of the assignee, labels, pull requests or position.

Taskman does not detect changes in your code. A verification comment therefore names the git commit that it checked.

### Deletion

Only the workspace UI (user interface) deletes items. The CLI has no command for it, and the plugin tells agents not to delete. The item must be a draft without children, and no other item can depend on it. The deletion removes its comments and its history.

## Comments

| Kind | Purpose | Result |
| --- | --- | --- |
| `comment` | A question, a note or an answer. | None |
| `progress` | What changed since the last comment. | None |
| `decision` | A choice and its reason. | None |
| `handoff` | Where the work stopped, and what the next agent needs. | None |
| `summary` | What changed, why, and what remains. | None |
| `verification` | The checks, the commands and their results. | `pass`, `fail` or `blocked` |
| `review` | The result of each check of the reviewer checklist. | `pass` or `fail` |

**Replies.** A reply has the kind `comment` and can answer a comment of any kind. Threads have one level: a reply to a reply joins the same thread.

**Edits and deletion.** Only a comment of the kind `comment` can change, and only while the item is open. Its owner is the person whose token added it. The owner can edit it or delete it, also when an agent wrote it. An edit with the same text changes nothing. A deleted comment with replies stays as a placeholder.

**Evidence.** Comments of all other kinds are evidence and never change.

## History

Taskman records each field change with the old value, the new value, the author and the time. The history shows that a comment was edited or deleted, without its text.

## Command-line interface

`taskman` is the command-line interface (CLI), and `tm` is a second name for it. It makes every change that the workspace UI makes, except deleting items. The advanced filter and the views All, Attention, Draft and Blocked exist only in the UI.

- **All or nothing.** One command can change more than one field. If Taskman refuses one change, it saves none.
- **Context for agents.** `taskman task context` prints, as JSON (JavaScript Object Notation), the item with its ancestors, descendants, dependencies, comments and history. It also prints a cursor. With that cursor, the next call prints only what is new.
- **Exit codes.** Code 0 means that the command succeeded or that there was nothing to change. Codes 1 and 2 mean an error, and the message gives the reason. Without a server, each command on items exits with code 2.

`taskman guide` prints the life cycle and the rules. `--help` after a command prints its options.

## Workspace UI

The server hosts the workspace UI, a web page for people.

### Views

| View | Items that it shows |
| --- | --- |
| All | All items, done items included. |
| Attention | Open items that wait for a person or for the next agent. Each item has one of these reasons: its current verification failed or is blocked, its latest evidence comment is a handoff, or it can close. |
| Draft | Drafts. |
| Ready | Finalized items in the backlog that are ready. |
| Active | Items with the status `active`. |
| Done | Closed items, the newest first. |
| Blocked | Finalized open items that are not ready. |

All opens on the first visit. After that, the browser keeps the last view that the person selected, and opens it for an address that names no view. A link that names a view opens that view and does not change the kept one.

A project, a search and filters limit each view. The filters are state, type, assignee, label and draft. The advanced filter combines conditions on item fields. The address of the page holds the view, the filters and the open item, so a person can share it.

### Item page

The item page shows the title, the description, the fields, the children, the pull requests, the dependencies and the timeline of comments.

An open item has one checklist, above the field **Status**. It shows the steps before the item moves to its next state:

| State | Steps | Last step |
| --- | --- | --- |
| Draft | Title, description, repository, passing review | **Finalize** |
| Blocked | The items to finish or finalize first | None |
| Ready | None | **Start** |
| Active | Children done, summary, passing verification | **Mark done** |

Each open step has a button or a link to the place where a person completes it. For a step of an agent, the button copies the command. The completed steps are one line that expands. The button of the last step shows only when no step is open. If all steps of a ready item are already complete, such as for a parent with closed children, the last step is **Mark done**.

A person edits an open item in place: the title, description, status, assignee, labels, repositories and pull requests. Only the CLI changes the type and the dependencies. The status field offers only the moves that the life cycle allows, and gives the reason for each other move.

If two people change the same title or description, the second person must choose. They can load the other text or replace it. The page keeps their own text until they decide.

### Updates

The page reads new data every 5 seconds while its browser tab is visible. An update does not replace text that a person types. When the server does not answer, the page keeps the last data and shows that it is offline.

The page also works on a phone. It has a light and a dark theme, and keyboard shortcuts for the most used actions.

## Tokens

| Kind | How a person gets it | When it ends |
| --- | --- | --- |
| Machine login | `taskman auth login` in a browser | When someone revokes it, when the person logs out, or when a new browser login on the same computer replaces it |
| Personal access token | The Tokens page or `taskman auth token create` | After 90 days, or when someone revokes it |
| Browser session | A sign-in to the workspace UI | After 30 days, when the person signs out, or when someone revokes it |

Taskman shows the value of a token one time. A revoked token stops at the next request.

**Person names.** Each token stands for one person. The name has 1 to 60 characters. It cannot contain ` for ` or start with `for `, because Taskman writes the author of an agent's change as `AGENT for PERSON`. The server refuses an older token of a person with such a name.

## Coding tools

The `tm` plugin gives Claude Code, Codex and GitHub Copilot the same skills: define, design, review, plan, implement and validate work. All tools use the same items. The plugin also has skills for code review, code comments, commits and documentation.

`taskman channel` is experimental. It sends the new comments of one item into a running Claude Code session.

## Where the server runs

The server runs on your computer in Docker, or on Google Cloud. The [operations runbook](operations-runbook.md) gives the steps and lists the services that Amazon Web Services (AWS) needs.
