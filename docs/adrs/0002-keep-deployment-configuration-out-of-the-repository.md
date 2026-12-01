# ADR 0002: Keep deployment configuration out of the repository

Status: accepted, Dec 1, 2026. It replaces the decision "Requirement R9 amended" of [ADR 0001](0001-deploy-the-server-to-google-cloud.md). The other decisions of ADR 0001 stay.

## Context

ADR 0001 put the names of one private environment into the repository: a committed environment file in `deploy/gcp/` and a workflow, both named after the private project. The runbook named the project, its project number, the Cloud SQL instance, the service address, the OAuth client ID and the allowed domain.

Taskman is an open-source project. The product owner decided on Dec 1, 2026: the repository holds no details of a private deployment. The repository gives the deployment scripts and a template; each operator gives the values of their own environment in a file outside version control, as with `.env` and `.env.example`.

## Decision

- **Template in the repository, values outside.** [`deploy/gcp/example.env`](../../deploy/gcp/example.env) names every setting, with example values. An operator copies it to a location outside version control and sets the values. Git ignores `deploy/*/*.env` except the template.
- **Scripts take the path.** `bootstrap.sh` and `deploy.sh` take the path of the copy as their first argument. They do not change otherwise.
- **The workflow reads a GitHub variable.** The workflow [`deploy-gcp.yml`](../../.github/workflows/deploy-gcp.yml) deploys to the GitHub environment `gcp`. Its variable `DEPLOY_CONFIG` holds the content of the configuration file. The workflow writes it to a temporary file and passes that file to `deploy.sh`. The two sign-in variables of ADR 0001 stay. A variable, not a secret: the file holds no password, and GitHub masks each secret value in every log line.
- **Generic documents.** The runbook [Run the Taskman server on Google Cloud](../deploy-gcp.md) and ADR 0001 name settings, for example `PROJECT_ID`, not their values.
- **Local and AWS.** The local target is the Docker Compose stack in `taskman/`; it needs no private values. The repository has no AWS (Amazon Web Services) scripts yet; the runbook lists the equivalent AWS services.

## Options

| Option | Fit |
| --- | --- |
| Committed environment file (ADR 0001) | Reviewed with the code, but it publishes the names of a private deployment. |
| One GitHub variable per setting | 25 variables to keep in step with the template. One variable with the file content matches the file that the scripts read. |
| A private deployment repository with the configuration and the workflow | Keeps the workflow private too, but adds a second repository to maintain. |

## Consequences

- A change of a setting is no longer a pull request. The operator changes the file, sets `DEPLOY_CONFIG` again, and deploys again. Nobody reviews the change with the code.
- The first deployment after this change needs the GitHub environment `gcp` with three variables: `DEPLOY_CONFIG`, `GCP_WORKLOAD_IDENTITY_PROVIDER` and `GCP_DEPLOYER_SERVICE_ACCOUNT`. Without them, the deployment stops at "Check the one-time setup" and changes nothing in Google Cloud.
- The git history keeps the values of the removed file. None is a password or a key.
- `tasks/` and `docs/taskman-history/` keep their names: they are read-only history.
