# Taskman

Taskman tracks tasks for AI agents and clarifies specs so work is unambiguous and executable.
It keeps requirements, plans, dependencies, decisions and verification as shared work items. Coding agents use the same CLI and records, so one agent can implement a task and another can review it without a conversation handoff.

Taskman provides a browser UI and CLI. Both allow creating tasks and viewing their hierarchy, status and evidence. Agents plan and execute through the CLI.

## Install and start

You need:

- Python 3.11+ and [uv](https://docs.astral.sh/uv/).
- Docker with Compose, for example Docker Desktop, Rancher Desktop or Docker Engine. Taskman runs its local server in Docker.
- Claude Code, Codex or both.

1. Install the CLI. `taskman` and `tm` are the same command.

   ```sh
   uv tool install 'git+https://github.com/vkroz/taskman.git@main#subdirectory=taskman'
   ```

2. Start the local server:

   ```sh
   taskmanctl init
   ```

   `taskmanctl init` builds the server image from the same commit as the CLI. It starts Postgres and the server in Docker on `http://127.0.0.1:8080` and creates the database. It saves a login for the CLI and prints a token for the browser. The first run takes a few minutes. The data stays in a Docker volume.

3. Open `http://127.0.0.1:8080` and paste the token that `taskmanctl init` printed. The browser keeps its session for 30 days. To sign in again or in another browser, see [Troubleshooting](#troubleshooting). Later, `taskmanctl status` shows whether the local server runs and prints the address of the workspace UI.

4. Install the plugin for your coding tools. Name one tool or both. `taskman install` without a tool lists the tools and installs nothing.

   ```sh
   taskman install claude-code codex
   ```

5. Start a new coding session. `taskman auth status` must print `Logged in to http://127.0.0.1:8080 as <you>`.

If a step fails, read [Troubleshooting](#troubleshooting).

To update Taskman, do steps 1, 2 and 4 again, and start new coding sessions. `taskmanctl init` rebuilds the server and upgrades the database schema. It keeps the data, the database password, the port and the login.

### Share work items between computers

The local server accepts calls only from this computer. To share work items between people, computers and cloud agents, run a Taskman server on Google Cloud and log in to it:

```sh
taskman auth login --server https://taskman.example.com
```

[Run the Taskman server on Google Cloud](docs/deploy-gcp.md) gives the steps. [Log in](#log-in) and [Connect an agent cloud environment](#connect-an-agent-cloud-environment) give the details. AWS (Amazon Web Services) has no scripts yet; [`deploy/README.md`](deploy/README.md) lists the equivalent services. `taskmanctl init --switch` makes the CLI use the local server again.

## Work on a project

The server that `taskman auth status` names keeps the work items.

Items belong to projects and have keys such as `TM-42`. A new top-level item names its project with `--project`; Taskman creates the project on first use. A child uses the project of its parent.

To add a project before its first item, and to give it a name, use `taskman project create`, or the "+" at the Projects heading of the UI sidebar. `taskman project list` lists the projects, also those without items, in the order of the sidebar.

```sh
taskman project create OPS --name "Ops tools"
taskman project list
```

`taskman task` lists the commands for tasks, with an example of each step:

```sh
taskman task new "Add conversation history" --type epic --project TM --body-file requirements.md --json
taskman task new "Persist conversations" --type feat --parent EPIC_ID --body-file story.md --json
taskman task new "Save messages" --parent STORY_ID --body-file task.md --json
```

Replace the uppercase placeholders with the keys that `task new` returns. New items are drafts. Finalize items once their scope is agreed; finalize their ancestors too before execution. `task finalize` applies the definition of ready: a title, a description beyond the title heading, a repository on the item or an ancestor, and a latest readiness review that passed at the current revision. `taskman guide` gives the reviewer checklist.

```sh
taskman task edit TASK_ID --add-repo github.com/OWNER/NAME
taskman task comment TASK_ID --kind review --result pass --body-file review.md
taskman task finalize TASK_ID
taskman task edit REVIEW_ID --add-dependency TASK_ID
taskman task list --ready --json
taskman task context TASK_ID
taskman task status TASK_ID active
```

`task list --ready` lists the open items that can start: the item and all its ancestors are finalized, and their dependencies are done. Without `--json`, it also names on stderr the open items that are not ready, and why.

`task list` shows items in the order of the plan, which you set in the UI or with `taskman task edit KEY --position N`. Items of one project stay together. Each parent comes before its children. Siblings follow their position. The text output of `task list` groups the items by status and keeps this order in each group.

A story uses type `feat`. Taskman permits other nesting shapes; `task` and `bugfix` are always leaves. Independent tasks can run in parallel. Each agent reads `task context` and records its contribution through the CLI. Taskman does not launch coding agents itself.

`task list` shows all projects. The filters `--project`, `--parent`, `--status`, `--type`, `--assignee`, `--label` and `--search` combine. `--search` reads the key, the title, the description and the comments. Items have assignees, labels and an activity history of every field change:

```sh
taskman task edit TM-42 --assignee claude-code --add-label backend --remove-label ui
taskman task edit TM-42 --add-repo git@github.com:vkroz/taskman.git
taskman task edit TM-42 --add-pr https://github.com/vkroz/taskman/pull/50
taskman task list --assignee claude-code --label backend
taskman task show TM-42 --history
taskman task show TM-42 --deps
```

`task edit` changes one or more parts of an open item. If one change fails, nothing is saved. `task show --history` adds the field changes, and `--deps` adds the unfinished dependencies and the items that wait for it.

`--add-repo` names a repository that the work of an item is about. Taskman stores each one as host and path, here `github.com/vkroz/taskman`, and refuses a local or relative path. `--remove-repo` removes one. An item without own repositories inherits those of its nearest ancestor; `task show`, `task context` and `task list --json` give them as `inherited_repositories`. A change of repositories makes the revision advance.

`--add-pr URL` and `--remove-pr URL` change the pull request links of an open item. `task show` lists the links of the item, then those of its descendants as a tree indented by depth, with each descendant's key and title. A link is an https URL; Taskman shows a GitHub pull request as `OWNER/REPO#N` and makes no call to GitHub. A link does not make the revision advance. The item panel of the UI shows the same tree and adds and removes the item's own links.

`task context` includes the activity of the item. Its field `checkout` gives the git remotes of the current directory and the one that is a repository of the item. A done item keeps its position among its siblings.

## Record work and verify

```sh
taskman task comment TASK_ID --kind decision --actor Codex --body-file decision.md
taskman task edit TASK_ID --body-file refined-requirements.md
taskman task comment TASK_ID --kind summary --actor Codex --body-file summary.md
taskman task comment TASK_ID --kind verification --result pass --actor "Claude Code" --body-file verification.md
taskman task done TASK_ID
```

Every command that changes an item accepts `--actor NAME`; without it, the author is the person of the token. `task comment` takes its text from `--body TEXT` or from `--body-file FILE`; `--body-file -` reads stdin. Comment on significant choices, their reasons and changes to scope. The completion summary should explain what changed, why, and any limits. Verification comments should name the checks, commands, results and source revision or relevant working-tree changes. Distinguish executed tests from source inspection and another agent's report.

Open requirements may be refined to achieve the agreed outcome. Changes to the title, description, dependencies, repositories, type or children, and new decision or progress comments, invalidate earlier completion evidence. `task done` requires a current summary, a current passing verification, and completed dependencies and descendants. A recorded pass is the agent's assertion: Taskman does not run tests or prove that assertion.

Closed tasks are immutable. Further changes belong in a new task that references the original key. Only discussion comments (kind `comment`) can change: their owner edits or deletes them with `taskman task comment KEY --edit ID` or `--delete ID`. Other comments are evidence and never change; summaries supplement them. Only people delete tasks, in the UI: the CLI has no command for it.

## View and check

```sh
taskman task list --parent EPIC_ID --recursive --json
taskman task context TASK_ID
taskman task context TASK_ID --since CURSOR
taskman project check
```

`task context` ends with a `cursor`. `task context --since CURSOR` prints only the comments and field changes of the item after that cursor, and the next cursor. A description change shows as a note with the current revision of the item, without its text. When nothing is new, the output is one line. So an agent that refreshes during its work adds only the new content to its context.

The workspace UI at the server address, which `taskman auth status` prints, refreshes as agents change tasks. `taskman project check` checks the dependency graph for unknown dependencies and cycles; acceptance testing is separate. Use `taskman guide` for the life cycle and the rules, and `--help` after any command for its syntax.

The plugin supplies define, design, review, plan, implement and validate skills, plus optional code review, commenting, commit and documentation skills. Skills use the same task records on either platform.

### Push new comments into a Claude Code session

`taskman channel` is experimental. It is a Claude Code channel: a local MCP (Model Context Protocol) server that pushes the new comments of one item into a running Claude Code session. The agent does not poll and does not restart. Channels are a research preview of Claude Code: the flags and the protocol can change.

1. Name the server in the `.mcp.json` file of the project:

   ```json
   {"mcpServers": {"taskman": {"command": "taskman", "args": ["channel"]}}}
   ```

2. Start Claude Code in an interactive terminal with the channel enabled. Claude Code ignores the flag with `-p`. Choose "I am using this for local development" in the dialog that follows.

   ```bash
   claude --dangerously-load-development-channels server:taskman
   ```

3. Give the agent an item. The agent calls the `watch` tool of the channel with the key and its own author name.

Every 10 seconds (`--interval`), the channel reads the item with `task context --since` and pushes the read when it holds new comments or field changes by others. Comments on other items and the agent's own comments and changes do not arrive. Claude Code holds an event that arrives during a turn and delivers it on the next turn. Events arrive only while the session is open. On claude.ai Team and Enterprise plans, an Owner must turn on channels (`channelsEnabled`) first. Without the flag, Claude Code runs the server as a plain MCP server, and the agent refreshes with `task context --since` at each step.

## Run a Taskman server

`taskmanctl init` runs a server for you. This section is for an operator who runs one by hand. A Taskman server lets agents and people on different computers share the same work items. The server alone opens the database. The CLI on each computer calls the server and does not know which database it uses.

On a machine that reaches the database, with the [storage settings](#storage-settings):

```bash
taskmanctl db upgrade                       # create or upgrade the schema
taskmanctl token create --person "Ada"      # prints a personal access token one time; it expires after 90 days
taskmanctl serve                            # listens on 127.0.0.1 and the port in PORT, or 8080
```

Open the server address, here `http://127.0.0.1:8080`, in a browser for the workspace UI. Without [browser login](#turn-on-browser-login), the page asks for a token: paste one from `taskmanctl token create`. For the local server of `taskmanctl init`, use `taskman auth token create NAME`: `taskmanctl token` on your computer does not open the database in Docker. The browser gets a session token of its own for 30 days; **Sign out** revokes it.

`taskmanctl serve --host 0.0.0.0` accepts calls from other machines. Each person sees and revokes their own tokens, on the Tokens page or with `taskman auth token`, as [Manage your tokens](#manage-your-tokens) shows. Only an administrator, named in `TASKMAN_ADMINS`, manages the tokens of other people through the server. On the machine of the server, `taskmanctl token list` lists the tokens of every person and `taskmanctl token revoke ID` revokes any token; both open the database directly.

### Storage settings

The server reads its storage settings from environment variables and from a `.env` file at the repository root. Only `taskmanctl` reads them, for `serve`, `db upgrade` and `token`; the `taskman` CLI never opens a database. A variable already set in the environment wins over `.env`. Docker Compose and Cloud Run set the same variables. Docker Compose reads the password from a mounted secret file; Cloud Run sets it as an environment variable from Secret Manager. Taskman ignores a `.env` file that git tracks, because a committed file could send your database password to another host. Keep `.env` out of git.

| Variable | Backend | Meaning |
| --- | --- | --- |
| `TASKMAN_BACKEND` | all | `sqlite` (default) or `postgres`. |
| `TASKMAN_DATABASE_URL` | sqlite | `sqlite:///absolute/path.db` or `sqlite://~/path.db`. Default: `~/.local/share/taskman/taskman.db`, one file for all repositories. |
| `TASKMAN_DATABASE_URL` | postgres | `postgresql://user@host:port/dbname`. |
| `TASKMAN_DB_SOCKET`, `TASKMAN_DB_NAME`, `TASKMAN_DB_USER` | postgres | Use these instead of a URL to connect through a unix socket, for example Cloud SQL. All three are required. |
| `TASKMAN_DB_PASSWORD` | postgres | The database password. Optional. |
| `TASKMAN_DB_PASSWORD_FILE` | postgres | A file that holds the password, for example a mounted secret. Surrounding whitespace is removed. Set this or `TASKMAN_DB_PASSWORD`, not both. |

Error messages never show a password or a connection URL.

`taskmanctl db upgrade` creates the schema in a new database and upgrades an older one. It does nothing when the schema is current. The postgres backend needs the `postgres` extra: `uv tool install 'taskman[postgres] @ git+https://github.com/vkroz/taskman.git@main#subdirectory=taskman'`.

SQLite:

```sh
TASKMAN_BACKEND=sqlite
```

Local Postgres:

```sh
TASKMAN_BACKEND=postgres
TASKMAN_DATABASE_URL=postgresql://taskman@localhost:5432/taskman
TASKMAN_DB_PASSWORD=change-me
```

Cloud SQL through its unix socket, for example on Cloud Run. Cloud Run sets `TASKMAN_DB_PASSWORD` from a Secret Manager secret:

```sh
TASKMAN_BACKEND=postgres
TASKMAN_DB_SOCKET=/cloudsql/project:region:instance
TASKMAN_DB_NAME=taskman
TASKMAN_DB_USER=taskman
TASKMAN_DB_PASSWORD=<the value of the secret>
```

### The local server of `taskmanctl init`

`taskmanctl init` keeps the files of the local server in `~/.local/share/taskman/server/`: the Docker Compose file, `.env` with the build source, the port and the administrator, and the database password in `secrets/db_password`. The Compose stack runs Postgres 16, the schema upgrade and the server. The server connects to Postgres through a unix socket, as on Cloud Run. Docker restarts the stack when Docker starts. `taskmanctl` controls it:

```sh
taskmanctl status                # the state of Postgres and the server, and the workspace UI address
taskmanctl stop                  # stop Postgres and the server; keep the data
taskmanctl start                 # start them again; --foreground stays attached, --port changes the port
taskmanctl restart               # stop, then start: for example, to connect again after Postgres restarts
taskmanctl logs --follow         # show the server log
```

`start` does not upgrade the schema: `taskmanctl init` does. To delete the server and all its data, run `docker compose down -v` in `~/.local/share/taskman/server`.

The image is built from `taskman/Dockerfile`.

To run the same image on Google Cloud Run with Cloud SQL, follow [docs/deploy-gcp.md](docs/deploy-gcp.md). `deploy/gcp/` holds the scripts that set up a project and deploy to it, and the template of their configuration file. Your copy of the template stays outside version control, and you run `deploy.sh` by hand. [`deploy/README.md`](deploy/README.md) lists the deployment targets.

### Log in

Install the CLI as [Install and start](#install-and-start) shows.

On a computer with a browser:

```bash
taskman auth login --server https://taskman.example.com
```

The command opens a browser. You sign in with your Google account, and the CLI saves its own token for this computer: a machine login, which does not expire. A new login to the same server revokes the machine login that it replaces. The server becomes the current context, and every later command works through it. `taskman auth status` prints `Logged in to URL as PERSON (context NAME).` Without a server, it prints how to set one and exits with code 1. Without a server, every work-item command exits with code 2: the CLI works only through a server. `taskman auth logout` revokes the token and removes it. The context stays, so `taskman auth login` with no options logs in to it again.

On a machine without a browser, for example a cloud virtual machine:

1. On any computer, open the Tokens page `https://taskman.example.com/tokens` (account menu > **Tokens**) and sign in. Select **New token** and give it a name. The page shows a personal access token one time. On a computer that is logged in, `taskman auth token create NAME` prints one instead.
2. On the machine, run `taskman auth login --server https://taskman.example.com --with-token` and paste the token.

An agent cloud environment sets `TASKMAN_SERVER_URL` and `TASKMAN_TOKEN` instead, as [Connect an agent cloud environment](#connect-an-agent-cloud-environment) shows. `TASKMAN_TOKEN` wins over a saved login.

The person of the token is the author of each change. With `--actor claude`, the author is `claude for ada@example.com`. Taskman reads `TASKMAN_SERVER_URL` and `TASKMAN_TOKEN` from the environment only, never from a `.env` file. The address must start with `https://`, unless the server runs on the same computer. The CLI keeps its tokens in `~/.config/taskman/credentials.json`, which only you can read. A machine login does not expire. A personal access token expires after 90 days.

### Use several servers

The CLI keeps each server as a context: a name, the backend kind `taskman` and the server address, as `kubectl config` does. The file `~/.config/taskman/config.toml` (`$XDG_CONFIG_HOME/taskman/` when that variable is set) holds the contexts and the name of the current one. It holds no token. A context here is a server; it is not `taskman task context KEY`, which shows the state of a work item.

```bash
taskman config set-context work --server https://taskman.example.com   # add a context; the first one becomes current
taskman config use-context work      # make it current; later commands use its server
taskman config get-contexts          # list the contexts; * marks the current one, TOKEN shows saved or none
taskman config current-context       # print the name of the current context
taskman config delete-context work   # remove a context; its saved token stays
```

`set-context` does not log in. Run `taskman auth login` to log in to the current context. `taskman auth login --server URL` uses the first context with that server, or adds one. The new name is `local` for a server on this computer. For another server, it is the host name, plus `-PORT` when the address names a port, for example `taskman.example.com-8443`. That context becomes current.

`delete-context` keeps the token, because it can still be valid on the server. When no other context uses that server, the command warns and names how to revoke the token: `taskman auth login --server URL`, then `taskman auth logout`.

`TASKMAN_SERVER_URL` and `TASKMAN_TOKEN` win over the current context. `taskman auth status` then prints `(from TASKMAN_SERVER_URL)` in place of the context name.

A login file from an earlier CLI names one server. The first command creates `config.toml` with one current context for that server, and changes nothing in the login file. The login file keeps a `server` key equal to the server of the current context, so an earlier CLI on the same computer uses the same server.

### Manage your tokens

Each token has a kind:

- Machine login: `taskman auth login` through the browser makes it. Its name is the `--label` value or the host name. It does not expire. It is valid until you revoke it or run `taskman auth logout`.
- Personal access token: you make it on purpose, with a name. It expires 90 days after you make it.
- Browser session: the browser gets it when you sign in to the workspace UI. It expires after 30 days. **Sign out** revokes it.

The account menu of the workspace UI (your name in the sidebar, or the person icon on a phone) leads to the Tokens page, `https://taskman.example.com/tokens`. The page lists your tokens with name, kind, created, last used, expires and revoked, and marks the session of this browser. **New token** makes a personal access token and shows its value one time, with a copy button. **Revoke** stops a token at any time; revoking the session of this browser signs it out.

The CLI acts on the same tokens on the server of the current context:

```bash
taskman auth token list               # ID, name, kind, created, last used, expires, revoked; --json for the API fields
taskman auth token create build-vm    # a personal access token; prints only the token, one time
taskman auth token revoke 7           # the next request with token 7 is refused
```

You see and revoke only your own tokens. No command or page shows the value of a token again. When you revoke the token that this computer uses, the next command fails with "refused the token": log in again.

An administrator of the server manages the tokens of all people. The server setting `TASKMAN_ADMINS` names the administrators: a comma-separated list of person names, which are email addresses for people who sign in with Google. `taskmanctl init` makes you the administrator of the local server; it writes `TASKMAN_ADMINS` in `~/.local/share/taskman/server/.env` and keeps a value that you change there. The account menu of an administrator leads to the Admin page, `https://taskman.example.com/admin`. It lists each person and their tokens, issues a personal access token for a person, and revokes any token. The CLI does the same:

```bash
taskman auth token list --all                     # each person and their tokens; --json for the API fields
taskman auth token create ci --person ada@example.com   # a 90-day token for Ada; a new name adds the person
taskman auth token revoke 7 --any-person          # revoke token 7 of any person
```

Another person gets the error "Only an administrator can manage the tokens of other people."

### Connect an agent cloud environment

A cloud agent session starts without the CLI, the server address and a token. Set these items one time in the settings of the cloud environment, never in the repository:

1. Network access: allow the exact host of the server, for example `taskman.example.com`. Do not allow a wildcard such as `*.run.app`, because it opens every service in that domain. Allow all HTTP methods: the CLI sends each change as a POST request.
2. Setup step: install the CLI with the `uv tool install` command in [Install and start](#install-and-start).
3. `TASKMAN_SERVER_URL`: set the server address as a plain variable, for example `https://taskman.example.com`. The address is not a secret.
4. Token: on your computer, make a personal access token on the Tokens page `https://taskman.example.com/tokens`, or run `taskman auth token create NAME`. Taskman shows the token one time. Give it to the environment in one of two ways:
   - The platform proxy adds the token to each request: save the token as a network secret for the host. For a Claude Code network secret, use the header `Authorization` and the prefix `Bearer`. Then set the plain variable `TASKMAN_TOKEN=proxy-injected`. The proxy replaces this placeholder.
   - The platform has no such proxy: save the token in the secret store of the platform as `TASKMAN_TOKEN`.
5. Check: in a new session, run `taskman auth status`. It must print `Logged in to https://taskman.example.com as <person>`. Any other output means that a setting is missing or wrong.

Never paste a token into a conversation with an agent.

A token belongs to one Taskman person. When all sessions of an environment share one token, all of them write as that person. Use `--actor` to name the agent, for example `--actor "Claude Code"`. The author is then `Claude Code for <person>`.

The lines below give the mechanism of each platform on Nov 15, 2026. They are not yet verified end to end. The team verifies them during acceptance testing.

- Claude Code on the web: set "Limited" network access and add the host to the allowed domains. Add a setup script. Set the variables `TASKMAN_SERVER_URL` and `TASKMAN_TOKEN=proxy-injected`. Add a network secret for the host.
- OpenAI Codex cloud: turn on agent internet access to the host for all HTTP methods. Add an install script. Set the variable `TASKMAN_SERVER_URL`. Add a network secret `TASKMAN_TOKEN` for the host. The agent sees only a placeholder.
- GitHub Copilot cloud agent: add the host to the Copilot internet access allowlist of the repository. Save `TASKMAN_TOKEN` and `TASKMAN_SERVER_URL` as secrets under "Secrets and variables" > "Agents". The default cloud sandbox gets no variables, so the address is a secret here. On the Actions runtime, install the CLI in `.github/workflows/copilot-setup-steps.yml`. This one repository file holds no address and no token. The agent can read the token.
- Grok: no hosted agent environment found as of Nov 15, 2026.

### Turn on browser login

Browser login signs people in to the CLI and to the workspace UI of the server, with its Tokens page. It needs a Google OAuth (Open Authorization) client of type "Web application". Create it on the Clients page of Google Auth Platform in the Google Cloud console, as [Google sign-in client and secret](docs/deploy-gcp.md#google-sign-in-client-and-secret) shows. Add `<public address>/auth/callback` as an authorized redirect URI (Uniform Resource Identifier). Then start the server with:

| Variable | Value |
| --- | --- |
| `TASKMAN_GOOGLE_CLIENT_ID` | The client ID. Browser login is off without it. |
| `TASKMAN_GOOGLE_CLIENT_SECRET` or `TASKMAN_GOOGLE_CLIENT_SECRET_FILE` | The client secret, or a file that holds it. |
| `TASKMAN_PUBLIC_URL` | The address that people open, for example `https://taskman.example.com`. |
| `TASKMAN_ALLOWED_EMAILS` | Comma-separated email addresses that may sign in. |
| `TASKMAN_ALLOWED_DOMAINS` | Comma-separated Google Workspace domains. Every member of these organizations may sign in. Google must report the account as managed by the organization; an address in the domain alone is not enough. Set this, `TASKMAN_ALLOWED_EMAILS`, or both. |

## Troubleshooting

**The shell does not find `taskman`.** Run `uv tool update-shell` and open a new terminal.

**`taskmanctl init` says that another program uses port 8080.** Run `taskmanctl init --port 8081`. Later runs keep that port.

**`taskmanctl init` says that Docker does not answer.** Start Docker, then run `taskmanctl init` again.

**`taskmanctl init` says that the current context names another server.** Run `taskmanctl init --switch` to make the context `local` current. The other context and its login stay saved: `taskman config use-context NAME` switches back. When the context `local` itself names a server on another computer, `--switch` changes it to the local server; first save that address under another name with `taskman config set-context NAME --server URL`.

**`taskmanctl init` says that a Docker volume holds a database from an earlier setup.** Earlier instructions ran `docker compose up` in the `taskman/` folder of a checkout. To keep that data, copy its password file, then run `taskmanctl init` again:

```sh
mkdir -p ~/.local/share/taskman/server/secrets
cp taskman/.secrets/db_password ~/.local/share/taskman/server/secrets/db_password
taskmanctl init
```

To delete that data instead, run `docker volume rm taskman_db-data`.

**The browser shows "Sign in to Taskman" and asks for a token.** Each browser needs its own sign-in, and so does each host name: `localhost:8080` and `127.0.0.1:8080` keep separate sessions. The CLI keeps working, because it uses its own login. On a computer where `taskman auth status` prints `Logged in`, run `taskman auth token create browser`, and paste the token that it prints. Do not use `taskmanctl token create` for the local server of `taskmanctl init`: on your computer, it does not open the database in Docker.

**A command says that no Taskman server is set.** The CLI works only through a server. Log in to one with `taskman auth login --server URL`, or run `taskmanctl init` for a local server. Earlier versions of Taskman kept work items in `~/.local/share/taskman/taskman.db`, without a server; the CLI no longer reads that file. `taskmanctl init` does not copy the items of that file to the server.

**A command says that the database schema is older or newer than Taskman.** Do steps 1 and 2 of [Install and start](#install-and-start) again.

**`taskman install` reports a conflict.** A host already has a `taskman` marketplace from another source, for example a local checkout or `vkroz/taskman` without `@main`. Remove it, then run `taskman install` again: `claude plugin marketplace remove taskman`, `codex plugin marketplace remove taskman`.

**Find what an earlier install left.** These commands show the parts of an install:

| Command | What it shows |
| --- | --- |
| `taskman --version` | The version of the CLI, from `taskman/pyproject.toml` at install time. |
| `uv tool list --show-version-specifiers` | The source of the CLI. `...taskman.git@main#...` is the production branch. Without `@main`, the CLI came from the default branch of the repository, `staging`. A path is a local checkout. |
| `cat "$(uv tool dir)"/taskman/lib/python*/site-packages/taskman-*.dist-info/direct_url.json` | The commit of a CLI that uv installed from git, in `commit_id`. |
| `taskman auth status` | The server of the CLI, from the current context in `~/.config/taskman/config.toml` or from `TASKMAN_SERVER_URL`. |
| `taskman config get-contexts` | The contexts of the CLI, and whether a token is saved for each. |
| `claude plugin list` and `codex plugin list` | The installed `tm@taskman` plugin, its version and, for Claude Code, its scope. |
| `claude plugin marketplace list` and `codex plugin marketplace list` | The source of the `taskman` marketplace of each host. |

**A command from an earlier version says "No such command".** The commands have new names since version 0.5. `taskman task` lists the task commands. If an agent uses an old name, its plugin is old: run `taskman install TOOL` again and start a new session.

**Skills appear twice.** `taskman install` does not copy skills into a project. A folder such as `.agents/skills/` in a repository or in your home folder can hold copies of the `tm` skills (`define`, `design`, `review`, `plan`, `implement`, `validate` and others) from another tool. These copies do not update with the plugin. Other tools use the same folder names, so compare each `SKILL.md` with `plugins/tm/skills/NAME/SKILL.md` before you remove a copy.

**Remove Taskman.**

```sh
claude plugin uninstall tm@taskman      # in a project with a project-scope plugin, add --scope project
claude plugin marketplace remove taskman
codex plugin remove tm@taskman          # remove the plugin before its marketplace
codex plugin marketplace remove taskman
taskman auth logout                     # while the server still runs, so that it revokes the token
(cd ~/.local/share/taskman/server && docker compose down)   # add -v to delete all work items
uv tool uninstall taskman
```

## Q&A

**Which name does `taskmanctl init` give me? I did not enter one.** `taskmanctl init` uses the first value that it finds: `git config user.email`, then `git config user.name`, then your login name on the computer. That name is the person of your token and the author of your changes. To use another name, set it before the first `init`: `git config --global user.email you@example.com`. `init` has no `--person` option, and it does not change the name of an existing token.

**`taskmanctl init` printed no token. How do I sign in to the browser?** `init` prints a token only when it creates one. A second run finds the saved login, keeps it and prints no token. To get a new token, delete the local server and run `init` again, as the next answer shows. If the CLI is logged in to a server that supports browser login, open that address in the browser instead.

**How do I delete the local server and its data, and start clean?** Run the commands in this order:

```sh
taskman auth logout                                      # revokes the token while the server still runs
cd ~/.local/share/taskman/server && docker compose down -v   # deletes the containers and all work items
rm -rf ~/.local/share/taskman                            # deletes the Compose file, the password and the settings
taskmanctl init
```

Then paste the new token into the browser. If you ran `docker compose down -v` first, `taskman auth logout` prints `the server did not revoke the token ... Connection refused`. The warning is harmless: the token went with the server, and the login is removed from your computer.

**How do I find old Taskman data on my computer?**

| What | Command | Delete with |
| --- | --- | --- |
| The local server, its password and its settings | `ls ~/.local/share/taskman` | `rm -rf ~/.local/share/taskman` after `docker compose down -v` |
| Docker volumes of the work items | `docker volume ls \| grep taskman` | `docker volume rm NAME` |
| The server image | `docker images \| grep taskman` | `docker rmi taskman:local` |
| An old SQLite database | `ls ~/.local/share/taskman/taskman.db` | `rm` of that file |
| A password file of an earlier `docker compose` setup | `ls taskman/.secrets` in the checkout | `rm -rf taskman/.secrets` |
| The contexts and saved logins of the CLI | `taskman config get-contexts` shows the contexts. The file `~/.config/taskman/credentials.json` holds the tokens: do not print it. | `taskman auth logout` for the current context, then `taskman config delete-context NAME` |
| The plugin and its marketplace | `claude plugin list`, `codex plugin list` | [Remove Taskman](#troubleshooting) |
| Copies of the skills | `ls .agents/skills` | `rm -rf` of the copies, after you compare them |

**The current context named another server before I ran `taskmanctl init`. What happened to it?** `init` stops with `taskmanctl init --switch`. With `--switch`, the context `local` becomes current. The other context and its login stay saved. `taskman config use-context NAME` makes it current again. `taskman auth logout` removes only the token of the current context's server. The context stays, and `taskman auth login` logs in to it again.

**Why does `taskmanctl init` run again without error after a successful run?** `init` is safe to repeat. It rebuilds the image, keeps the database password, the port and the login, and upgrades the schema. It does not delete data.

**Where does `taskmanctl init` keep its files?** In `~/.local/share/taskman/server/`: `compose.yaml`, `.env` (the build source, the port and the administrator) and `secrets/db_password`. The data is in the Docker volume `taskman_db-data`. [The local server of `taskmanctl init`](#the-local-server-of-taskmanctl-init) lists the commands to manage it.

## Develop Taskman

```sh
git config core.hooksPath .githooks   # refuse to push branches that break the naming rule of AGENTS.md
cd taskman
uv sync --extra dev
uv run pytest
```

Without a test database, the Postgres tests are reported as skipped. To run them, start Postgres 16 and point `TASKMAN_TEST_DATABASE_URL` at a database whose name ends in `_test`. The tests delete and recreate its `public` schema. Use a glibc image such as `postgres:16`: Alpine images sort text by bytes and hide collation errors.

```sh
docker run -d --name taskman-pg-test -e POSTGRES_USER=taskman -e POSTGRES_PASSWORD=taskman -e POSTGRES_DB=taskman_test -p 127.0.0.1:54329:5432 postgres:16
uv sync --extra dev --extra postgres
TASKMAN_TEST_DATABASE_URL=postgresql://taskman:taskman@127.0.0.1:54329/taskman_test uv run pytest
```

The browser tests of the workspace page need the `ui` extra, which installs Playwright 1.63.0. They also need its Chromium build (`uv run playwright install chromium`). Without Playwright or Chromium, pytest reports them as skipped. With `TASKMAN_TEST_REQUIRE_BROWSER=1`, as in CI, pytest reports an error and the run fails. Without Playwright, pytest stops before it runs a test. `uv run pytest -m ui` runs only the workspace page tests.

```sh
uv sync --extra dev --extra postgres --extra ui
uv run pytest -m ui
```

To run the local server and the plugin from your checkout, install the CLI from it. `taskmanctl init` then builds the server image from the checkout:

```sh
uv tool install --force --editable ./taskman
taskmanctl init
taskman install claude-code codex --source "$PWD"
```

`taskman/pyproject.toml` is the only file that sets the version. `taskman --version` prints the version that was recorded when the CLI was installed, so an edit of `pyproject.toml` shows only after a reinstall. After you change the version, refresh each install:

```sh
cd taskman && uv sync --extra dev --extra postgres --extra ui && cd ..   # the environment of `uv run`; also updates the version in uv.lock, which CI checks
uv tool install --force --editable ./taskman   # the `taskman` command on your PATH
taskmanctl init                                # the local server image
taskman --version                              # prints the new version
```

Commit `uv.lock` with the version change: CI runs `uv sync --locked`, which fails when the lock has a different version.

Python code is under `taskman/src/taskman/`; plugin sources are under `plugins/tm/`. Add a platform adapter to the installer to support another coding tool without changing task storage.

### Workspace UI

The Taskman server hosts the workspace UI. Open its address in a browser; `taskman auth status` prints it, and `taskmanctl status` prints the address of the local server. **Copy link** gives `SERVER/items/KEY`, which opens the item there. The sidebar selects a view (Attention, Active, Ready, Blocked, Drafts, Backlog or Done) and a project. Search, facet filters and the epic scope apply at once and stay in the URL. Sort orders siblings; drag an open item to change its position within its parent and project. Select a row to open its details; Back or Esc closes them. [docs/ui-design.md](docs/ui-design.md) describes the page.

Create work with **New**; a top-level item needs a project key. Details show the state, blockers, close readiness and a timeline of comments; its History filter shows the field changes. In open work, click the title, the description, the status, the assignee, the labels or the repositories to change them. Each field saves when it loses focus; Esc cancels. A reason for a title or description change is optional; a given reason becomes a decision comment. The status offers only the moves that the lifecycle allows now, and Done needs all close checks. The **Leave a comment…** field at the timeline adds a comment with Ctrl+Enter or Cmd+Enter; its kind selector gives the agent kinds (and a result for a verification or a review). Each comment offers **Reply**, and your own discussion comments also offer **Edit** and **Delete**. The menu offers **Delete draft** for draft leaves with no incoming dependencies. Finalized and completed work cannot be deleted. Only the UI deletes drafts. Completed work shows read-only fields. A draft shows its definition of ready: each check with pass or fail, and **Finalize**, which stays disabled while a check fails and names the cause. **Copy link** in the item header copies the server address and the key, for example `https://taskman.example.com/items/TM-42`, to paste into a coding session.

The CLI has the same operations, except deletion and the advanced filters. `taskman task` lists them. In JSON, comments are in `frontmatter.journal`.
