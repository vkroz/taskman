# Taskman architecture

Taskman is one Python program. It runs as a command-line tool (CLI) and as a server. Coding agents and people use the CLI on their own computer. The CLI reaches work items only through a Taskman server. It never opens a database. With no server set, every work-item command exits with code 2 and names how to set one. `taskmanctl` is the only CLI that opens the database: `serve`, `db upgrade` and `token`.

## Components

| Component | Responsibility |
| --- | --- |
| CLI | `taskman`: the work-item commands of agents and people. Reads arguments, opens one store for each command, and reports results and exit codes. |
| Server control | `taskmanctl`: sets up the local Docker stack (`init`), starts, stops, restarts and shows it (`start`, `stop`, `restart`, `status`, `logs`), upgrades a database schema (`db upgrade`), and creates, lists and revokes the tokens of every person in the database (`token`). `start` applies no schema version. |
| Lifecycle | Checks every work-item rule: drafts, close gates, immutability, revisions, projects and dependencies. A backend does not check rules. |
| Store interface | The operations of the storage: read, create, create a project, save, change status or type, delete, reorder, and read activity. |
| SQL backend | Keeps items in SQLite or Postgres, with the model in [the data model](data-model.md). It changes item data from the lifecycle into rows: a changed field becomes a column update and an activity entry, a new journal entry becomes a comment, and dependencies become links. |
| Remote store | The store of a CLI that uses a server. It sends reads and whole operations to the server over HTTP. It does not know which database the server uses. |
| Server | `taskmanctl serve`, the default command of the server image. It alone opens the database. It checks the token of each call, runs each operation through the lifecycle in one transaction, and answers in JSON. |
| Tokens | A token is a secret string that stands for one person. The database keeps only a SHA-256 fingerprint of each token. Each token has a kind: machine login, personal access token or browser session. |
| Settings | Select the server, or the backend and the connection, from environment variables and from a `.env` file at the repository root. |
| Workspace UI | A local HTTP server and one web page. It uses the same lifecycle and store as the CLI. |
| Installer | Installs the shared plugin into Codex and Claude Code through platform adapters. |

## Flow of a change

1. The CLI sends the operation to its server, with the token.
2. The server starts one write transaction.
3. The lifecycle reads the items, checks the rules, and tells the store what to write.
4. The store writes the change. It also writes an activity entry with the author: the `--actor` value, or the person of the token.
5. The transaction commits. If a step fails, the transaction rolls back and the database does not change.

The CLI does none of steps 2 to 5 itself. It sends the operation and its arguments to the server. The server finds the person of the token, then does steps 2 to 5. The author of the change is that person. When the caller gives `--actor`, the author is `<actor> for <person>`, for example `claude for Vlad`.

## Storage technology

- **SQLite.** One database file. The default is `~/.local/share/taskman/taskman.db`, shared by all repositories of the user.
- **Postgres 16.** The driver is psycopg 3, installed with the `postgres` extra. Taskman connects with a URL, or through a unix socket directory, for example the Cloud SQL socket `/cloudsql/<connection name>` on Cloud Run. The password comes from an environment variable or a mounted secret file. No error message shows a password or a URL.
- **Schema versions.** `taskmanctl db upgrade` applies the missing schema versions in order, in one transaction, and records each version. A version below the highest recorded one is also applied when it is missing. A store refuses a database with an older or a newer schema version, or with a missing version.

## Concurrency

Many agents can change items at the same time. Each change is one transaction that holds the database write lock:

- SQLite takes the write lock with `BEGIN IMMEDIATE`.
- Postgres takes a transaction-scoped advisory lock as the first statement of a READ COMMITTED transaction.
- Both wait 30 seconds for the lock, then stop with an error.
- Reads use a snapshot transaction and do not wait for writers.

Key numbers come from the project row in the same transaction, so two writers never get the same key. A discarded key is not used again.

## Server

`taskmanctl serve` (hidden from `taskmanctl --help`) listens on `127.0.0.1` and on the port in the `PORT` variable, or 8080. `--host 0.0.0.0` makes it reachable from other machines, for example in a container.

- Each call under `/api/v1/` needs a token in the `Authorization: Bearer` header. A call without a valid token gets status 401 and changes nothing. `/healthz` and `/readyz` need no token.
- Token kinds: `taskman auth login` through the browser makes a machine login, named by `--label` or the host name, that does not expire. A person makes a personal access token on purpose, on the Tokens page or with `taskman auth token create`; it expires after 90 days. A browser that signs in to the web UI gets a browser session, which expires after 30 days. Schema version 10 gave the existing tokens a kind: a token labeled `browser` became a browser session, and every other token a personal access token with its expiry unchanged.
- `taskmanctl token create --person NAME` creates a personal access token in the database and shows it one time. Its token expires after 90 days unless `--days` sets another period. `taskmanctl token list` lists the tokens of every person, without their values, and `taskmanctl token revoke ID` revokes any token. These commands open the database directly, so they run on the machine of the server; `taskmanctl init` calls `taskmanctl token create` inside the server container. Through the server, only an administrator manages the tokens of another person.
- `GET /api/v1/tokens` lists the tokens of the caller, with their kind. `POST /api/v1/tokens` with a name of 1 to 60 characters creates a personal access token for the caller that expires after 90 days, and gives its value one time. `POST /api/v1/tokens/ID/revoke` revokes a token of the caller. Another person's token gets the same answer as a token that does not exist. A revoked token is refused on the next call, also when it is the token of the revoking call. `GET /api/v1/whoami` gives the person, whether the person is an administrator, and the ID and kind of the calling token. `taskman auth token list|create|revoke` call these on the server of the CLI.
- Administrators. `TASKMAN_ADMINS` holds a comma-separated list of person names; for a person who signs in with Google, the name is the email address. The server reads it at start and compares names without case and without leading or trailing spaces. An empty or absent list means no administrator. The role comes from this setting, not from the database, so the operator controls it with the deployment and the first administrator needs no bootstrap step. `taskmanctl init` writes the local person as the administrator of the local stack; `deploy.sh` passes `ADMINS` of its configuration file.
- Administrator functions: `GET /api/v1/admin/tokens` lists each person that the server knows, also a person with no token, with each of their tokens, without secrets or fingerprints. `POST /api/v1/admin/tokens` with `person` and an optional `label` issues a personal access token for that person that expires after 90 days, and gives its value one time; a new name adds the person. `POST /api/v1/admin/tokens/ID/revoke` revokes any active token of any person, also a browser session; an unknown or revoked ID gets status 404. A valid token of a person who is not an administrator gets status 403 with an error of kind `authorization`, and the request changes nothing. `taskman auth token list --all`, `create --person NAME` and `revoke ID --any-person` call them. The Admin page of the web UI does the same through the browser session.
- When `taskman auth login` replaces the saved token of a server, and that token is a machine login, the CLI revokes it on the server. A replaced personal access token stays valid. When the server cannot revoke it, the login completes with a warning.
- The CLI uses the server of `TASKMAN_SERVER_URL` when it is set, else the server that `taskman configure` saved. It sends the token from `TASKMAN_TOKEN`, or the saved token of that server. Taskman reads these two variables from the environment only, never from a `.env` file, so a repository cannot send the token to another host.
- A computer uses one server. `taskman configure` saves its address in `~/.config/taskman/config.toml`, which holds no token. The file format can hold several named servers (`contexts`) and the name of the current one; the CLI has no command for the others. `taskman auth logout` removes the token and keeps the server setting. `taskman auth status` prints `Logged in to URL as PERSON.`, with `(from TASKMAN_SERVER_URL)` when that variable sets the server.
- The saved tokens are in `~/.config/taskman/credentials.json`, one for each server address. Both files have mode 0600 in a directory with mode 0700, and a write replaces a whole file. No command prints a token.
- When `config.toml` does not exist and the login file names a server (the format before contexts), the first command creates `config.toml` with that server. The login file keeps a `server` key equal to the saved server, for earlier CLIs.
- The CLI sends a token over HTTPS, or over HTTP to the same machine. It does not follow redirects.
- A change is one operation, for example `close`. The server has no call that writes a field directly, so no caller can skip a lifecycle rule.
- The server stops cleanly on SIGTERM.

## Browser login

`taskman auth login` signs a person in with Google and gives this computer its own token. The server must have a Google OAuth (Open Authorization) client (`TASKMAN_GOOGLE_CLIENT_ID`).

1. The CLI starts a listener on `127.0.0.1` and opens `/auth/cli` in the browser. It sends a random state and the hash of a secret of its own (PKCE, RFC 7636).
2. The server records the login and sends the browser to Google.
3. Google returns the browser to `/auth/callback` with a code. The server trades the code with Google for the person's ID token over HTTPS. It checks the issuer, the audience, the expiry, the nonce and a verified email address. The email address must be in `TASKMAN_ALLOWED_EMAILS`, or the account must belong to a Google Workspace organization in `TASKMAN_ALLOWED_DOMAINS`. Google reports that membership in the `hd` claim of the ID token.
4. The server sends the browser to the CLI's listener with a one-time code. The CLI trades that code and its secret at `/auth/exchange` for a token.

Each sign-in works one time and for 10 minutes. The one-time code works for 2 minutes. The person's email address is the person name. The server keeps the login steps in the `logins` table, so any server instance can serve any step.

The exchange gives a machine login, which does not expire, as with `gh`. A machine without a browser uses a personal access token from the Tokens page of the web UI (`/tokens`) with `taskman auth login --with-token`. A copy of a token works on any machine; the owner accepted this risk for machines without a browser. The Tokens page and `taskman auth token list` show the last use of each token, so the person can find and revoke a copied one.

`/auth/token`, the token page of earlier versions, sends the browser to `/tokens`. `/auth/token/revoke` and its page key are removed, and the server writes no login of the token-page kind. A sign-in that an earlier version started there ends without a token.

The web UI signs a browser in at `/auth/web`. With Google sign-in on, the steps are the same, and the server then creates a browser session: a token labeled `browser` that expires after 30 days. The server binds the sign-in to the browser that started it: that browser gets a random key in the `taskman_login` cookie for 10 minutes, and the login's row keeps the SHA-256 challenge of the key. The callback starts a session only when the browser sends the key, so a person cannot send an unused callback address to another person and sign them in as themselves. A sign-in that starts at another address of the service first goes to the public address, where Google returns. Without Google sign-in, the page asks for a personal access token, and the server creates a `browser` token for the person of that token. The browser keeps the `browser` token in the `taskman_session` cookie: `HttpOnly`, `SameSite=Lax`, and `Secure` behind HTTPS. Sign out revokes the `browser` token and leaves the other tokens of the person working. After the sign-in, the browser returns to the page that it asked for, but only to a path on the same server.

## Deployment

- One container image runs the server. The entry point is `taskman`, and the default command is `serve --host 0.0.0.0`. Other arguments run another command with the same image, for example `db upgrade`.
- The image holds no settings. All settings come from environment variables and secret files, so the same variables work for the CLI, Docker Compose and Cloud Run.
- On Google Cloud, the server runs on Cloud Run, and the database is Cloud SQL for PostgreSQL. Cloud Run opens the Cloud SQL unix socket in `/cloudsql/<connection name>`. It sets the database password, and the OAuth client secret of browser login, as environment variables from Secret Manager.
- A Cloud Run job runs `taskmanctl db upgrade` before a new image serves traffic. The server does not start with an older schema, so a deploy without the upgrade fails and the previous revision continues to serve.
- The service accepts calls from any address, and Cloud Run does not check the caller's Google identity. Taskman checks the token of each call. Thus agent machines need no cloud credentials.
- [`deploy/gcp/bootstrap.sh`](../deploy/gcp/bootstrap.sh) sets up a Google Cloud project once: the database and its user, the secrets, the server service account and its roles, the public service, and optionally the sign-in of GitHub Actions. An operator or GitHub Actions runs [`deploy/gcp/deploy.sh`](../deploy/gcp/deploy.sh): it builds and pushes the image of the current commit, runs the upgrade job with it, then deploys the service with the same image.
- The GitHub Actions workflow `ci.yml` (continuous integration) tests each pull request. The workflow `deploy-gcp.yml` deploys each push to `main` when the repository variable `DEPLOY_GCP` is `true`, and masks the private values in its public logs ([ADR (Architecture Decision Record) 0003](adrs/0003-deploy-from-github-actions-and-by-hand.md)).
- This repository holds no names of a private deployment. The scripts read them from a configuration file outside version control; [`deploy/gcp/example.env`](../deploy/gcp/example.env) is its template ([ADR 0002](adrs/0002-keep-deployment-configuration-out-of-the-repository.md)).
- The local Docker Compose stack has the same layout. Postgres shares its unix socket through a volume at `/cloudsql/local`, and the password comes from a secret file.
- Another cloud needs a container service with environment variables, PostgreSQL 16, a one-time task for `db upgrade`, and HTTPS in front of the server. Secrets can come as files or as environment variables.

[Run the Taskman server on Google Cloud](deploy-gcp.md) gives the steps and the equivalent AWS (Amazon Web Services) services. The Taskman maintainers have not tested the AWS path.

## Workspace UI

Only the Taskman server serves the page: at `/` and at `/items/KEY`, the address that Copy link gives, and with its Tokens page at `/tokens` and its Admin page at `/admin`. The server marks the page of an administrator, and the page then shows the Admin link; the server checks the role again for each Admin request. It also runs the workspace API. `taskman auth status` prints the address of the server that the CLI uses; `taskmanctl status` prints the address of the local server. The page polls the server every 5 seconds. All server threads share one store, and the store serializes access to its connection. A request needs the session cookie of a signed-in browser; a page request without it goes to `/auth/web` and comes back after the sign-in. The person of the session is the author of each change. A request that changes data must send the `X-Taskman` header and an `Origin` with the same scheme, host and port as the server, so another site cannot make a signed-in browser change data. The page has a Content Security Policy that allows only its own inline script and styles and calls to the same server.

## Limits

- Google is the only sign-in provider. Without it, a person signs in to the web UI with a personal access token.
- Each open workspace page polls every 5 seconds, and each poll reads all items of the database.
- The server uses one database connection for all calls. On Postgres, the first statement of a transaction has a 5-second time limit. After it, the connection counts as lost. When a transaction starts on a closed, broken or lost connection, the server opens a new connection and tries the start again, at most 3 more times, after 0.5, 1 and 2 seconds. It does not try again a transaction that failed after its start, so a change is never written twice. After a database restart, `/readyz` answers 200 again at the first call after the database is back, in the same server process. While the database is away, `/readyz` answers 503. On Cloud Run, a liveness probe on `/readyz` replaces an instance after 3 failed checks.
- With browser login on, anyone can open `/auth/web` and `/auth/cli` without a token. Each request adds a row to the `logins` table and deletes old rows, under the database write lock. A row stays 1 day when Google signed in a person who may use the server, and 1 hour in all other cases. A sign-in that returns with an error, or that fails a later check, stays 1 hour. Taskman does not limit the rate of these requests.
- Taskman does not read `tasks/` Markdown files from earlier versions, and imports nothing from them (decision D4).
- There is no consolidation of completed work (decision D8).
