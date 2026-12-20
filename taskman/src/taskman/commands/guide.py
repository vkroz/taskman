"""`guide` command: the life cycle, the rules and the settings.

This is the in-tool source of truth for the model, keys, life cycle and
invariants. For the syntax of a command, use ``taskman COMMAND --help``.
"""
from __future__ import annotations

import typer

_GUIDE = """\
TASKMAN — Shared work items for coding agents and people

This guide explains the life cycle and the rules. For the commands, run
`taskman --help` and `taskman task`. For one command, add `--help`.

Taskman calls each unit of work a task. A task of type epic or feat can have
child tasks. This guide also says item for a task of any type.

================================================================================
STORAGE
================================================================================

  The `taskman` CLI works only through a Taskman server. The server keeps
  the work items and checks every rule. The CLI never opens a database.
  Commands use the server of TASKMAN_SERVER_URL, else the server of the
  current context (`taskman config`). `taskman auth status` shows which one
  applies.

  With no server set, every work-item command exits with code 2. Set a
  server in one of these ways:

    taskman config set-context NAME --server URL, then taskman auth login
    taskman auth login --server URL       add the context and log in
    taskmanctl init                       start a local server in Docker

  `taskmanctl` sets up and controls the Taskman server on its machine:
  init, start, stop, restart, status, logs, db upgrade and token. Only
  `taskmanctl` opens the server's database. Administrators run it; agents
  use `taskman` only and never run `taskmanctl`. An administrator runs
  `taskmanctl db upgrade` when a Taskman release changes the schema. An
  agent that gets a schema error stops and reports it to the person.

  Taskman does not read `tasks/` Markdown files. Such files are historical
  text from earlier versions.

================================================================================
ITEMS AND KEYS
================================================================================

  An item has a key, a type, a title, a description, a status, an optional
  parent, dependencies, an assignee, labels, comments and an activity
  history.

  key        <PROJECT>-<number>, for example TM-42. The project key has 2-10
             uppercase letters or digits and starts with a letter. Numbers
             count up per project and are never used again, even after a
             person deletes a draft.
  type       epic | feat | task | bugfix. A bugfix is a task that fixes a
             bug. To change the type: `taskman task edit KEY --type TYPE`.
  status     backlog | active | done.
  draft      A new item is a draft until `task finalize`. See DEFINITION OF
             READY.

  A new top-level item needs --project KEY; Taskman creates the project on
  first use. A child gets the project of its parent. Dependencies stay inside
  one project. A command finds the item and its project from the key. For
  an unknown key, every command prints `Error: item not found: KEY` and
  exits with code 1.

  `taskman project create KEY --name NAME` creates a project without items.
  Without --name, the name is the key. The key keeps its case: `a1` is not a
  key. An existing key exits with code 1. `taskman project list` prints each
  project as `KEY · NAME`, in the order of the UI sidebar, also projects
  without items; --json prints a list of key and name. In the UI, the "+"
  at the Projects heading of the sidebar adds a project.

  A comment has an ID and a kind: comment, decision, progress, handoff,
  summary, verification or review. A verification comment has a result:
  pass, fail or blocked. A review comment has a result: pass or fail. A
  comment of kind comment is discussion: it does not change a revision. A
  reply (--reply-to ID) has the kind comment and joins the thread of the
  first comment. The owner of a comment of kind comment can edit or delete
  it: the person of the token that added it, also when --actor named an
  agent. Other kinds do not change. A deleted comment keeps its ID and its
  replies, with an empty text. An edit or a delete writes an activity entry
  with field comment, old value #ID and new value edited or deleted, and
  changes no revision.

  Each change to a field writes an activity entry with its author and time.
  The author is the --actor value. Without it, the author is the person of
  the token. --actor NAME gives the author `NAME for <person>`.

================================================================================
LIFECYCLE
================================================================================

  The commands of `taskman task`, in the order of the work:

  new       Create a draft: with --project, or with --parent for a child.
  edit      Change the parts of an open item. Options that start with --add-
            and --remove- change one entry of a list; the rest stays. If one
            change fails, nothing is saved.
  finalize  Approve a draft that meets the definition of ready. Otherwise
            name each check that fails.
  list      List items in the order of the plan, which you set in the UI or
            with `task edit --position`. Filters combine. --search reads the
            key, title, description and comments. --ready lists the items
            that can start: finalized, not done, with finalized parents and
            no unfinished dependency.
  context   Read item, ancestors, descendants, dependencies and activity as
            JSON, with a cursor. `--since CURSOR` gives only the comments
            and field changes after that cursor, and the next cursor. The
            changes include edits and deletes of comments. It takes a key or
            a link from Copy link and refuses a link to another server. Its
            field `checkout` gives the git remotes of this directory and the
            one that is a repository of the item, or null.
  show      Print one item. --history adds its field changes. --deps adds
            its unfinished dependencies and the items that wait for it.
  status    Print the status, or set it. Children keep their own status.
  comment   Add a comment, decision, progress, handoff, summary,
            verification or review comment, or a reply with --reply-to ID.
            `--edit ID --body TEXT` replaces the text of your own comment of
            kind comment; `--delete ID` deletes it.
  done      Finish an item. Requires all descendants and dependencies done,
            a current summary, and a current passing verification. It is
            short for `task status KEY done`.

  A summary, verification or review is current when the item did not change
  after it. These changes make it out of date: title, description, type,
  dependencies, repositories, decision and progress comments, and changes
  of child items. Changes of the assignee, labels, pull requests and
  position do not.

  Repositories are git addresses such as github.com/OWNER/NAME. Without its
  own repositories, an item uses those of its nearest ancestor. A pull
  request is an https URL.

  Only people delete tasks, in the UI. Agents never do, and the CLI has no
  command for it.

  `taskman project check` checks the dependencies of all items: unknown
  items and cycles. `taskman install TOOL` installs the plugin with the
  skills. `taskman channel` is experimental: Claude Code runs it as a
  channel (MCP server on stdin and stdout) that pushes new comments of the
  watched item into the session, and edits and deletes of its comments.

================================================================================
DEFINITION OF READY
================================================================================

  `task finalize` succeeds only when all of these are true:

  - The description holds more than a first heading that repeats the title.
  - The item or an ancestor names at least one repository
    (`task edit --add-repo`).
  - The title is not empty.
  - The latest `review` comment has result `pass` and was recorded at the
    current revision. A change that makes the revision advance makes the
    review stale.

  The reviewer, an agent or a person, records the review with
  `taskman task comment KEY --kind review --result pass|fail`. Its text gives
  the result of each check of the reviewer checklist:

  - Outcome: what is true when the item is done.
  - Scope: what is in and what is out.
  - Acceptance criteria: each one is observable.
  - Verification: the exact local check for each criterion.
  - Bugfix: steps to reproduce, expected behavior and actual behavior.
  - Dependencies: each one is named, with its order.
  - Size: a task or bugfix fits one change; a larger item needs children.
  - Code context: the reviewer read the affected code, and the item names
    the affected area.
  - Clarity: no open question and no undefined term.

  Taskman checks that a current review passed; it does not judge the text.

================================================================================
INVARIANTS
================================================================================

  - Closed items are immutable. A done item accepts no change, no comment
    and no new position. Subsequent changes require a new linked item.
    Open items may change. Summarize decisions and results before you finish
    an item. Taskman records checks but does not run them.

  - task = leaf. A `task` or `bugfix` item has no children. To add a child
    to one, first change its type to `feat` or `epic`.

  - Free type ladder. Any nesting is allowed: epic > feat > task is one
    shape; epic > task and feat > task and feat > feat are equally valid.
    The epic > feat > task ladder is not enforced.

================================================================================
ENVIRONMENT
================================================================================

  `taskman` reads these variables from the environment only, never from a
  .env file: a repository file must not send a token to a host.

  TASKMAN_SERVER_URL   The address of a Taskman server, for example
                       https://taskman.example.com. It wins over the current
                       context. https:// is required unless the server runs
                       on this computer.
  TASKMAN_TOKEN        The token for that server. Without it, Taskman uses the
                       token of `taskman auth login`. Where a network proxy
                       adds the token to each request to the server, set
                       TASKMAN_TOKEN=proxy-injected. The proxy replaces it.

  The settings of the server, for example its database, belong to
  `taskmanctl` and the server. README.md describes them for operators.

  CONTEXTS. A context is a named Taskman server: a name, a backend kind
  (only `taskman`) and a server address. It is not `taskman task context KEY`,
  which shows the state of a work item. ~/.config/taskman/config.toml
  ($XDG_CONFIG_HOME/taskman/ when set) holds the contexts and the name of the
  current one, never a token. Commands use the server of the current context.

    taskman config set-context NAME --server URL   add or change a context
    taskman config use-context NAME                make NAME current
    taskman config get-contexts                    list them; * is current
    taskman config current-context                 print the current name
    taskman config delete-context NAME             remove one; its token stays

  `taskman auth login --server URL` signs in through a browser, saves a
  token for that server in ~/.config/taskman/credentials.json, and makes the
  context of that server current. It uses the first context with that
  server, else it adds one: `local` for a server on this computer, else the
  host name, plus `-PORT` when the address names a port. `taskman auth login`
  with no `--server` logs in to the current context. `--with-token` reads a
  personal access token from stdin instead of the browser. `taskman auth
  status` prints `Logged in to URL as PERSON (context NAME).` `taskman auth
  logout` revokes and removes the token of the current server; the context
  stays. A login file from before contexts becomes one current context in
  config.toml at the first command; the login file does not change. The
  login file keeps a `server` key equal to the current server, for earlier
  CLIs.

  TOKENS. Each token has a kind. `taskman auth login` through the browser
  makes a machine login: its name is the --label or the host name, and it
  does not expire. It is valid until you revoke it or run `taskman auth
  logout`. A new login to the same server revokes the machine login that it
  replaces. A personal access token expires after 90 days; you make one on
  purpose. A browser session of the workspace UI expires after 30 days.

    taskman auth token list [--json]   your tokens on the server of the
                                         current context: ID, name, kind,
                                         created, last used, expires, revoked
    taskman auth token create NAME     a personal access token; prints only
                                         the token, one time
    taskman auth token revoke ID       the next call with the token fails

  The Tokens page of the workspace UI (SERVER/tokens, also in the account
  menu) shows the same list, makes personal access tokens and revokes
  tokens. On a machine without a browser, make a personal access token there
  or with `taskman auth token create`, then run `taskman auth login
  --with-token` on that machine. No command or page shows a token's value
  again.

  ADMINISTRATORS. Only the administrators that the server names see and
  revoke the tokens of other people, on the Admin page (SERVER/admin) or
  with these commands. Other people get an authorization error (exit code 1).

    taskman auth token list --all              each person and their tokens
    taskman auth token create [NAME] --person PERSON
                                                 a 90-day personal access token
                                                 for PERSON; a new name adds
                                                 the person
    taskman auth token revoke ID --any-person  revoke the token of anyone

  On the machine of the server, an operator runs `taskmanctl token create
  --person NAME`, `taskmanctl token list` and `taskmanctl token revoke ID`.
  They open the server's database directly and reach the tokens of every
  person, for example before the server has an administrator. On the
  computer of the local server of `taskmanctl init`, they do not open the
  database in Docker: use `taskman auth token create` there.
"""


def guide() -> None:
    """Explain the life cycle and the rules."""
    typer.echo(_GUIDE)
