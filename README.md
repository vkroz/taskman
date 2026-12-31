# Taskman

Taskman is mission control for building software products. It links goals to projects, projects to plans and tasks, and lets people and coding agents fly them together. It works with Claude Code and Codex.

It solves two problems of work with agents:

- **Unclear tasks.** An agent reviews each task with you before the work starts. Work can start only after the task has a description, a repository and a passing review, and you approve it.
- **Lost context.** Requirements, decisions, progress and test results stay with the task, not in a chat. Another agent, or the same agent in a new session, continues from there.

## How it works

You create and follow tasks in the browser. Agents read and update the same tasks with the command-line tool `taskman`. The Taskman server keeps the tasks and checks the rules. For example, an agent cannot close a task without a summary and a passing verification.

The server runs on your computer in Docker, or in the cloud for a team.

## Quick start

You need:

- Git, Python 3.11 or later, and [uv](https://docs.astral.sh/uv/)
- Docker with Docker Compose, for example Docker Desktop
- Claude Code or Codex, with its command `claude` or `codex` in the terminal

1. Install the command-line tool:

   ```bash
   uv tool install 'git+https://github.com/vkroz/taskman.git@main#subdirectory=taskman'
   ```

2. Start Docker. Then start the Taskman server on your computer. The first run takes a few minutes. The command prints an address and a token.

   ```bash
   taskmanctl init
   ```

3. Open the address in a browser and paste the token. The default address is `http://127.0.0.1:8080`.

4. Install the Taskman plugin in your coding tool. Use the line for your tool, or both:

   ```bash
   taskman install claude-code
   taskman install codex
   ```

5. Check the login. The output starts with `Logged in to` and the server address.

   ```bash
   taskman auth status
   ```

If a step fails, see [Troubleshooting](docs/user-guide.md#troubleshooting).

## Your first task

You need a git repository with a remote address, for example on GitHub.

1. In the browser, select **+** at **Projects**. Enter a name and a short key, for example `TM`.
2. Select **New**. Enter a title and describe the result that you want. Then select **Create task**.
3. The new task is a draft until you approve it. Open it in the view **Drafts** and select the link icon, **Copy link**.
4. In the folder of your repository, start a new session of your coding tool. In Claude Code, type `/tm:review`. In Codex, type `$` and select the skill `review` of the `tm` plugin. Then paste the link and press Enter. The agent asks about unclear points and improves the description.
5. When the agent asks to finalize the task, answer yes to approve it.
6. In Claude Code, type `/tm:implement`. In Codex, type `$` and select the skill `implement` of the `tm` plugin. Then type the key of your task, for example `TM-1`, and press Enter. The agent does the work, records the test results and closes the task.

The browser shows each step while the agent works.

## Documentation

| Document | Content |
| --- | --- |
| [User guide](docs/user-guide.md) | Daily work, shared servers, cloud agents, update, troubleshooting |
| [Operations runbook](docs/operations-runbook.md) | Run a server on Google Cloud, on your computer or on another platform |
| [Developer runbook](docs/developer-runbook.md) | Change the code of Taskman |
| [Specification](docs/specification.md) | What Taskman does, and its rules |
| [Architecture](docs/architecture.md) | How Taskman works inside, and why |

Taskman has the [Apache License 2.0](LICENSE).
