# Taskman user guide

This guide shows how to do daily work with Taskman. Install Taskman as the [README](../README.md#quick-start) shows. If your team has a shared server, [log in to it](#log-in-to-a-shared-server) instead of starting a local server. The [specification](specification.md) defines the terms and the rules.

You can work in two ways:

- **Workspace UI** (user interface). Open the server address in a browser. `taskman auth status` prints that address.
- **Command-line interface (CLI).** `taskman task` lists the commands with examples. `--help` after a command prints its options.

Taskman has four types of work: epic, feature, task and bugfix. This guide calls each of them an item; the README and the CLI help call it a task. Examples use the project `TM` and the item `TM-42`.

## Work with an agent

This is the usual path of one item. The next sections explain each step.

The agent has skills for this work, written here as in Claude Code and Copilot, for example `/tm:review`. In Codex, type `$` and select the skill of the same name. In Grok Build, type `/` and select it.

1. In the UI, create an item and describe the outcome.
2. Open the item and select **Copy link**.
3. In the git checkout of your project, start your coding tool. Enter `/tm:review` and paste the link. The agent asks you about each unclear point.
4. When the agent asks "Finalize?", answer yes if you agree with the text.
5. Enter `/tm:implement TM-42`. The agent does the work, records a summary and a verification, and closes the item.
6. Read the result in the UI.

For a large outcome, create an epic or a feature. After the review, enter `/tm:plan TM-42`. The agent divides it into smaller items.

The agent can also write the items: enter `/tm:define` and describe what you want.

## Projects

Each item belongs to a project. A project key has 2 to 10 capital letters or digits and starts with a letter.

- **UI:** in the sidebar, select **+** at **Projects**.
- **CLI:**

  ```bash
  taskman project create TM --name "My product"
  taskman project list
  ```

You cannot change the key later.

## Create an item

- **UI:** select **New**. Enter a title and a description. Then select a type, and a parent or a project.
- **CLI:** write the description in a Markdown file. The command prints the key of the new item.

  ```bash
  taskman task new "Export tasks as CSV" --project TM --body-file spec.md
  taskman task new "Add the export button" --type feat --parent TM-42 --body-file button.md
  ```

Use these types:

| Type | Use |
| --- | --- |
| `epic` | A large outcome that needs more than one feature or task. |
| `feat` | A feature. It can have children. |
| `task` | One change. It has no children. |
| `bugfix` | One correction of a bug. It has no children. |

A child uses the project of its parent. Each new item is a draft: nobody can start it before you finalize it.

## Prepare a draft

A draft needs a description, a repository and a passing review before you can finalize it.

### Add the repository

Name the git repository that the work changes. Use its remote address, not a local path. The children of an item use its repositories, so for a tree of items you add the repository only to the top item.

- **UI:** open the item and click the **Repositories** field.
- **CLI:** `taskman task edit TM-42 --add-repo github.com/OWNER/NAME`

### Review and finalize

- **With an agent:** enter `/tm:review TM-42`. The agent checks the draft, asks you about open points, corrects the description and records the review. It finalizes the item after your yes.
- **Without an agent:** `taskman guide` prints the reviewer checklist. Write the result of each check in a file, then run:

  ```bash
  taskman task comment TM-42 --kind review --result pass --body-file review.md
  taskman task finalize TM-42
  ```

In the UI, the card **Definition of ready** shows the checks of a draft. **Finalize** works when all checks pass.

If you change the title or the description after the review, the review is out of date. Review the item again. The specification lists [each change that has this effect](specification.md#revision).

## Plan the order

**Dependencies.** An item with a dependency waits until the other item is done.

```bash
taskman task edit TM-43 --add-dependency TM-42
```

**Position.** In the UI, open the view **Active**, **Backlog** or **Drafts** and sort by **Manual**. Then drag the item among the items with the same parent. In the CLI, run `taskman task edit TM-43 --position 1`.

## Work on an item

1. Find the items that can start. In the UI, open the view **Ready**. In the CLI, run `taskman task list --ready --status backlog`.
2. Set the status. In the UI, click the status field. In the CLI, run `taskman task status TM-42 active`.
3. Do the work. With an agent, enter `/tm:implement TM-42`.

Agents can work on independent items at the same time. To show who works on an item, set the assignee:

```bash
taskman task edit TM-42 --assignee claude-code
```

An agent that starts reads the item and everything related to it:

```bash
taskman task context TM-42
taskman task context TM-42 --since CURSOR
```

The first command prints a cursor. The second command prints only what changed after that cursor.

## Change an item

You can change each open item, but not its parent. A done item never changes: create a new item that refers to it.

- **UI:** click a field. It saves when you leave it. Esc cancels the change. To change the type or a dependency, use the CLI.
- **CLI:** one `edit` command can change more than one field:

  ```bash
  taskman task edit TM-42 --title "Export tasks" --body-file spec.md --add-label backend
  ```

When you change a title or a description in the UI, you can give a reason. Taskman saves the reason as a decision comment.

## Link pull requests

- **UI:** open the item, paste the link in the section **Pull requests** and select **Add**.
- **CLI:** `taskman task edit TM-42 --add-pr https://github.com/OWNER/NAME/pull/50`

An item also shows the pull requests of its children.

## Comment

- **UI:** use the field **Leave a comment…** on the item. The selector next to it sets the kind.
- **CLI:**

  ```bash
  taskman task comment TM-42 --kind comment --body "Which date format do we use?"
  taskman task comment TM-42 --reply-to 17 --body "ISO 8601."
  taskman task comment TM-42 --kind decision --body-file decision.md
  ```

With `--body-file -`, the command reads the text from standard input. `taskman task show TM-42` prints the item with its comments and their IDs, such as 17.

Record each important choice as a decision, with its reason. Before you stop unfinished work, add a handoff that tells the next agent where to continue. The specification lists [all kinds of comments](specification.md#comments).

You can edit or delete your own comments of the kind `comment` while the item is open. The other kinds are evidence and never change.

- **UI:** select **Edit** or **Delete** on the comment.
- **CLI:**

  ```bash
  taskman task comment TM-42 --edit 17 --body "Which time zone do we use?"
  taskman task comment TM-42 --delete 17
  ```

An agent adds its name with `--actor`, for example `--actor "Claude Code"`. The author is then `Claude Code for ada@example.com`.

## Verify and close an item

An agent does these steps in `/tm:implement`. To check the work again in a new session, enter `/tm:validate TM-42`.

To close an item by hand:

1. Write what changed, why, and what remains:

   ```bash
   taskman task comment TM-42 --kind summary --body-file summary.md
   ```

2. Write the checks that you ran, their results and the git commit:

   ```bash
   taskman task comment TM-42 --kind verification --result pass --body-file checks.md
   ```

3. Close the item:

   ```bash
   taskman task done TM-42
   ```

If Taskman refuses, it names each open condition. In the UI, the card **Close readiness** shows the same conditions. Close the children and the dependencies first.

## Find items

**UI.** The sidebar selects a view and a project. The view **Attention** shows the items that wait for you or for the next agent. Search finds text, and a key such as `TM-42` with Enter opens that item. The address of the page keeps the view and the filters, so you can save it or send it. Press `?` to see the keyboard shortcuts.

**CLI.** The filters combine:

```bash
taskman task list --project TM --status active
taskman task list --assignee claude-code --label backend
taskman task list --search "csv"
taskman task show TM-42 --history --deps
```

The list shows parents before their children, and siblings in the order of their position. Without `--ready` or `--search`, the text output groups the items by status.

`--history` adds the field changes. `--deps` adds the open dependencies and the items that wait for this one. `--json` prints JSON (JavaScript Object Notation) for scripts.

## Delete a draft

Only the UI deletes items. Open the draft, open the menu **More actions** (**⋯**) and select **Delete draft**. The draft must have no children, and no other item can depend on it. You cannot undo the deletion.

## Set up and maintain Taskman

### Log in to a shared server

A computer uses one server. A shared server needs no Docker and no `taskmanctl init` on your computer. Ask the operator of the server for its address.

Install the CLI with the first command of the [README](../README.md#quick-start). Then run:

```bash
taskman configure --server https://taskman.example.com
taskman auth login
taskman auth status
```

`taskman auth login` opens the browser, and you sign in with your Google account. `taskman auth status` must print `Logged in to https://taskman.example.com as` and your name. Then install the plugin with `taskman install` and the name of your coding tool, for example `taskman install claude-code`. Without a name, the command lists the tools.

**On a machine without a browser**, or on a server without Google sign-in, use a personal access token:

1. Create a token on the page `https://taskman.example.com/tokens`. If you cannot sign in there, ask an administrator for a token.
2. On the machine, run `taskman configure --server https://taskman.example.com`.
3. Run `taskman auth login --with-token` and paste the token.

**Return to the local server.** Run `taskmanctl init --switch`. The login of the shared server stays saved.

**Log out.** Run `taskman auth logout`. This revokes the token of this computer.

Taskman keeps the server in `~/.config/taskman/config.toml` and the tokens in `~/.config/taskman/credentials.json`. If you set `XDG_CONFIG_HOME`, the folder is `$XDG_CONFIG_HOME/taskman/`. The environment variables `TASKMAN_SERVER_URL` and `TASKMAN_TOKEN` replace the saved values.

### Control the local server

```bash
taskmanctl status
taskmanctl stop
taskmanctl start
```

`stop` keeps your items. The [operations runbook](operations-runbook.md#local-server) explains the files and the logs of this server.

### Manage your tokens

A token lets a program act as you. The specification lists [the kinds of tokens and when they end](specification.md#tokens).

- **UI:** select your name in the sidebar, then **Tokens**. **New token** creates a personal access token. **Revoke** stops a token.
- **CLI:**

  ```bash
  taskman auth token list
  taskman auth token create build-vm
  taskman auth token revoke 7
  ```

Taskman shows a new token one time. Do not paste a token into a conversation with an agent.

### Connect a cloud agent

A cloud agent runs on a computer of its vendor. It cannot reach the local server on your computer: it needs a server with a public `https` address.

Nobody has tested the steps for these vendors from start to end. The names of the vendor settings are from the vendor documentation of Dec 30, 2026.

Each environment needs four settings:

| Setting | Value |
| --- | --- |
| Network access | The host of your server, for example `taskman.example.com`. Do not allow a wildcard such as `*.run.app`: it opens the services of other people. The setup command also needs GitHub and the Python Package Index (PyPI). |
| Setup command | The `uv tool install` command of the [README](../README.md#quick-start). |
| `TASKMAN_SERVER_URL` | The server address, for example `https://taskman.example.com`. |
| `TASKMAN_TOKEN` | A personal access token that you create for this environment. |

After the setup, ask the agent to run `taskman auth status`. It must print `Logged in to` and your server address.

The setup does not install the `tm` plugin. Tell the agent to read `taskman guide` before it works on an item.

#### Claude Code on the web

In the settings of the [cloud environment](https://code.claude.com/docs/en/cloud-environments):

1. Set the network access to **Limited**. Add the host to **Allowed domains**. Keep the access to package managers on: the setup command needs it.
2. Put the setup command in **Setup script**.
3. In **Environment variables**, add these two lines:

   ```text
   TASKMAN_SERVER_URL=https://taskman.example.com
   TASKMAN_TOKEN=proxy-injected
   ```

4. In **Network secrets**, add a secret of the type **Bearer** with your token. Set the host as the allowed website. On some Team and Enterprise accounts, this form has the fields **Host** and **Token** instead.

The network proxy adds the real token to each request, so the agent does not see it. The CLI needs a value in `TASKMAN_TOKEN`, and `proxy-injected` is that placeholder.

#### OpenAI Codex cloud

In the configuration of the [cloud environment](https://learn.chatgpt.com/docs/environments/cloud-environments):

1. In **Network access**, add the host to **Additional allowed domains**. Turn on **Allow package manager domains**, which includes GitHub and PyPI.
2. Ask Codex to add the setup command to the **Install script**.
3. In **Environment variables**, add `TASKMAN_SERVER_URL`.
4. In **HTTP secrets**, add the key `TASKMAN_TOKEN` with your token as the value. Set the host as the allowed domain. Do not add `TASKMAN_TOKEN` as an environment variable.
5. Publish the environment, then start a new task.

The agent sees a placeholder, and the network proxy replaces it with the real token.

#### GitHub Copilot cloud agent

In the settings of the GitHub repository:

1. Open **Copilot** > **Internet access**. Add the host to the custom allowlist.
2. Open **Secrets and variables** > **Agents**. Add `TASKMAN_SERVER_URL` and `TASKMAN_TOKEN` as secrets.
3. If Copilot runs on GitHub Actions, put the setup command in the workflow `.github/workflows/copilot-setup-steps.yml`. In the default cloud sandbox, GitHub does not run this file: ask the agent to run the setup command.

The agent can read this token. Revoke it when you no longer need it.

### Receive comments in a running session

`taskman channel` is experimental. It sends new comments of one item into a running Claude Code session. It uses Claude Code channels, a research preview that can change.

1. Add this server to the file `.mcp.json` of your project:

   ```json
   {"mcpServers": {"taskman": {"command": "taskman", "args": ["channel"]}}}
   ```

2. Start Claude Code in a terminal:

   ```bash
   claude --dangerously-load-development-channels server:taskman
   ```

3. Confirm the questions about local development and about the server of the project.
4. Tell the agent to watch an item, for example "Watch TM-42".

The channel reads the item every 10 seconds. It sends comments and changes of other authors, not those of the agent itself. A comment that arrives during a turn reaches the agent in the next turn. On Claude Team and Enterprise plans, an owner must first allow channels.

### Update Taskman

1. Install the newest CLI with the `uv tool install` command of the [README](../README.md#quick-start).
2. If you use the local server, run `taskmanctl init`. It updates the server and keeps your data.
3. Run `taskman install` again with the names of your coding tools.
4. Start new coding sessions.

### Troubleshooting

#### Installation

**The shell does not find `taskman`.** Run `uv tool update-shell`, then open a new terminal.

**Docker is installed but does not answer.** Start Docker. Then run `taskmanctl init` again.

**Another program uses port 8080.** Run `taskmanctl init --port 8081`. Later runs keep this port.

**This computer uses another server.** Run `taskmanctl init --switch` to change to the local server.

**A Docker volume holds a database from an earlier setup.** The volume has data, but its password file is missing. To keep the data, copy the password file from the checkout where you ran Docker Compose. In that checkout, run:

```bash
mkdir -p ~/.local/share/taskman/server/secrets
cp taskman/.secrets/db_password ~/.local/share/taskman/server/secrets/db_password
taskmanctl init
```

To delete the data instead, run `docker volume rm taskman_db-data`, then `taskmanctl init`.

**`taskman install` says that the tool already has a `taskman` marketplace.** The plugin came from another source before. Remove that source, then run `taskman install` again:

```bash
claude plugin marketplace remove taskman
codex plugin marketplace remove taskman
copilot plugin marketplace remove taskman --force
```

**`taskman install grok-build` does not replace a folder.** The folder `~/.cursor/plugins/local/tm` did not come from this command. Move it away, then run the command again.

#### Login

**No Taskman server is set.** For a local server, run `taskmanctl init`. For a shared server, [log in to it](#log-in-to-a-shared-server).

**The server refused the token.** The token ended or someone revoked it.

- On the local server, run `taskmanctl init` again. The login that it makes ends after 90 days.
- On a shared server, [log in again](#log-in-to-a-shared-server).

**The browser asks for a token.** Run `taskman auth token create browser` and paste the token that it prints. Each browser signs in separately. The addresses `localhost` and `127.0.0.1` also count as different.

**Taskman shows a name that you do not want.** On the local server, `taskmanctl init` takes your name from `git config user.email`. Without that value, it takes `git config user.name`, then your login name on the computer. To change the name:

1. Run `taskman auth logout`.
2. Run `git config --global user.email ada@example.com` with the name that you want. This also changes the author of your later git commits.
3. In `~/.local/share/taskman/server/.env`, set `TASKMAN_ADMINS` to the same name.
4. Run `taskmanctl init` in a folder outside git repositories: a repository can have its own `user.email`.

Earlier changes keep the old name.

**`taskman auth status` names a server that you did not expect.** The environment variable `TASKMAN_SERVER_URL` wins over the saved server. The output then contains `(from TASKMAN_SERVER_URL)`.

#### Work

**The database schema is older or newer than Taskman.** On the local server, [update Taskman](#update-taskman). On a shared server, tell its operator.

**An agent uses a command that does not exist.** Its plugin is old. [Update Taskman](#update-taskman).

**A skill shows two times in Grok Build.** It has its own copy of the plugin and also uses the one of Claude Code. Run `taskman install grok-build` to remove the copy.

**A skill shows two times in another tool.** Another tool copied the skills into a folder such as `.agents/skills/`. Compare each copy with the [skills of the plugin](../plugins/tm/skills), then delete the copy.

For problems of the local server itself, see the [operations runbook](operations-runbook.md#local-server).

### Uninstall Taskman

1. Remove the plugin from each coding tool:

   ```bash
   claude plugin uninstall tm@taskman
   claude plugin marketplace remove taskman
   codex plugin remove tm@taskman
   codex plugin marketplace remove taskman
   copilot plugin uninstall tm@taskman
   copilot plugin marketplace remove taskman
   rm -rf ~/.cursor/plugins/local/tm   # Grok Build
   ```

2. Log out while the server still runs:

   ```bash
   taskman auth logout
   ```

   If you used other servers, log out of each one: `TASKMAN_SERVER_URL=https://taskman.example.com taskman auth logout`.

3. If you use the local server, remove it. **This command deletes all items on the local server:**

   ```bash
   (cd ~/.local/share/taskman/server && docker compose down --volumes)
   ```

   To keep the items, omit `--volumes`, and keep the folder `~/.local/share/taskman/server`. It holds the database password.

4. If you deleted the items, delete the image and the files of the server:

   ```bash
   docker image rm taskman:local
   rm -r ~/.local/share/taskman/server
   ```

5. Remove the CLI and its saved settings:

   ```bash
   uv tool uninstall taskman
   rm -f ~/.config/taskman/config.toml ~/.config/taskman/credentials.json
   ```

#### Start again with an empty local server

**These commands delete all items on the local server.** They keep the CLI, the plugin and the logins of other servers.

```bash
(cd ~/.local/share/taskman/server && docker compose down --volumes)
rm -r ~/.local/share/taskman/server
taskmanctl init
```
