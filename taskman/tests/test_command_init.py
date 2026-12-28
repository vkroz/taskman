import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from taskman.ctl import app
from taskman.commands import init as module
from taskman.storage.config import Config, Context, load_config, save_config
from taskman.storage.credentials import load_credentials
from tests.conftest import write_old_login

TOKEN = "tmn_abcDEF123_-xyz"


class FakeDocker:
    """Records docker calls and answers them as a working Docker would."""

    def __init__(self, volume_exists=False, published=""):
        self.calls: list[list[str]] = []
        self.volume_exists = volume_exists
        self.published = published

    def __call__(self, args, cwd, capture=False):
        self.calls.append(args)
        if args[:2] == ["volume", "inspect"] and not self.volume_exists:
            raise module.InitError("no such volume")
        if args[:2] == ["compose", "port"]:
            return self.published
        if args[:2] == ["compose", "run"]:
            return f"Token 1 for ada, valid for 90 days. Store it now; it is not shown again.\n{TOKEN}\n"
        return ""


@pytest.fixture
def docker(monkeypatch):
    fake = FakeDocker()
    monkeypatch.setattr(module, "docker", fake)
    monkeypatch.setattr(module.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
    monkeypatch.setattr(module, "build_context", lambda: "https://github.com/vkroz/taskman.git#abc:taskman")
    monkeypatch.setattr(module, "port_free", lambda port: True)
    monkeypatch.setattr(module, "person_name", lambda: "ada@example.com")
    monkeypatch.setattr(module.RemoteStore, "whoami", lambda self: "ada@example.com")
    monkeypatch.delenv("TASKMAN_SERVER_URL", raising=False)
    monkeypatch.delenv("COMPOSE_PROJECT_NAME", raising=False)
    return fake


def run(*args):
    return CliRunner().invoke(app, ["init", *args])


def test_init_starts_the_stack_saves_a_login_and_prints_the_ui_token(docker):
    result = run()
    assert result.exit_code == 0, result.output
    folder = module.server_dir()
    assert (folder / "compose.yaml").read_text().startswith("# Local Taskman stack")
    assert (folder / ".env").read_text() == (
        "TASKMAN_BUILD_CONTEXT=https://github.com/vkroz/taskman.git#abc:taskman\nTASKMAN_PORT=8080\n"
        "TASKMAN_ADMINS=ada@example.com\n")
    assert len((folder / "secrets/db_password").read_text().strip()) >= 24
    assert ["compose", "up", "--detach", "--build", "--wait"] in docker.calls
    assert ["compose", "run", "--rm", "--no-deps", "--entrypoint", "taskmanctl", "server", "token", "create",
            "--person", "ada@example.com", "--label", "taskmanctl init"] in docker.calls
    assert load_credentials() == {"server": "http://127.0.0.1:8080", "tokens": {"http://127.0.0.1:8080": TOKEN}}
    config = load_config()
    assert config.current == "local" and config.contexts["local"].server == "http://127.0.0.1:8080"
    assert "The CLI is logged in to http://127.0.0.1:8080 as " in result.output
    assert "The Taskman server runs at http://127.0.0.1:8080." in result.output
    assert f"paste this token. It is shown only now:\n{TOKEN}" in result.output


def test_a_second_init_keeps_the_password_the_port_and_the_token(docker):
    assert run("--port", "8090").exit_code == 0
    password = (module.server_dir() / "secrets/db_password").read_text()
    docker.calls.clear()
    docker.published = "127.0.0.1:8090"
    result = run()
    assert result.exit_code == 0, result.output
    assert (module.server_dir() / "secrets/db_password").read_text() == password
    assert "TASKMAN_PORT=8090" in (module.server_dir() / ".env").read_text()
    assert not [c for c in docker.calls if c[:2] == ["compose", "run"]]
    assert "Open the workspace UI at http://127.0.0.1:8090." in result.output
    assert TOKEN not in result.output


def test_init_refuses_to_replace_the_current_context_of_another_server(docker):
    write_old_login("https://taskman.example.com", "tmn_other")
    result = run()
    assert result.exit_code == 1
    assert ("This computer uses the server https://taskman.example.com. "
            "To use the local server instead, run: taskmanctl init --switch.") in result.output
    assert docker.calls == []
    assert "local" not in load_config().contexts
    result = run("--switch")
    assert result.exit_code == 0, result.output
    credentials = load_credentials()
    assert credentials["server"] == "http://127.0.0.1:8080"
    assert credentials["tokens"]["https://taskman.example.com"] == "tmn_other"
    assert ("To use the earlier server again, run: taskman configure --server https://taskman.example.com\n"
            in result.output)
    config = load_config()
    assert config.current == "local" and config.contexts["local"].server == "http://127.0.0.1:8080"
    assert config.contexts["taskman.example.com"].server == "https://taskman.example.com"


def test_init_names_another_port_when_its_port_is_in_use(docker, monkeypatch):
    monkeypatch.setattr(module, "port_free", lambda port: False)
    result = run()
    assert result.exit_code == 1
    assert "Another program uses port 8080. Choose a free port, for example: taskmanctl init --port 8081" in result.output
    assert ["compose", "up", "--detach", "--build", "--wait"] not in docker.calls


def test_init_accepts_its_port_when_the_local_server_holds_it(docker, monkeypatch):
    monkeypatch.setattr(module, "port_free", lambda port: False)
    docker.published = "127.0.0.1:8080"
    assert run().exit_code == 0


def test_init_keeps_an_earlier_database_whose_password_it_does_not_have(docker):
    docker.volume_exists = True
    result = run()
    assert result.exit_code == 1
    assert "The Docker volume taskman_db-data holds a Taskman database from an earlier setup" in result.output
    assert ["compose", "up", "--detach", "--build", "--wait"] not in docker.calls
    assert not (module.server_dir() / "secrets/db_password").exists()


def test_init_without_docker_tells_the_person_to_install_it(docker, monkeypatch):
    monkeypatch.setattr(module.shutil, "which", lambda cmd: None)
    result = run()
    assert result.exit_code == 1
    assert "Taskman runs its local server in Docker. Install Docker Desktop or Docker Engine" in result.output


def test_init_when_docker_does_not_answer(docker, monkeypatch):
    def stopped(args, cwd, capture=False):
        raise module.InitError("Cannot connect to the Docker daemon")

    monkeypatch.setattr(module, "docker", stopped)
    result = run()
    assert result.exit_code == 1
    assert "Docker is installed but does not answer. Start Docker" in result.output


class FakeDistribution:
    def __init__(self, direct_url):
        self.direct_url = direct_url

    def read_text(self, name):
        return json.dumps(self.direct_url) if self.direct_url is not None else None


@pytest.mark.parametrize("direct_url, expected", [
    ({"url": "https://github.com/vkroz/taskman.git", "subdirectory": "taskman",
      "vcs_info": {"vcs": "git", "commit_id": "f3dc434", "requested_revision": "main"}},
     "https://github.com/vkroz/taskman.git#f3dc434:taskman"),
    ({"url": "https://github.com/vkroz/taskman.git", "vcs_info": {"vcs": "git", "commit_id": "f3dc434"}},
     "https://github.com/vkroz/taskman.git#f3dc434"),
])
def test_build_context_of_a_git_install_is_its_commit(monkeypatch, direct_url, expected):
    monkeypatch.setattr(module.metadata, "distribution", lambda name: FakeDistribution(direct_url))
    assert module.build_context() == expected


def test_build_context_of_an_editable_install_is_its_folder(monkeypatch, tmp_path):
    folder = tmp_path / "a checkout" / "taskman"
    folder.mkdir(parents=True)
    (folder / "Dockerfile").write_text("FROM scratch\n")
    url = (tmp_path / "a checkout" / "taskman").as_uri()
    monkeypatch.setattr(module.metadata, "distribution",
                        lambda name: FakeDistribution({"url": url, "dir_info": {"editable": True}}))
    assert module.build_context() == str(folder)


@pytest.mark.parametrize("direct_url", [None, {"url": "file:///nowhere/taskman", "dir_info": {}}])
def test_build_context_fails_for_an_install_without_a_known_source(monkeypatch, direct_url):
    monkeypatch.setattr(module.metadata, "distribution", lambda name: FakeDistribution(direct_url))
    with pytest.raises(module.InitError, match="Cannot find the source of this Taskman"):
        module.build_context()


def test_docker_reports_the_failed_command(monkeypatch):
    monkeypatch.setattr(module.subprocess, "run",
                        lambda args, **kw: subprocess.CompletedProcess(args, 1, "", "no such service"))
    with pytest.raises(module.InitError, match="docker compose port failed. no such service"):
        module.docker(["compose", "port", "server", "8080"], Path("."), capture=True)


def test_the_packaged_compose_file_publishes_the_port_of_init():
    from importlib import resources

    text = resources.files("taskman.local").joinpath("compose.yaml").read_text()
    assert '"127.0.0.1:${TASKMAN_PORT:-8080}:8080"' in text
    assert "build: ${TASKMAN_BUILD_CONTEXT:?run taskmanctl init}" in text


def test_the_packaged_compose_file_gives_the_server_the_administrators_of_init():
    from importlib import resources

    from ruamel.yaml import YAML

    stack = YAML(typ="safe").load(resources.files("taskman.local").joinpath("compose.yaml").read_text())
    environment = stack["services"]["server"]["environment"]
    assert environment["TASKMAN_ADMINS"] == "${TASKMAN_ADMINS:-}"
    # The server keeps the database settings of the shared block.
    assert environment["TASKMAN_DB_SOCKET"] == "/cloudsql/local"


def _env():
    return module.read_env(module.server_dir() / ".env")


def test_init_writes_the_administrator_before_it_starts_the_stack(docker, monkeypatch):
    written = []
    original = docker.__call__

    def up(args, cwd, capture=False):
        if args[:2] == ["compose", "up"]:
            written.append(_env().get("TASKMAN_ADMINS"))
        return original(args, cwd, capture)

    monkeypatch.setattr(module, "docker", up)
    assert run().exit_code == 0
    assert written == ["ada@example.com"]


def test_init_adds_the_administrator_to_the_settings_of_an_earlier_init(docker):
    folder = module.server_dir()
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TASKMAN_BUILD_CONTEXT=/old\nTASKMAN_PORT=8080\n")
    assert run().exit_code == 0
    assert _env()["TASKMAN_ADMINS"] == "ada@example.com"


@pytest.mark.parametrize("value", ["ops@example.com,ada@example.com", ""])
def test_a_second_init_keeps_the_administrators_that_the_person_set(docker, value):
    assert run().exit_code == 0
    path = module.server_dir() / ".env"
    path.write_text(path.read_text().replace("TASKMAN_ADMINS=ada@example.com", f"TASKMAN_ADMINS={value}"))
    docker.published = "127.0.0.1:8080"
    assert run().exit_code == 0
    assert _env()["TASKMAN_ADMINS"] == value


def test_init_on_another_port_moves_the_current_context_local_without_switch(docker):
    write_old_login("http://127.0.0.1:8090", "tmn_old")
    result = run("--port", "8095")
    assert result.exit_code == 0, result.output
    config = load_config()
    assert config.current == "local" and config.contexts["local"].server == "http://127.0.0.1:8095"
    assert load_credentials()["server"] == "http://127.0.0.1:8095"


def test_init_refuses_to_replace_a_current_context_local_of_a_remote_server(docker):
    # An earlier version let a person give the name `local` to any server.
    save_config(Config("local", {"local": Context("taskman", "https://taskman.example.com")}))
    result = run()
    assert result.exit_code == 1
    assert ("This computer uses the server https://taskman.example.com. To use the local server instead, run: "
            "taskmanctl init --switch.") in result.output
    assert docker.calls == []
    assert load_config().contexts["local"].server == "https://taskman.example.com"
    result = run("--switch")
    assert result.exit_code == 0, result.output
    config = load_config()
    assert config.current == "local" and config.contexts["local"].server == "http://127.0.0.1:8080"
