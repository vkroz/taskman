# Shared Taskman workflow

Taskman is the source of truth for work shared by Codex, Claude Code and other agents. Use `taskman` (alias `tm`) for all task mutations. Run `taskman task` to see the task commands, and `taskman task COMMAND --help` when syntax is uncertain. `taskman guide` gives the rules. Do not write Taskman's database directly, and do not treat Markdown task files from earlier Taskman versions as current state.

## Context and scope

Before work, run `taskman auth status`. When the project instructions or the user name a Taskman server, continue only when it prints `Logged in to` that server. Otherwise stop and report the output.

The CLI works only through a Taskman server; it never opens a database. When no server is named, use the server that `taskman auth status` prints. If it reports that no server is set, or a command reports a schema error, stop and report the output to the person. A schema upgrade is an administrator task at a Taskman release. The server setting and the login belong to the person: do not run `taskman configure` or `taskman auth login` unless the person asks. Agents use `taskman` only and never run `taskmanctl`.

Items have keys such as `TM-42`: the project key, then a number. A key identifies the item and its project. Read `taskman task context KEY` before work: it includes requirements, ancestors, descendants, dependencies, comments and activity. Resolve a missing key with `taskman task list --json` (add `--project KEY` or `--search TEXT` to narrow it); ask only if the target remains ambiguous.

Use `epic`, `feat` (story/feature), `task`, and `bugfix` (a task that fixes a bug); a task or bugfix is a leaf. Product-level requirements and architecture live in the project's existing documents. Follow that project's document conventions and link documents from tasks rather than duplicating requirements.

The UI creates tasks, edits the title and description of open items in place, moves and closes them from the status field, adds comments, sets assignees and labels, deletes unfinished drafts, and displays agent-written context. All lifecycle operations are available through the CLI. Only people delete tasks, in the UI: an agent never deletes a task. Taskman does not launch agents itself.

## Create and plan

```sh
taskman task new "Outcome" --type epic --project PROJECT --body-file requirements.md --json
taskman task new "Story" --type feat --parent PARENT_KEY --body-file story.md --json
taskman task new "Work" --parent PARENT_KEY --body-file task.md --json
taskman task edit TASK_KEY --add-dependency DEPENDENCY_KEY
taskman task edit PARENT_KEY --add-repo github.com/OWNER/NAME
taskman task comment TASK_KEY --kind review --result pass --body-file review.md
taskman task finalize TASK_KEY
```

A top-level item needs `--project` with the project key (2-10 uppercase letters or digits); Taskman creates the project on first use. A child gets the project of its parent, and dependencies stay inside one project. Replace placeholders with returned keys. `task edit` changes one or more parts of an open item in one call; if one change fails, nothing is saved. Options that start with `--add-` and `--remove-` change one entry of a list and keep the rest; repeat them for more entries. Use parent relationships for decomposition and dependencies for execution order. Independent tasks may run in parallel if the host supports it and shared files remain coordinated.

Items begin as drafts. Finalize a draft only when the user agrees to its scope in this conversation. `finalize` also needs a title, a description beyond the title heading, a repository on the item or an ancestor, and a latest `review` comment that passed at the current revision; [composition guidance](../rules/task-composition.md) gives the reviewer checklist. Name repositories on the top-level item, so that children inherit them. The `review` skill takes a person through the checklist and finalizes on their yes. A request to work on "the first task" does not approve a draft. Leave unresolved drafts open. When a draft is no longer needed, say so to the person, who can delete it in the UI. Finalize ancestors before executing children.

## Execute and comment

```sh
taskman task list --ready --json
taskman task status TASK_KEY active --actor ACTOR
taskman task edit TASK_KEY --assignee ACTOR --actor ACTOR
taskman task edit TASK_KEY --body-file refined-requirements.md --actor ACTOR
taskman task comment TASK_KEY --kind decision --actor ACTOR --body-file decision.md
taskman task comment TASK_KEY --kind progress --actor ACTOR --body "Parser done; tests next."
```

Every command that changes an item accepts `--actor` to name the agent. Without it, the author is the person of the token. Each field change is recorded in the item's activity (`taskman task show TASK_KEY --history`). Use `--assignee` and `--add-label` of `task edit` to show who works on an item and how it is grouped. Add each pull request that you open to the item it implements with `taskman task edit TASK_KEY --add-pr URL`; the parent items show it in their pull request tree.

Use `--kind comment` for discussion, such as a question to the person or another agent: it does not change the revision, so it does not make a review or evidence stale. Reply to a comment with `taskman task comment TASK_KEY --reply-to COMMENT_ID --body TEXT`; a reply has the kind `comment`. `task context` gives each comment its `id`, and each reply its `reply_to`.

Open requirements may be refined to reach the agreed outcome. Comment on significant choices, reasons, scope refinements and implementation progress. Use a `handoff` comment for the next agent's entry point and remaining work. These are concise engineering rationales, not a transcript of internal deliberation. Do not relax acceptance criteria merely to make a failing result pass. Ask about material changes to the user's intended outcome; routine implementation choices remain within authorized work.

## Verify and complete

Run the specified local quality gates and compare the actual result against acceptance criteria. Parent completion also needs checks of integrated behavior; passing child tests alone does not establish it.

```sh
taskman task comment TASK_KEY --kind summary --actor ACTOR --body-file summary.md
taskman task comment TASK_KEY --kind verification --result pass --actor ACTOR --body-file evidence.md
taskman task done TASK_KEY --actor ACTOR
```

`task comment` takes its text from exactly one of `--body TEXT` (a short note) and `--body-file FILE` (`-` reads stdin). Summarize what changed, why, and any limits without copying every comment. Only the owner's comments of kind `comment` can change (`taskman task comment KEY --edit ID --body TEXT` or `--delete ID`); decisions, progress, handoffs, summaries, verifications and reviews never change, so earlier decisions stay available. Evidence should identify commands, exit codes, observed results, relevant source revision or working-tree state, and acceptance coverage. Distinguish tests you ran, source inspection, and another agent's report.

Use `--result fail` or `blocked` when appropriate and leave the item open. A passing verification is an agent assertion, not a test runner. `taskman project check` checks the dependency graph, not product correctness.

`task done` requires a current summary, a current passing verification, completed dependencies (including inherited ones), and completed descendants. Title, description, type, dependency, repository and child changes, and new decision or progress comments, invalidate earlier completion evidence. Existing authorization to implement and verify includes closing work that meets the criteria; respect any explicit human sign-off requirement.

Closed tasks and their comments are immutable. New changes require a new task referencing the original key. Do not reopen or rewrite completed work. Deployment, commits and pushes require the user's applicable authorization; local completion does not imply them.

## Clean up after the merge

Keep the worktree and its local branch after the pull request is merged. Delete them only after the person approves it. A merge is not an approval: the person may still need the folder to check the result. Name the worktree and the branch in your report, and ask if you can delete them. Delete only what the person approved. After the approval, first check that:

1. The worktree is on the branch. The first line of `git status` must name BRANCH. In a worktree without a branch, a later commit can be lost.
2. The pull request is merged, and it contains your last commit. `state` must be `MERGED`, and `git merge-base` must exit with 0.
3. The worktree holds nothing to keep. Git refuses to remove uncommitted changes, but it deletes ignored files such as `.env` without a warning. `git ls-files` lists them one by one, without the folders that tools can build again. Only caches and build output may remain in the list.
4. No open session, editor, terminal, running server or local setting uses the folder. Git's own file watcher does not count: stop it with `git -C WORKTREE fsmonitor--daemon stop`.

REMOTE is the remote of the repository that has the pull request. It is `origin`, except in a clone of a fork.

```sh
git -C WORKTREE status --short --branch
gh pr view BRANCH --json number,state,baseRefName
git fetch REMOTE pull/NUMBER/head && git merge-base --is-ancestor BRANCH FETCH_HEAD
git -C WORKTREE ls-files --others --ignored --exclude-standard | grep -vE '(^|/)(\.venv|node_modules|__pycache__|\.pytest_cache)/'
```

`gh` and `pull/NUMBER/head` are for GitHub. On another host, use its own tools to check that the request is merged and contains your last commit.

Then run these commands from another checkout of the repository:

```sh
git worktree remove WORKTREE
git branch -D BRANCH
```

`git branch -d` refuses a branch that was merged with a squash, so use `-D`, but only after these checks. Never use `git worktree remove --force`. If a check fails, keep both and tell the person why.
