# Taskman operations runbook

This runbook is for the person who runs a Taskman server for other people. It shows how to set up the server, deploy it, give people access, and correct failures.

Choose where to run the server:

- [Google Cloud](#google-cloud): recommended for a shared server.
- [Local server](#local-server): Docker on one computer, for one person.
- [By hand](#run-the-server-by-hand): without Docker or the scripts, for example to try SQLite.
- [Other platforms](#other-platforms): a container platform such as Amazon Web Services (AWS).

[Server settings](#server-settings) lists the settings for all of them.

A Taskman server has three parts:

| Part | What it does |
| --- | --- |
| Server | One container. It serves the workspace UI (user interface) and the API (application programming interface). |
| Database | PostgreSQL 16. It holds all data. |
| Schema upgrade | A task that runs `taskmanctl db upgrade` before a new version starts. |

## Google Cloud

Two scripts set up and deploy the Taskman server in your Google Cloud project:

1. [`bootstrap.sh`](../deploy/gcp/bootstrap.sh) creates the infrastructure. Run it once.
2. [`deploy.sh`](../deploy/gcp/deploy.sh) builds and deploys Taskman. Run it for each new version, by hand or from [GitHub Actions](#deploy-from-github-actions).

People and agents then use the server with a Taskman token. They need no Google Cloud account.

### Before you start

**Not tested on a real project:** the build with Cloud Build and the steps for a cloud agent.

You need:

- A Google Cloud project with billing, and the Owner role on it.
- The Google Cloud command-line interface (`gcloud`), signed in: `gcloud auth login`. The sign-in expires. The scripts then stop and ask you to run this command again.
- Docker with buildx, and `python3`. Without Docker, see [Build without Docker](#build-without-docker).
- A clone of this repository. Run all commands from its root folder.

### Write the configuration file

```bash
mkdir -p ~/.config/taskman
cp -n deploy/gcp/example.env ~/.config/taskman/gcp.env
```

The option `-n` keeps an existing file. If your file comes from an older version, add the settings that it does not have. This command shows the differences: `diff deploy/gcp/example.env ~/.config/taskman/gcp.env`.

Set `PROJECT_ID`, `PROJECT_NUMBER`, `REGION` and `ADMINS`. The other settings have defaults, and the comments in the file explain each one.

These settings stay empty at first:

- `GOOGLE_CLIENT_ID`, `ALLOWED_DOMAINS` and `ALLOWED_EMAILS`. You set them when you [turn on Google sign-in](#turn-on-google-sign-in), after the first deployment.
- `PUBLIC_URL`. Set it only if you use your own domain.

The file holds no passwords: they are in Secret Manager. Keep a backup of the file, and do not commit it to a public repository.

One file describes one environment. For production and staging, for example, write two files: see [More than one environment](#more-than-one-environment).

### Create the infrastructure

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
| Cloud Run job | The upgrade job. It upgrades the database schema. Only a deployment runs it. |

With `GITHUB_REPO` set, the script also creates the deployer service account and the sign-in rule for [GitHub Actions](#deploy-from-github-actions).

At the end, the script prints the server address. Use only this address: a saved login works for one exact address. The Google Cloud console can show a second one.

You can run the script again: it creates only what is missing, and it never replaces a password. If it stops, it prints the reason. Four reasons need a decision:

| Reason | What to do |
| --- | --- |
| The database or the user exists, but the password secret is empty | Another application uses the name. Set other `DB_NAME` and `DB_USER` values. |
| An organization policy blocked the public service | Ask an organization administrator to allow it. The message names the policy. |
| The GitHub provider admits another repository or branch | If your repository must deploy instead, run the command that the script prints. Then run the script again. |
| The deployer service account already accepts another GitHub environment | For a separate environment, set another `DEPLOYER_SA`. If you changed `GITHUB_BRANCH`, run the command that the script prints. Then run the script again. |

### Deploy

```bash
deploy/gcp/deploy.sh ~/.config/taskman/gcp.env
```

The script deploys the current commit. It stops if the checkout has changes or untracked files. Deploy only a commit that passed its checks on GitHub. The script builds the image, upgrades the database schema, then starts the new version.

If a step fails, the previous version stays in place. If the failure comes after the schema upgrade, correct the error and deploy again immediately. The previous version cannot start new instances on the new schema.

Then [check the server](#check-the-server).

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

### Turn on Google sign-in

With Google sign-in, people log in with a Google account, in the browser and in the CLI (command-line interface). The messages of the server call it "browser login". Without it, an operator [creates one token](#create-a-token-as-an-operator) for the first administrator. That administrator issues all other tokens.

Google has no command that creates the app and the client, so you do this part in the Google Cloud console.

1. Create the app. Open [Google Auth Platform](https://console.cloud.google.com/auth/overview), select your project, and click **Get started**. If the page has no **Get started**, the app exists: create the client.

   - **Name.** A project has one app. All applications in the project share its name and its audience. If the project has other applications, choose a name that covers them all, for example your company name.
   - **Audience.** Select **Internal** if all people are in one Google Workspace organization. Otherwise, select **External**. You do not need to add test users, because Taskman asks Google only for the email address.

2. Create the client. Click **Clients**, then **Create client**, and select **Web application**.

   - **Name.** Name the client after this environment, for example `Taskman` for production and `Taskman Staging` for staging. Only administrators see this name.
   - **Use this client for an AI-powered agent.** Leave this checkbox empty: people use this client, and agents use a Taskman token.
   - **Authorized redirect URI** (web address). Add `<server address>/auth/callback`.

   Click **Create**, and keep the window open: Google shows the client secret only once.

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

If a sign-in fails, see [Google sign-in fails](#google-sign-in-fails).

### Deploy from GitHub Actions

GitHub Actions runs the same `deploy.sh`. A push to a branch deploys with the configuration file of that branch. No branch deploys until you set it up.

You need the Admin role on the GitHub repository and the GitHub CLI (`gh`).

1. In your configuration file, set `GITHUB_REPO` and `GITHUB_BRANCH`. The examples in this section use the branch `main`. Keep `BUILD_WITH=docker`.
2. Run `bootstrap.sh` again. It gives the GitHub repository permission to deploy, without a key.
3. Run the `gh` commands that the script prints. They store the configuration in GitHub and turn on the deployment.
4. Start the first deployment: `gh workflow run deploy-gcp.yml --ref main`. That branch and the default branch of the repository must contain the workflow file `deploy-gcp.yml`.

After each change of the configuration file, store it in GitHub again:

```bash
gh secret set TASKMAN_GCP_CONFIG --env taskman-main < ~/.config/taskman/gcp.env
```

The repository variable `TASKMAN_DEPLOY_BRANCHES` lists the branches that deploy, with commas and without spaces, for example `main,staging`. To stop one branch, set the list without it: `gh variable set TASKMAN_DEPLOY_BRANCHES --body staging`. To stop all branches, run `gh variable delete TASKMAN_DEPLOY_BRANCHES`.

The workflow does not run the tests. Protect each branch that deploys, so that each change passes the pull request checks first.

The logs of a public repository are public. The workflow shows these values as `***`: the project ID and number, `PUBLIC_URL`, `SQL_INSTANCE`, `GOOGLE_CLIENT_ID`, `ALLOWED_DOMAINS`, `ALLOWED_EMAILS` and `ADMINS`. Other names, for example of the region and the service, stay visible.

### More than one environment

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

In one project, give each environment its own `SERVICE`, `UPGRADE_JOB`, `DB_NAME`, `DB_USER`, `SECRET_DB_PASSWORD`, `SECRET_GOOGLE_CLIENT`, `SERVER_SA` and `DEPLOYER_SA`. The environments can share one Cloud SQL instance. Each database user then has administrator rights on the databases of the other environments. The same is true for other applications on that instance.

For Google sign-in, all environments in a project share [one app](#turn-on-google-sign-in). Create one client for each environment, with the redirect URI of its server address.

In Cloud Run, the deployer service account of an environment can change only the service and the upgrade job of that environment. It can view all services and jobs in the project.

If you change `GITHUB_BRANCH` of an environment, run `bootstrap.sh` again. It stops and prints the command that removes the old branch from the deployer service account. Run that command, then run `bootstrap.sh` again. At the end, the script prints the `gh` commands for the new branch: run them too.

### Deploy from a cloud agent

An agent environment has no configuration file, and it can be without Docker.

The environment needs:

1. **The configuration.** Set the values of your configuration file as environment variables with the same names. Without Docker, set `BUILD_WITH=cloud-build`. The agent then runs `deploy/gcp/deploy.sh -`.
2. **A Google Cloud sign-in.** Use the key of a deployer service account, as below. Keep the key only in the secret store of the platform, never in the repository or in a conversation.
3. **Network access.** Allow `*.googleapis.com`. With `BUILD_WITH=docker`, also allow `REGION-docker.pkg.dev`, Docker Hub and the Python Package Index (`pypi.org`, `files.pythonhosted.org`).
4. **Tools.** `gcloud` and `git`. With `BUILD_WITH=docker`, also Docker with buildx, and `python3`.

First run [`bootstrap.sh`](#create-the-infrastructure): it creates the service and the upgrade job. Then create the deployer service account once, as an Owner. Use one terminal for all commands: later commands use the variables of earlier ones. First load your configuration file: `source ~/.config/taskman/gcp.env`.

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

To stop an environment from deploying, delete its key. The first command lists the keys of the account:

```bash
source ~/.config/taskman/gcp.env
gcloud iam service-accounts keys list --iam-account "$DEPLOYER_SA@$PROJECT_ID.iam.gserviceaccount.com"
```

```bash
gcloud iam service-accounts keys delete <key ID> --iam-account "$DEPLOYER_SA@$PROJECT_ID.iam.gserviceaccount.com"
```

## Give people access

### Connect a person

- **With Google sign-in:** add the person to `ALLOWED_EMAILS` or their organization to `ALLOWED_DOMAINS`, as in [Change a setting](#change-a-setting).
- **Without Google sign-in:** an administrator issues a token on the Admin page.

Then send the person the server address and the link to [Log in to a shared server](user-guide.md#log-in-to-a-shared-server).

### Manage the tokens of all people

An administrator sees, issues and revokes the tokens of all people. `ADMINS` in the configuration file names the administrators, separated by commas. For Google sign-in, the name is the email address. Upper and lower case are the same. To change the list, see [Change a setting](#change-a-setting).

- **UI:** open `<server address>/admin`, or select your name in the sidebar, then **Admin**. **Issue token** creates a personal access token for a person. **Revoke** stops a token.
- **CLI:**

  ```bash
  taskman auth token list --all
  taskman auth token create ci --person ada@example.com
  taskman auth token revoke 7 --any-person
  ```

A token that an administrator issues ends after 90 days. A new person name adds the person. The name cannot contain ` for ` or start with `for `. If an older token has such a name, the server refuses it: issue a token with another name.

### Remove a person

1. Remove the person from `ALLOWED_EMAILS` and `ADMINS`, as in [Change a setting](#change-a-setting). For a person of an allowed domain, remove their account from your Google Workspace organization.
2. Revoke each token of the person on the Admin page. A change of the sign-in lists does not stop existing tokens.

### Create a token as an operator

Use this for the first administrator when Google sign-in is off, or when no administrator can log in. For an administrator, use a name from `ADMINS`.

You need [uv](https://docs.astral.sh/uv/) and the [Cloud SQL Auth Proxy version 2](https://github.com/GoogleCloudPlatform/cloud-sql-proxy). You also need the roles Cloud SQL Client and Secret Manager Secret Accessor; the Owner role has them. Run `gcloud auth application-default login` once: the proxy uses that sign-in.

Check out the commit of the deployed image: Taskman refuses a database with a different schema version. In Artifact Registry, the tag of the image is that commit. Then run:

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

With Google sign-in on, the browser accepts no pasted token. Use this token in the CLI: `taskman auth login --with-token`.

Do not run `token create` as a Cloud Run job: Cloud Logging would keep the token.

## Operate the server

### Check the server

Open `<server address>/readyz`. The answer is `{"ok":true}` when the server reaches its database, and status 503 when it does not.

Do not use `/healthz` on Google Cloud: Google answers that path itself. On other platforms, `/healthz` shows only that the process runs.

Cloud Run reads `/readyz` every 30 seconds. It replaces an instance after 3 failures in a row. Taskman sends no alerts: set up an uptime check on `/readyz` in your monitoring tool.

### Deploy a new version

If GitHub Actions deploys, merge the change into the branch that deploys. By hand:

1. Check out the commit that you want to run.
2. [Deploy](#deploy) it. The deployment also upgrades the database schema.
3. [Check the server](#check-the-server).

A new version can need a new CLI. Tell people to [update Taskman](user-guide.md#update-taskman).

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

Store the new secret as in [Turn on Google sign-in](#turn-on-google-sign-in), then deploy. Then disable the old version. In a new terminal, first run `source ~/.config/taskman/gcp.env`.

```bash
gcloud secrets versions list "$SECRET_GOOGLE_CLIENT" --project "$PROJECT_ID"
```

```bash
gcloud secrets versions disable <old version> --secret "$SECRET_GOOGLE_CLIENT" --project "$PROJECT_ID"
```

### Read the logs

The log of the server is in the Google Cloud console: open Cloud Run, select the service, then **Logs**. It has one line for each request and no token values.

Before the line of a request with status 500 or 503, the log gives the cause:

- **500:** one line with the type of the error, then a traceback, which shows where the server failed. The line has the error message only when the database cannot be used. Other messages can hold private data.
- **503 from `/readyz`:** one line with the database error.

Search for `failed with` to find these lines.

This command prints the log of the schema upgrade:

```bash
source ~/.config/taskman/gcp.env
gcloud logging read "resource.type=\"cloud_run_job\" AND resource.labels.job_name=\"$UPGRADE_JOB\"" --project "$PROJECT_ID" --limit 50 --format 'value(textPayload)'
```

### Back up and recover

| What | State |
| --- | --- |
| Daily backup of Cloud SQL | `bootstrap.sh` turns it on for a new instance, at 02:00 UTC (Coordinated Universal Time). It does not change an existing instance. |
| Number of backups that Google keeps | The default of Cloud SQL. The script does not set it. |
| Recovery to a point in time | The script does not turn it on. |
| Restore procedure | Taskman has no tested procedure. Google describes [how to restore an instance](https://docs.cloud.google.com/sql/docs/postgres/backup-recovery/restoring). |
| Backup command of Taskman | None exists, for any database. |

Test a restore before you depend on the backups. A restore returns the whole instance to the time of the backup, with all its databases.

## Correct a failure

These steps are for Google Cloud. For your own computer, see [Local server](#local-server).

### `/readyz` gives 503

The server runs, but the database does not answer. [The log](#read-the-logs) gives the database error.

1. In the Google Cloud console, check that the Cloud SQL instance runs.
2. If it runs, wait 3 minutes. The server connects again by itself, and Cloud Run replaces an instance that stays in this state.

### The server does not answer

The server did not start. [Read the log](#read-the-logs) of the service: it gives the reason. If the reason is the schema, see [The database schema does not match](#the-database-schema-does-not-match).

### A deployment fails

| Message or step | What to do |
| --- | --- |
| "The Google Cloud sign-in is missing or expired" | Run `gcloud auth login`, then deploy again. |
| "The checkout … has uncommitted changes" | Stash or remove the changes and the untracked files, then deploy again. Commit them only if they belong to the version that you deploy. |
| "Set … in …" | Set the named settings in the configuration file. |
| The schema upgrade fails | Read [its log](#read-the-logs). The previous version stays in place. |
| The new version does not start | Read the log of the service. The schema is already new, so correct the error and deploy immediately. |

### Google sign-in fails

| Code or message on the page | What to do |
| --- | --- |
| `invalid_client` | The client ID or the client secret is wrong. Correct it, then deploy. |
| `redirect_uri_mismatch` | The redirect URI of the client is not `<server address>/auth/callback`. Correct it. Google can take 5 minutes to a few hours to apply the change. |
| `invalid_grant` | The sign-in expired. Start again. |
| `org_internal` | The audience is **Internal**, and the account is not in your organization. Use another account, or change the audience to **External**. |
| "… may not use this Taskman server" | [Connect the person](#connect-a-person). For `ALLOWED_DOMAINS`, the Google Workspace organization must manage the account. An address in the domain is not enough. |

### A token is in the wrong hands

A stolen token can create other tokens for the same person. A token of an administrator can create tokens for all people.

1. On the Admin page, revoke all active tokens of the person, also the browser sessions and the machine logins. The next request with each one fails.
2. If the person is an administrator, check the tokens and the names of all people. Revoke the tokens that you do not know.
3. Compare **Created** and **Last used** to find when the misuse started.
4. Read the history of the items that changed after that time: `taskman task show KEY --history`.
5. Give the person a new token, or ask them to log in again.

### The database schema does not match

The error says that the schema is older, newer or incomplete. The server and the schema come from different versions of Taskman. Deploy the newest version: the deployment upgrades an older schema. No command makes a schema older.

## Server settings

`deploy.sh` and `taskmanctl init` set these variables for you. Set them yourself only when you [run the server by hand](#run-the-server-by-hand) or on another platform.

| Variable | Meaning |
| --- | --- |
| `TASKMAN_BACKEND` | `sqlite` (default) or `postgres`. |
| `TASKMAN_DATABASE_URL` | For SQLite: `sqlite:///absolute/path.db` or `sqlite://~/path.db`. The default is `~/.local/share/taskman/taskman.db`. For Postgres: `postgresql://user@host:port/dbname`. |
| `TASKMAN_DB_SOCKET`, `TASKMAN_DB_NAME`, `TASKMAN_DB_USER` | The unix socket folder, the database and the user, instead of a Postgres URL. Set all three. |
| `TASKMAN_DB_PASSWORD` or `TASKMAN_DB_PASSWORD_FILE` | The Postgres password, or a file that holds it. Do not set both. |
| `TASKMAN_ADMINS` | The names of the administrators, separated by commas. |
| `TASKMAN_PUBLIC_URL` | The address that people open, for example `https://taskman.example.com`. Google sign-in needs it, and so does a server behind an HTTPS proxy. |
| `TASKMAN_GOOGLE_CLIENT_ID` | The ID of the Google client. Without it, Google sign-in is off. |
| `TASKMAN_GOOGLE_CLIENT_SECRET` or `TASKMAN_GOOGLE_CLIENT_SECRET_FILE` | The secret of the Google client, or a file that holds it. Do not set both. |
| `TASKMAN_ALLOWED_EMAILS` | The email addresses that can sign in, separated by commas. Google sign-in needs this list, `TASKMAN_ALLOWED_DOMAINS` or both. |
| `TASKMAN_ALLOWED_DOMAINS` | Google Workspace domains, separated by commas. Each member of these organizations can sign in. |
| `PORT` | The port of the server. The default is 8080. |

`taskmanctl` also reads these variables from a `.env` file at the root of the current git repository. An environment variable wins over the file. Keep that file out of git: Taskman ignores a `.env` file that git tracks.

## Local server

`taskmanctl init` runs the server on your computer with Docker Compose. Only this computer can reach it.

```bash
taskmanctl status
taskmanctl logs --follow
taskmanctl stop
taskmanctl start
taskmanctl restart
```

`stop` keeps the data. `start --port 8081` changes the port. `start` does not upgrade the schema: `taskmanctl init` does. The server starts again when Docker starts, except after `stop`.

The files are in `~/.local/share/taskman/server/`:

| File | Content |
| --- | --- |
| `compose.yaml` | The Docker Compose services. `init` replaces this file. |
| `.env` | The source of the image, the port and `TASKMAN_ADMINS`. |
| `secrets/db_password` | The database password. Without it, you cannot open the database. |

The work items are in the Docker volume `taskman_db-data`. Taskman has no command to back it up.

To manage tokens, use `taskman auth token`. `taskmanctl token` cannot open the database in Docker.

If the server does not start, read `taskmanctl logs`. For the logs of the database and the schema upgrade, run `docker compose logs db upgrade` in the folder of these files. The [user guide](user-guide.md#troubleshooting) explains the errors of `taskmanctl init`.

## Run the server by hand

Do this on a platform without the scripts, or to try the server with SQLite.

1. Install the CLI. For Postgres, include its driver:

   ```bash
   uv tool install 'taskman[postgres] @ git+https://github.com/vkroz/taskman.git@main#subdirectory=taskman'
   ```

2. Set the [server settings](#server-settings) as environment variables.
3. Create the schema, create a first token and start the server:

   ```bash
   taskmanctl db upgrade
   taskmanctl token create --person "ada@example.com"
   taskmanctl serve
   ```

The server listens on `127.0.0.1`. With `--host 0.0.0.0`, other computers can reach it. The CLI refuses a plain `http` address of another computer, so put an HTTPS proxy in front of the server. Set `TASKMAN_PUBLIC_URL` to the `https` address. The proxy must pass the original `Host` header. Otherwise, the UI can refuse sign-ins and changes.

For a new version, stop the server, install the CLI again, run `taskmanctl db upgrade`, then start the server.

## Other platforms

The container image runs on each platform that gives:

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

## Known limits

- Taskman does not limit the rate of requests to the sign-in pages `/auth/web` and `/auth/cli`.
- Each person with a token can read and change all projects.
- Cloud SQL gives the Taskman database user administrator rights on the whole instance.
