"""`taskmanctl` controls the local Docker stack of `taskmanctl init`; `taskman` has no server-control commands."""
import json
import socket

import pytest
from typer.main import get_command
from typer.testing import CliRunner

from taskman.cli import app as taskman_app
from taskman.commands import init as setup
from taskman.commands import stack
from taskman.ctl import app
from taskman.storage.config import load_config
from taskman.storage.credentials import load_credentials
from tests.conftest import write_old_login

UP_DB = ["compose", "up", "--detach", "--wait", "db"]
UP_SERVER = ["compose", "up", "--detach", "--wait", "--no-deps", "server"]


class FakeDocker:
    """Records docker calls. ``states`` is what `docker compose ps` reports."""

    def __init__(self):
        self.calls: list[list[str]] = []
        self.states: dict[str, tuple[str, str]] = {}
        self.published = ""

    def __call__(self, args, cwd, capture=False):
        self.calls.append(args)
        if args[:2] == ["compose", "ps"]:
            return "\n".join(json.dumps({"Service": name, "State": state, "Health": health})
                             for name, (state, health) in self.states.items())
        if args[:2] == ["compose", "port"]:
            return self.published
        return ""

    def compose(self) -> list[list[str]]:
        """The calls that change or read the stack, without the checks of Docker itself."""
        return [call for call in self.calls if call[0] == "compose" and call[1] not in ("version", "port")]


@pytest.fixture
def docker(monkeypatch):
    fake = FakeDocker()
    monkeypatch.setattr(setup, "docker", fake)
    monkeypatch.setattr(setup.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
    monkeypatch.setattr(setup, "port_free", lambda port: True)
    monkeypatch.setattr(stack, "answers", lambda port: fake.states.get("server", ("", ""))[0] == "running")
    return fake


@pytest.fixture
def stack_folder():
    """A stack as `taskmanctl init` leaves it."""
    folder = setup.server_dir()
    folder.mkdir(parents=True)
    (folder / "compose.yaml").write_text("services: {}\n")
    (folder / ".env").write_text("TASKMAN_BUILD_CONTEXT=/src/taskman\nTASKMAN_PORT=8090\n")
    return folder


def run(*args):
    return CliRunner().invoke(app, list(args))


def test_taskmanctl_lists_the_server_commands():
    names = set(get_command(app).commands)
    assert {"init", "start", "stop", "restart", "status", "logs", "db", "token"} <= names
    help_text = run("--help").output
    for name in ("init", "start", "stop", "restart", "status", "logs", "db", "token"):
        assert f" {name} " in help_text
    # The server image runs the hidden `serve`; people use `start`.
    assert " serve " not in help_text


def test_taskman_has_no_server_commands():
    names = set(get_command(taskman_app).commands)
    assert not names & {"init", "serve", "url", "db", "start", "stop", "restart", "status", "logs", "token"}


# ---- taskmanctl token: the tokens of every person, in the database directly ----


def test_token_commands_create_list_and_revoke(sqlite_db, monkeypatch):
    from taskman.storage.accounts import list_tokens
    from taskman.storage.sql_store import open_sql_store
    from tests.conftest import RunningServer
    from tests.sql_helpers import new, show

    result = run("token", "create", "--person", "Ada", "--label", "laptop", "--days", "30")
    assert result.exit_code == 0, result.output
    token = result.stdout.strip()
    assert token.startswith("tmn_") and "valid for 30 days" in result.output
    store = open_sql_store(sqlite_db)
    try:
        (row,) = list_tokens(store)
    finally:
        store.close()
    assert (row["person"], row["label"], row["kind"]) == ("Ada", "laptop", "personal_access_token")
    assert row["expires_at"] and token not in json.dumps(row)

    running = RunningServer(sqlite_db, person="Bo")  # adds a token of another person
    try:
        listed = run("token", "list")
        assert listed.exit_code == 0, listed.output
        lines = listed.output.splitlines()
        assert [line.split()[:3] for line in lines] == [[str(row["id"]), "Ada", "laptop"], [str(running.token_id), "Bo", "-"]]
        assert "personal access token" in lines[0] and "not revoked" in lines[0] and token not in listed.output

        # The token works for a login against a server on that database.
        monkeypatch.delenv("TASKMAN_TOKEN", raising=False)
        CliRunner().invoke(taskman_app, ["configure", "--server", running.url])
        login = CliRunner().invoke(taskman_app, ["auth", "login", "--with-token"], input=token + "\n")
        assert login.exit_code == 0 and "as Ada" in login.output, login.output
        assert new("By Ada") == "TM-1"
        assert show("TM-1")["frontmatter"]["created_by"] == "Ada"

        revoked = run("token", "revoke", str(row["id"]))
        assert revoked.exit_code == 0 and revoked.output == f"Revoked token {row['id']}.\n"
        assert "revoked " in run("token", "list").output.splitlines()[0]
        refused = CliRunner().invoke(taskman_app, ["task", "list"])
        assert refused.exit_code == 2 and "refused the token" in refused.output
    finally:
        running.stop()


def test_token_revoke_of_an_unknown_or_revoked_token_exits_1(sqlite_db):
    assert run("token", "list").output == "(no tokens)\n"
    result = run("token", "revoke", "7")
    assert result.exit_code == 1 and result.output == "Error: no active token has the ID 7.\n"
    token_id = run("token", "create", "--person", "Ada").output.split()[1]
    assert run("token", "revoke", token_id).exit_code == 0
    assert run("token", "revoke", token_id).exit_code == 1


def test_token_commands_reach_every_token_while_a_server_is_set(sqlite_db, monkeypatch):
    from tests.conftest import RunningServer

    running = RunningServer(sqlite_db, person="Vlad")
    try:
        monkeypatch.setenv("TASKMAN_SERVER_URL", running.url)
        monkeypatch.setenv("TASKMAN_TOKEN", running.token)
        created = run("token", "create", "--person", "Ada", "--label", "build-vm")
        assert created.exit_code == 0 and created.stdout.strip().startswith("tmn_")
        assert [line.split()[1] for line in run("token", "list").output.splitlines()] == ["Vlad", "Ada"]
    finally:
        running.stop()


def test_token_create_reports_wrong_input(sqlite_db):
    for args, message, code in ((["--person", " "], "1 to 60 characters", 1), (["--person", "Ada", "--days", "0"], "1 day or more", 1),
                                ([], "Missing option '--person'", 2)):
        result = run("token", "create", *args)
        assert result.exit_code == code and message in result.output, result.output


def test_start_runs_the_database_and_the_server_but_not_the_upgrade(docker, stack_folder):
    result = run("start")
    assert result.exit_code == 0, result.output
    assert docker.compose() == [["compose", "ps", "--all", "--format", "json"], UP_DB, UP_SERVER]
    assert not any("upgrade" in call for call in docker.calls)
    assert "The local Taskman server runs at http://127.0.0.1:8090." in result.output


def test_start_says_so_when_the_server_already_runs(docker, stack_folder):
    docker.states = {"db": ("running", "healthy"), "server": ("running", "healthy")}
    result = run("start")
    assert result.exit_code == 0, result.output
    assert "already runs at http://127.0.0.1:8090" in result.output
    assert UP_SERVER not in docker.calls


def test_start_in_the_foreground_stays_attached_to_the_server(docker, stack_folder):
    result = run("start", "--foreground")
    assert result.exit_code == 0, result.output
    assert docker.compose()[-2:] == [UP_DB, ["compose", "up", "--no-deps", "server"]]
    assert "Press Ctrl+C to stop it." in result.output


def test_start_on_another_port_writes_it_and_moves_the_local_login(docker, stack_folder):
    write_old_login("http://127.0.0.1:8090", "tmn_local")
    result = run("start", "--port", "8095")
    assert result.exit_code == 0, result.output
    assert "TASKMAN_PORT=8095" in (stack_folder / ".env").read_text()
    assert "TASKMAN_BUILD_CONTEXT=/src/taskman" in (stack_folder / ".env").read_text()
    assert "The CLI login moves to http://127.0.0.1:8095." in result.output
    assert load_credentials()["server"] == "http://127.0.0.1:8095"
    assert load_credentials()["tokens"]["http://127.0.0.1:8095"] == "tmn_local"
    assert load_config().contexts["local"].server == "http://127.0.0.1:8095"


def test_start_on_another_port_keeps_the_login_to_another_server(docker, stack_folder):
    write_old_login("https://taskman.example.com", "tmn_remote")
    result = run("start", "--port", "8095")
    assert result.exit_code == 0, result.output
    assert load_credentials()["server"] == "https://taskman.example.com"
    assert load_config().contexts["taskman.example.com"].server == "https://taskman.example.com"
    assert "moves" not in result.output


def test_start_refuses_a_port_that_another_program_holds(docker, stack_folder, monkeypatch):
    monkeypatch.setattr(setup, "port_free", lambda port: False)
    result = run("start")
    assert result.exit_code == 1
    assert "Another program uses port 8090." in result.output
    assert UP_DB not in docker.calls


@pytest.mark.parametrize("command", [["start"], ["stop"], ["restart"], ["status"], ["logs"]])
def test_every_command_needs_the_stack_of_init(docker, command):
    result = run(*command)
    assert result.exit_code == 1
    assert "The local Taskman server is not set up. Run: taskmanctl init" in result.output
    assert docker.calls == []


def test_every_command_needs_docker(docker, stack_folder, monkeypatch):
    def stopped(args, cwd, capture=False):
        raise setup.InitError("docker info failed.")

    monkeypatch.setattr(setup, "docker", stopped)
    for command in ("start", "stop", "status", "logs"):
        result = run(command)
        assert result.exit_code == 1, command
        assert "Docker is installed but does not answer." in result.output, command


def test_stop_keeps_the_containers_and_the_volumes(docker, stack_folder):
    result = run("stop")
    assert result.exit_code == 0, result.output
    assert docker.compose() == [["compose", "stop"]]
    assert "Its database stays." in result.output


def test_restart_stops_and_starts_on_the_same_port(docker, stack_folder):
    result = run("restart")
    assert result.exit_code == 0, result.output
    assert docker.compose() == [["compose", "stop"], ["compose", "ps", "--all", "--format", "json"], UP_DB, UP_SERVER]
    assert "runs at http://127.0.0.1:8090" in result.output


def test_status_of_a_running_server_prints_the_ui_address(docker, stack_folder):
    docker.states = {"db": ("running", "healthy"), "server": ("running", "healthy")}
    result = run("status")
    assert result.exit_code == 0, result.output
    assert result.output == ("db: running (healthy)\nserver: running (healthy)\n"
                             "Server: answers at http://127.0.0.1:8090/readyz\nWorkspace UI: http://127.0.0.1:8090\n")


def test_status_of_a_stopped_server_exits_1(docker, stack_folder):
    docker.states = {"db": ("exited", ""), "server": ("exited", "")}
    result = run("status")
    assert result.exit_code == 1
    assert "server: exited\n" in result.output
    assert "Server: does not answer at http://127.0.0.1:8090/readyz" in result.output
    assert "Workspace UI: http://127.0.0.1:8090" in result.output


def test_status_reads_the_array_of_an_older_compose(docker, stack_folder, monkeypatch):
    rows = [{"Service": "db", "State": "running", "Health": ""}, {"Service": "server", "State": "running", "Health": ""}]
    monkeypatch.setattr(setup, "docker", lambda args, cwd, capture=False: json.dumps(rows) if args[1] == "ps" else "")
    assert "server: running\n" in run("status").output


def test_status_of_containers_that_were_never_created(docker, stack_folder):
    result = run("status")
    assert result.exit_code == 1
    assert "db: not created\nserver: not created\n" in result.output


def test_logs_prints_the_server_log(docker, stack_folder):
    assert run("logs").exit_code == 0
    assert run("logs", "--follow", "--tail", "50").exit_code == 0
    assert docker.compose() == [["compose", "logs", "--tail", "all", "server"],
                                ["compose", "logs", "--tail", "50", "--follow", "server"]]


def test_a_port_is_free_after_its_server_stops_but_not_while_one_listens():
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen()
        assert setup.port_free(port) is False
        # A closed connection leaves TIME_WAIT on the port, as after `taskmanctl stop`.
        client = socket.create_connection(("127.0.0.1", port))
        accepted, _ = listener.accept()
        accepted.close()
        client.close()
    assert setup.port_free(port) is True


def test_answers_is_false_without_a_server():
    assert stack.answers(1) is False


def test_start_on_another_port_moves_the_context_local_when_another_context_is_current(docker, stack_folder):
    from taskman.storage.config import Config, Context, save_config
    from taskman.storage.credentials import save_token

    save_token("http://127.0.0.1:8090", "tmn_local")
    save_config(Config(current="work", contexts={
        "local": Context("taskman", "http://127.0.0.1:8090"), "work": Context("taskman", "https://taskman.example.com")}))
    result = run("start", "--port", "8095")
    assert result.exit_code == 0, result.output
    config = load_config()
    assert config.current == "work" and config.contexts["local"].server == "http://127.0.0.1:8095"
    assert load_credentials()["server"] == "https://taskman.example.com"
    assert load_credentials()["tokens"]["http://127.0.0.1:8095"] == "tmn_local"
