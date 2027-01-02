# Taskman developer runbook

This runbook is for people who change the code of Taskman itself. To use Taskman, read the [user guide](user-guide.md).

[AGENTS.md](../AGENTS.md) holds the repository rules for people and agents: branch names, commits, code style and tests. The [architecture](architecture.md) explains the components.

You need Python 3.11 or later, [uv](https://docs.astral.sh/uv/), git, and Docker for the local server.

## Set up a checkout

**When:** one time for each clone.

```bash
git clone https://github.com/vkroz/taskman.git
cd taskman
git config core.hooksPath .githooks
cd taskman
uv sync --extra dev --extra postgres --extra ui
uv run playwright install chromium
uv run taskman --version
```

**Result:** the last command prints the version from `taskman/pyproject.toml`. The git hook now refuses a push of a branch with a wrong name.

In the other recipes, "repository root" is the folder of the clone. `taskman/` is the Python project in it.

## Run your code without Docker

**When:** you change the CLI (command-line interface), the server or the workspace UI (user interface). Your installed Taskman and its data do not change.

1. In `taskman/`, create a database for the test, create a token and start the server:

   ```bash
   export TASKMAN_BACKEND=sqlite
   export TASKMAN_ADMINS=dev
   export TASKMAN_DATABASE_URL=sqlite:///tmp/taskman-dev.db
   uv run taskmanctl db upgrade
   uv run taskmanctl token create --person dev
   uv run taskmanctl serve --port 8090
   ```

2. Open `http://127.0.0.1:8090` and paste the token.
3. For the CLI, open a second terminal in `taskman/`:

   ```bash
   export TASKMAN_SERVER_URL=http://127.0.0.1:8090
   export TASKMAN_TOKEN=<the token>
   uv run taskman auth status
   ```

**Result:** the output starts with `Logged in to http://127.0.0.1:8090 as dev`. Restart the server after each change of the server code. Delete `/tmp/taskman-dev.db` when you are done.

## Change the UI with your local tasks

**When:** you make a batch of small changes to the workspace UI, and want to see each one immediately with the tasks of your local server.

**Warning:** the preview and your local server use the same database. Each edit, comment or deletion in the preview changes your real tasks. For a schema change, or a change of how the server writes data, [run your code without Docker](#run-your-code-without-docker) instead.

You need the local server that `taskmanctl init` starts. It continues to run on its own port with its own code.

1. Create one branch for the batch, for example `feat/task-page-layout`.
2. From the repository root, start a preview server on port 8090 with the code of your checkout:

   ```bash
   docker compose -f ~/.local/share/taskman/server/compose.yaml run --rm --no-deps \
     --publish 127.0.0.1:8090:8080 --volume "$PWD/taskman/src:/src:ro" --env PYTHONPATH=/src server
   ```

3. Open `http://127.0.0.1:8090`. If the preview asks for a token, paste a token of your local server.
4. Change `taskman/src/taskman/commands/workspace.html`, save it and reload the browser page. This file holds all HTML, CSS and JavaScript of the UI. After a change of a Python file, stop the preview with Ctrl+C and start it again.
5. When a change is right, commit it. Then edit, reload and commit for the next change.
6. When the batch is complete, stop the preview with Ctrl+C. Then [run the tests](#run-the-tests): first `uv run pytest -m ui`, then all tests.
7. [Open one pull request](#open-a-pull-request) for the batch.

**Result:** the preview shows each saved change after a reload, without a new image and without a deployment. If the preview does not start and tells you to run `taskmanctl db upgrade`, do not run it: your checkout and your local database have different schema versions. Update the checkout or the local server first.

## Run your code as the installed Taskman

**When:** you want to use your checkout for daily work, or test `taskmanctl init`.

Run these commands from the repository root. In the last one, name only the coding tools that you have:

```bash
uv tool install --force --editable ./taskman
taskmanctl init
taskman install claude-code codex copilot --source "$PWD"
```

**Result:** `taskman` runs the code of the checkout. The local server in Docker has an image of that code. It keeps the data of your local server. After a change of the server code, run `taskmanctl init` again. If this computer uses another server, `init` stops: `taskmanctl init --switch` changes to the local server.

`taskman install` refuses the checkout when the plugin came from another source before. The [user guide](user-guide.md#installation) shows how to remove that source.

To return to the released version, remove the checkout as the plugin source in the same way. Then do the [quick start](../README.md#quick-start) again. If your checkout added a schema version, the released version cannot open the local database. Test a schema change [without Docker](#run-your-code-without-docker).

## Run the tests

In `taskman/`:

| What | Command |
| --- | --- |
| All tests | `uv run pytest` |
| One file | `uv run pytest tests/test_command_edit.py` |
| The tests of the workspace UI | `uv run pytest -m ui` |
| The deployment scripts, from the repository root | `shellcheck -x deploy/gcp/*.sh` |

**Result:** pytest reports no failure. It skips the Postgres tests without a test database, and the browser tests without Chromium.

**Browser tests.** To make a missing browser an error, as in continuous integration (CI), set `TASKMAN_TEST_REQUIRE_BROWSER=1`.

**Postgres tests.** Start a test database, then name it for pytest:

```bash
docker run -d --name taskman-pg-test -e POSTGRES_USER=taskman -e POSTGRES_PASSWORD=taskman -e POSTGRES_DB=taskman_test -p 127.0.0.1:54329:5432 postgres:16
TASKMAN_TEST_DATABASE_URL=postgresql://taskman:taskman@127.0.0.1:54329/taskman_test uv run pytest
```

The tests delete all data in that database, so its name must end with `_test`. Use the image `postgres:16`, not an Alpine image: Alpine sorts text in another way and hides errors. To remove the database, run `docker rm -f taskman-pg-test`.

## Test a change of the plugin

**When:** you change a file in `plugins/tm/` or `.claude-plugin/`.

1. From the repository root, validate the manifests:

   ```bash
   claude plugin validate .
   claude plugin validate plugins/tm
   ```

2. Install the plugin from the checkout: `taskman install claude-code codex copilot --source "$PWD"`.
3. Start a new session in each tool and use the skill that you changed.
4. In `taskman/`, run `uv run pytest tests/test_command_tree.py tests/test_install.py`. The first file checks that each `taskman` command in the texts exists.

**Result:** the validation has no errors, and the new session uses your text.

## Add a command

**When:** the CLI needs a new operation.

1. If the command changes items, write the operation in `lifecycle.py`. Give it the decorator `@served`, and add it to `OPERATIONS` in `server.py`.
2. Write the command in a module of `commands/`. Keep the rules in `lifecycle.py`.
3. Register the command: `task` and `project` commands in `cli.py`, `auth` commands in `commands/auth.py`.
4. Add a `task` or top-level command to the help screen in `commands/screens.py`. The tests refuse one without a line there.
5. Describe the command in `commands/guide.py` when agents need it. A line has at most 80 characters.
6. Add tests for success and failure. Then update the [specification](specification.md) and the [user guide](user-guide.md).

**Result:** `uv run pytest` passes, and the help of the CLI shows the command.

## Add a schema version

**When:** a change needs another table, column or constraint.

1. In `storage/schema.py`, add a `Migration` with the next number at the end of `MIGRATIONS`. Never change an earlier one: databases already have it.
2. Write the statements for both databases. The placeholders `{pk}`, `{bigint}` and `{real}` give the right type for each one.
3. To change a `CHECK` constraint, use the `run` function, as the earlier versions do. SQLite cannot change a constraint in place.
4. Keep the previous version of Taskman compatible with the new schema. During a deployment, it still runs.
5. Update `storage/sql_store.py`, and add cases to `tests/test_schema.py` and `tests/test_storage_contract.py`.
6. Run all tests, with Postgres.

**Result:** `uv run taskmanctl db upgrade` upgrades an old database and prints the new number. A second run prints `The database schema is current.`

## Support another coding tool

**When:** another coding tool must get the `tm` plugin.

1. Add an entry to `PLATFORMS` in `commands/install.py`, with the program name and the arguments of its install command.
2. Check how the tool lists and updates a marketplace. The class `Platform` reads the JSON (JavaScript Object Notation) output of that command. If the output has another form, add a subclass, as for Copilot.
3. If the tool updates a plugin in another way than Codex, add a branch to `install()`.
4. Add cases to `tests/test_install.py`.
5. Test the installation in the tool itself.

**Result:** `taskman install` lists the tool, and `taskman install NAME` installs the plugin.

## Change the version

**When:** a release has changes for users. Claude Code updates the plugin only when its version changed.

1. Change `version` in `taskman/pyproject.toml` and in `plugins/tm/.claude-plugin/plugin.json`.
2. In `taskman/`, run `uv sync --extra dev --extra postgres --extra ui`. This updates `uv.lock`.
3. Commit the three files together. CI fails when `uv.lock` has another version.

**Result:** `uv run taskman --version` prints the new version.

## Open a pull request

**When:** a change is complete and all tests pass.

1. Name the branch as [AGENTS.md](../AGENTS.md#commit--pull-request-guidelines) requires, for example `feat/csv-export`.
2. Push the branch and open a pull request to `staging`:

   ```bash
   git push -u origin feat/csv-export
   gh pr create --base staging
   ```

**Result:** GitHub runs `ci.yml`: all tests with Postgres and a browser, `shellcheck`, and a build of the container image. If GitHub Actions deploys `staging`, the merge deploys your change.

## Release

**When:** `staging` has the changes that users must get. `main` is the production branch: `uv tool install` and `taskman install` use it.

1. If `plugins/tm/` changed since the last release, check that its [version changed](#change-the-version) too.
2. Check that the CI run of the last pull request passed.
3. Open a pull request from `staging` to `main`: `gh pr create --base main --head staging`.
4. Merge it with a merge commit. Do not squash or rebase.

**Result:** new installations get the release. Users get it when they [update Taskman](user-guide.md#update-taskman). If GitHub Actions deploys `main`, the merge deploys the release to that server immediately. For another server, the operator [deploys it](operations-runbook.md#deploy-a-new-version).
