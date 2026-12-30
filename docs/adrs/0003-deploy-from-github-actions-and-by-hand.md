# ADR 0003: Deploy with one script, by hand or from GitHub Actions

Status of this Architecture Decision Record (ADR): accepted, Dec 29, 2026. It replaces "No deployment from GitHub Actions" of [ADR 0002](0002-keep-deployment-configuration-out-of-the-repository.md).

## Context

ADR 0002 stopped deployment from GitHub Actions: `gcloud` prints private values, and the logs of this repository are public. Each release then needed the operator's computer.

On Dec 29, 2026, the product owner decided:

- Shell scripts replace Terraform.
- One script deploys from GitHub and from a local computer.
- Secret Manager holds the secrets.

## Decision

- **Two scripts.** [`bootstrap.sh`](../../deploy/gcp/bootstrap.sh) creates the missing infrastructure. [`deploy.sh`](../../deploy/gcp/deploy.sh) deploys one commit, by hand or from GitHub Actions.
- **One configuration file for each environment.** The scripts contain no environment names, so the number of environments has no limit.
- **One branch for each file.** `GITHUB_BRANCH` names the branch that deploys with the file. Each branch has its own GitHub environment and sign-in rule.
- **Off by default.** The repository variable `TASKMAN_DEPLOY_BRANCHES` lists the branches that deploy.
- **Names with "taskman".** Another application can deploy from the same GitHub repository, so each GitHub name contains "taskman". GitHub stores the configuration file as the secret `TASKMAN_GCP_CONFIG` of the GitHub environment `taskman-<branch>`, for example `taskman-main`.
- **Masked logs.** [`github-config.sh`](../../deploy/gcp/github-config.sh) hides the private values in the public logs.
- **No key.** GitHub signs in through Workload Identity Federation. Google Cloud accepts only the configured repository, branch and GitHub environment.

## Options

| Option | Fit |
| --- | --- |
| By hand only (ADR 0002) | Nothing private in GitHub. Each release needs the operator's computer. |
| Private deployment repository | Private logs. Needs a second repository and a token that expires. |
| Public repository, masked logs (chosen) | One repository. A value missing from the mask list shows in the logs. |
| Setting with the fixed values prod and stage | Allows two environments only. Repeats what the configuration file defines. |
| Terraform | Corrects manual changes. Adds a state file and a second language for about 10 resources. |

## Consequences

- From GitHub, one branch deploys to one environment. By hand, there is no limit.
- A branch other than `main` and `staging` needs an entry in `deploy-gcp.yml`.
- Add each new private setting to the mask list of `github-config.sh`.
- Update the secret `TASKMAN_GCP_CONFIG` after each change of the configuration file.
- `bootstrap.sh` creates missing resources. It does not remove resources or correct most manual changes.
