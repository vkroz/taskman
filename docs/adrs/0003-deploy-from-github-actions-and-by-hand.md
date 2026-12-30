# ADR 0003: Deploy from GitHub Actions and by hand with one script

Status: accepted, Dec 29, 2026. It replaces the decision "No deployment from GitHub Actions" of [ADR 0002](0002-keep-deployment-configuration-out-of-the-repository.md). The other decisions of ADR 0002 stay. An ADR (Architecture Decision Record) records one decision.

## Context

ADR 0002 stopped deployments from GitHub Actions: the logs of a public repository are public, and `gcloud` prints private values. Each release then needed a computer with `gcloud`, Docker and the configuration file.

The product owner decided on Dec 29, 2026: shell scripts set up the infrastructure, without Terraform. A separate script deploys Taskman, from GitHub Actions and from a local computer. Sensitive values are in Secret Manager.

## Decision

- **Two scripts.** [`bootstrap.sh`](../../deploy/gcp/bootstrap.sh) sets up the infrastructure once, and a repeated run creates only what is missing. [`deploy.sh`](../../deploy/gcp/deploy.sh) deploys one commit. The workflow [`deploy-gcp.yml`](../../.github/workflows/deploy-gcp.yml) runs the same `deploy.sh` as an operator.
- **A push to `main` deploys.** `main` is the production branch, and only a reviewed release pull request changes it. A merge to `staging` deploys nothing.
- **Off by default.** The workflow runs only when the repository variable `DEPLOY_GCP` is `true`. Thus a fork, or a repository before its setup, deploys nothing.
- **One configuration file.** The operator stores the file as the secret `DEPLOY_CONFIG` of the GitHub environment `gcp`. The file holds names and addresses. The passwords stay in Secret Manager.
- **Masked logs.** [`github-config.sh`](../../deploy/gcp/github-config.sh) registers each private value of the file as a mask before any other step prints it: the project ID and number, the service address, the database instance, the OAuth client ID, the domains and the people. The logs still show general names, such as the region and the service.
- **No key.** GitHub signs in through Workload Identity Federation. The provider accepts only the configured repository on `main`. Its pool serves only Taskman.

## Options

| Option | Fit |
| --- | --- |
| Deployment by hand only (ADR 0002) | No private value in GitHub. Each release needs the operator's computer. |
| Private deployment repository | Private logs. It needs a second repository and a token that expires. |
| Public repository with masked logs (chosen) | One repository and one script. A value that nobody added to the mask list can show in a log. |
| Terraform | It adds a state file and a second language for one project with about 10 resources. |

## Consequences

- A new private setting in `example.env` needs an entry in the mask list of `github-config.sh`.
- After a change of the configuration file, the operator updates the secret `DEPLOY_CONFIG`. Otherwise the next deployment from GitHub uses the old values.
- `bootstrap.sh` does not remove a resource, and it does not correct a resource that a person changed by hand. Terraform does both.
