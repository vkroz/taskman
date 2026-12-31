# ADR 0001: Deploy the server to Google Cloud

Status of this Architecture Decision Record (ADR): accepted, Nov 12, 2026. [ADR 0002](0002-keep-deployment-configuration-out-of-the-repository.md) replaces the decisions "Requirement R9 amended" and "Deployment". On Dec 1, 2026, it also removed the names of the private environment from this record. The [architecture](../architecture.md#deployment) describes the result.

## Context

The first cloud design kept every organization name out of the repository. The workflow `CI` read the names from GitHub repository variables. A project owner did the one-time setup by hand, from a guide outside the repository.

Requirement R9 of the epic that moved Taskman to SQL storage asked for this: "The repository holds no organization-specific project IDs, service accounts or URLs". It also said: "Cloud SQL provisioning, IAM and secrets are prerequisites and out of scope". IAM is Identity and Access Management.

ADR 0007 of the Fabric repository uses a different standard. One committed configuration file names every resource. `bootstrap.sh` sets up the project once. `deploy.sh` deploys one image. A GitHub workflow deploys each push to `staging`.

On Nov 12, 2026, the product owner decided that Taskman uses the Fabric standard, so that all repositories have one standard.

## Decision

- **One standard.** Taskman copies the file layout, the scripts, the workflow and the pinned actions of Fabric. It differs only where the product differs: one job and one service, a public service, and a new database on a shared instance.
- **Requirement R9 amended (replaced by ADR 0002).** Organization names live only in the committed file `deploy/gcp/<environment>.env`. The code, the tests and the product documents hold none. Cloud SQL, IAM and secrets are now in scope: [`bootstrap.sh`](../../deploy/gcp/bootstrap.sh) sets them up. Reason: one reviewed standard is worth more than a repository without organization names.
- **Resources.** One image ([`taskman/Dockerfile`](../../taskman/Dockerfile)) runs everything, from an Artifact Registry repository. A Cloud Run job runs `taskmanctl db upgrade`, and a Cloud Run service runs `taskmanctl serve`. The database is on Cloud SQL for PostgreSQL 16. The job and the service run as a server service account. GitHub deploys as a deployer service account.
- **Setup by script.** `bootstrap.sh` creates the resources, the roles, the database password and Workload Identity Federation. It creates the OAuth (Open Authorization) client secret without a value, and the service with a placeholder image. A repeated run creates only what is missing and never replaces a password.
- **Public service; Taskman checks tokens.** Agent machines have no Google identity, so Cloud Run does not check callers. Taskman checks the bearer token of each call under `/api/v1/`; `/healthz` and `/readyz` need no token. `bootstrap.sh` turns off the Cloud Run check once, and `deploy.sh` keeps that setting. The first deployment, on Nov 14, 2026, showed that the role Cloud Run Developer is enough to deploy the service with this setting. This is the one access difference from Fabric, whose services are private.
- **New database on the shared instance.** Taskman gets its own database and user on the Cloud SQL instance that serves other applications. When the names exist but the password secret has no value, they belong to another application, and `bootstrap.sh` stops. On each run, it sets the password of the user from the secret, so the two always match.
- **Passwords.** Cloud Run sets `TASKMAN_DB_PASSWORD` as an environment variable from Secret Manager. With browser login on, it also sets `TASKMAN_GOOGLE_CLIENT_SECRET`. The server service account reads only these two secrets.
- **Schema before the service.** [`deploy.sh`](../../deploy/gcp/deploy.sh) runs the schema job with the new image, then deploys the service. A failed job stops the deployment before the service changes. The server listens only after it finds the current schema, so `gcloud run deploy` fails when the new revision cannot start. A liveness probe replaces an instance that fails `/readyz` 3 times in a row.
- **Deployment (replaced by ADR 0002).** Each push to `staging` starts a GitHub workflow. It runs the checks of [`ci.yml`](../../.github/workflows/ci.yml), builds and pushes the image, and runs `deploy.sh` with the image digest. Thus the job and the service run exactly the image that the run built. One deployment runs at a time, and none is cancelled. GitHub signs in through Workload Identity Federation, without a key, with a new provider in an existing pool. The provider accepts only the Taskman repository on `staging`. The deployer binding names the pool, so it also trusts the other providers of the pool that map `attribute.repository`. `bootstrap.sh` lists them for the owner to check.
- **Browser login.** A project owner creates the OAuth client in the Google Cloud console. Its secret goes into Secret Manager. The client ID, `PUBLIC_URL` and the people who may sign in are in the environment file. To turn browser login on, or to change who may sign in, a person changes that file and deploys again. Cloud Run gives the service two addresses; people, agents and Google use only `PUBLIC_URL`.
- **Earlier resources stay.** The new deployment does not use or change the resources of the earlier one.

## Options

| Option | Fit |
| --- | --- |
| GitHub variables and a setup guide outside the repository (the earlier design) | No organization names in the repository. But nobody reviews the setup with the code, and each repository has its own standard. |
| Secrets as mounted files | Taskman reads both. Environment variables match Fabric and need no volume. Docker Compose still uses a secret file. |
| Private service, with IAP (Identity-Aware Proxy) or `gcloud run services proxy` | Each call needs a Google identity. Agent machines have none. |
| Smoke test after the deployment | Repeats a check: `gcloud run deploy` already fails when the new revision does not start. |

## Consequences

- A merge to `staging` reaches Google Cloud in one workflow run. A failed check or build changes nothing there.
- A failure after the schema job can leave the job on the new image and the service on the previous one, until the next deployment.
- During a deployment, the previous release runs on the new schema, and its new instances do not start. Migrations must stay compatible with the previous release. Schema upgrades go forward only.
- Each deployment sets the environment variables and the secrets from the environment file. It replaces changes that a person made in the console.
- Cloud SQL gives the Taskman database user the role `cloudsqlsuperuser`. The user can create roles and databases next to those of other applications.
- GitHub shows the "Run workflow" button only for a workflow on the default branch. `main` has no deployment files. Thus a deployment runs again only after a new push to `staging`, or with "Re-run all jobs".
- The first deployment needs [the infrastructure](../deploy-gcp.md#create-the-infrastructure) and the GitHub environment of the workflow. Another project needs its own environment file and workflow.

Open points: backup retention and recovery targets of the shared instance, a rate limit for the login pages, audit, and a production environment.
