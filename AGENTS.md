# Repository Guidelines

## Product purpose

Taskman is a general-purpose tool and the shared source of truth for development work performed by Codex, Claude Code, or another agent. Store requirements, plans, decisions, progress, and verification evidence in Taskman so another agent can continue from that context. Reservoir is a real-world testing ground; keep project-specific assumptions out of Taskman's core.

Agents execute the lifecycle through local acceptance. The UI creates and edits open work, discards eligible drafts, adds comments, sets assignees and labels, and displays hierarchy, dependencies, progress, verification, and activity. Deployment is outside this workflow.

The CLI supports every operation available in the UI, except deletion and the advanced filters, and installs the shared plugin through platform adapters. Open tasks may be refined to reach their agreed outcome. Closed tasks, including requirements and evidence, are immutable; subsequent changes require a new linked task. Record significant decisions, reasons, and scope refinements as comments during work; summarize them before closing.

## Project Structure & Module Organization

This repository ships the `taskman` marketplace for Codex and Claude Code and its `tm` software-development lifecycle plugin. Marketplace metadata lives in `.claude-plugin/marketplace.json`; plugin manifests, skills, agents, and rules live under `plugins/tm/`. Product documentation is in `docs/`. `tasks/` (earlier work items) and `docs/taskman-history/` (earlier consolidation summaries) are read-only history; Taskman does not read them.

This repository's work items are project `TASKMAN` on the maintainers' Taskman server. The repository does not name its address. Before work, run `taskman auth status`. Stop if it does not print `Logged in to` a server, and ask the person for the server address.

Work only in this repository. Any change to another repository needs the owner's approval first. Taskman development needs no other repository; such a need signals unwanted coupling.

`taskman/` is the Python 3.11+ CLI. `src/taskman/commands/` implements Typer commands. Commands use the storage interface in `src/taskman/storage/store.py` and check lifecycle rules through `src/taskman/lifecycle.py`. `src/taskman/storage/sql_store.py` is the SQL backend (SQLite and Postgres) for the model in `docs/data-model.md`; `settings.py`, `sql.py` and `schema.py` beside it hold the settings, connections and schema versions. `tests/` mirrors those behaviors with pytest; `tests/test_storage_contract.py` holds the cases every SQL backend must pass.

`taskman/Dockerfile`, `.github/workflows/` and `deploy/` hold the image, the continuous integration (CI) and the deployment scripts; `deploy/gcp/bootstrap.sh` sets up a Google Cloud project, and `deploy/gcp/deploy.sh` deploys to it, by hand or from the workflow `deploy-gcp.yml` (`docs/adrs/0003-deploy-from-github-actions-and-by-hand.md`). This repository holds no values of a private deployment; never add one (`docs/adrs/0002-keep-deployment-configuration-out-of-the-repository.md`). Its Actions logs are public: add each new private setting to the mask list of `deploy/gcp/github-config.sh`.

## Build, Test, and Development Commands

Run Python commands from `taskman/`:

```bash
uv sync --extra dev --extra postgres --extra ui   # create/update the development environment
uv run playwright install chromium   # install the browser of the browser tests; CI adds --with-deps for its system libraries
uv run pytest                   # run the full test suite; Postgres tests skip without a test database
TASKMAN_TEST_DATABASE_URL=postgresql://user:pass@host:5432/taskman_test uv run pytest   # include Postgres; the name must end in _test
TASKMAN_TEST_REQUIRE_BROWSER=1 uv run pytest   # as in CI: browser tests fail, not skip, without Playwright or Chromium
uv run pytest tests/test_model_names.py -q
uv run taskman --help           # exercise the local CLI entry point
```

`taskman project check` checks the dependency graph of the work items on the configured server. Test plugin changes by installing the checkout through `taskman install TOOL --source PATH` and starting fresh sessions in both hosts, as described in `README.md`.

## Coding Style & Naming Conventions

Match the surrounding code; no formatter or linter is configured. Python uses four-space indentation, type annotations, `snake_case` functions/modules, and focused command modules. Keep tests named `test_*.py` with descriptive `test_<behavior>` functions. Plugin skills use `plugins/tm/skills/<verb>/SKILL.md`; work-item slugs use lowercase letters, digits, and underscores.

Edit plugin sources under `plugins/tm/`, not their `.claude/` symlinks. Keep plugin paths self-contained because Claude Code resolves them from the plugin root.

## Testing Guidelines

Add pytest coverage beside every `taskman` behavior change, including success and failure paths. Use `tmp_path` and Typer's `CliRunner` for isolated filesystem and command tests. Run the full suite before submitting. For marketplace or skill changes, also validate manifests and complete the local install/reload smoke test.

## Commit & Pull Request Guidelines

Name each branch by change type: `feat/<slug>` for new functionality, `bugfix/<slug>` for bug fixes, and `chore/<slug>` for maintenance that does not change functionality. The slug uses lowercase letters, digits, `-`, `_` and `.`. There are no exceptions. A tool or platform that starts you on another branch name, such as `claude/<name>`, `codex/<name>`, `copilot/<name>` or a generated worktree name, does not change the rule: rename the branch (`git branch -m <type>/<slug>`) before the first commit, and push only the renamed branch. `.githooks/pre-push` refuses to push any other branch name, except a direct push to `staging`; turn it on once per clone with `git config core.hooksPath .githooks`.

`main` is the production branch. `staging` is the system-test branch. Develop on a `feat/`, `bugfix/` or `chore/` branch and open its pull request against `staging`. A maintainer may also push directly to `staging`. To release, open a pull request from `staging` to `main` and merge it with a merge commit. Do not squash or rebase it: `main` must contain every commit of `staging`.

Put a worktree outside the repository and outside any tool folder such as `.claude/`, `.codex/` or `.github/`. Use one tool-neutral folder for the worktrees of Claude Code, Codex, Copilot and people, such as a `worktrees` folder beside your checkouts. Do not create worktrees under `.claude/worktrees`.

Recent commits use concise, imperative subjects such as `Ship ...`, `Enable ...`, `Remove ...`, and `Update ...`; several append the closed task or feature. Keep each commit scoped to one outcome. Pull requests should state the affected plugin or CLI behavior, link the work item when applicable, list verification performed, and update user-facing documentation when commands or workflows change.

Change work items only through the `taskman` CLI or UI, so lifecycle rules, revisions and activity stay consistent. Do not edit files under `tasks/` or treat them as current state.
