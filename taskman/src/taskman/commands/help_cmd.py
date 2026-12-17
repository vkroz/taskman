"""`help` command — print the taskman storage model documentation.

This is the in-tool source of truth for the storage model, keys, lifecycle
and invariants. For per-command syntax, use
``taskman <command> --help``.

Module named ``help_cmd`` (not ``help``) to avoid shadowing the builtin.
"""
from __future__ import annotations

import typer

_HELP_TEXT = """\
TASKMAN — Shared work items for coding agents and people

This help documents the storage model and the lifecycle rules. For command
syntax, run `taskman <command> --help`. For the command list, run
`taskman --help`.

================================================================================
STORAGE
================================================================================

  Taskman keeps work items in a SQL database: SQLite (the default) or
  Postgres. An administrator runs `taskmanctl db upgrade` to create the
  schema, and again when a Taskman release changes it. It does nothing when
  the schema is current. An agent that gets a schema error stops and reports
  it to the person.

  With TASKMAN_SERVER_URL set, or after `taskman auth login`, commands work
  through a Taskman server and open no database: the server of the variable,
  else the server of the current context (`taskman config`).
  `taskman auth status` shows which one applies.

  `taskmanctl` sets up and controls the local Taskman server in Docker:
  init, start, stop, restart, status, logs and db upgrade. Administrators
  run it; agents use `taskman` only and never run `taskmanctl`.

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
             discard.
  type       epic | feat | task | bugfix. A bugfix is a task that fixes a
             bug. Change the type with `convert`.
  status     backlog | active | done.
  draft      A new item is a draft until `finalize`. See DEFINITION OF READY.

  A new top-level item needs --project KEY; Taskman creates the project on
  first use. A child gets the project of its parent. Dependencies stay inside
  one project. A command finds the item and its project from the key. For
  an unknown key, every command prints `Error: item not found: KEY` and
  exits with code 1.

  A comment has a kind: decision, progress, handoff, summary, verification
  or review. A verification comment has a result: pass, fail or blocked. A
  review comment has a result: pass or fail. Nobody can change or delete a
  comment.

  Each change to a field writes an activity entry with its author and time.
  The author is the --actor value. Without it, the author is the person of
  the token on a server, or the git user.name with a local database. On a
  server, --actor NAME gives the author `NAME for <person>`.

================================================================================
LIFECYCLE
================================================================================

  new       Create a draft work item (top-level with --project, or nested
            with --parent). Give the title as TITLE or with --title.
  finalize  Clear the draft marker when the item meets the definition of
            ready. Otherwise name each check that fails.
  move      Change status. Children keep their own status.
  convert   Change an item's type. An item with children cannot become a task.
  close     Mark a completed item done. Requires all descendants and
            dependencies done, a current summary, and a current passing
            verification.
  list      List items in the order set in the UI or with `reorder`; --json
            for agents.
  ready     List the items that can start: open and finalized, with
            finalized ancestors and no unfinished dependency.
  search    Find items by key, slug, title or description text.
  browse    Query items by field and emit JSON that keeps the hierarchy.
  show      Print an item's fields and description.
  locate    Find the item of a key or a copied link, and check that this
            directory is a checkout of one of its repositories.
  context   Read item, ancestors, descendants, dependencies and activity as
            JSON, with a cursor. `--since CURSOR` gives only the comments
            and field changes after that cursor, and the next cursor.
  update    Replace an open item's description using --body-file.
  edit      Change an open item's title and description, with a reason.
  depend    Replace dependencies with repeated --on keys, or --clear.
  waiting-on
            List the unfinished dependencies of an item and its ancestors.
  dependents
            List the open items that depend on an item.
  comment   Add a decision, progress, handoff, summary, verification or
            review comment. `record` is an alias.
  assign    Set the assignee of an open item; `unassign` removes it.
  label     Add or remove labels of an open item.
  repo      Show, replace or clear the repositories of an item: git remote
            addresses such as github.com/OWNER/NAME. Without own
            repositories, an item inherits those of its nearest ancestor.
  pr        Add (--add URL) or remove (--remove URL) pull request links of
            an open item; without options, list the links of the item and
            its descendants as a tree. A link is an https URL. It does not
            change the revision.
  activity  Show the field changes of an item.
  reorder   Move an open item to another position among its siblings.
  discard   Remove an unreferenced draft leaf.
  install   Install the shared plugin using repeated --platform targets.
  channel   Run a Claude Code channel (MCP server on stdin and stdout) that
            pushes new comments of the watched item into the session.
  validate  Check the dependency graph: unknown dependencies and cycles.

================================================================================
DEFINITION OF READY
================================================================================

  `finalize` succeeds only when all of these are true:

  - The description holds more than a first heading that repeats the title.
  - The item or an ancestor names at least one repository (`repo`).
  - The title is not empty.
  - The latest `review` comment has result `pass` and was recorded at the
    current revision. A change that makes the revision advance makes the
    review stale.

  The reviewer, an agent or a person, records the review with
  `taskman comment KEY --kind review --result pass|fail`. Its text gives the
  result of each check of the reviewer checklist:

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
    Open items may change; description, dependency, type, decision and
    progress changes, and child changes, invalidate prior completion
    evidence. Summarize decisions and results before closing. Taskman
    records checks but does not run them.

  - task = leaf. A `task` or `bugfix` item has no children. To add a child
    to one, first `convert` it to `feat` or `epic`.

  - Free type ladder. Any nesting is allowed: epic > feat > task is one
    shape; epic > task and feat > task and feat > feat are equally valid.
    The epic > feat > task ladder is not enforced.

================================================================================
ENVIRONMENT
================================================================================

  Taskman reads these variables from the environment and from a .env file
  at the repository root. A variable in the environment wins over .env.
  Taskman ignores a .env file that git tracks. Keep .env out of git.

  TASKMAN_BACKEND      sqlite (default) or postgres.
  TASKMAN_DATABASE_URL sqlite: sqlite:///absolute/path.db (or sqlite://~/...).
                       Default: ~/.local/share/taskman/taskman.db.
                       postgres: postgresql://user@host:port/dbname.
  TASKMAN_DB_SOCKET    postgres without a URL: the directory of the unix
                       socket, for example /cloudsql/project:region:instance.
  TASKMAN_DB_NAME      postgres without a URL: the database name.
  TASKMAN_DB_USER      postgres without a URL: the database user.
  TASKMAN_DB_PASSWORD  postgres: the password. Optional.
  TASKMAN_DB_PASSWORD_FILE
                       postgres: a file that holds the password, for example
                       a mounted secret. Surrounding whitespace is removed.
                       Set this or TASKMAN_DB_PASSWORD, not both.

  The postgres backend needs the `postgres` extra.

  TASKMAN_SERVER_URL   The address of a Taskman server, for example
                       https://taskman.example.com. When set, every command
                       works through the server and opens no database.
                       https:// is required unless the server runs on this
                       computer.
  TASKMAN_TOKEN        The token for that server. Without it, Taskman uses the
                       token of `taskman auth login`. Where a network proxy
                       adds the token to each request to the server, set
                       TASKMAN_TOKEN=proxy-injected. The proxy replaces it.
  PORT                 The server image only: the port to listen on.
                       Default: 8080.

  Taskman reads TASKMAN_SERVER_URL and TASKMAN_TOKEN from the environment
  only, never from .env: a repository file must not send a token to a host.

  CONTEXTS. A context is a named Taskman server: a name, a backend kind
  (only `taskman`) and a server address. It is not `taskman context KEY`,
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

    taskman config token list [--json]   your tokens on the server of the
                                         current context: ID, name, kind,
                                         created, last used, expires, revoked
    taskman config token create NAME     a personal access token; prints only
                                         the token, one time
    taskman config token revoke ID       the next call with the token fails

  The Tokens page of the workspace UI (SERVER/tokens, also in the account
  menu) shows the same list, makes personal access tokens and revokes
  tokens. On a machine without a browser, make a personal access token there
  or with `taskman config token create`, then run `taskman auth login
  --with-token` on that machine. No command or page shows a token's value
  again.

  ADMINISTRATORS. Only the persons in the server setting TASKMAN_ADMINS see
  and revoke the tokens of other people, on the Admin page (SERVER/admin) or
  with these commands. Other people get an authorization error (exit code 1).

    taskman config token list --all              each person and their tokens
    taskman config token create [NAME] --person PERSON
                                                 a 90-day personal access token
                                                 for PERSON; a new name adds
                                                 the person
    taskman config token revoke ID --any-person  revoke the token of anyone

  `taskman token create --person NAME` writes a personal access token
  into the database of the storage settings, on the machine of the server.
  With a server set, it needs `--database`.

  Browser login on the server needs TASKMAN_GOOGLE_CLIENT_ID,
  TASKMAN_GOOGLE_CLIENT_SECRET (or _FILE), TASKMAN_PUBLIC_URL, and
  TASKMAN_ALLOWED_EMAILS (addresses) or TASKMAN_ALLOWED_DOMAINS (Google
  Workspace organizations: every member may sign in).

  Examples (.env):

    # SQLite, one shared file for all repositories (no settings needed)
    TASKMAN_BACKEND=sqlite

    # Local Postgres
    TASKMAN_BACKEND=postgres
    TASKMAN_DATABASE_URL=postgresql://taskman@localhost:5432/taskman
    TASKMAN_DB_PASSWORD=change-me

    # Cloud SQL through its unix socket (Cloud Run)
    TASKMAN_BACKEND=postgres
    TASKMAN_DB_SOCKET=/cloudsql/project:region:instance
    TASKMAN_DB_NAME=taskman
    TASKMAN_DB_USER=taskman
    TASKMAN_DB_PASSWORD=<Cloud Run sets it from Secret Manager>
"""


def help_cmd() -> None:
    """Print the taskman persistence model documentation."""
    typer.echo(_HELP_TEXT)
