# Taskman

Taskman tracks tasks for AI agents and helps make each specification clear enough to execute. It keeps requirements, plans, dependencies, decisions and verification as shared work items. All coding agents use the same records. Thus one agent can implement a task and another can review it, without a conversation handoff.

People use the browser UI or the command-line interface (CLI). Agents use the CLI. The UI and the CLI both create tasks and show their hierarchy, status and evidence.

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

   This builds the server image from the same commit as the CLI. It then starts Postgres and the server in Docker. It saves a login for the CLI and prints a token for the browser. The first run takes a few minutes. The data stays in a Docker volume.

3. Open `http://127.0.0.1:8080` and paste the token. The browser keeps its session for 30 days. To sign in again or in another browser, see [Troubleshooting](#troubleshooting). `taskmanctl status` shows whether the local server runs, and its address.

4. Install the plugin for one or both coding tools. `taskman install` without a tool only lists the tools.

   ```sh
   taskman install claude-code codex
   ```

5. Start a new coding session. `taskman auth status` must print `Logged in to http://127.0.0.1:8080 as <you>`.

If a step fails, read [Troubleshooting](#troubleshooting).

To update Taskman, do steps 1, 2 and 4 again, and start new coding sessions. `taskmanctl init` rebuilds the server and upgrades the database schema. It keeps the data, the database password, the port and the login.

### Share work items between computers

The local server accepts calls only from this computer. To share work items between people, computers and cloud agents, [run Taskman on Google Cloud](docs/deploy-gcp.md). Amazon Web Services (AWS) has no scripts yet: see the [equivalent services](docs/deploy-gcp.md#other-clouds).

On each computer, set the server address and log in:

```sh
taskman configure --server https://taskman.example.com
taskman auth login
```

[Log in](#log-in) and [Connect an agent cloud environment](#connect-an-agent-cloud-environment) give the details. `taskmanctl init --switch` makes the CLI use the local server again.

## Work on a project

The server that `taskman auth status` names keeps the work items. `taskman task` lists the task commands, with an example of each step.

### Projects

Each item belongs to a project and has a key such as `TM-42`. A new top-level item names its project with `--project`; Taskman creates the project on first use. A child uses the project of its parent.

`taskman project create` adds a project before its first item, and can give it a name. In the UI, use the "+" at the Projects heading of the sidebar. `taskman project list` lists all projects in the order of the sidebar.

```sh
taskman project create OPS --name "Ops tools"
taskman project list
```

### Create and start tasks

```sh
taskman task new "Add conversation history" --type epic --project TM --body-file requirements.md --json
taskman task new "Persist conversations" --type feat --parent EPIC_ID --body-file story.md --json
taskman task new "Save messages" --parent STORY_ID --body-file task.md --json
```

Replace the uppercase placeholders with the keys that `task new` returns. The example puts a task in a story (type `feat`), and the story in an epic. Other nesting is possible, but `task` and `bugfix` never have children.

New items are drafts. Finalize an item and its ancestors when their scope is agreed: work can start only then. `task finalize` applies the definition of ready:

- a title, and a description beyond the title heading
- a repository on the item or an ancestor
- the latest readiness review passed at the current revision; `taskman guide` gives the checklist

The revision is a number that increases when the content of an item changes.

```sh
taskman task edit TASK_ID --add-repo github.com/OWNER/NAME
taskman task comment TASK_ID --kind review --result pass --body-file review.md
taskman task finalize TASK_ID    # do the same review and finalize for STORY_ID and EPIC_ID
taskman task edit OTHER_TASK_ID --add-dependency TASK_ID    # OTHER_TASK_ID waits for TASK_ID
taskman task list --ready --json
taskman task context TASK_ID
taskman task status TASK_ID active
```

`task list --ready` lists the open items that can start: the item and its ancestors are finalized, and their dependencies are done. Without `--json`, it also names on stderr the open items that are not ready, and why.

Independent tasks can run in parallel. Each agent reads `task context` and records its work through the CLI. Taskman does not launch agents.

### List and find items

`task list` shows all projects. You can combine the filters `--project`, `--parent`, `--status`, `--type`, `--assignee`, `--label` and `--search`. `--search` reads the key, the title, the description and the comments.

The list follows the order of the plan: items of one project stay together, parents come before children, and siblings follow their position. Set the position in the UI or with `taskman task edit KEY --position N`. A done item keeps its position. The text output groups the items by status and keeps this order in each group.

### Edit an item

```sh
taskman task edit TM-42 --assignee claude-code --add-label backend --remove-label ui
taskman task edit TM-42 --add-repo git@github.com:vkroz/taskman.git
taskman task edit TM-42 --add-pr https://github.com/vkroz/taskman/pull/50
taskman task list --assignee claude-code --label backend
taskman task show TM-42 --history
taskman task show TM-42 --deps
```

- **`task edit`** changes one or more parts of an open item. If one change fails, nothing is saved.
- **`task show --history`** adds every field change. **`--deps`** adds the unfinished dependencies and the items that wait for this one.
- **Repositories.** `--add-repo` and `--remove-repo` set the repositories that the work is about. Taskman stores each one as host and path, here `github.com/vkroz/taskman`, and refuses a local or relative path. A change makes the revision advance.
- **Inherited repositories.** An item without its own repositories uses those of its nearest ancestor. `task show`, `task context` and `task list --json` give them as `inherited_repositories`.
- **Pull requests.** `--add-pr URL` and `--remove-pr URL` change the https links of an open item. The revision does not advance, and Taskman does not call GitHub. `task show` and the item panel of the UI list the links of the item, then those of its descendants as a tree.
- **`task context`** includes the activity of the item. Its field `checkout` gives the git remotes of the current directory, and names the one that is a repository of the item.

## Record work and verify

```sh
taskman task comment TASK_ID --kind decision --actor Codex --body-file decision.md
taskman task edit TASK_ID --body-file refined-requirements.md
taskman task comment TASK_ID --kind summary --actor Codex --body-file summary.md
taskman task comment TASK_ID --kind verification --result pass --actor "Claude Code" --body-file verification.md
taskman task done TASK_ID
```

Every command that changes an item accepts `--actor NAME`. Without it, the author is the person of the token. `task comment` takes its text from `--body TEXT` or `--body-file FILE`; `--body-file -` reads stdin.

Write these comments:

- **Decision:** a significant choice or a change of scope, with its reason.
- **Summary:** what changed, why, and the limits.
- **Verification:** the checks, commands and results, with the git commit or the relevant uncommitted changes. Separate the tests that you ran from source inspection and from the report of another agent.

You can refine open requirements to reach the agreed outcome. Earlier completion evidence becomes invalid after a change of the title, description, dependencies, repositories, type or children, and after a new decision or progress comment.

`task done` needs a current summary, a current passing verification, and completed dependencies and descendants. A recorded pass is the statement of the agent: Taskman does not run tests.

Closed tasks are immutable. Put further changes in a new task that refers to the original key. Only discussion comments (kind `comment`) can change: their owner uses `taskman task comment KEY --edit ID` or `--delete ID`. All other comments are evidence and never change. Only people delete tasks, in the UI.

## View and check

```sh
taskman task list --parent EPIC_ID --recursive --json
taskman task context TASK_ID
taskman task context TASK_ID --since CURSOR
taskman project check
```

`task context` ends with a `cursor`. `task context --since CURSOR` prints only the later comments and field changes, and the next cursor. Thus an agent adds only new content to its context. A changed description shows as a note with the current revision, without its text. When nothing is new, the output is one line.

The workspace UI refreshes as agents change tasks. `taskman auth status` prints its address.

`taskman project check` finds unknown dependencies and cycles. It does not replace acceptance testing. `taskman guide` gives the life cycle and the rules. `--help` after a command gives its syntax.

The plugin has skills to define, design, review, plan, implement and validate. It also has optional skills for code review, commenting, commits and documentation. The skills use the same task records in Claude Code and Codex.

### Push new comments into a Claude Code session

`taskman channel` is experimental. It is a Claude Code channel: a local MCP (Model Context Protocol) server that pushes the new comments of one item into a running session. The agent does not poll or restart. Channels are a research preview of Claude Code: the flags and the protocol can change.

1. Name the server in the `.mcp.json` file of the project:

   ```json
   {"mcpServers": {"taskman": {"command": "taskman", "args": ["channel"]}}}
   ```

2. Start Claude Code in an interactive terminal with the channel enabled. Claude Code ignores the flag with `-p`. Choose "I am using this for local development" in the dialog that follows.

   ```bash
   claude --dangerously-load-development-channels server:taskman
   ```

3. Give the agent an item. The agent calls the `watch` tool of the channel with the key and its own author name.

How the channel works:

- Every 10 seconds (`--interval`), it reads the item with `task context --since`. It pushes new comments and field changes by others.
- It does not push the agent's own comments and changes, or comments on other items.
- Events arrive only while the session is open. When an event arrives during a turn, Claude Code delivers it on the next turn.
- On claude.ai Team and Enterprise plans, an Owner must first turn on channels (`channelsEnabled`).
- Without the flag, Claude Code runs a plain MCP server. The agent then refreshes with `task context --since` at each step.

## Run a Taskman server

This section is for an operator who runs a server by hand; `taskmanctl init` runs a local one for you. With a shared server, agents and people on different computers use the same work items. Only the server opens the database.

On a machine that reaches the database, with the [storage settings](#storage-settings):

```bash
taskmanctl db upgrade                       # create or upgrade the schema
taskmanctl token create --person "Ada"      # prints a personal access token one time; it expires after 90 days
taskmanctl serve                            # listens on 127.0.0.1 and the port in PORT, or 8080
```

`taskmanctl serve --host 0.0.0.0` accepts calls from other machines.

**Sign in to the workspace UI.** Open the server address, here `http://127.0.0.1:8080`, in a browser. Without [browser login](#turn-on-browser-login), the page asks for a token. The browser then gets its own session token for 30 days; **Sign out** revokes it. For the token:

- On a server that you run by hand, use `taskmanctl token create`.
- On the local server of `taskmanctl init`, use `taskman auth token create NAME`. `taskmanctl token` does not open the database in Docker.

**Manage tokens.** Each person manages their own tokens, as [Manage your tokens](#manage-your-tokens) shows. An administrator, named in `TASKMAN_ADMINS`, manages the tokens of all people through the server. On the machine of the server, `taskmanctl token list` and `taskmanctl token revoke ID` act on the tokens of all people. They open the database directly and need no administrator.

### Storage settings

`taskmanctl` reads these settings for `serve`, `db upgrade` and `token`. They come from environment variables and from a `.env` file at the repository root. An environment variable wins over `.env`.

Keep `.env` out of git. Taskman ignores a `.env` file that git tracks: a committed file could send your database password to another host.

| Variable | Backend | Meaning |
| --- | --- | --- |
| `TASKMAN_BACKEND` | all | `sqlite` (default) or `postgres`. |
| `TASKMAN_DATABASE_URL` | sqlite | `sqlite:///absolute/path.db` or `sqlite://~/path.db`. Default: `~/.local/share/taskman/taskman.db`, one file for all repositories. |
| `TASKMAN_DATABASE_URL` | postgres | `postgresql://user@host:port/dbname`. |
| `TASKMAN_DB_SOCKET`, `TASKMAN_DB_NAME`, `TASKMAN_DB_USER` | postgres | Connect through a unix socket instead of a URL, for example to Cloud SQL. Set all three. |
| `TASKMAN_DB_PASSWORD` | postgres | The database password. Optional. |
| `TASKMAN_DB_PASSWORD_FILE` | postgres | A file that holds the password, for example a mounted secret. Taskman removes whitespace around it. Set this or `TASKMAN_DB_PASSWORD`, not both. |

Error messages never show a password or a connection URL.

`taskmanctl db upgrade` creates the schema or upgrades an older one. It does nothing when the schema is current. The postgres backend needs the `postgres` extra: `uv tool install 'taskman[postgres] @ git+https://github.com/vkroz/taskman.git@main#subdirectory=taskman'`.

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

Cloud SQL through its unix socket, for example on Cloud Run. Cloud Run sets the password from Secret Manager:

```sh
TASKMAN_BACKEND=postgres
TASKMAN_DB_SOCKET=/cloudsql/project:region:instance
TASKMAN_DB_NAME=taskman
TASKMAN_DB_USER=taskman
TASKMAN_DB_PASSWORD=<the value of the secret>
```

### The local server of `taskmanctl init`

`taskmanctl init` keeps its files in `~/.local/share/taskman/server/`:

- `compose.yaml`: the Docker Compose stack of Postgres 16, the schema upgrade and the server
- `.env`: the build source, the port and the administrator
- `secrets/db_password`: the database password

The server connects to Postgres through a unix socket, as on Cloud Run. The stack starts again when Docker starts. `taskmanctl` controls it:

```sh
taskmanctl status                # the state of Postgres and the server, and the workspace UI address
taskmanctl stop                  # stop Postgres and the server; keep the data
taskmanctl start                 # start them again; --foreground stays attached, --port changes the port
taskmanctl restart               # stop, then start: for example, to connect again after Postgres restarts
taskmanctl logs --follow         # show the server log
```

`start` does not upgrade the schema: `taskmanctl init` does. To delete the server and all its data, run `docker compose down -v` in `~/.local/share/taskman/server`.

The image comes from `taskman/Dockerfile`. To run the same image on Google Cloud, follow [Run Taskman on Google Cloud](docs/deploy-gcp.md). [`deploy/README.md`](deploy/README.md) lists the deployment targets.

### Log in

First install the CLI as [Install and start](#install-and-start) shows.

On a computer with a browser:

```bash
taskman configure      # asks for the server address, here https://taskman.example.com
taskman auth login
```

`taskman auth login` opens a browser, and you sign in with your Google account. The CLI saves a token for this computer: a machine login, which does not expire. A new login to the same server revokes the machine login that it replaces.

On a machine without a browser, for example a cloud virtual machine:

1. On any computer, open the Tokens page `https://taskman.example.com/tokens` and sign in. Select **New token** and give it a name. The page shows a personal access token one time. On a computer that is logged in, `taskman auth token create NAME` prints one instead.
2. On the machine, run `taskman configure --server https://taskman.example.com`. Then run `taskman auth login --with-token` and paste the token.

In an agent cloud environment, set `TASKMAN_SERVER_URL` and `TASKMAN_TOKEN` instead, as [Connect an agent cloud environment](#connect-an-agent-cloud-environment) shows.

These facts apply to each login:

- **Check.** `taskman auth status` prints `Logged in to URL as PERSON.` Without a server, it prints how to set one and exits with code 1. Every work-item command then exits with code 2.
- **Log out.** `taskman auth logout` revokes the token and removes it. The server setting stays.
- **Author.** The person of the token is the author of each change. With `--actor claude`, the author is `claude for ada@example.com`.
- **Address.** It must start with `https://`, unless the server runs on the same computer.
- **Saved tokens.** They are in `~/.config/taskman/credentials.json`, which only you can read.

### Set the server

A computer uses one server. `taskman configure` asks for its address and shows the saved one; Enter keeps it. `--server URL` sets the address without a question, for example in a script.

```bash
taskman configure --server https://taskman.example.com
```

`configure` does not log in. When you change the server, the login of the earlier server stays saved, and `configure` prints the command that revokes it.

The file `~/.config/taskman/config.toml` holds the server and no token. When `XDG_CONFIG_HOME` is set, the folder is `$XDG_CONFIG_HOME/taskman/`.

`TASKMAN_SERVER_URL` and `TASKMAN_TOKEN` win over the saved server and login. `taskman auth status` then prints `(from TASKMAN_SERVER_URL)`. Taskman reads both from the environment only, never from a `.env` file.

### Manage your tokens

| Kind | How you get it | When it ends |
| --- | --- | --- |
| Machine login | `taskman auth login` through the browser. Its name is the `--label` value or the host name. | When you revoke it or run `taskman auth logout` |
| Personal access token | You create it, with a name. | After 90 days, or when you revoke it |
| Browser session | You sign in to the workspace UI. | After 30 days, or with **Sign out** |

The Tokens page, `https://taskman.example.com/tokens`, lists your tokens and marks the session of this browser. To open it, select your name in the sidebar, or the person icon on a phone. In this account menu, select **Tokens**. **New token** creates a personal access token and shows its value one time. **Revoke** stops a token; if you revoke the session of this browser, it signs out.

The CLI acts on the same tokens:

```bash
taskman auth token list               # ID, name, kind, created, last used, expires, revoked; --json for the API fields
taskman auth token create build-vm    # a personal access token; prints only the token, one time
taskman auth token revoke 7           # the next request with token 7 is refused
```

You see and revoke only your own tokens. Taskman never shows the value of a token again. When you revoke the token that this computer uses, the next command fails with "refused the token": log in again.

#### Administrators

An administrator manages the tokens of all people. The server setting `TASKMAN_ADMINS` names the administrators: person names, separated by commas. For people who sign in with Google, the name is the email address.

`taskmanctl init` makes you the administrator of the local server. It writes `TASKMAN_ADMINS` in `~/.local/share/taskman/server/.env` and keeps a value that you change there.

The Admin page, `https://taskman.example.com/admin`, lists each person and their tokens, creates a personal access token for a person, and revokes any token. The account menu of an administrator leads to it. The CLI does the same:

```bash
taskman auth token list --all                     # each person and their tokens; --json for the API fields
taskman auth token create ci --person ada@example.com   # a 90-day token for Ada; a new name adds the person
taskman auth token revoke 7 --any-person          # revoke token 7 of any person
```

Other people get the error "Only an administrator can manage the tokens of other people."

### Connect an agent cloud environment

A cloud agent session starts without the CLI, the server address and a token. Set them once in the settings of the cloud environment, never in the repository:

1. **Network access.** Allow the exact host of the server, for example `taskman.example.com`, with all HTTP methods. Do not allow a wildcard such as `*.run.app`: it opens every service in that domain.
2. **Setup step.** Install the CLI with the `uv tool install` command in [Install and start](#install-and-start).
3. **Server address.** Set the plain variable `TASKMAN_SERVER_URL`, for example to `https://taskman.example.com`. The address is not a secret.
4. **Token.** Create a personal access token on the Tokens page or with `taskman auth token create NAME`. Give it to the environment in one of two ways:
   - If the platform has a proxy that adds the token to each request, save the token as a network secret for the host. For Claude Code, use the header `Authorization` and the prefix `Bearer`. Then set the plain variable `TASKMAN_TOKEN=proxy-injected`; the proxy replaces this placeholder.
   - If the platform has no such proxy, save the token as `TASKMAN_TOKEN` in its secret store.
5. **Check.** In a new session, `taskman auth status` must print `Logged in to https://taskman.example.com as <person>`. Any other output means that a setting is missing or wrong.

Never paste a token into a conversation with an agent.

All sessions that share a token write as the person of that token. Name the agent with `--actor`, for example `--actor "Claude Code"`. The author is then `Claude Code for <person>`.

The settings of each platform on Nov 15, 2026 follow. Nobody has tested them end to end yet.

- **Claude Code on the web.** Set "Limited" network access and add the host to the allowed domains. Add a setup script. Set the variables `TASKMAN_SERVER_URL` and `TASKMAN_TOKEN=proxy-injected`. Add a network secret for the host.
- **OpenAI Codex cloud.** Turn on agent internet access to the host for all HTTP methods. Add an install script. Set the variable `TASKMAN_SERVER_URL`. Add a network secret `TASKMAN_TOKEN` for the host. The agent sees only a placeholder.
- **GitHub Copilot cloud agent.** Add the host to the Copilot internet access allowlist of the repository. Save `TASKMAN_TOKEN` and `TASKMAN_SERVER_URL` as secrets under "Secrets and variables" > "Agents": the default cloud sandbox gets no variables. On the Actions runtime, install the CLI in `.github/workflows/copilot-setup-steps.yml`, which holds no address and no token. The agent can read the token.
- **Grok.** We found no hosted agent environment.

### Turn on browser login

With browser login, people sign in to the CLI and to the workspace UI with a Google account. It needs a Google OAuth (Open Authorization) client of type "Web application", with the authorized redirect URI (Uniform Resource Identifier) `<public address>/auth/callback`. [Turn on Google sign-in](docs/deploy-gcp.md#turn-on-google-sign-in) shows how to create it. Then start the server with:

| Variable | Value |
| --- | --- |
| `TASKMAN_GOOGLE_CLIENT_ID` | The client ID. Browser login is off without it. |
| `TASKMAN_GOOGLE_CLIENT_SECRET` or `TASKMAN_GOOGLE_CLIENT_SECRET_FILE` | The client secret, or a file that holds it. |
| `TASKMAN_PUBLIC_URL` | The address that people open, for example `https://taskman.example.com`. |
| `TASKMAN_ALLOWED_EMAILS` | Comma-separated email addresses that may sign in. |
| `TASKMAN_ALLOWED_DOMAINS` | Comma-separated Google Workspace domains. Every member of these organizations may sign in. An address in the domain is not enough: Google must report that the organization manages the account. Set this, `TASKMAN_ALLOWED_EMAILS`, or both. |

## Troubleshooting

**The shell does not find `taskman`.** Run `uv tool update-shell` and open a new terminal.

**`taskmanctl init` says that another program uses port 8080.** Run `taskmanctl init --port 8081`. Later runs keep that port.

**`taskmanctl init` says that Docker does not answer.** Start Docker, then run `taskmanctl init` again.

**`taskmanctl init` says that this computer uses another server.** Run `taskmanctl init --switch` to use the local server. The login of the other server stays saved. To switch back, run `taskman configure --server URL`.

**`taskmanctl init` says that a Docker volume holds a database from an earlier setup.** Earlier instructions ran `docker compose up` in the `taskman/` folder of a checkout. To keep that data, copy its password file, then run `taskmanctl init` again:

```sh
mkdir -p ~/.local/share/taskman/server/secrets
cp taskman/.secrets/db_password ~/.local/share/taskman/server/secrets/db_password
taskmanctl init
```

To delete that data instead, run `docker volume rm taskman_db-data`.

**The browser shows "Sign in to Taskman" and asks for a token.** Each browser needs its own sign-in, and so does each host name: `localhost:8080` and `127.0.0.1:8080` keep separate sessions. On a computer where `taskman auth status` prints `Logged in`, run `taskman auth token create browser` and paste the token. Do not use `taskmanctl token create` for the local server of `taskmanctl init`: it does not open the database in Docker.

**A command says that no Taskman server is set.** The CLI works only through a server. For a shared server, run `taskman configure`, then `taskman auth login`. For a local server, run `taskmanctl init`. Earlier versions kept work items in `~/.local/share/taskman/taskman.db`. The CLI no longer reads that file, and `taskmanctl init` does not copy its items.

**A command says that the database schema is older or newer than Taskman.** Install the CLI and run `taskmanctl init` again, as [Install and start](#install-and-start) shows.

**`taskman install` reports a conflict.** A host already has a `taskman` marketplace from another source, for example a local checkout or `vkroz/taskman` without `@main`. Remove it, then run `taskman install TOOL` again: `claude plugin marketplace remove taskman`, `codex plugin marketplace remove taskman`.

**Find what an earlier install left.** These commands show the parts of an install:

| Command | What it shows |
| --- | --- |
| `taskman --version` | The version of the CLI, from `taskman/pyproject.toml` at install time. |
| `uv tool list --show-version-specifiers` | The source of the CLI. `...taskman.git@main#...` is the production branch. Without `@main`, the CLI came from the default branch of the repository, `staging`. A path is a local checkout. |
| `cat "$(uv tool dir)"/taskman/lib/python*/site-packages/taskman-*.dist-info/direct_url.json` | The commit of a CLI that uv installed from git, in `commit_id`. |
| `taskman auth status` | The server of the CLI, from `~/.config/taskman/config.toml` or from `TASKMAN_SERVER_URL`, and your login. |
| `claude plugin list` and `codex plugin list` | The installed `tm@taskman` plugin, its version and, for Claude Code, its scope. |
| `claude plugin marketplace list` and `codex plugin marketplace list` | The source of the `taskman` marketplace of each host. |

**A command from an earlier version says "No such command".** Version 0.5 renamed the commands. `taskman configure` sets the server, and `taskman auth login` has no `--server`. `taskman task` lists the task commands. If an agent uses an old name, its plugin is old: run `taskman install TOOL` again and start a new session.

**Skills appear twice.** Another tool can put copies of the `tm` skills, such as `define` and `plan`, in a folder such as `.agents/skills/`. The folder can be in a repository or in your home folder. `taskman install` does not make or update these copies. A skill of another tool can have the same name. Thus compare each `SKILL.md` with `plugins/tm/skills/NAME/SKILL.md` before you remove it.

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

**Which name does `taskmanctl init` give me? I did not enter one.** The first value that it finds: `git config user.email`, then `git config user.name`, then your login name on the computer. That name is the author of your changes. To use another name, set it before the first `init`: `git config --global user.email you@example.com`. `init` does not change the name of an existing token.

**`taskmanctl init` printed no token. How do I sign in to the browser?** `init` prints a token only when it creates one. A later run keeps the saved login. Run `taskman auth token create browser` and paste the token that it prints. If your server has browser login, open its address in the browser instead.

**How do I delete the local server and its data, and start clean?** Run the commands in this order:

```sh
taskman auth logout                                      # revokes the token while the server still runs
cd ~/.local/share/taskman/server && docker compose down -v   # deletes the containers and all work items
rm -rf ~/.local/share/taskman                            # deletes the Compose file, the password and the settings
taskmanctl init
```

Then paste the new token into the browser. If you ran `docker compose down -v` first, `taskman auth logout` prints `the server did not revoke the token ... Connection refused`. This is harmless: the token went with the server, and `logout` still removes the login from your computer.

**How do I find old Taskman data on my computer?**

| What | Command | Delete with |
| --- | --- | --- |
| The local server, its password and its settings | `ls ~/.local/share/taskman` | `rm -rf ~/.local/share/taskman` after `docker compose down -v` |
| Docker volumes of the work items | `docker volume ls \| grep taskman` | `docker volume rm NAME` |
| The server image | `docker images \| grep taskman` | `docker rmi taskman:local` |
| An old SQLite database | `ls ~/.local/share/taskman/taskman.db` | `rm` of that file |
| A password file of an earlier `docker compose` setup | `ls taskman/.secrets` in the checkout | `rm -rf taskman/.secrets` |
| The server setting and the saved logins of the CLI | `ls ~/.config/taskman`. The file `config.toml` holds the server. The file `credentials.json` holds the tokens: do not print it. | `taskman auth logout`, then `rm -r ~/.config/taskman` |
| The plugin and its marketplace | `claude plugin list`, `codex plugin list` | [Remove Taskman](#troubleshooting) |
| Copies of the skills | `ls .agents/skills` | `rm -rf` of the copies, after you compare them |

**My computer used another server before I ran `taskmanctl init`. What happened to it?** Nothing: `init` stops and names `taskmanctl init --switch`. With `--switch`, the computer uses the local server, and the login of the other server stays saved. `taskman configure --server URL` returns to that server.

**Why does `taskmanctl init` run again without error after a successful run?** `init` is safe to repeat. It rebuilds the image and upgrades the schema. It keeps the data, the database password, the port and the login.

**Where does `taskmanctl init` keep its files?** In `~/.local/share/taskman/server/`, as [The local server of `taskmanctl init`](#the-local-server-of-taskmanctl-init) shows. The data is in the Docker volume `taskman_db-data`.

## Develop Taskman

```sh
git config core.hooksPath .githooks   # refuse to push branches that break the naming rule of AGENTS.md
cd taskman
uv sync --extra dev
uv run pytest
```

Without a test database, pytest skips the Postgres tests. To run them, start Postgres 16 and set `TASKMAN_TEST_DATABASE_URL` to a database whose name ends in `_test`. Each test run deletes the `public` schema of that database and creates a new one. Use a glibc image such as `postgres:16`: Alpine images sort text by bytes and hide collation errors.

```sh
docker run -d --name taskman-pg-test -e POSTGRES_USER=taskman -e POSTGRES_PASSWORD=taskman -e POSTGRES_DB=taskman_test -p 127.0.0.1:54329:5432 postgres:16
uv sync --extra dev --extra postgres
TASKMAN_TEST_DATABASE_URL=postgresql://taskman:taskman@127.0.0.1:54329/taskman_test uv run pytest
```

The browser tests of the workspace page need Playwright, from the `ui` extra, and its Chromium build. Without them, pytest skips these tests. With `TASKMAN_TEST_REQUIRE_BROWSER=1`, as in CI (continuous integration), the run fails instead.

```sh
uv sync --extra dev --extra postgres --extra ui
uv run playwright install chromium
uv run pytest -m ui   # only the workspace page tests
```

To run the CLI, the local server and the plugin from your checkout:

```sh
uv tool install --force --editable ./taskman
taskmanctl init
taskman install claude-code codex --source "$PWD"
```

Only `taskman/pyproject.toml` sets the version. `taskman --version` prints the version at install time. After you change the version, refresh each install:

```sh
cd taskman && uv sync --extra dev --extra postgres --extra ui && cd ..   # the environment of `uv run`; also updates the version in uv.lock, which CI checks
uv tool install --force --editable ./taskman   # the `taskman` command on your PATH
taskmanctl init                                # the local server image
taskman --version                              # prints the new version
```

Commit `uv.lock` with the version change: CI runs `uv sync --locked`, which fails when the lock has a different version.

The Python code is in `taskman/src/taskman/`, and the plugin sources are in `plugins/tm/`. To support another coding tool, add a platform adapter to the installer.

### Workspace UI

The Taskman server hosts the workspace UI. `taskman auth status` prints its address, and `taskmanctl status` prints the address of the local server. [docs/ui-design.md](docs/ui-design.md) describes the page.

**Find work.** The sidebar selects a project and a view: Attention, Active, Ready, Blocked, Drafts, Backlog or Done. Search, facet filters and the epic scope apply at once and stay in the URL. Sort orders siblings. In the Manual order, drag an open item to change its position among them.

**Open an item.** Select a row to open its details; Back or Esc closes them. Details show the state, the blockers, the close readiness and a timeline of comments. The History filter of the timeline shows the field changes. **Copy link** copies the address of the item, for example `https://taskman.example.com/items/TM-42`, to paste into a coding session.

**Create an item.** Select **New**. A top-level item needs a project key.

**Edit open work.**

- Click the title, the description, the status, the assignee, the labels or the repositories. Each field saves when it loses focus; Esc cancels.
- Add or remove pull request links in the Pull requests section.
- You can give a reason for a change of the title or the description. It becomes a decision comment.
- The status offers only the moves that the lifecycle allows now. Done needs all close checks.
- Completed work is read-only.

**Finalize a draft.** A draft shows each check of its definition of ready, with pass or fail. **Finalize** stays disabled while a check fails, and names the cause.

**Comment.** The **Leave a comment…** field adds a comment with Ctrl+Enter or Cmd+Enter. Its kind selector has the comment kinds of the CLI. A verification or a review also needs a result. Each comment has **Reply**. Your own discussion comments also have **Edit** and **Delete**.

**Delete a draft.** The menu of an item has **Delete draft**. It works only for a draft that has no children and that no other item depends on. Nobody can delete finalized or completed work.

The CLI has the same operations, except deletion and the advanced filters. `taskman task` lists them. In JSON, comments are in `frontmatter.journal`.
