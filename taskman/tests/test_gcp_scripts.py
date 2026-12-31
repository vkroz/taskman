import os
import re
import subprocess
from pathlib import Path

import pytest

GCP = Path(__file__).resolve().parents[2] / "deploy" / "gcp"

# A stub of gcloud. Each resource is a file KIND.NAME in $STATE, and $STATE/log has the calls.
# The file $STATE/unready holds the number of role changes that still fail, as after the
# creation of a service account.
GCLOUD = r"""#!/usr/bin/env bash
cd "$STATE" || exit 9
echo "$*" >>log
names() { ls | sed -n "s/^$1\.//p"; }
bind() {
  left=$(cat unready 2>/dev/null || echo 0)
  if [[ $left -gt 0 ]]; then
    echo $((left - 1)) >unready
    echo "ERROR: ${BIND_ERROR:-Service account x does not exist.}" >&2
    exit 1
  fi
}
case "$*" in
  "auth print-access-token") [[ ! -e expired && ! -t 0 ]] ;;
  "services enable"* | "sql users set-password"*) ;;
  "secrets list"*) names secret ;;
  "secrets describe"*) [[ -e secret.$3 ]] ;;
  "secrets create"*) touch "secret.$3" ;;
  "secrets versions list"*) if [[ -e version.$4 ]]; then echo 1; fi ;;
  "secrets versions add"*) cat >"version.$4" ;;
  "secrets versions access"*) cat version.taskman-db-password ;;
  "sql instances list"*) names instance ;;
  "sql instances create"*) touch "instance.$4" ;;
  "sql databases list"*) names database ;;
  "sql databases create"*) touch "database.$4" ;;
  "sql users list"*) names user ;;
  "sql users create"*) touch "user.$4" ;;
  "artifacts repositories describe"*) [[ -e repository.$4 ]] ;;
  "artifacts repositories create"*) touch "repository.$4" ;;
  "iam service-accounts describe"*) [[ -e account.$4 ]] ;;
  "iam service-accounts create"*) touch "account.$4@my-project.iam.gserviceaccount.com" ;;
  "iam service-accounts list"*) names account ;;
  "iam service-accounts get-iam-policy"*) cat "members.$4" 2>/dev/null || true ;;
  # The last argument is the member.
  *"add-iam-policy-binding"*"roles/iam.workloadIdentityUser"*) bind && echo "${@: -1}" >>"members.$4" ;;
  *add-iam-policy-binding*) bind ;;
  "iam workload-identity-pools describe"*) [[ -e pool.$4 ]] ;;
  "iam workload-identity-pools create"*) touch "pool.$4" ;;
  "iam workload-identity-pools providers describe"*) cat "provider.$5" ;;
  # The last argument is the attribute condition.
  "iam workload-identity-pools providers create-oidc"*) echo "${@: -1}" >"provider.$5" ;;
  "projects describe"*) echo 123456789012 ;;
  "run services list"*) names service ;;
  "run services describe"*) echo true ;;
  "run deploy"*) touch "service.$3" ;;
  "run jobs list"*) [[ ! -e jobs-error ]] && names job ;;
  "run jobs create"*) touch "job.$4" ;;
  "run jobs deploy"* | "run jobs execute"*) ;;
  *) echo "unexpected: $*" >&2; exit 9 ;;
esac
"""


@pytest.fixture
def bootstrap(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    commands = tmp_path / "bin"
    commands.mkdir()
    for name, text in {"gcloud": GCLOUD, "sleep": "#!/bin/sh\n"}.items():
        (commands / name).write_text(text)
        (commands / name).chmod(0o755)

    def run(bind_error: str = "", script: str = "bootstrap.sh", args: tuple[str, ...] = (), **values: str) -> subprocess.CompletedProcess:
        text = (GCP / "example.env").read_text()
        for name, value in values.items():
            text = re.sub(rf"^{name}=.*$", f"{name}={value}", text, flags=re.M)
        config = tmp_path / "gcp.env"
        config.write_text(text)
        env = {**os.environ, "PATH": f"{commands}:{os.environ['PATH']}", "STATE": str(state), "BIND_ERROR": bind_error}
        return subprocess.run(["bash", str(GCP / script), str(config), *args], env=env, capture_output=True, text=True)

    run.state = state
    return run


def changes(state: Path) -> list[str]:
    return [line for line in (state / "log").read_text().splitlines() if re.search(r" create(-oidc)? | versions add |^run deploy ", line)]


def test_bootstrap_creates_every_resource_and_a_second_run_creates_nothing(bootstrap):
    result = bootstrap()
    assert result.returncode == 0, result.stderr
    assert "OAuth redirect URI of Google sign-in: https://taskman-123456789012.us-central1.run.app/auth/callback" in result.stdout
    placeholder = "The first deployment replaces the placeholder image."
    assert placeholder in result.stdout
    created = {path.name for path in bootstrap.state.iterdir()} - {"log"}
    assert created == {
        "account.taskman-server@my-project.iam.gserviceaccount.com",
        "database.taskman",
        "instance.taskman-pg",
        "job.taskman-db-upgrade",
        "repository.taskman",
        "secret.taskman-db-password",
        "secret.taskman-google-client-secret",
        "service.taskman",
        "user.taskman",
        "version.taskman-db-password",
    }
    password = (bootstrap.state / "version.taskman-db-password").read_text()
    assert password and password not in result.stdout + result.stderr

    (bootstrap.state / "log").unlink()
    result = bootstrap()
    assert result.returncode == 0
    assert "Creating" not in result.stdout and placeholder not in result.stdout
    assert changes(bootstrap.state) == []
    assert (bootstrap.state / "version.taskman-db-password").read_text() == password


def test_bootstrap_names_empty_settings_before_any_call(bootstrap):
    result = bootstrap(DB_NAME="", SERVICE="")
    assert result.returncode == 2
    assert "Set DB_NAME SERVICE in " in result.stderr
    assert not (bootstrap.state / "log").exists()


def test_bootstrap_waits_for_a_new_service_account(bootstrap):
    (bootstrap.state / "unready").write_text("3")
    result = bootstrap()
    assert result.returncode == 0, result.stderr


def test_bootstrap_does_not_repeat_a_refused_role_change(bootstrap):
    (bootstrap.state / "unready").write_text("99")
    result = bootstrap(bind_error="PERMISSION_DENIED")
    assert result.returncode == 1
    assert "PERMISSION_DENIED" in result.stderr
    assert (bootstrap.state / "unready").read_text().strip() == "98"


def test_bootstrap_stops_at_a_database_of_another_application(bootstrap):
    for name in ("instance.taskman-pg", "database.taskman"):
        (bootstrap.state / name).touch()
    result = bootstrap()
    assert result.returncode == 1
    assert "the database taskman" in result.stderr
    assert changes(bootstrap.state) == []


@pytest.mark.parametrize(("script", "args"), [("bootstrap.sh", ()), ("deploy.sh", ("image@sha256:0",))])
def test_an_expired_sign_in_stops_a_script_before_any_other_call(bootstrap, script, args):
    (bootstrap.state / "expired").touch()
    result = bootstrap(script=script, args=args)
    assert result.returncode == 1
    assert result.stderr == 'The Google Cloud sign-in is missing or expired. Run "gcloud auth login", then run this script again.\n'
    assert (bootstrap.state / "log").read_text().splitlines() == ["auth print-access-token"]


def test_bootstrap_stops_at_a_wrong_project_number_before_any_change(bootstrap):
    result = bootstrap(PROJECT_NUMBER="999")
    assert result.returncode == 1
    assert "Set PROJECT_NUMBER=123456789012 in " in result.stderr
    assert (bootstrap.state / "log").read_text().splitlines() == [
        "auth print-access-token", "projects describe my-project --format value(projectNumber)"
    ]


@pytest.mark.parametrize("repository", ["https://github.com/my-org/taskman", "github.com/my-org/taskman", "taskman"])
def test_bootstrap_refuses_a_repository_in_another_format(bootstrap, repository):
    result = bootstrap(GITHUB_REPO=repository, GITHUB_BRANCH="main")
    assert result.returncode == 2
    assert "GITHUB_REPO must be OWNER/REPOSITORY" in result.stderr
    assert not (bootstrap.state / "log").exists()


@pytest.mark.parametrize("branch", ["feat/x", "Main", "release_1", "b" * 25])
def test_bootstrap_refuses_a_branch_that_google_cannot_name(bootstrap, branch):
    result = bootstrap(GITHUB_REPO="my-org/taskman", GITHUB_BRANCH=branch)
    assert result.returncode == 2
    assert f"only lowercase letters, digits and hyphens, and at most 24 characters, not {branch}." in result.stderr
    assert not (bootstrap.state / "log").exists()


def test_bootstrap_without_a_repository_sets_up_no_github_deployment(bootstrap):
    result = bootstrap(GITHUB_BRANCH="")
    assert result.returncode == 0, result.stderr
    assert "gh secret set" not in result.stdout
    assert not (bootstrap.state / "pool.taskman-github").exists()


@pytest.mark.parametrize("branch", ["main", "staging", "demo-2", "b" * 24])
def test_bootstrap_sets_up_the_github_deployment_of_a_branch(bootstrap, branch):
    values = {"GITHUB_REPO": "my-org/taskman", "GITHUB_BRANCH": branch}
    result = bootstrap(**values)
    assert result.returncode == 0, result.stderr
    name = f"taskman-{branch}"
    assert f"gh api -X PUT repos/my-org/taskman/environments/{name} " in result.stdout
    assert "-F 'deployment_branch_policy[custom_branch_policies]=true'" in result.stdout
    assert f"gh api repos/my-org/taskman/environments/{name}/deployment-branch-policies -f name={branch}\n" in result.stdout
    assert f"gh secret set TASKMAN_GCP_CONFIG --repo my-org/taskman --env {name} < " in result.stdout
    assert f"gh variable set TASKMAN_DEPLOY_BRANCHES --repo my-org/taskman --body {branch}\n" in result.stdout
    assert (bootstrap.state / f"provider.{name}").read_text().strip() == (
        f"assertion.repository == 'my-org/taskman' && assertion.ref == 'refs/heads/{branch}' && assertion.environment == '{name}'"
    )
    log = (bootstrap.state / "log").read_text()
    assert f"projects/123456789012/locations/global/workloadIdentityPools/taskman-github/attribute.environment/{name}" in log

    (bootstrap.state / "log").unlink()
    assert bootstrap(**values).returncode == 0
    assert changes(bootstrap.state) == []


def test_bootstrap_limits_the_deployer_to_the_service_and_the_job(bootstrap):
    result = bootstrap(GITHUB_REPO="my-org/taskman", GITHUB_BRANCH="main")
    assert result.returncode == 0, result.stderr
    log = (bootstrap.state / "log").read_text().splitlines()
    member = "--member serviceAccount:taskman-deployer@my-project.iam.gserviceaccount.com"
    grants = [line for line in log if "add-iam-policy-binding" in line and member in line]
    assert [line for line in grants if line.endswith("--role roles/run.developer")] == [
        f"run services add-iam-policy-binding taskman --project my-project --region us-central1 --quiet {member} --role roles/run.developer",
        f"run jobs add-iam-policy-binding taskman-db-upgrade --project my-project --region us-central1 --quiet {member} --role roles/run.developer",
    ]
    assert {line.partition("--role ")[2] for line in grants if line.startswith("projects ")} == {
        "roles/run.viewer --condition None", "roles/cloudsql.viewer --condition None"
    }
    created = [index for index, line in enumerate(log) if line.startswith(("run deploy ", "run jobs create "))]
    assert len(created) == 2 and max(created) < log.index(next(line for line in grants if line.endswith("roles/run.developer")))


def test_bootstrap_never_runs_the_upgrade_job(bootstrap):
    assert bootstrap().returncode == 0
    log = (bootstrap.state / "log").read_text()
    assert "run jobs create taskman-db-upgrade " in log
    assert "run jobs execute" not in log and "--execute-now" not in log


def test_bootstrap_stops_when_it_cannot_list_the_jobs(bootstrap):
    (bootstrap.state / "jobs-error").touch()
    result = bootstrap(GITHUB_REPO="my-org/taskman", GITHUB_BRANCH="main")
    assert result.returncode == 1
    assert "Done." not in result.stdout
    log = (bootstrap.state / "log").read_text()
    assert "run jobs create" not in log and "roles/run.developer" not in log


def test_bootstrap_adds_a_branch_with_its_own_deployer(bootstrap):
    for branch in ("main", "staging"):
        result = bootstrap(GITHUB_REPO="my-org/taskman", GITHUB_BRANCH=branch, DEPLOYER_SA=f"deployer-{branch}")
        assert result.returncode == 0, result.stderr
        assert f"refs/heads/{branch}'" in (bootstrap.state / f"provider.taskman-{branch}").read_text()
        members = (bootstrap.state / f"members.deployer-{branch}@my-project.iam.gserviceaccount.com").read_text().splitlines()
        assert [member.rpartition("/")[2] for member in members] == [f"taskman-{branch}"]


def test_bootstrap_stops_when_the_deployer_accepts_another_branch(bootstrap):
    assert bootstrap(GITHUB_REPO="my-org/taskman", GITHUB_BRANCH="staging").returncode == 0
    (bootstrap.state / "log").unlink()
    result = bootstrap(GITHUB_REPO="my-org/taskman", GITHUB_BRANCH="main")
    assert result.returncode == 1
    account = "taskman-deployer@my-project.iam.gserviceaccount.com"
    assert f"The service account {account}\nalready accepts the GitHub environment taskman-staging." in result.stderr
    assert "set another DEPLOYER_SA in " in result.stderr
    member = "principalSet://iam.googleapis.com/projects/123456789012/locations/global/workloadIdentityPools/taskman-github/attribute.environment/taskman-staging"
    assert (
        f"  gcloud iam service-accounts remove-iam-policy-binding {account} --project my-project \\\n"
        f'    --role roles/iam.workloadIdentityUser --member "{member}"\n'
    ) in result.stderr
    assert changes(bootstrap.state) == []
    assert "add-iam-policy-binding" not in (bootstrap.state / "log").read_text()


def test_bootstrap_stops_when_the_provider_admits_another_repository(bootstrap):
    assert bootstrap(GITHUB_REPO="my-org/old", GITHUB_BRANCH="main").returncode == 0
    (bootstrap.state / "log").unlink()
    result = bootstrap(GITHUB_REPO="my-org/new", GITHUB_BRANCH="main")
    assert result.returncode == 1
    assert "assertion.repository == 'my-org/old'" in result.stderr
    assert "providers update-oidc taskman-main " in result.stderr
    assert "Done." not in result.stdout
    assert "--role roles/iam.workloadIdentityUser" not in (bootstrap.state / "log").read_text()
    assert changes(bootstrap.state) == []


def test_bootstrap_needs_a_branch_and_a_deployer_for_github_actions(bootstrap):
    result = bootstrap(GITHUB_REPO="my-org/taskman", GITHUB_BRANCH="", DEPLOYER_SA="")
    assert result.returncode == 2
    assert "Set DEPLOYER_SA GITHUB_BRANCH in " in result.stderr
    assert not (bootstrap.state / "log").exists()


def test_bootstrap_ignores_the_environment_setting_of_an_old_file(bootstrap):
    result = bootstrap(GITHUB_REPO="my-org/taskman", GITHUB_BRANCH="main\nENVIRONMENT=stage")
    assert result.returncode == 0, result.stderr
    assert (bootstrap.state / "provider.taskman-main").exists()


IMAGE = "us-central1-docker.pkg.dev/my-project/taskman/taskman@sha256:0"
SIGN_IN = {"GOOGLE_CLIENT_ID": "id.apps.googleusercontent.com", "ALLOWED_EMAILS": "ana@example.com"}


@pytest.mark.parametrize(("values", "url"), [
    ({}, "https://taskman-123456789012.us-central1.run.app"),
    ({"PUBLIC_URL": "https://taskman.example.com"}, "https://taskman.example.com"),
    ({"PUBLIC_URL": "https://taskman.example.com", "PROJECT_NUMBER": ""}, "https://taskman.example.com"),
])
def test_deploy_gives_the_server_its_address(bootstrap, values, url):
    result = bootstrap(script="deploy.sh", args=(IMAGE,), **SIGN_IN, **values)
    assert result.returncode == 0, result.stderr
    service = next(line for line in (bootstrap.state / "log").read_text().splitlines() if line.startswith("run deploy "))
    assert f";TASKMAN_PUBLIC_URL={url};" in service


def test_deploy_with_google_sign_in_needs_an_address_before_any_call(bootstrap):
    result = bootstrap(script="deploy.sh", args=(IMAGE,), PROJECT_NUMBER="", **SIGN_IN)
    assert result.returncode == 2
    assert "needs PROJECT_NUMBER or PUBLIC_URL in " in result.stderr
    assert not (bootstrap.state / "log").exists()


def github_config(tmp_path: Path, config: str, branch: str = "main") -> tuple[subprocess.CompletedProcess, str]:
    output = tmp_path / "output"
    output.touch()
    env = {**os.environ, "TASKMAN_GCP_CONFIG": config, "GITHUB_REF_NAME": branch, "GITHUB_OUTPUT": str(output)}
    result = subprocess.run(["bash", str(GCP / "github-config.sh"), str(tmp_path / "gcp.env")], env=env, capture_output=True, text=True)
    return result, output.read_text()


def test_github_config_masks_the_private_values(tmp_path):
    config = "PROJECT_ID=private-1\nPROJECT_NUMBER=123\nDEPLOYER_SA=deployer\nGITHUB_BRANCH=main\nPUBLIC_URL=https://x-123.run.app\nALLOWED_EMAILS=ana@example.com,ben@example.com\nADMINS=\n"
    result, output = github_config(tmp_path, config)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        f"::add-mask::{value}" for value in ("private-1", "123", "https://x-123.run.app", "ana@example.com", "ben@example.com")
    ]
    assert output.splitlines() == [
        "provider=projects/123/locations/global/workloadIdentityPools/taskman-github/providers/taskman-main",
        "deployer=deployer@private-1.iam.gserviceaccount.com",
    ]
    assert (tmp_path / "gcp.env").read_text().strip() == config.strip()


def test_github_config_stops_at_the_file_of_another_branch(tmp_path):
    config = "PROJECT_ID=private-1\nPROJECT_NUMBER=123\nDEPLOYER_SA=deployer\nGITHUB_BRANCH=main\n"
    result, output = github_config(tmp_path, config, branch="staging")
    assert result.returncode == 1
    assert "has GITHUB_BRANCH=main, but this run deploys the branch staging." in result.stderr
    assert output == ""


def test_github_config_names_missing_settings(tmp_path):
    result, output = github_config(tmp_path, "")
    assert result.returncode == 2
    assert "Set PROJECT_ID PROJECT_NUMBER DEPLOYER_SA GITHUB_BRANCH in the secret TASKMAN_GCP_CONFIG of the GitHub environment taskman-main." in result.stderr
    assert output == ""
