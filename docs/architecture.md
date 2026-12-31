# Taskman architecture

Taskman is one Python program with two commands:

- `taskman` is the command-line interface (CLI) of people and agents. It reaches work items only through a Taskman server and never opens a database. Without a server, each work-item command exits with code 2 and explains how to set one.
- `taskmanctl` sets up and runs the server. Its commands `serve`, `db upgrade` and `token` open the database.

## Components

| Component | Responsibility |
| --- | --- |
| CLI | `taskman`: reads arguments, opens one store for each command, and reports results and exit codes. |
| Server control | `taskmanctl`: sets up the local Docker stack (`init`) and controls it (`start`, `stop`, `restart`, `status`, `logs`). It upgrades the schema (`db upgrade`) and manages the tokens of every person (`token`). `start` does not upgrade the schema. |
| Lifecycle | Checks every work-item rule: drafts, close gates, immutability, revisions, projects and dependencies. The backends check no rules. |
| Store interface | The storage operations: read, create, create a project, save, change status or type, delete, reorder, and read activity. |
| SQL backend | Keeps items in SQLite or Postgres, as [the data model](data-model.md) describes. A changed field becomes a column update and an activity entry. A new journal entry becomes a comment. Dependencies become links. |
| Remote store | The store of the CLI. It sends reads and whole operations to the server over HTTP and does not know the database. |
| Server | `taskmanctl serve`, the default command of the server image. It checks the token of each call, runs each operation through the lifecycle in one transaction, and answers in JSON. |
| Tokens | A token is a secret string that stands for one person. The database keeps only its SHA-256 fingerprint. Its kind is machine login, personal access token or browser session. |
| Settings | The server address and the token of the CLI come from environment variables or its saved files. The database backend and connection of the server come from environment variables or a `.env` file at the repository root. |
| Workspace UI | One web page that the server hosts. It uses the lifecycle and the store of the server. |
| Installer | Installs the shared plugin into Codex and Claude Code through platform adapters. |

## Flow of a change

1. The CLI sends the operation, its arguments and the token to the server.
2. The server finds the person of the token and starts one write transaction.
3. The lifecycle reads the items, checks the rules, and tells the store what to write.
4. The store writes the change and an activity entry with the author.
5. The transaction commits. If a step fails, it rolls back and the database does not change.

The author is the person of the token. With `--actor claude`, the author is `claude for <person>`.

## Storage technology

- **SQLite.** One database file for all repositories of the user. The default is `~/.local/share/taskman/taskman.db`.
- **Postgres 16.** The `postgres` extra installs the driver, psycopg 3. Taskman connects with a URL or through a unix socket directory, for example `/cloudsql/<connection name>` on Cloud Run. The password comes from an environment variable or a mounted secret file. No error message shows a password or a URL.
- **Schema versions.** `taskmanctl db upgrade` applies each missing version in order, in one transaction, and records it. It also applies a missing version below the highest recorded one. A store refuses a database whose schema is older, newer or incomplete.

## Concurrency

Many agents can change items at the same time. Each change is one transaction that holds the database write lock:

- SQLite takes the lock with `BEGIN IMMEDIATE`.
- Postgres takes a transaction-scoped advisory lock as the first statement of a READ COMMITTED transaction.
- Both wait 30 seconds for the lock, then stop with an error.
- Reads use a snapshot transaction and do not wait for writers.

Key numbers come from the project row in the same transaction, so two writers never get the same key. Taskman does not reuse a discarded key.

## Server

`taskmanctl serve` (hidden from `taskmanctl --help`) listens on `127.0.0.1` and the port in `PORT`, or 8080. With `--host 0.0.0.0`, other machines can reach it, for example in a container. It stops cleanly on SIGTERM.

A change is one operation, for example `close`. No call writes a field directly, so no caller can skip a lifecycle rule.

### Tokens

Each call under `/api/v1/` needs a token in the `Authorization: Bearer` header. Without a valid token, the call gets status 401 and changes nothing. `/healthz` and `/readyz` need no token.

| Kind | Made by | Expires |
| --- | --- | --- |
| Machine login | `taskman auth login` through the browser. Its name is `--label` or the host name. | Never |
| Personal access token | A person, on the Tokens page or with `taskman auth token create` | After 90 days |
| Browser session | A browser that signs in to the web UI | After 30 days |

Schema version 10 gave the existing tokens a kind. A token labeled `browser` became a browser session. Every other token became a personal access token and kept its expiry.

A person manages their own tokens through the server, with `taskman auth token list|create|revoke`:

- `GET /api/v1/tokens` lists the tokens of the caller, with their kind.
- `POST /api/v1/tokens` creates a personal access token for the caller and gives its value one time. The name has 1 to 60 characters.
- `POST /api/v1/tokens/ID/revoke` revokes a token of the caller, from the next call on. The token of another person gets the same answer as a token that does not exist.
- `GET /api/v1/whoami` gives the person, whether they are an administrator, and the ID and kind of the calling token.

An operator manages the tokens of every person with `taskmanctl token`. It opens the database directly, so it runs on the machine of the server:

- `create --person NAME` creates a personal access token and shows it one time. It expires after 90 days, or after `--days`. `taskmanctl init` runs this command inside the server container.
- `list` shows the tokens of every person, without their values.
- `revoke ID` revokes any token.

### Administrators

`TASKMAN_ADMINS` names the administrators: person names, separated by commas. For a person who signs in with Google, the name is the email address. The server reads the list at start and ignores case and surrounding spaces. An empty list means no administrator.

The role comes from this setting, not from the database. Thus the operator controls it with the deployment, and the first administrator needs no extra step. `taskmanctl init` makes the local person the administrator of the local stack. `deploy.sh` passes `ADMINS` of its configuration file.

- `GET /api/v1/admin/tokens` lists each person that the server knows, with their tokens. It shows no secrets or fingerprints.
- `POST /api/v1/admin/tokens` issues a personal access token for `person`, with an optional `label`, and gives its value one time. It expires after 90 days. A new name adds the person.
- `POST /api/v1/admin/tokens/ID/revoke` revokes any active token, also a browser session. An unknown or revoked ID gets status 404.

A person who is not an administrator gets status 403 with an error of kind `authorization`, and the request changes nothing. In the CLI, `taskman auth token list --all`, `create --person NAME` and `revoke ID --any-person` make these calls. The Admin page makes them through the browser session.

### Server and login of the CLI

- A computer uses one server: `TASKMAN_SERVER_URL` when it is set, else the server that `taskman configure` saved. The token comes from `TASKMAN_TOKEN`, or is the saved token of that server.
- Taskman reads these two variables from the environment only, never from a `.env` file. Thus a repository cannot send the token to another host.
- `~/.config/taskman/config.toml` holds the server and no token. Its format can hold several named servers (`contexts`) and the current one; the CLI has no command for the others.
- `~/.config/taskman/credentials.json` holds the saved tokens, one for each server address. Both files have mode 0600 in a directory with mode 0700. A write replaces the whole file.
- When `config.toml` does not exist and the login file names a server (the format before contexts), the first command creates `config.toml` with that server. The login file keeps a `server` key for earlier CLIs.
- `taskman auth status` prints `Logged in to URL as PERSON.`, with `(from TASKMAN_SERVER_URL)` when that variable sets the server. `taskman auth logout` revokes and removes the token, and keeps the server. No command prints a saved token.
- A new `taskman auth login` revokes the machine login that it replaces. A replaced personal access token stays valid. When the server cannot revoke the old token, the login completes with a warning.
- The CLI sends a token over HTTPS, or over HTTP to the same machine. It does not follow redirects.

## Browser login

`taskman auth login` signs a person in with Google and gives this computer its own token. The server must have a Google OAuth (Open Authorization) client (`TASKMAN_GOOGLE_CLIENT_ID`).

1. The CLI starts a listener on `127.0.0.1` and opens `/auth/cli` in the browser. It sends a random state and the hash of its own secret (PKCE, RFC 7636).
2. The server records the login and sends the browser to Google.
3. Google returns the browser to `/auth/callback` with a code. The server trades the code with Google for the person's ID token over HTTPS. It checks the issuer, the audience, the expiry, the nonce and a verified email address.
4. The server checks that this person may sign in. The email address must be in `TASKMAN_ALLOWED_EMAILS`, or the account must belong to a Google Workspace organization in `TASKMAN_ALLOWED_DOMAINS`. Google reports the organization in the `hd` claim of the ID token.
5. The server sends the browser to the CLI's listener with a one-time code. The CLI trades that code and its secret at `/auth/exchange` for a machine login.

Each sign-in works one time and for 10 minutes. The one-time code works for 2 minutes. The person name is the email address. The server keeps the login steps in the `logins` table, so any server instance can serve any step.

A machine without a browser uses a personal access token from the Tokens page (`/tokens`) with `taskman auth login --with-token`. A copy of a token works on any machine; the owner accepted this risk. The Tokens page and `taskman auth token list` show the last use of each token, so a person can find and revoke a copied one.

`/auth/token`, the token page of earlier versions, sends the browser to `/tokens`. `/auth/token/revoke` no longer exists. A sign-in that an earlier version started there ends without a token.

### Sign-in of the web UI

The web UI signs a browser in at `/auth/web`. With Google sign-in, the steps are the same, and the server then creates a browser session. Without it, the page asks for a personal access token, and the server creates a browser session for the person of that token.

- **Cookie.** The browser keeps the session token in the `taskman_session` cookie: `HttpOnly`, `SameSite=Lax`, and `Secure` behind HTTPS.
- **Binding.** A sign-in completes only in the browser that started it. That browser gets a random key in the `taskman_login` cookie for 10 minutes, and the login's row keeps the SHA-256 challenge of the key. Thus an attacker cannot send an unused callback address to another person, to sign that person in to the attacker's account.
- **Address.** A sign-in that starts at another address of the service first goes to the public address, where Google returns.
- **Return.** After the sign-in, the browser returns to the page that it asked for, but only to a path on the same server.
- **Sign out.** This revokes the session and leaves the other tokens of the person working.

## Deployment

- One container image runs the server. Its default command is `serve --host 0.0.0.0`. Other arguments run another command, for example `db upgrade`.
- The image holds no settings. The same environment variables and secret files work for Docker Compose and Cloud Run.
- On Google Cloud, the server runs on Cloud Run, and the database is Cloud SQL for PostgreSQL. Cloud Run opens the database socket in `/cloudsql/<connection name>`. It sets the database password and the OAuth client secret as environment variables from Secret Manager.
- A Cloud Run job runs `taskmanctl db upgrade` before a new image serves traffic. The server does not start with an older schema. Thus a deployment without the upgrade fails, and the previous revision continues to serve.
- The service accepts calls from any address, and Cloud Run does not check the caller's Google identity. Taskman checks the token of each call, so agent machines need no cloud credentials.
- [`deploy/gcp/bootstrap.sh`](../deploy/gcp/bootstrap.sh) sets up a Google Cloud project once: database, secrets, service accounts, roles, the public service and the upgrade job. [`deploy/gcp/deploy.sh`](../deploy/gcp/deploy.sh) builds the image of the current commit, runs the upgrade job, then deploys the service.
- `ci.yml` (continuous integration) tests each pull request. `deploy-gcp.yml` runs `deploy.sh` on a push to a branch, with the configuration of that branch. No branch deploys until an admin of the GitHub repository turns it on. The workflow masks private values in its public logs ([ADR (Architecture Decision Record) 0003](adrs/0003-deploy-from-github-actions-and-by-hand.md)).
- This repository holds no names of a private deployment. The scripts read them from a configuration file outside version control, a copy of [`deploy/gcp/example.env`](../deploy/gcp/example.env) ([ADR 0002](adrs/0002-keep-deployment-configuration-out-of-the-repository.md)).
- The local Docker Compose stack has the same layout. Postgres shares its unix socket through a volume at `/cloudsql/local`, and the password comes from a secret file.
- Another cloud needs a container service with environment variables, PostgreSQL 16, a one-time task for `db upgrade`, and HTTPS in front of the server. Secrets can come as files or as environment variables.

[Run Taskman on Google Cloud](deploy-gcp.md) gives the steps and the equivalent AWS (Amazon Web Services) services. Nobody has tested the AWS path.

## Workspace UI

The Taskman server serves the page at four addresses: `/`, `/items/KEY` (the address that **Copy link** gives), `/tokens` and `/admin`. It also runs the workspace API.

- **Session.** A request needs the session cookie of a signed-in browser. A page request without it goes to `/auth/web` and comes back after the sign-in. The person of the session is the author of each change.
- **Administrators.** The page shows the Admin link only to an administrator. The server checks the role again for each Admin request.
- **Protection.** A request that changes data must send the `X-Taskman` header and an `Origin` with the scheme, host and port of the server. Thus another site cannot make a signed-in browser change data. The Content Security Policy allows only the page's own inline script and styles, and calls to the same server.
- **Updates.** The page polls the server every 5 seconds. All server threads share one store, which serializes access to its connection.

`taskman auth status` prints the address of the server that the CLI uses. `taskmanctl status` prints the address of the local server.

## Limits

- Google is the only sign-in provider. Without it, a person signs in to the web UI with a personal access token.
- Each open workspace page polls every 5 seconds, and each poll reads all items of the database.
- The server uses one database connection for all calls. On Postgres, the first statement of a transaction has a 5-second limit; after it, the connection counts as lost.
- When a transaction starts on a closed, broken or lost connection, the server opens a new one. It tries the start at most 3 more times, after 0.5, 1 and 2 seconds. It does not repeat a transaction that failed after its start, so it never writes a change twice.
- While the database is away, `/readyz` answers 503. It answers 200 again at the first call after the database is back. On Cloud Run, a liveness probe on `/readyz` replaces an instance after 3 failed checks.
- With browser login on, anyone can open `/auth/web` and `/auth/cli` without a token. Each request adds a row to the `logins` table and deletes old rows, under the write lock. Taskman does not limit the rate of these requests.
- A `logins` row stays 1 day when Google signed in a person who may use the server, and 1 hour in all other cases.
- Taskman does not read or import `tasks/` Markdown files from earlier versions (decision D4).
- Taskman does not consolidate completed work (decision D8).
