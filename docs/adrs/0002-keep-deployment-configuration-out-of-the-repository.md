# ADR 0002: Keep deployment configuration out of the repository

Status: accepted, Dec 1, 2026. It replaces the decision "Requirement R9 amended" of [ADR 0001](0001-deploy-the-server-to-google-cloud.md), and moves the deployment workflow of ADR 0001 to a private repository. The other decisions of ADR 0001 stay.

## Context

ADR 0001 put the names of one private environment into the repository: a committed environment file in `deploy/gcp/` and a workflow, both named after the private project. The runbook named the project, its project number, the Cloud SQL instance, the service address, the OAuth client ID and the allowed domain.

Taskman is an open-source project in a public repository. The product owner decided on Dec 1, 2026: the repository holds no details of a private deployment. The owner runs private deployments on Google Cloud and, later, on AWS (Amazon Web Services).

The logs of GitHub Actions in a public repository are public. A deployment run prints private values: GitHub prints the `env:` block of each step and the variables in it, `gcloud` prints the project ID and the service address, and `docker push` prints the registry path. GitHub hides only secret values, and only where the whole value shows. Thus private values in GitHub variables or secrets of the public repository still leak through its deployment logs.

## Decision

- **The public repository gives tools, not values.** It holds the scripts, the templates [`deploy/gcp/example.env`](../../deploy/gcp/example.env) and [`deploy/gcp/example-workflow.yml`](../../deploy/gcp/example-workflow.yml), and the reusable workflow [`deploy-gcp.yml`](../../.github/workflows/deploy-gcp.yml). Git ignores `deploy/*/*.env` except the templates.
- **A private repository deploys.** Each operator keeps a private deployment repository with their configuration files and a copy of the workflow template. Its workflow calls the reusable workflow, so each run, its logs and its configuration stay private. The Workload Identity Federation provider admits only the private repository on its default branch.
- **The public repository checks and requests.** On each push to `staging`, [`staging.yml`](../../.github/workflows/staging.yml) runs the checks, then sends the commit to the private repository with a `repository_dispatch` event. Two repository secrets name the private repository and hold a token for it. Without them, the workflow only checks, so forks need no setup.
- **Generic documents.** The runbook [Run the Taskman server on Google Cloud](../deploy-gcp.md) and ADR 0001 name settings, for example `PROJECT_ID`, not their values.
- **Local and AWS.** The local target is the Docker Compose stack in `taskman/`; it needs no private values. The repository has no AWS scripts yet; the runbook lists the equivalent AWS services. An AWS deployment follows the same split: scripts and templates here, values and runs in the private repository.

## Options

| Option | Fit |
| --- | --- |
| Committed environment file (ADR 0001) | Reviewed with the code, but it publishes the names of a private deployment. |
| Configuration in a GitHub variable or secret of the public repository | Keeps the values out of the files, but the public deployment logs show them. |
| Deployment by hand only | No values in GitHub at all, but no automatic deployment of `staging`. |
| Private deployment repository (chosen) | Values, runs and logs stay private, and configuration changes keep a reviewed history. It adds a second repository and a token that expires. |

## Consequences

- The first deployment needs the private repository, its workflow, and a Workload Identity Federation provider that admits it. Automatic deployment of `staging` also needs the two secrets in the public repository.
- The dispatch token expires. When it expires, `staging.yml` fails at the request, and nothing deploys until an admin renews it.
- A deployment runs the Taskman commit that the request names, with the reusable workflow of `staging`.
- The git history and the earlier deployment logs of the public repository keep the values of ADR 0001. None is a password or a key. An admin can delete the old workflow runs.
- `tasks/` and `docs/taskman-history/` keep their names: they are read-only history.
