---
name: define
description: Create requirements and scoped work items in Taskman, from product direction to an epic, feature or task.
---

Arguments: `[product|epic|feature|task]`.

Read [the shared workflow](../../references/workflow.md) for CLI syntax, context, comments and closure rules.

Establish the intended outcome, scope, observable acceptance criteria and meaningful quality gates from the user's request and repository context. Ask only about unresolved decisions that affect the outcome. For a bug, include reproduction, expected and actual behavior; create it as type `bugfix`.

For product work, update the project's existing vision, requirements or specification documents. For an epic or feature, create the parent and the minimum useful decomposition. For a single task, create only that task. Use `--parent` for hierarchy; do not invent separate slug-based links or mandatory tiers.

Read [composition guidance](../../rules/task-composition.md) when drafting work items. Persist with `taskman task new TITLE --body-file ... --json` (a top-level item also needs `--project KEY`), then set actual dependencies with `taskman task edit KEY --add-dependency KEY`. Finalize items whose scope is agreed, each after a passing review comment at its current revision (the `review` skill); leave unresolved questions visible in drafts. Return the created keys and the outcome they describe. Definition does not authorize implementation.
