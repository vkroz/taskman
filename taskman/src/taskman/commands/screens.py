"""The help screens of `taskman` and `taskman task`: the commands in groups, and what to run first."""
from __future__ import annotations

from typer.core import TyperGroup

MAIN = """\
Usage: taskman COMMAND [ARGS]...

Taskman keeps development tasks on a server.
Agents use this tool. People follow and steer the work in the web UI.

Work
  task       Create, find, change and finish tasks.
  project    Create, list and check projects.

Setup
  configure  Set the server that this computer uses.
  auth       Log in, log out and manage access tokens.
  install    Install the tm plugin in Claude Code, Codex and GitHub Copilot.

Background
  channel    (Experimental) Deliver new comments to Claude Code, which runs this itself.

Help
  guide      Explain the life cycle and the rules.

Start here:
  taskman configure
  taskman auth login
  taskman install
  taskman task list
No server yet? Run: taskmanctl init

Options: --version, --help, --install-completion
For one command, run: taskman COMMAND --help
"""

TASK = """\
Usage: taskman task COMMAND [ARGS]...

A task is an epic, feat, task or bugfix. It starts as a draft.

Life cycle
  new        Create a draft.
  finalize   Approve a draft. Needs a description, a repository and a passing review.
  status     Show or set the status: backlog, active or done.
  done       Finish a task. Needs a summary and a passing verification.

Read
  list       List, search and filter tasks.
  show       Show one task and its comments.
  context    For agents: a task and everything related to it, as JSON.

Change
  edit       Change the title, description, type, assignee, labels, dependencies,
             repositories, pull requests or order.
  comment    Add a comment, such as a decision, progress, review, summary
             or verification.

Plan a task:
  taskman task new "Export tasks as CSV" --project TM --body-file spec.md
  taskman task edit TM-42 --add-repo github.com/acme/app
  taskman task comment TM-42 --kind review --result pass --body "All checks pass"
  taskman task finalize TM-42

Do a task:
  taskman task list --ready
  taskman task status TM-42 active
  taskman task comment TM-42 --kind summary --body "Added the CSV export"
  taskman task comment TM-42 --kind verification --result pass --body "All tests pass"
  taskman task done TM-42

Run taskman guide for the rules. For one command, run: taskman task COMMAND --help
"""


class HelpGroup(TyperGroup):
    """A command group that prints its help and exits with code 0 when no command is given."""

    def parse_args(self, ctx, args):
        return super().parse_args(ctx, args or ([] if ctx.resilient_parsing else ["--help"]))


class _Screen(HelpGroup):
    """A command group whose help is a written screen. A test keeps the screen and the commands equal."""

    screen = ""

    def format_help(self, ctx, formatter) -> None:
        formatter.write(self.screen)


class MainScreen(_Screen):
    screen = MAIN


class TaskScreen(_Screen):
    screen = TASK
