# Run Taskman on Google Cloud

Two scripts set up and deploy the Taskman server in your Google Cloud project:

1. [`bootstrap.sh`](../deploy/gcp/bootstrap.sh) creates the infrastructure. Run it once.
2. [`deploy.sh`](../deploy/gcp/deploy.sh) builds and deploys Taskman. Run it for each new version, by hand or from [GitHub Actions](#deploy-from-github-actions).

People and agents then use the server with a Taskman token. They need no Google Cloud account.

## Before you start

You need:

- A Google Cloud project with billing, and the Owner role on it.
- The Google Cloud command-line interface (`gcloud`), signed in: `gcloud auth login`. The sign-in expires. The scripts then stop and ask you to run this command again.
- Docker with buildx, and `python3`. Without Docker, see [Build without Docker](#build-without-docker).
- A clone of this repository. Run all commands from its root folder.

## Write the configuration file

```bash
mkdir -p ~/.config/taskman
cp -n deploy/gcp/example.env ~/.config/taskman/gcp.env
```

The option `-n` keeps an existing file. If your file comes from an older version, add the settings that it does not have. This command shows the differences: `diff deploy/gcp/example.env ~/.config/taskman/gcp.env`.

Set `PROJECT_ID`, `PROJECT_NUMBER`, `REGION` and `ADMINS`. The other settings have defaults, and the comments in the file explain each one.

These settings stay empty for now:

- `GOOGLE_CLIENT_ID`, `ALLOWED_DOMAINS` and `ALLOWED_EMAILS`: you set them when you [turn on Google sign-in](#turn-on-google-sign-in), after the first deployment.
- `PUBLIC_URL`: set it only if you use your own domain.

The file holds no passwords: they are in Secret Manager. Keep a backup of the file.

One file describes one environment. For production and staging, for example, write two files: see [More than one environment](#more-than-one-environment).

## Create the infrastructure

```bash
deploy/gcp/bootstrap.sh ~/.config/taskman/gcp.env
```

The script creates:

| Resource | Purpose |
| --- | --- |
| Cloud SQL instance | PostgreSQL 16 server, with daily backups. It costs money while it exists. An existing instance must be PostgreSQL 16 and in `REGION`. |
| Database and user | Taskman data. |
| Secret Manager secrets | The database password, which the script generates, and an empty secret for Google sign-in. |
| Artifact Registry repository | The container images. |
| Service account | The identity of the server. It can read the two secrets and connect to Cloud SQL. |
| Cloud Run service | The public web address, with a placeholder page until the first deployment. |
| Cloud Run job | The upgrade of the database schema. Only a deployment runs it. |

With `GITHUB_REPO` set, it also creates the deployer service account and the sign-in rule for [GitHub Actions](#deploy-from-github-actions).

At the end, the script prints the server address. Use only this address: a saved login works for one exact address. The Google Cloud console can show a second one.

You can run the script again: it creates only what is missing, and it never replaces a password. If it stops, it prints the reason. Two reasons need a decision:

| Reason | What to do |
| --- | --- |
| The database or the user exists, but the password secret is empty | Another application uses the name. Set other `DB_NAME` and `DB_USER` values. |
| An organization policy blocked the public service | Ask an organization administrator to allow it. The message names the policy. |

The service is public because agents have no Google account. Taskman checks the token of each call.

## Deploy

```bash
deploy/gcp/deploy.sh ~/.config/taskman/gcp.env
```

The script deploys the current commit, so commit or stash your changes first. Deploy only a commit that passed its checks on GitHub. The script builds the image, upgrades the database schema, then starts the new version.

If a step fails, the previous version stays in place. If the failure comes after the schema upgrade, correct the error and deploy again immediately. The previous version cannot start new instances on the new schema.

Check the server: open `<server address>/readyz`. The answer is `{"ok":true}`. Do not use `/healthz`: Google answers that path itself.

A person without the Owner role needs these roles:

| Role | Resource |
| --- | --- |
| Cloud Run Developer | The Cloud Run service and the upgrade job |
| Cloud Run Viewer | The project |
| Cloud SQL Viewer | The project |
| Artifact Registry Writer | The Artifact Registry repository |
| Service Account User | The server service account |

The service has 1 CPU, 512 MiB of memory, and 0 to 3 instances.

### Build without Docker

Google Cloud Build can build the image. Set `BUILD_WITH=cloud-build` in your configuration file. Then do this setup once, as an Owner. The last command prints the service account that runs the builds.

```bash
source ~/.config/taskman/gcp.env
gcloud services enable cloudbuild.googleapis.com --project "$PROJECT_ID"
gcloud storage buckets create "gs://${PROJECT_ID}_cloudbuild" --project "$PROJECT_ID" --location US
gcloud builds get-default-service-account --project "$PROJECT_ID"
```

Let that account read the uploaded files, push the image and write the log:

```bash
builder="serviceAccount:<the account that the last command printed>"
for role in roles/storage.objectViewer roles/artifactregistry.writer roles/logging.logWriter; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "$builder" --role "$role" --condition None
done
```

## Turn on Google sign-in

The CLI and the server call it "browser login". Without it, an operator [creates each token](#create-a-token-as-an-operator).

Google has no command that creates this client, so steps 1 and 2 use the Google Cloud console.

1. Open [Google Auth Platform](https://console.cloud.google.com/auth/overview), select your project, and click **Get started**. If the page has no **Get started**, the configuration exists: create the client.

   A project has one app, and all applications in the project share its name and audience. If the project hosts other applications, choose a name that covers them all, for example your company name.

   As the audience, select **Internal** for one Google Workspace organization. Select **External** for other accounts. You do not need to add test users, because Taskman asks Google only for the email address.
2. Click **Clients**, then **Create client**. Select **Web application**. Name the client after this environment, for example `Taskman` for production and `Taskman Staging` for staging. Only administrators see this name. Leave **Use this client for an AI-powered agent** empty: people use this client, and agents use a Taskman token. Add the authorized redirect URI `<server address>/auth/callback`. Click **Create**, and keep the window open: Google shows the client secret only once.
3. Store the client secret. It starts with `GOCSPX-`. Do not store the downloaded JSON file. Run these commands, paste the secret, then press Enter. The terminal does not show the pasted text.

   ```bash
   source ~/.config/taskman/gcp.env
   printf 'Client secret: '; read -rs CLIENT_SECRET; echo
   ```

   Continue only if this command prints `ok`:

   ```bash
   [[ $CLIENT_SECRET == GOCSPX-* ]] && echo ok || echo 'Not a client secret. Repeat the read command.'
   ```

   Store the secret, then remove it from the terminal:

   ```bash
   printf %s "$CLIENT_SECRET" | gcloud secrets versions add "$SECRET_GOOGLE_CLIENT" --project "$PROJECT_ID" --data-file -
   unset CLIENT_SECRET
   ```

4. In your configuration file, set `GOOGLE_CLIENT_ID` to the client ID. Set who can sign in: `ALLOWED_DOMAINS`, `ALLOWED_EMAILS`, or both. A personal Gmail address goes in `ALLOWED_EMAILS`.
5. [Deploy](#deploy) again. Then open the server address and sign in.

If a sign-in fails, the page shows the reason:

| Reason | Fix |
| --- | --- |
| `invalid_client` | The client ID or the client secret is wrong. Correct it, then deploy. |
| `redirect_uri_mismatch` | The redirect URI of the client is not `<server address>/auth/callback`. Correct it. Google can take 5 minutes to a few hours to apply the change. |
| `invalid_grant` | The sign-in expired. Start again. |
| `org_internal` | The audience is **Internal**, and the account is not in your organization. Use another account, or change the audience to **External**. |
| `may not use this Taskman server` | Add the address to `ALLOWED_EMAILS` or its domain to `ALLOWED_DOMAINS`, then deploy. |

## Connect a computer

You need [uv](https://docs.astral.sh/uv/).

```bash
uv tool install 'git+https://github.com/vkroz/taskman.git@main#subdirectory=taskman'
taskman configure --server <server address>
taskman auth login
```

The last command opens the browser.

On a machine without a browser, replace the last command with `taskman auth login --with-token`, and paste a token. Create the token on the page `<server address>/tokens`. Without Google sign-in, do the same on each computer, with a token from [an operator](#create-a-token-as-an-operator).

For a cloud agent, follow [Connect an agent cloud environment](../README.md#connect-an-agent-cloud-environment).

## Deploy from GitHub Actions

GitHub Actions runs the same `deploy.sh`. A push to a branch deploys with the configuration file of that branch. No branch deploys until you set it up. Nobody has run this workflow on a real project yet.

You need the Admin role on the GitHub repository and the GitHub CLI (`gh`).

1. In your configuration file, set `GITHUB_REPO` and `GITHUB_BRANCH`. The examples in this section use the branch `main`. Keep `BUILD_WITH=docker`.
2. Run `bootstrap.sh` again. It gives the GitHub repository permission to deploy, without a key.
3. Run the `gh` commands that the script prints. They store the configuration in GitHub and turn on the deployment.
4. Start the first deployment: `gh workflow run deploy-gcp.yml --ref main`. The branch must contain the workflow file `deploy-gcp.yml`.

After each change of the configuration file, store it in GitHub again:

```bash
gh secret set TASKMAN_GCP_CONFIG --env taskman-main < ~/.config/taskman/gcp.env
```

The repository variable `TASKMAN_DEPLOY_BRANCHES` lists the branches that deploy, with commas and without spaces, for example `main,staging`. To stop one branch, set the list without it: `gh variable set TASKMAN_DEPLOY_BRANCHES --body staging`. To stop all branches, run `gh variable delete TASKMAN_DEPLOY_BRANCHES`.

The workflow does not run the tests. Protect each branch that deploys, so that each change passes the pull request checks first.

The logs of a public repository are public. The workflow shows these values as `***`: the project ID and number, `PUBLIC_URL`, `SQL_INSTANCE`, `GOOGLE_CLIENT_ID`, `ALLOWED_DOMAINS`, `ALLOWED_EMAILS` and `ADMINS`. Other names, for example of the region and the service, stay visible.

## More than one environment

Write one configuration file for each environment. Then run `bootstrap.sh` and `deploy.sh` with that file. For example:

| Configuration file | `GITHUB_REPO` | `GITHUB_BRANCH` | How it deploys |
| --- | --- | --- | --- |
| `gcp-prod.env` | `my-org/taskman` | `main` | A push to `main` |
| `gcp-stage.env` | `my-org/taskman` | `staging` | A push to `staging` |
| `gcp-test.env` | Empty | Empty | By hand |

By hand, you can deploy any number of environments. GitHub Actions has these limits:

- One branch deploys to one environment. A second file with the same `GITHUB_BRANCH` replaces the first one in GitHub.
- A branch other than `main` and `staging` also needs an entry under `branches` in [`deploy-gcp.yml`](../.github/workflows/deploy-gcp.yml).

We recommend a separate Google Cloud project for each environment: the environments then share nothing.

In one project, give each environment its own `SERVICE`, `UPGRADE_JOB`, `DB_NAME`, `DB_USER`, `SECRET_DB_PASSWORD`, `SECRET_GOOGLE_CLIENT`, `SERVER_SA` and `DEPLOYER_SA`. The environments can share one Cloud SQL instance. Each database user then has administrator rights on the databases of the other environments.

All environments and other applications in a project share [one app for Google sign-in](#turn-on-google-sign-in). Create one client for each environment, with the redirect URI of its server address.

In Cloud Run, the deployer service account of an environment can change only the service and the upgrade job of that environment. It can view all services and jobs in the project.

If you change `GITHUB_BRANCH` of an environment, run `bootstrap.sh` again. It stops and prints the command that removes the old branch from the deployer.

## Deploy from a cloud agent

An agent environment has no configuration file and often no Docker. Nobody has run these steps on a real project yet.

The environment needs:

1. **The configuration.** Set the values of your configuration file as environment variables with the same names. Without Docker, set `BUILD_WITH=cloud-build`. The agent then runs `deploy/gcp/deploy.sh -`.
2. **A Google Cloud sign-in.** Use the key of a deployer service account, as below. Keep the key only in the secret store of the platform, never in the repository or in a conversation.
3. **Network access.** Allow `*.googleapis.com`. With `BUILD_WITH=docker`, also allow `REGION-docker.pkg.dev`, Docker Hub and the Python Package Index (`pypi.org`, `files.pythonhosted.org`).
4. **Tools.** `gcloud` and `git`. With `BUILD_WITH=docker`, also Docker with buildx, and `python3`.

### Create the deployer service account

Run `bootstrap.sh` first: it creates the service and the upgrade job. Then do these steps once, as an Owner. Use one terminal for all commands: later commands use the variables of earlier ones. First load your configuration file: `source ~/.config/taskman/gcp.env`.

1. Create the service account and give it its roles. Skip the first command if `bootstrap.sh` created the account: it does so when `GITHUB_REPO` is set. The last two roles in the list are for `BUILD_WITH=cloud-build`.

   ```bash
   gcloud iam service-accounts create "$DEPLOYER_SA" --project "$PROJECT_ID" --display-name "Taskman deployer"
   ```

   ```bash
   deployer="serviceAccount:$DEPLOYER_SA@$PROJECT_ID.iam.gserviceaccount.com"
   gcloud run services add-iam-policy-binding "$SERVICE" --project "$PROJECT_ID" --region "$REGION" \
     --member "$deployer" --role roles/run.developer
   gcloud run jobs add-iam-policy-binding "$UPGRADE_JOB" --project "$PROJECT_ID" --region "$REGION" \
     --member "$deployer" --role roles/run.developer
   for role in roles/run.viewer roles/cloudsql.viewer roles/artifactregistry.writer roles/cloudbuild.builds.editor roles/viewer; do
     gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "$deployer" --role "$role" --condition None
   done
   gcloud iam service-accounts add-iam-policy-binding "$SERVER_SA@$PROJECT_ID.iam.gserviceaccount.com" \
     --project "$PROJECT_ID" --member "$deployer" --role roles/iam.serviceAccountUser
   ```

2. For `BUILD_WITH=cloud-build`, first do the setup in [Build without Docker](#build-without-docker), in the same terminal. Then let the deployer use the bucket:

   ```bash
   gcloud storage buckets add-iam-policy-binding "gs://${PROJECT_ID}_cloudbuild" --member "$deployer" --role roles/storage.admin
   gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "$deployer" --role roles/serviceusage.serviceUsageConsumer --condition None
   ```

   Let the deployer act as the account that runs the builds. Skip this command for the legacy account `PROJECT_NUMBER@cloudbuild.gserviceaccount.com`. For other accounts, `gcloud builds submit` fails on `iam.serviceAccounts.actAs` without it.

   ```bash
   gcloud iam service-accounts add-iam-policy-binding "${builder#serviceAccount:}" \
     --project "$PROJECT_ID" --member "$deployer" --role roles/iam.serviceAccountUser
   ```

3. Create a key. Save it as a secret of the environment, for example `TASKMAN_DEPLOYER_KEY`, then delete the file `~/taskman-deployer.json`. If an organization policy forbids keys, ask an organization administrator.

   ```bash
   gcloud iam service-accounts keys create "$HOME/taskman-deployer.json" \
     --iam-account "$DEPLOYER_SA@$PROJECT_ID.iam.gserviceaccount.com"
   ```

4. In the setup script of the environment, sign in with the key:

   ```bash
   printf '%s' "$TASKMAN_DEPLOYER_KEY" > "$HOME/taskman-deployer.json"
   gcloud auth activate-service-account --key-file "$HOME/taskman-deployer.json"
   ```

To stop an environment from deploying, delete its key. `gcloud iam service-accounts keys list` shows the keys of the account, and `gcloud iam service-accounts keys delete` deletes one.

## Operate the server

### Change a setting

Change your configuration file, then [deploy](#deploy). If GitHub Actions deploys, also [store the file in GitHub](#deploy-from-github-actions): otherwise the next push restores the old settings. A deployment replaces settings that a person changed in the Google Cloud console.

### Roll back

```bash
source ~/.config/taskman/gcp.env
gcloud run revisions list --service "$SERVICE" --project "$PROJECT_ID" --region "$REGION" --format 'table(metadata.name,status.imageDigest,metadata.creationTimestamp)'
```

```bash
deploy/gcp/deploy.sh ~/.config/taskman/gcp.env <image digest>
```

`<image digest>` is a value of the second column of the list. You can roll back only to a version with the same database schema: schema upgrades go forward only.

If GitHub Actions deploys, the next push to the branch deploys its newer version again.

### Replace the client secret

Store the new secret as in [Turn on Google sign-in](#turn-on-google-sign-in), then deploy. Then disable the old version:

```bash
gcloud secrets versions list "$SECRET_GOOGLE_CLIENT" --project "$PROJECT_ID"
```

```bash
gcloud secrets versions disable <old version> --secret "$SECRET_GOOGLE_CLIENT" --project "$PROJECT_ID"
```

### Create a token as an operator

Use this when Google sign-in is off, or in an emergency. Otherwise, an administrator (`ADMINS`) creates tokens on the page `<server address>/admin`.

You need [uv](https://docs.astral.sh/uv/) and the [Cloud SQL Auth Proxy version 2](https://github.com/GoogleCloudPlatform/cloud-sql-proxy). You also need the roles Cloud SQL Client and Secret Manager Secret Accessor; the Owner role has them. Run `gcloud auth application-default login` once: the proxy uses that sign-in.

Check out the commit of the deployed image: Taskman refuses a database with a different schema version. Then run:

```bash
source ~/.config/taskman/gcp.env
cloud-sql-proxy --port 15432 "$PROJECT_ID:$REGION:$SQL_INSTANCE" &
export TASKMAN_BACKEND=postgres
export TASKMAN_DATABASE_URL="postgresql://$DB_USER@127.0.0.1:15432/$DB_NAME"
export TASKMAN_DB_PASSWORD="$(gcloud secrets versions access latest --secret "$SECRET_DB_PASSWORD" --project "$PROJECT_ID")"
cd taskman
uv run --extra postgres taskmanctl token create --person "ada@example.com"
```

The last command prints the token once. To list or revoke the tokens of all people, use `uv run --extra postgres taskmanctl token list` or `token revoke ID` in the same way. When you are done:

```bash
cd ..
unset TASKMAN_BACKEND TASKMAN_DATABASE_URL TASKMAN_DB_PASSWORD
kill %1
```

Do not run `token create` as a Cloud Run job: Cloud Logging would keep the token.

### Read the logs of the schema upgrade

```bash
source ~/.config/taskman/gcp.env
gcloud logging read "resource.type=\"cloud_run_job\" AND resource.labels.job_name=\"$UPGRADE_JOB\"" --project "$PROJECT_ID" --limit 50 --format 'value(textPayload)'
```

## Known limits

- Taskman does not limit the rate of requests to the sign-in pages `/auth/web` and `/auth/cli`.
- Cloud SQL gives the Taskman database user administrator rights on the whole instance. Consider this before you share the instance with other applications.

## Other clouds

The same image runs on another platform that gives:

- One container with environment variables.
- Secrets as files or as environment variables.
- PostgreSQL 16, through a connection URL or a unix socket.
- A one-time task that runs `taskmanctl db upgrade` before a new image serves traffic.
- HTTPS in front of the server.

Amazon Web Services (AWS) has no scripts yet. These are the equivalent services. The maintainers have not tested them.

| Google Cloud | AWS |
| --- | --- |
| Artifact Registry | Elastic Container Registry (ECR) |
| Cloud Run service | Elastic Container Service (ECS) on Fargate |
| HTTPS address of the Cloud Run service | Application Load Balancer with an AWS Certificate Manager certificate |
| Cloud SQL for PostgreSQL | Relational Database Service (RDS) for PostgreSQL |
| Secret Manager | AWS Secrets Manager |
| Cloud Run job for `db upgrade` | ECS task that `aws ecs run-task` starts |

On AWS, set `TASKMAN_DATABASE_URL` without the password, for example `postgresql://taskman@<RDS endpoint>:5432/taskman`. ECS gives a secret to the container as an environment variable, so put the password in `TASKMAN_DB_PASSWORD`.
