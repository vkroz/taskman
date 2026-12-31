# ADR 0002: Keep deployment configuration out of the repository

Status of this Architecture Decision Record (ADR): accepted, Dec 1, 2026. It replaces the decisions "Requirement R9 amended" and "Deployment" of [ADR 0001](0001-deploy-the-server-to-google-cloud.md). [ADR 0003](0003-deploy-from-github-actions-and-by-hand.md) replaces the decision "No deployment from GitHub Actions".

## Context

ADR 0001 put the names of one private environment into the repository. A committed environment file and a workflow had the name of the private project. The guide named the project and its number, the Cloud SQL instance, the service address, the OAuth client ID and the allowed domain.

Taskman is an open-source project in a public repository. On Dec 1, 2026, the product owner decided that the repository holds no details of a private deployment. The owner runs private deployments on Google Cloud and, later, on AWS (Amazon Web Services).

The GitHub Actions logs of a public repository are public, and a deployment prints private values. GitHub prints the `env:` block of each step. `gcloud` prints the project ID and the service address. `docker push` prints the registry path. GitHub hides only secrets, and only where the whole value shows. Thus a deployment from the public repository leaks private values, wherever GitHub stores them.

## Decision

- **Template in the repository, values outside.** [`example.env`](../../deploy/gcp/example.env) names every setting, with example values. An operator copies it outside version control and sets the values. Git ignores `deploy/*/*.env` except the template.
- **Deployment by hand.** The operator runs [`deploy.sh`](../../deploy/gcp/deploy.sh) with the path of the copy, from a clean checkout and with their own `gcloud` sign-in. The script builds the image of the commit, pushes it, and deploys it by digest. With an image argument, it deploys that image, for example to roll back.
- **No deployment from GitHub Actions.** The repository has no deployment workflow, GitHub environment or Workload Identity Federation setup. `ci.yml` still checks each pull request.
- **Generic documents.** [Run Taskman on Google Cloud](../deploy-gcp.md) and ADR 0001 name settings, for example `PROJECT_ID`, not their values.
- **Local and AWS.** The local Docker Compose stack in `taskman/` needs no private values. AWS has no scripts yet; an AWS deployment follows the same split.

## Options

| Option | Fit |
| --- | --- |
| Committed environment file (ADR 0001) | Reviewed with the code. Publishes the names of a private deployment. |
| Configuration in a GitHub variable or secret | Keeps the values out of the files. The public logs show them. |
| Private deployment repository that calls a reusable workflow | Private values and logs, automatic deployment. Needs a second repository, a token that expires, and a sign-in setup for each project: too much for one operator now. |
| Deployment by hand (chosen) | No private values in GitHub, and the least setup. No automatic deployment of `staging`. |

## Consequences

- A merge to `staging` deploys nothing. The operator chooses when to deploy, from a commit that passed its checks.
- The operator's computer needs `gcloud`, Docker with buildx, and the configuration file. The operator keeps a backup of the file.
- The git history and the earlier public logs keep the values of ADR 0001. None is a password or a key. An admin can delete the old workflow runs.
- An existing project keeps the deployer service account and the Workload Identity Federation provider of ADR 0001. Nothing uses them; an owner can delete them.
- `tasks/` and `docs/taskman-history/` keep their names: they are read-only history.
