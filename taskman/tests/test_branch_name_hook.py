import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[2] / ".githooks" / "pre-push"
SHA = "1" * 40
ZERO = "0" * 40


def push(*remote_refs: str, local_sha: str = SHA) -> subprocess.CompletedProcess:
    lines = "".join(f"refs/heads/x {local_sha} {ref} {ZERO}\n" for ref in remote_refs)
    return subprocess.run(["sh", str(HOOK), "origin", "url"], input=lines, capture_output=True, text=True)


@pytest.mark.parametrize("branch", ["feat/pr-links", "bugfix/login_500", "chore/branch-and-worktree-rules", "feat/v1.2", "staging"])
def test_pre_push_accepts_named_branches(branch):
    assert push(f"refs/heads/{branch}").returncode == 0


@pytest.mark.parametrize(
    "branch",
    ["claude/project-thread-7hrtea", "codex/fix", "copilot/add-theme", "gallant-kilby", "feature/x", "feat/", "feat/Upper", "main", "staging2", "feat/staging/x"],
)
def test_pre_push_refuses_other_branches(branch):
    result = push(f"refs/heads/{branch}")
    assert result.returncode == 1
    assert f"refused branch '{branch}'" in result.stderr


def test_pre_push_refuses_when_any_branch_breaks_the_rule():
    assert push("refs/heads/feat/ok", "refs/heads/claude/x").returncode == 1


def test_pre_push_skips_tags_and_deletions():
    assert push("refs/tags/v1.0").returncode == 0
    assert push("refs/heads/claude/old", local_sha=ZERO).returncode == 0
