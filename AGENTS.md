# Repository Guidelines

## Product purpose

Taskman is a general-purpose tool. It is the shared source of truth for development work by Codex, Claude Code or another agent. Store requirements, plans, decisions, progress and verification evidence in Taskman, so that another agent can continue from them. Reservoir is a real-world testing ground: keep project-specific assumptions out of Taskman's core.

Agents execute the lifecycle through local acceptance; deployment is outside this workflow. The UI creates and edits open work, discards eligible drafts, adds comments, and sets assignees and labels. It shows hierarchy, dependencies, progress, verification and activity.

The CLI supports every operation of the UI, except deletion and the advanced filters. It installs the shared plugin through platform adapters.

You may refine open tasks to reach their agreed outcome. Closed tasks, with their requirements and evidence, are immutable: a later change needs a new linked task. During work, record significant decisions, reasons and scope changes as comments. Summarize them before you close the task.

## Project Structure & Module Organization

This repository ships the `taskman` marketplace for Codex, Claude Code, GitHub Copilot and Grok Build, and its `tm` software-development lifecycle plugin.

| Path | Content |
| --- | --- |
| `.claude-plugin/marketplace.json` | Marketplace metadata. |
| `plugins/tm/` | Plugin manifests, skills, agents and rules. |
| `taskman/` | The Python 3.11+ CLI and server, with the `Dockerfile` of the image. |
| `taskman/src/taskman/commands/` | Typer commands. They use the storage interface in `storage/store.py` and check lifecycle rules through `lifecycle.py`. |
| `taskman/src/taskman/storage/` | `sql_store.py` is the SQL backend (SQLite and Postgres) for the model in `docs/specification.md`. `settings.py`, `sql.py` and `schema.py` hold the settings, connections and schema versions. |
| `taskman/tests/` | pytest tests. `test_storage_contract.py` holds the cases that every SQL backend must pass. |
| `docs/` | The user guide, the developer and operations runbooks, the specification and the architecture. |
| `.github/workflows/` | Continuous integration (CI) and the deployment workflow. |
| `deploy/gcp/` | `bootstrap.sh` sets up a Google Cloud project. `deploy.sh` deploys to it, by hand or from GitHub Actions. |

**Work items.** This repository's work items are project `TASKMAN` on the maintainers' Taskman server. The repository does not name its address. Before work, run `taskman auth status`. If it does not print `Logged in to` a server, stop and ask the person for the server address.

**Other repositories.** Work only in this repository. Any change to another repository needs the owner's approval first. Taskman development needs no other repository; such a need signals unwanted coupling.

**Private deployments.** Never commit values of a private deployment (`docs/architecture.md`, "Deployment"). Actions logs are public: add each new private setting to the mask list of `deploy/gcp/github-config.sh`.

## Build, Test, and Development Commands

Run Python commands from `taskman/`:

```bash
uv sync --extra dev --extra postgres --extra ui   # create/update the development environment
uv run playwright install chromium   # install the browser of the browser tests; CI adds --with-deps for its system libraries
uv run pytest                   # run the full test suite; Postgres tests skip without a test database
TASKMAN_TEST_DATABASE_URL=postgresql://user:pass@host:5432/taskman_test uv run pytest   # include Postgres; the name must end in _test
TASKMAN_TEST_REQUIRE_BROWSER=1 uv run pytest   # as in CI: browser tests fail, not skip, without Playwright or Chromium
uv run pytest tests/test_command_tree.py -q   # run one file
uv run taskman --help           # exercise the local CLI entry point
```

`taskman project check` checks the dependency graph of the work items on the configured server. To test plugin changes, install the checkout with `taskman install TOOL --source PATH`, then start a new session in each tool, as `docs/developer-runbook.md` describes.

## Coding Style & Naming Conventions

Match the surrounding code; the repository has no formatter or linter.

- Python: four-space indentation, type annotations, `snake_case` functions and modules, focused command modules.
- Tests: `test_*.py` files with descriptive `test_<behavior>` functions.
- Plugin skills: `plugins/tm/skills/<verb>/SKILL.md`.
- Work-item slugs: lowercase letters, digits and underscores.

Edit plugin sources under `plugins/tm/`, not their `.claude/` symlinks. Keep plugin paths self-contained because Claude Code resolves them from the plugin root.

## Testing Guidelines

Add pytest coverage with every change of `taskman` behavior, for success and failure paths. Use `tmp_path` and Typer's `CliRunner` for isolated filesystem and command tests. Run the full suite before you submit. For marketplace or skill changes, also validate the manifests and complete the local install and reload smoke test.

## Commit & Pull Request Guidelines

**Branch names.** Name each branch by change type, without exceptions:

- `feat/<slug>` for new functionality
- `bugfix/<slug>` for bug fixes
- `chore/<slug>` for maintenance that does not change functionality

The slug uses lowercase letters, digits, `-`, `_` and `.`. If a tool or platform starts you on another name, rename the branch (`git branch -m <type>/<slug>`) before the first commit. Examples are `claude/<name>`, `codex/<name>`, `copilot/<name>` and a generated worktree name. Push only the renamed branch.

`.githooks/pre-push` refuses to push any other branch name, except a direct push to `staging`. Turn it on once per clone: `git config core.hooksPath .githooks`.

**Target branch.** `main` is the production branch, and `staging` is the system-test branch. Open the pull request of your branch against `staging`. A maintainer may also push directly to `staging`.

**Release.** Open a pull request from `staging` to `main` and merge it with a merge commit. Do not squash or rebase it: `main` must contain every commit of `staging`.

**Worktrees.** Put a worktree outside the repository and outside any tool folder such as `.claude/`, `.codex/` or `.github/`. Use one folder for the worktrees of Claude Code, Codex, Copilot and people, such as a `worktrees` folder beside your checkouts.

When the pull request of a branch is merged into `staging` or `main`, delete its worktree and its local branch. First do the checks in `plugins/tm/references/workflow.md`, "Clean up after the merge". Never delete the branches `staging` and `main`.

**Commits.** Use short, imperative subjects such as `Ship ...`, `Enable ...`, `Remove ...` and `Update ...`. You can append the closed task or feature. Keep each commit to one outcome.

**Pull requests.** State the affected plugin or CLI behavior, link the work item when there is one, and list the verification that you did. Update user-facing documentation when commands or workflows change.

**Architecture decision records (ADRs).** An ADR in `docs/adrs/` is temporary. When its change is in `main`, move its content into `docs/specification.md` and `docs/architecture.md`, then delete the ADR.

Change work items only through the `taskman` CLI or UI, so lifecycle rules, revisions and activity stay consistent.
