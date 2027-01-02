---
name: implement
description: Execute authorized Taskman work through implementation, local verification and recorded completion.
---

Arguments: `[task|feature|epic] KEY`.

Read [the shared workflow](../../references/workflow.md) for CLI syntax, context, comments and closure rules.

Read the target with `taskman task context KEY`, and the relevant repository rules. When the item names repositories and `checkout.match` is null, this directory is not a checkout of them: stop and report it. For a parent, inspect the existing decomposition and execute ready children in dependency order. Create missing work only within the authorized scope; avoid duplicate tasks.

Activate ready work, implement the agreed outcome, and add decision comments for significant decisions and refinements. Add each pull request that you open to the item you work on: `taskman task edit KEY --add-pr URL`. If the implementation reveals a necessary detail, update the open task and record why. If it changes the intended outcome or contradicts a parent requirement, surface that specific decision rather than silently widening scope.

Run the target's local checks, record truthful evidence and a concise completion summary, then finish completed items with `taskman task done KEY`. Fix in-scope failures and revalidate; keep unresolved work open. Verify parent-level integration after children complete. After the merge of your pull request, keep its worktree and local branch until the person approves their deletion; see "Clean up after the merge" in the shared workflow. At handoff, record the next action and remaining uncertainty so another agent can continue from Taskman.
