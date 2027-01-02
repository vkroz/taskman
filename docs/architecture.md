# Taskman architecture

This document explains how Taskman works inside, and why. It is for people who change Taskman or examine its design. The [specification](specification.md) defines what Taskman does and the terms, for example item, draft and revision.

## Overview

Taskman is one Python program with two commands:

- `taskman` is the command-line interface (CLI) for people and agents. It sends each operation to a Taskman server. It never opens a database.
- `taskmanctl` sets up, controls and runs the server.

```text
person ──> browser ─────────┐
                            ├──> Taskman server ──> SQL database
agent ───> taskman CLI ─────┘    checks tokens      Postgres or SQLite
                                 checks the rules
```

**Why only the server opens the database.** One place checks the rules, so no client can skip them. An agent computer needs one token and no database access.

## Components

All Python code is in `taskman/src/taskman/`.

| Component | Code | Responsibility |
| --- | --- | --- |
| CLI | `cli.py`, `commands/` | Reads arguments, calls the server, prints results and sets exit codes. |
| Server control | `ctl.py`, `commands/init.py`, `commands/stack.py`, `commands/serve.py`, `commands/db.py`, `local/compose.yaml` | Runs the local server in Docker. Upgrades the schema and manages tokens. |
| Server | `server.py`, `login.py` | Checks the token of each request. Runs operations. Signs people in. |
| Life cycle | `lifecycle.py`, `model/` | Checks all rules of work items. |
| Store interface | `storage/store.py` | The operations of a store: read, create, save, delete, reorder. |
| SQL store | `storage/sql_store.py`, `sql.py`, `schema.py`, `accounts.py` | Keeps items, people and tokens in SQLite or Postgres. |
| Remote store | `storage/remote.py` | The store of the CLI. It sends whole operations to the server. |
| Workspace UI (user interface) | `commands/ui.py`, `commands/workspace.html` | One web page and its queries. |
| Installer | `commands/install.py` | Installs the `tm` plugin in Claude Code, Codex, GitHub Copilot and Grok Build. |
| Channel | `commands/channel.py` | Sends new comments into a Claude Code session, through the Model Context Protocol (MCP). |

The `tm` plugin is in `plugins/tm/`. It contains only text: skills, agents and rules. All changes of items go through the CLI.

## Flow of a change

1. The CLI sends the name of the operation, its arguments and the token.
2. The server finds the person of the token and starts one write transaction.
3. The life cycle reads the items and checks the rules.
4. The store writes the change and a history entry with the author.
5. The transaction commits. If a step fails, the database does not change.

Each request is one whole operation, for example `close`. The workspace UI uses the same life cycle and the same store.

## Storage

### Databases

| Database | Use |
| --- | --- |
| Postgres 16 | The shared server and the local server of `taskmanctl init`. Taskman connects with a URL or a unix socket. |
| SQLite | A server that runs by hand, and the tests. One file, without a database server. |

Both databases use the same tables and the same code. `tests/test_storage_contract.py` runs the same cases on both.

### Tables

| Table | Content |
| --- | --- |
| `projects` | The key, the name and the next item number. |
| `items` | One row for each item, with its fields, its position and its revision. |
| `labels`, `repositories`, `pull_requests`, `dependencies` | The lists of an item. |
| `comments` | Comments with kind, result, author, text and revision. A reply names the first comment of its thread. |
| `activity` | One row for each field change, with the old and the new value. |
| `persons`, `tokens` | People, and the fingerprint, name, kind and times of each token. |
| `logins` | The steps of each Google sign-in that is not complete. |
| `schema_versions` | The schema versions of this database. |

The change of a description stores the full old and new text. An edit or a deletion of a comment stores no comment text.

### Schema versions

`schema.py` holds the list of schema versions. `taskmanctl db upgrade` applies the missing ones in order, in one transaction. A server does not start when the schema is older, newer or incomplete.

Versions only go forward, so a rollback works only between versions with the same schema.

### Concurrency

Agents change items at the same time. Each change is one transaction that holds the write lock of the database:

- SQLite takes the lock with `BEGIN IMMEDIATE`. Postgres uses an advisory lock.
- A change waits 30 seconds for the lock, then stops with an error.
- The server takes the same lock for reads, so that one answer never mixes two states. A read can wait for a change.

The number of a new item comes from its project row in the same transaction. Thus two items never get the same key.

The server uses one database connection for all requests. If the connection is lost, the server opens a new one. It tries to start a transaction 3 more times, after 0.5, 1 and 2 seconds. It never repeats a transaction that started, so it never writes a change twice.

## Tokens

A token is a random string with the prefix `tmn_`. It stands for one person. The database keeps only its SHA-256 fingerprint, so nobody can read a token from the database.

The CLI sends its token only over HTTPS, or over HTTP to the same computer. It does not follow redirects. It reads the server address and the token from the environment or from its own files, never from a file of a repository. Thus a repository cannot send a token to another host.

**A copied token works on every computer.** Taskman does not bind a token to a computer. The list of tokens shows the last use of each one, so that a person can find a copy and revoke it.

**Administrators.** The server reads their names from `TASKMAN_ADMINS` when it starts, not from the database. Thus the operator controls the role with the deployment, and the first administrator needs no extra step.

## Sign-in

### CLI

`taskman auth login` uses a Google OAuth (Open Authorization) client of the server:

1. The CLI starts a listener on `127.0.0.1` and opens `/auth/cli` in the browser. It sends a random state and the hash of its own secret. This method is Proof Key for Code Exchange (PKCE, RFC 7636).
2. The server sends the browser to Google. Google returns it to `/auth/callback` with a code.
3. The server exchanges the code with Google for the identity of the person. It checks the issuer, the audience, the expiry, the nonce and that the email address is verified.
4. The server checks that the person can sign in: by email address, or by the Google Workspace organization that Google reports in the `hd` claim.
5. The server sends the browser to the listener of the CLI with a one-time code. The CLI exchanges the code and its secret for a machine login.

A sign-in works one time, within 10 minutes. The one-time code works for 2 minutes. The database keeps these steps, so that each instance of the server can continue a sign-in.

### Browser

The UI signs a browser in at `/auth/web`, with Google, or with a personal access token when Google sign-in is off. The browser gets a session token in a cookie with `HttpOnly` and `SameSite=Lax`. With HTTPS, the cookie also has `Secure`.

A sign-in completes only in the browser that started it. Without this rule, an attacker can send a person a link that signs them in to the account of the attacker.

## HTTP API

| Address | Purpose | Access |
| --- | --- | --- |
| `/api/v1/...` | The API of the CLI. | Token in the `Authorization: Bearer` header |
| `/`, `/items/KEY`, `/tokens`, `/admin` | The workspace UI. | Browser session |
| `/api/...` | The API of the workspace UI. | Browser session |
| `/auth/...` | Sign-in and sign-out. | None |
| `/healthz` | The process runs. | None |
| `/readyz` | The database answers. Otherwise, the status is 503. | None |

Main requests of `/api/v1`:

| Request | Purpose |
| --- | --- |
| `GET whoami` | The person, the role and the kind of the token. |
| `GET items`, `GET items/KEY`, `GET projects` | Reads. |
| `POST operations/NAME` | One operation of the life cycle. `OPERATIONS` in `server.py` lists the names. |
| `GET tokens`, `POST tokens`, `POST tokens/ID/revoke` | The tokens of the caller. |
| `GET admin/tokens`, `POST admin/tokens`, `POST admin/tokens/ID/revoke` | The tokens of all people, for administrators. |

An error of `/api/v1` is JSON (JavaScript Object Notation) with a kind and a message. An error of the API of the UI has only a message. These are the main statuses of `/api/v1`:

| Status | Meaning |
| --- | --- |
| 401 | The token is not valid. |
| 403 | The person does not have the necessary role. |
| 409 | The store refused or could not save the change. |
| 422 | The life cycle refused the operation, or a value is not valid. |
| 500 | The server failed, for example because the database does not answer. |

In the API of the UI, 409 means that the title or the description changed after the editor opened.

**JSON of an item.** `taskman task show --json` and `taskman task context` give an item with these keys:

| Key | Content |
| --- | --- |
| `id` | The key of the item, only in `context`. In `show`, read `id` in `frontmatter`. |
| `path` | The location, for example `server:TM-42`. |
| `frontmatter` | The fields of the item. Its list `journal` holds the comments. |
| `body` | The description. |

**Protection of the UI.** A request that changes data needs the header `X-Taskman` and an `Origin` of the same server. Thus another website cannot change data through a signed-in browser. The Content Security Policy permits no scripts and no connections of other sites.

## Workspace UI

The UI is one HTML file, `workspace.html`. It has no framework, no build step and no external files.

These principles guide its design:

- **Show conclusions, not raw fields.** The page shows whether an item can start or close, and what stops it. The server derives this information with the code that enforces the rules.
- **Name the next action.** Each failed check says who can correct it and how.
- **Edit in place.** A field saves when a person leaves it. A failed save keeps the typed text and shows the error.
- **Never lose typed text.** An update from the server does not replace a field in use. The page asks before it discards text.
- **Keep the state in the address.** The view, the filters and the open item are in the URL.
- **Color has a meaning.** It shows a state, a verification result or an interaction. An icon always has a text or a label.
- **Text from items is never markup.** The page builds each element from text, so an item cannot inject a script.

The page asks the server for changes every 5 seconds and sends the tag of its last answer. An unchanged workspace gives an answer without rows. The page stops when it is hidden.

Text has a contrast of at least 4.5:1 in both themes. Below a width of 720 pixels, the page changes to a phone layout. The tests in `tests/ui/` check these rules.

## Deployment

One container image runs everything. Its default command is the server. The same image runs `db upgrade`. The image holds no settings: they come from environment variables and secret files.

| Target | Server | Database | Setup |
| --- | --- | --- | --- |
| Your computer | Docker Compose | Postgres container | `taskmanctl init` |
| Google Cloud | Cloud Run | Cloud SQL | `deploy/gcp/bootstrap.sh`, `deploy/gcp/deploy.sh` |

The [operations runbook](operations-runbook.md) gives the steps. These decisions shape the deployment:

- **The service is public, and Taskman checks the tokens.** Agent computers have no Google identity. A private service with Identity-Aware Proxy or `gcloud run services proxy` needs one for each call.
- **The schema upgrade runs before the service changes.** If the upgrade fails, the old version continues. During a deployment, the old version runs on the new schema. Thus a schema change must stay compatible with the previous version.
- **The repository holds no private values.** Taskman is open source, so `deploy/gcp/example.env` holds only example values. Each operator keeps a copy outside the repository. A committed file for each environment would publish the names of private projects.
- **Passwords stay in Secret Manager.** Cloud Run gives them to the server as environment variables. Mounted files also work, but they need a volume.
- **One script deploys, by hand and from GitHub Actions.** GitHub signs in through Workload Identity Federation, without a stored key. It acts as the deployer service account of one environment. In Cloud Run, this account can change only the service and the upgrade job of that environment, so one environment cannot replace another. The workflow hides private values in its public logs. A private setting that is missing from the mask list of `github-config.sh` can show in these logs. A private deployment repository avoids this risk, but it needs a second repository and a token that expires.
- **One configuration file describes one environment.** The scripts contain no environment names, so the number of environments has no limit. From GitHub, one branch deploys to one environment.
- **Shell scripts create the infrastructure, not Terraform.** Taskman needs about 10 resources. Terraform corrects manual changes, but it adds a state file and a second language. `bootstrap.sh` creates missing resources. It does not remove resources or correct most manual changes.

## Coding tools

`taskman install` uses the plugin commands of each coding tool. Grok Build has no such command, so Taskman copies the plugin to `~/.cursor/plugins/local/tm`. Grok Build also loads the plugins of Claude Code. When the plugin is there, Taskman makes no copy, because each skill would show two times.

Grok Build reads `.cursor-plugin/plugin.json`. Its empty list `rules` keeps the files in `plugins/tm/rules/` out of sessions that do not use Taskman. The skills still read these files.

A new tool needs an entry in `PLATFORMS` in `commands/install.py`, and a branch in `install()` if it updates plugins in another way. The storage and the life cycle do not change.

All these tools read the same skills. The skills call only the `taskman` CLI, so they follow the same rules.

## Limits

- Google is the only sign-in provider. Without it, people use personal access tokens.
- Each read of the item list reads all items of the database. Each open page does this every 5 seconds.
- All requests share one database connection, so the server handles one database operation at a time.
- Anyone can open `/auth/web` and `/auth/cli`. Each request writes a row in `logins`, and Taskman does not limit the rate. At each new sign-in, the server deletes the rows older than 1 hour. For a completed sign-in, it keeps the row for 1 day.
- Taskman has no permissions for single projects.
