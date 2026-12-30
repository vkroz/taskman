# ADR 0002: Keep deployment configuration out of the repository

Status: accepted, Dec 1, 2026. It replaces the decisions "Requirement R9 amended" and "Deployment" of [ADR 0001](0001-deploy-the-server-to-google-cloud.md). The other decisions of ADR 0001 stay. [ADR 0003](0003-deploy-from-github-actions-and-by-hand.md) replaces the decision "No deployment from GitHub Actions".

## Context

ADR 0001 put the names of one private environment into the repository: a committed environment file in `deploy/gcp/` and a workflow, both named after the private project. The runbook named the project, its project number, the Cloud SQL instance, the service address, the OAuth client ID and the allowed domain.

Taskman is an open-source project in a public repository. The product owner decided on Dec 1, 2026: the repository holds no details of a private deployment. The owner runs private deployments on Google Cloud and, later, on AWS (Amazon Web Services).

The logs of GitHub Actions in a public repository are public. A deployment run prints private values: GitHub prints the `env:` block of each step, `gcloud` prints the project ID and the service address, and `docker push` prints the registry path. GitHub hides only secret values, and only where the whole value shows. Thus a deployment from the public repository leaks private values, wherever GitHub stores them.

## Decision

- **Template in the repository, values outside.** [`deploy/gcp/example.env`](../../deploy/gcp/example.env) names every setting, with example values. An operator copies it to a location outside version control and sets the values. Git ignores `deploy/*/*.env` except the template.
- **Deployment by hand.** The operator runs [`deploy/gcp/deploy.sh`](../../deploy/gcp/deploy.sh) with the path of the copy, from a clean checkout and with their own `gcloud` sign-in. Without an image argument, the script builds the image of the commit for `linux/amd64`, pushes it, and deploys it by digest. With an image argument, it deploys that image, for example to roll back.
- **No deployment from GitHub Actions.** The repository has no deployment workflow, no GitHub environment, and no Workload Identity Federation setup. `ci.yml` still checks each pull request.
- **Generic documents.** The runbook [Run the Taskman server on Google Cloud](../deploy-gcp.md) and ADR 0001 name settings, for example `PROJECT_ID`, not their values.
- **Local and AWS.** The local target is the Docker Compose stack in `taskman/`; it needs no private values. The repository has no AWS scripts yet; the runbook lists the equivalent AWS services. An AWS deployment follows the same split.

## Options

| Option | Fit |
| --- | --- |
| Committed environment file (ADR 0001) | Reviewed with the code, but it publishes the names of a private deployment. |
| Configuration in a GitHub variable or secret of the public repository | Keeps the values out of the files, but the public deployment logs show them. |
| Private deployment repository that calls a reusable workflow | Values, runs and logs stay private, and deployments stay automatic. It needs a second repository, a token that expires, and a sign-in setup per project. Too much effort for one operator now. |
| Deployment by hand (chosen) | No private values in GitHub at all, and the least setup. No automatic deployment of `staging`. |

## Consequences

- A merge to `staging` deploys nothing. The operator deploys when they choose, from a checkout of the commit that passed its checks.
- The operator's computer needs `gcloud`, Docker with buildx, and the configuration file. The operator keeps a copy of the file: the repository does not hold it.
- The git history and the earlier deployment logs of the public repository keep the values of ADR 0001. None is a password or a key. An admin can delete the old workflow runs.
- An existing project keeps the deployer service account and the Workload Identity Federation provider of ADR 0001. Nothing uses them; an owner can delete them.
- `tasks/` and `docs/taskman-history/` keep their names: they are read-only history.
