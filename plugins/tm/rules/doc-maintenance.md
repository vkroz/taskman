# Doc Maintenance: When and What to Update on Closure

Whenever a work unit (task, feature, epic) closes, the agent reviews upstream documents for drift and proposes diffs. The user reviews diffs before commit.

## What to check

Use the documents that the project has. Find them through its agent instructions, its README and its documentation folder. Projects use different names, and one document can cover more than one subject. Do not create a document only because a subject has none.

Check the subjects in this order:

1. Product direction: does the closed work change the direction or the scope? (rare)
2. User-facing behavior: does it add, remove or change a capability that a document describes?
3. Requirements: does it change a formal requirement?
4. Architecture: does it add, remove or change a system component, an integration or a technology choice?
5. A specification that the work item links: does it still match the result?

A change in one subject often requires an update in an earlier one. A new architecture component can change the described behavior. A removed user flow can change the product direction.

## When to propose an update

Propose a diff when **either** of these is true after the work closes:

- The doc states a behavior or intent that the running code no longer matches.
- The doc is missing a behavior or intent that the running code now exhibits.

Do not propose updates for:

- Implementation details (file paths, function names, internal classes) — those belong in code comments, not product docs.
- Speculative future state — only document what shipped.
- Cosmetic prose edits unrelated to the closure.

## How to propose

Show the diff: file, before, after. Explain why in one sentence. Wait for user approval. Do not commit. The user owns the decision on whether the diff lands.

## When no doc update is needed

State that explicitly: *"No doc updates needed — closure does not affect product direction, user-facing behavior, requirements, or architecture."* This is a valid and common outcome. Silence is worse than a deliberate no-op note.
