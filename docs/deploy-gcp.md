# Run the Taskman server on Google Cloud

[`deploy/gcp/deploy.sh`](../deploy/gcp/deploy.sh) deploys the Taskman server to one Google Cloud project. An operator runs it by hand, or [GitHub Actions](#deploy-from-github-actions) runs it on each push to `main`. [ADR (Architecture Decision Record) 0001](adrs/0001-deploy-the-server-to-google-cloud.md) gives the design. [ADR 0002](adrs/0002-keep-deployment-configuration-out-of-the-repository.md) keeps the names of your project out of this public repository. [ADR 0003](adrs/0003-deploy-from-github-actions-and-by-hand.md) gives the deployment from GitHub Actions. Agents and people use the `taskman` command-line interface (CLI) with a Taskman token. They need no Google Cloud credentials. Only an environment that deploys needs them, as [Deploy from a development environment](#deploy-from-a-development-environment) shows.

## The configuration file

One file names every resource of your environment: the project, the region, the database, the service account, the service, and the settings of browser login. [`deploy/gcp/example.env`](../deploy/gcp/example.env) is the template, and its comments describe each value. The file holds names and addresses, never passwords: the passwords are in Secret Manager.

1. Copy the template to a location outside version control, for example `~/.config/taskman/gcp.env`. Git ignores `deploy/*/*.env` except the template, so a copy in `deploy/gcp/` also stays local.
2. Set the values of your project. Keep `PUBLIC_URL` empty until the setup prints the service address.

This document calls the copy "your configuration file". The commands below read its values as shell variables, for example `$PROJECT_ID`. `bootstrap.sh` and `deploy.sh` take its path as their first argument.

The logs of GitHub Actions in a public repository are public, and `gcloud` prints the project ID and the service address. Deploy from there only with the workflow of this repository, which masks these values.

## Choose a setup path

A project owner sets up the project one time, before the first deployment. Two paths create the same Google Cloud resources:

- **The steps of [Set up the environment once](#set-up-the-environment-once).** The maintainers did these steps on a real project on Nov 14 and 15, 2026. Use this path.
- **The script [`bootstrap.sh`](#set-up-with-bootstrapsh).** It does the Google Cloud steps in one run. Nobody has run it against a real project yet.

## How a deployment runs

Run `deploy.sh` from the root of a clean checkout of the commit to deploy, usually `staging`. You need `gcloud`, signed in with the roles Cloud Run Developer, Cloud SQL Viewer, Artifact Registry Writer, and Service Account User on the server service account; the Owner role has them. You also need Docker with buildx, and `python3`. Without Docker, set `BUILD_WITH=cloud-build`: Cloud Build builds the image in the project.

```bash
git switch staging && git pull
deploy/gcp/deploy.sh ~/.config/taskman/gcp.env
```

The script:

1. Checks the settings of browser login in your configuration file. It stops before any change when they are incomplete.
2. Stops when the checkout has uncommitted changes: the image tag names one commit.
3. Builds the image of [`taskman/Dockerfile`](../taskman/Dockerfile) for `linux/amd64`, also on an arm64 Mac, and pushes it to `REGION-docker.pkg.dev/PROJECT_ID/REPOSITORY/IMAGE_NAME`, tagged with the commit.
4. Updates the Cloud Run job `UPGRADE_JOB` with the image digest and runs it: `taskmanctl db upgrade`. The script waits for it.
5. Deploys the Cloud Run service `SERVICE` with the same digest.

A failure at any step stops the deployment. A failed build changes nothing in Google Cloud. A failed schema upgrade leaves the new image on the job only: the service keeps its previous image. The server listens only after it connects to the database and finds the current schema. Thus `gcloud run deploy` fails when the new revision cannot start, and the previous revision continues to serve.

Pull requests to this repository run the checks of [`ci.yml`](../.github/workflows/ci.yml). Deploy a commit only after its checks pass.

The service runs `taskmanctl serve` on port 8080, with 1 CPU (central processing unit), 512 MiB (mebibytes) of memory, 0 to 3 instances and a request timeout of 120 seconds. Each instance keeps one database connection. When the connection breaks, for example after a Cloud SQL restart, the next call opens a new connection. A connection that drops with no signal is found within 5 seconds. The first `/readyz` after such a drop can fail one probe. `/readyz` answers 503 only while the database is away. A liveness probe calls `/readyz` every 30 seconds, and after 3 failures Cloud Run replaces the instance.

## Deploy from GitHub Actions

The workflow [`deploy-gcp.yml`](../.github/workflows/deploy-gcp.yml) runs `deploy.sh` on each push to `main`, and when a person starts it on `main` in the **Actions** tab. It signs in to Google Cloud without a key. It is off until you set it up. Nobody has run it against a real project yet.

You need the Owner role on the project, the Admin role on the repository, and the GitHub CLI `gh`. Keep `BUILD_WITH=docker`: the runner of GitHub has Docker.

1. In your configuration file, set `GITHUB_REPO` to the repository, for example `my-org/taskman`.
2. Run [`bootstrap.sh`](#set-up-with-bootstrapsh), also when the project is already set up. It creates the service account `DEPLOYER_SA` and a Workload Identity Federation pool, `taskman-github`. The pool accepts only `GITHUB_REPO` on `main`.
3. Set `PROJECT_NUMBER` and `PUBLIC_URL` in your configuration file to the values that the script prints.
4. Run the four `gh` commands that the script prints. They create the GitHub environment `gcp`, limit it to the branch `main`, store your configuration file as its secret `DEPLOY_CONFIG`, and set the repository variable `DEPLOY_GCP` to `true`.
5. Start the workflow: `gh workflow run deploy-gcp.yml --ref main`.

   Result: the log of the step **Deploy** ends with `Deployed …`. The log shows `***` in place of the project ID and the service address.

After each change of your configuration file, run the `gh secret set` command again. To turn the workflow off, run `gh variable set DEPLOY_GCP --body false`.

The workflow does not run the tests again: `ci.yml` ran them on the pull request. Protect `main`, so that each change needs a pull request. To roll back, use `deploy.sh` with an image by hand, as [Roll back](#roll-back) shows.

## Deploy from a development environment

A development environment can deploy, for example the cloud environment of an agent that runs an integration test. A project owner sets it up one time. Nobody has run these steps against a real project yet.

The environment needs:

1. **The configuration.** Set the values of your configuration file as environment variables with the same names, in the settings of the environment. Set `BUILD_WITH=cloud-build` when the environment has no Docker. Give `-` in place of the file: `deploy/gcp/deploy.sh -`. The values are names and addresses, not passwords. Keep the master copy where your team keeps such values, for example a password manager.
2. **A Google Cloud sign-in for `gcloud`.** Use the key of a deployer service account, as below. The key is a secret: keep it only in the secret store of the platform, never in the repository or in a conversation.
3. **Network access.** Allow `*.googleapis.com`. With `BUILD_WITH=docker`, also allow `REGION-docker.pkg.dev`.
4. **Tools.** `gcloud` and `git`. With `BUILD_WITH=docker`, also Docker with buildx, and `python3`.

### Create the deployer service account

Do these steps one time, as an Owner, with the values of your configuration file as shell variables.

1. Create the service account and give it the roles of a deployment. If `bootstrap.sh` created `taskman-deployer` for GitHub Actions, skip the first command. Cloud Build Editor and Viewer are for `BUILD_WITH=cloud-build`: they let the deployer start a build and follow its log.

   ```bash
   gcloud iam service-accounts create taskman-deployer --project "$PROJECT_ID" --display-name "Taskman deployer"
   deployer="serviceAccount:taskman-deployer@$PROJECT_ID.iam.gserviceaccount.com"
   for role in roles/run.developer roles/cloudsql.viewer roles/artifactregistry.writer roles/cloudbuild.builds.editor roles/viewer; do
     gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "$deployer" --role "$role" --condition None
   done
   gcloud iam service-accounts add-iam-policy-binding "$SERVER_SA@$PROJECT_ID.iam.gserviceaccount.com" \
     --project "$PROJECT_ID" --member "$deployer" --role roles/iam.serviceAccountUser
   ```

2. For `BUILD_WITH=cloud-build`: turn on Cloud Build, and create the bucket to which `gcloud builds submit` uploads the files of the commit. Let the deployer use the bucket. Then let the Cloud Build service account read the uploaded files, push the image and write the log. The `get-default-service-account` command prints that service account. When it is a service account of the project, such as the Compute Engine default service account of a new project, the deployer must also act as it: `gcloud builds submit` fails on `iam.serviceAccounts.actAs` without that binding. The last command gives it on that account only. A project on the legacy Cloud Build service account, `PROJECT_NUMBER@cloudbuild.gserviceaccount.com`, does not need it: skip the last command.

   ```bash
   gcloud services enable cloudbuild.googleapis.com --project "$PROJECT_ID"
   gcloud storage buckets create "gs://${PROJECT_ID}_cloudbuild" --project "$PROJECT_ID" --location US
   gcloud storage buckets add-iam-policy-binding "gs://${PROJECT_ID}_cloudbuild" --member "$deployer" --role roles/storage.admin
   gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "$deployer" --role roles/serviceusage.serviceUsageConsumer --condition None
   gcloud builds get-default-service-account --project "$PROJECT_ID"
   builder="serviceAccount:<the account that the last command printed>"
   for role in roles/storage.objectViewer roles/artifactregistry.writer roles/logging.logWriter; do
     gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "$builder" --role "$role" --condition None
   done
   gcloud iam service-accounts add-iam-policy-binding "${builder#serviceAccount:}" \
     --project "$PROJECT_ID" --member "$deployer" --role roles/iam.serviceAccountUser
   ```

3. Create a key and save it as a secret of the environment, for example `TASKMAN_DEPLOYER_KEY`. Then delete the local file. An organization policy can forbid keys. If the command fails with such a policy, ask an organization administrator.

   ```bash
   gcloud iam service-accounts keys create taskman-deployer.json \
     --iam-account "taskman-deployer@$PROJECT_ID.iam.gserviceaccount.com"
   ```

4. In the setup script of the environment, sign in with the key:

   ```bash
   printf '%s' "$TASKMAN_DEPLOYER_KEY" > "$HOME/taskman-deployer.json"
   gcloud auth activate-service-account --key-file "$HOME/taskman-deployer.json"
   ```

To stop an environment from deploying, delete its key: `gcloud iam service-accounts keys list` shows the keys of the account, and `gcloud iam service-accounts keys delete` deletes one.

## Set up the environment once

You need the Owner role on the project, your configuration file, and a computer with a browser. Do the steps in this order. Paste each command alone, and wait until it stops.

The steps reuse a resource that already exists in the project: the Cloud SQL instance and the Artifact Registry repository. Each of these steps checks the resource first and creates it only when it is missing.

### Google Cloud (Cloud Shell)

Cloud Shell is a terminal in the Google Cloud console. It has `gcloud` and `python3`. The role commands change IAM (Identity and Access Management) policies.

1. Open Cloud Shell. Open https://console.cloud.google.com/, select your project, and click the Cloud Shell icon (`>_`) at the top right. If Cloud Shell asks you to authorize `gcloud`, click **Authorize**.

   Result: a terminal opens at the bottom of the page.

2. Load your configuration file. In Cloud Shell, click **More** (⋮), then **Upload**, and upload the file. Then read its values into the shell. Replace `gcp.env` with the name of the file.

   ```bash
   source ~/gcp.env && echo "$PROJECT_ID $REGION"
   ```

   Output: your project ID and region. If you open a new Cloud Shell tab, run this command again.

3. Select the project for the next commands.

   ```bash
   gcloud config set project "$PROJECT_ID"
   ```

   Output: `Updated property [core/project].`

4. Turn on the APIs (application programming interfaces) that Taskman uses. This takes up to 1 minute.

   ```bash
   gcloud services enable run.googleapis.com sqladmin.googleapis.com secretmanager.googleapis.com artifactregistry.googleapis.com iam.googleapis.com cloudresourcemanager.googleapis.com
   ```

   Output: `Operation "operations/…" finished successfully.`

5. Check the Cloud SQL instance.

   ```bash
   gcloud sql instances describe "$SQL_INSTANCE" --format 'value(databaseVersion,state)'
   ```

   Output: `POSTGRES_16 RUNNABLE`. If the output has `NOT_FOUND` or "does not exist", create the instance. This takes several minutes. The instance has no authorized networks: Cloud Run connects through the Cloud SQL connector, which encrypts every connection.

   ```bash
   gcloud sql instances create "$SQL_INSTANCE" --database-version POSTGRES_16 --edition ENTERPRISE --tier "$SQL_TIER" --region "$REGION" --storage-auto-increase --backup-start-time 02:00 --ssl-mode ENCRYPTED_ONLY
   ```

6. Check that no database has the name `DB_NAME`.

   ```bash
   gcloud sql databases list --instance "$SQL_INSTANCE"
   ```

   Output: the databases of the instance. If the list has `DB_NAME`, stop: the name belongs to another application. Choose another `DB_NAME` in your configuration file, and load the file again.

7. Check that no user has the name `DB_USER`.

   ```bash
   gcloud sql users list --instance "$SQL_INSTANCE"
   ```

   Output: the users of the instance. If the list has `DB_USER`, stop, and choose another `DB_USER`.

8. Check that the two secret names are free.

   ```bash
   gcloud secrets list
   ```

   Output: the secrets of the project. If the list has `SECRET_DB_PASSWORD` or `SECRET_GOOGLE_CLIENT`, stop, and choose other names.

9. Create the server service account, which runs the schema job and the service.

   ```bash
   gcloud iam service-accounts create "$SERVER_SA" --display-name "Taskman server"
   ```

   Output: `Created service account [taskman-server].`, with the name of `SERVER_SA`.

10. Check the image repository.

    ```bash
    gcloud artifacts repositories describe "$REPOSITORY" --location "$REGION"
    ```

    Output: the details of the repository, with `format: DOCKER`. If the output has `NOT_FOUND`, create it:

    ```bash
    gcloud artifacts repositories create "$REPOSITORY" --location "$REGION" --repository-format docker --description "Taskman images"
    ```

11. Create the database password secret with a random password. The password does not show.

    ```bash
    python3 -c 'import secrets; print(secrets.token_urlsafe(32), end="")' | gcloud secrets create "$SECRET_DB_PASSWORD" --replication-policy automatic --data-file -
    ```

    Output: `Created version [1] of the secret [taskman-db-password].`, with the name of `SECRET_DB_PASSWORD`.

12. Create the database. This takes up to 1 minute.

    ```bash
    gcloud sql databases create "$DB_NAME" --instance "$SQL_INSTANCE"
    ```

    Output: `Created database [taskman].`, with the name of `DB_NAME`.

13. Create the user with the password of the secret. `CLOUDSDK_CORE_DISABLE_FILE_LOGGING=1` keeps the password out of the log files of `gcloud`, as in `bootstrap.sh`. This takes up to 1 minute.

    ```bash
    CLOUDSDK_CORE_DISABLE_FILE_LOGGING=1 gcloud sql users create "$DB_USER" --instance "$SQL_INSTANCE" --password="$(gcloud secrets versions access latest --secret "$SECRET_DB_PASSWORD")"
    ```

    Output: `Created user [taskman].`, with the name of `DB_USER`.

    Cloud SQL gives the user the `cloudsqlsuperuser` role, with `CREATEROLE` and `CREATEDB` on the whole instance ([About PostgreSQL users and roles](https://cloud.google.com/sql/docs/postgres/users)). This matters when other applications share the instance.

14. Create the secret for the client secret of browser login. It has no value until [Google sign-in client and secret](#google-sign-in-client-and-secret).

    ```bash
    gcloud secrets create "$SECRET_GOOGLE_CLIENT" --replication-policy automatic
    ```

    Output: `Created secret [taskman-google-client-secret].`, with the name of `SECRET_GOOGLE_CLIENT`.

15. Let the server read the database password. If the command says that the service account does not exist, wait 1 minute and run it again. A new service account can take 1 minute to become usable.

    ```bash
    gcloud secrets add-iam-policy-binding "$SECRET_DB_PASSWORD" --member "serviceAccount:$SERVER_SA@$PROJECT_ID.iam.gserviceaccount.com" --role roles/secretmanager.secretAccessor
    ```

    Output: `Updated IAM policy for secret [...]`, then the policy.

16. Let the server read the client secret.

    ```bash
    gcloud secrets add-iam-policy-binding "$SECRET_GOOGLE_CLIENT" --member "serviceAccount:$SERVER_SA@$PROJECT_ID.iam.gserviceaccount.com" --role roles/secretmanager.secretAccessor
    ```

    Output: `Updated IAM policy for secret [...]`.

17. Let the server connect to Cloud SQL.

    ```bash
    gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$SERVER_SA@$PROJECT_ID.iam.gserviceaccount.com" --role roles/cloudsql.client --condition None
    ```

    Output: `Updated IAM policy for project [...]`, then the policy of the project.

18. Create the public service with a placeholder image. The first deployment replaces the placeholder. This takes up to 2 minutes. Do this step only when the service does not exist. On an existing service, the placeholder replaces the server until the next deployment.

    ```bash
    gcloud run deploy "$SERVICE" --region "$REGION" --image us-docker.pkg.dev/cloudrun/container/hello --service-account "$SERVER_SA@$PROJECT_ID.iam.gserviceaccount.com" --no-invoker-iam-check --labels app=taskman
    ```

    Output: `Service [...] revision [...] has been deployed and is serving 100 percent of traffic.`, then `Service URL: https://SERVICE-PROJECT_NUMBER.REGION.run.app`. This is [the service address](#the-service-address). Set `PUBLIC_URL` to it in your configuration file.

    The service accepts calls without a Google identity: Cloud Run does not check the invoker, and Taskman checks the token of each call. If the command fails with an error that names an organization policy, ask an organization administrator to allow `constraints/run.managed.requireInvokerIam` for the service.

### First deployment

1. Start the first deployment. When `GOOGLE_CLIENT_ID` has a value, first create the client and store its secret, with steps 1 to 4 of [Google sign-in client and secret](#google-sign-in-client-and-secret): a deployment with a client ID fails while the client secret has no value. Then deploy as [How a deployment runs](#how-a-deployment-runs) shows.

   Result: `Deployed <image> to <PROJECT_ID>`. The schema job creates the tables, and the service replaces the placeholder.

2. Check the server. Open `PUBLIC_URL/readyz` in a browser. [Check deployments](#check-deployments) tells why you use only `/readyz`.

   Result: `{"ok":true}`.

### Google sign-in client and secret

With browser login, each person signs in with a Google account and receives a Taskman token. You create the OAuth (Open Authorization) client in Google Auth Platform, in the Google Cloud console of your project. You need the Owner role or OAuth Config Editor (`roles/oauthconfig.editor`).

1. Configure Google Auth Platform. Open https://console.cloud.google.com/auth/overview, select your project, and click **Get started**. Complete the four pages:
   - **App Information:** in **App name**, type `Taskman`. In **User support email**, select your address.
   - **Audience:** select **Internal** when each person signs in with an account of the Google Workspace organization of the project. For a personal Gmail account, or another account outside the organization, select **External**, and later add each person under **Audience**, **Test users**.
   - **Contact Information:** type your email address.
   - **Finish:** agree to the Google API Services User Data Policy, click **Continue**, then **Create**.

   Result: `OAuth configuration created!` If the page shows an overview and no **Get started**, the configuration exists: continue with the client.

2. Create the client. Click **Clients**, then **Create client**. In **Application type**, select **Web application**. In **Name**, type `Taskman server`. Under **Authorized redirect URIs** (Uniform Resource Identifiers), click **Add URI** and type `PUBLIC_URL/auth/callback`: see [The service address](#the-service-address). Click **Create**.

   Result: `OAuth client created`, and a window shows the client ID and the client secret. Keep the window open for the next step. Google can take 5 minutes to a few hours to apply a new or changed redirect URI.

3. Store the client secret, as [Store the client secret](#store-the-client-secret) shows. Store only the value that starts with `GOCSPX-`.

   Output: `Created version [<number>] of the secret [...]`. The number is the next version number of the secret.

4. Check the stored value. The command shows the length and the start of the value, not the value.

   ```bash
   gcloud secrets versions access latest --secret "$SECRET_GOOGLE_CLIENT" --project "$PROJECT_ID" | python3 -c 'import sys; s=sys.stdin.read(); print("length", len(s), "| starts with GOCSPX-:", s.startswith("GOCSPX-"), "| spaces or newlines at ends:", s != s.strip())'
   ```

   Output: `length 35 | starts with GOCSPX-: True | spaces or newlines at ends: False`.

5. Turn on browser login. In your configuration file, set `GOOGLE_CLIENT_ID` to the client ID, and set [who may sign in](#who-may-sign-in). `PUBLIC_URL` must hold the service address. Then [apply the change](#change-the-configuration).

   Result: `deploy.sh` ends with `Deployed …`, and browser login is on.

Cloud Run gives the service a second address, `https://SERVICE-<hash>-<region code>.a.run.app`. Do not add its redirect URI to the client: the server sends only `PUBLIC_URL` to Google.

### First login from a computer

Each person does these steps on a computer with a browser. They need [uv](https://docs.astral.sh/uv/).

1. Check that uv is installed.

   ```bash
   uv --version
   ```

   Output: a version. If the shell cannot find the command, install uv as its [installation page](https://docs.astral.sh/uv/getting-started/installation/) shows.

2. Install the CLI from `main`, the production branch.

   ```bash
   uv tool install --force 'git+https://github.com/vkroz/taskman.git@main#subdirectory=taskman'
   ```

   Output: the installed packages, then `Installed 2 executables: taskman, tm`.

3. Log in. Replace `<PUBLIC_URL>` with the service address. The second command opens the Google sign-in page in the browser. Select an account that [may sign in](#who-may-sign-in). When the page shows "You are logged in to Taskman. You can close this tab.", close the tab.

   ```bash
   taskman configure --server <PUBLIC_URL>
   taskman auth login
   ```

   Output: `Open this address in a browser on this computer to log in:` and the address, then `Logged in to <PUBLIC_URL> as <your email address>.` If the login fails, see [Fix a failed login](#fix-a-failed-login).

4. Check the login.

   ```bash
   taskman auth status
   ```

   Output: `Logged in to <PUBLIC_URL> as <your email address>. Token from <your home folder>/.config/taskman/credentials.json.`

5. Make one call to the server.

   ```bash
   taskman task list
   ```

   Output: `(no items)` while the database has no items, else the items.

### Set up with bootstrap.sh

[`deploy/gcp/bootstrap.sh`](../deploy/gcp/bootstrap.sh) does the [Google Cloud steps](#google-cloud-cloud-shell) in one run. You need `gcloud`, signed in as an Owner, and `python3`, for example in Cloud Shell. Run the script from the root of a checkout of `staging`, with the path of your configuration file:

```bash
deploy/gcp/bootstrap.sh ~/.config/taskman/gcp.env
```

A repeated run creates only what is missing and never replaces a password. When the secret `SECRET_DB_PASSWORD` has no value but the database `DB_NAME` or the user `DB_USER` exists on `SQL_INSTANCE`, the script stops. At that point, it has turned on the APIs and set up no resource. These names belong to another application: choose other `DB_NAME` and `DB_USER` values in your configuration file, and run the script again. If an organization policy blocks the public service, the script prints what to ask of an organization administrator.

At the end, it prints the service address, the project number and the redirect URI. Set `PUBLIC_URL` and `PROJECT_NUMBER` in your configuration file, then continue with [First deployment](#first-deployment).

The script differs from the Google Cloud steps in these points:

- It gives `--project` to each command, and `--quiet` to the deployment of the placeholder. The steps select the project one time.
- It stops at a taken database or user name only when the password secret has no value. Thus a repeated run continues.
- It creates the password secret and its first version with two commands. When the user `DB_USER` exists, it sets the password of the user from the secret.
- It waits up to 2 minutes for Google to find a new service account.
- With `GITHUB_REPO` set, it also sets up the [deployment from GitHub Actions](#deploy-from-github-actions).
- When the service `SERVICE` exists, it does not deploy the placeholder. It only makes the service public.

## Change the configuration

To change a setting, for example who may sign in, change your configuration file and deploy again, as [How a deployment runs](#how-a-deployment-runs) shows. Keep a copy of the file: this repository does not hold it.

Each deployment sets the environment variables and the secrets of the job and the service from the configuration. It replaces changes that a person makes by hand in the console.

## Browser login

### The service address

The service address is `PUBLIC_URL` in your configuration file. `gcloud run deploy` and `bootstrap.sh` print it: `https://SERVICE-PROJECT_NUMBER.REGION.run.app`. People, agents and Google use only this address. Cloud Run also gives the service a second address, `https://SERVICE-<hash>-<region code>.a.run.app`. Do not use it: Google accepts only a registered redirect URI, and the CLI keeps each login for one exact address.

### Store the client secret

Put only the value of the client secret into the secret `SECRET_GOOGLE_CLIENT`. The value starts with `GOCSPX-`. Do not put the downloaded file `client_secret_*.json` into it: Google then refuses each sign-in with `invalid_client`. Do this before you set the client ID: a deployment with a client ID fails while this secret has no value.

In Cloud Shell, `read` waits for you to paste the client secret and press Enter. The terminal does not show it. Then the second command stores the value, and the third command removes it from the shell.

```bash
read -rs CLIENT_SECRET
```

```bash
printf %s "$CLIENT_SECRET" | gcloud secrets versions add "$SECRET_GOOGLE_CLIENT" --project "$PROJECT_ID" --data-file -
```

```bash
unset CLIENT_SECRET
```

If you downloaded the client as a JSON file, this command takes the client secret from the file. It does not show the value. Replace `<downloaded file>` with the path of the file:

```bash
python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["web"]["client_secret"], end="")' <downloaded file> | gcloud secrets versions add "$SECRET_GOOGLE_CLIENT" --project "$PROJECT_ID" --data-file -
```

A server instance reads the secret only when it starts. When browser login is on, a new version thus needs a new deployment. Deploy again. Then find the old version, and disable it:

```bash
gcloud secrets versions list "$SECRET_GOOGLE_CLIENT" --project "$PROJECT_ID"
```

```bash
gcloud secrets versions disable <old version> --secret "$SECRET_GOOGLE_CLIENT" --project "$PROJECT_ID"
```

### Who may sign in

Set `ALLOWED_DOMAINS`, `ALLOWED_EMAILS`, or both, in your configuration file, as comma-separated lists without spaces. `ALLOWED_DOMAINS` admits the members of a Google Workspace organization. A personal Gmail account has no Workspace domain: put its address in `ALLOWED_EMAILS`. To change who may sign in, change the lists and [apply the change](#change-the-configuration). `deploy.sh` stops before it changes anything when `GOOGLE_CLIENT_ID` is set and `PUBLIC_URL` is empty, or both lists are empty. To turn browser login off, empty `GOOGLE_CLIENT_ID` and apply the change.

When browser login is on, anyone can open `/auth/web` and `/auth/cli` on the public service. Each request adds a row to the `logins` table under the database write lock, and Taskman does not limit the rate of these requests. Each new request deletes a row after 1 day when Google signed in a person who may use the server, and after 1 hour in all other cases, also when the sign-in returned with an error.

### Fix a failed login

When a login fails, the Taskman page or the Google page names an OAuth error code:

- `invalid_client`: the client ID or the client secret is wrong. Compare `GOOGLE_CLIENT_ID` with the client in Google Auth Platform. Add the correct client secret as a new version, then re-run the last deployment.
- `invalid_grant`: the sign-in code expired, or Taskman used it before. Start the login again.
- `redirect_uri_mismatch`: `PUBLIC_URL/auth/callback` is not an authorized redirect URI of the client. Add it, and wait until Google applies the change.

## Use the server

Each person logs in from a computer with a browser, as [First login from a computer](#first-login-from-a-computer) shows. On a machine without a browser, open the Tokens page `PUBLIC_URL/tokens` on any computer and sign in, then select **New token**. The page shows a personal access token one time. `taskman auth token create NAME` on a computer that is logged in prints one too. On the machine, run `taskman configure --server <PUBLIC_URL>`, then `taskman auth login --with-token`, and paste the token. To connect an agent cloud environment, follow [Connect an agent cloud environment](../README.md#connect-an-agent-cloud-environment) in the README. Without browser login, an operator creates the token, as "Run operator commands" shows.

Each person lists, creates and revokes their own tokens with `taskman auth token list`, `taskman auth token create NAME` and `taskman auth token revoke ID`, or on the Tokens page. [Manage your tokens](../README.md#manage-your-tokens) in the README gives the steps.

### Administrators

An administrator manages the tokens of all people: on the Admin page `PUBLIC_URL/admin`, or with `taskman auth token list --all`, `taskman auth token create [NAME] --person PERSON` and `taskman auth token revoke ID --any-person`. An administrator issues a personal access token for a person, valid for 90 days, and revokes any token. A token for a new name adds that person. Other people get an authorization error.

Set `ADMINS` in your configuration file: a comma-separated list of person names, without spaces. For a person who signs in with Google, the name is the email address, for example `ADMINS=ana@example.com`. `deploy.sh` passes the list to the service as `TASKMAN_ADMINS`. The server compares the names without case. An empty `ADMINS` is allowed and means no administrator. To change the list, change `ADMINS` and [apply the change](#change-the-configuration): the server reads the list when it starts.

## Run operator commands

`taskmanctl token create` opens the database directly and creates a personal access token for any person. `taskmanctl token list` and `taskmanctl token revoke ID` list and revoke the tokens of every person the same way. Use it when the server has no administrator yet, or in an emergency; an [administrator](#administrators) manages the tokens of other people through the server. Run it on your computer through the [Cloud SQL Auth Proxy version 2](https://github.com/GoogleCloudPlatform/cloud-sql-proxy), with [uv](https://docs.astral.sh/uv/), a checkout of this repository and your configuration file. You need the roles Cloud SQL Client and Secret Manager Secret Accessor; the Owner role has them. The proxy uses your Application Default Credentials: run `gcloud auth application-default login` one time.

```bash
source ~/.config/taskman/gcp.env
cloud-sql-proxy --port 15432 "$PROJECT_ID:$REGION:$SQL_INSTANCE" &
export TASKMAN_BACKEND=postgres
export TASKMAN_DATABASE_URL="postgresql://$DB_USER@127.0.0.1:15432/$DB_NAME"
export TASKMAN_DB_PASSWORD="$(gcloud secrets versions access latest --secret "$SECRET_DB_PASSWORD" --project "$PROJECT_ID")"
cd taskman
uv run --extra postgres taskmanctl token create --person "ada@example.com"
```

The last command creates a token in an emergency. When you are done:

```bash
cd ..
unset TASKMAN_BACKEND TASKMAN_DATABASE_URL TASKMAN_DB_PASSWORD
kill %1
```

- `uv run` uses the Taskman code of this checkout. Check out the commit of the deployed image: Taskman refuses a database with a different schema version.
- Do not run `token create` as a Cloud Run job. Cloud Logging keeps the output of a job, and the token would stay there.

## Check deployments

`deploy.sh` prints each step, and ends with `Deployed <image> to <PROJECT_ID>`; the image reference names the digest. The log of the schema upgrade job is in Cloud Logging:

```bash
gcloud logging read "resource.type=\"cloud_run_job\" AND resource.labels.job_name=\"$UPGRADE_JOB\"" --project "$PROJECT_ID" --limit 50 --format 'value(textPayload)'
```

The Cloud Run page of the Google Cloud console shows the image of the job and of the service. `curl -fsS "$PUBLIC_URL/readyz"` prints `{"ok":true}` when the server can query the database. `/readyz` needs no token. Do not use `/healthz` on Cloud Run: Google's front end reserves some paths that end in `z`, and it answers `/healthz` with its own 404 page. The request does not reach Taskman.

## Roll back

To roll back, deploy an earlier image by its digest. `deploy.sh` with an image reference skips the build. The column `IMAGE_DIGEST` of the revisions shows each reference:

```bash
gcloud run revisions list --service "$SERVICE" --project "$PROJECT_ID" --region "$REGION" --format 'table(metadata.name,status.imageDigest,metadata.creationTimestamp)'
deploy/gcp/deploy.sh ~/.config/taskman/gcp.env <image reference>
```

Schema upgrades go forward only. With an image that has an older schema version than the database, the upgrade job fails, and the service keeps its image. Roll back only to an image with the current schema version.

## Another project or cloud

Another Google Cloud project needs its own configuration file: copy the template again, and run `bootstrap.sh` and `deploy.sh` with it.

The same image runs on another platform that gives:

- One container from the image, with environment variables.
- Secrets as files or as environment variables. Taskman reads both.
- PostgreSQL 16, through a connection URL (Uniform Resource Locator) or a unix socket.
- A one-time task that runs `taskmanctl db upgrade` before a new image serves traffic.
- HTTPS (Hypertext Transfer Protocol Secure) in front of the server.

The repository has no deployment scripts for AWS (Amazon Web Services) yet. The table shows the equivalent services on AWS. The Taskman maintainers have not tested the AWS path.

| Google Cloud | AWS |
| --- | --- |
| Artifact Registry | Amazon ECR (Elastic Container Registry) |
| Cloud Run service | Amazon ECS (Elastic Container Service) service on AWS Fargate |
| HTTPS address of the Cloud Run service | Application Load Balancer with an AWS Certificate Manager (ACM) certificate |
| Cloud SQL for PostgreSQL | Amazon RDS (Relational Database Service) for PostgreSQL |
| Secret Manager | AWS Secrets Manager |
| Cloud Run job for `db upgrade` | ECS task that `aws ecs run-task` starts |

On AWS, set `TASKMAN_DATABASE_URL` without the password, for example `postgresql://taskman@<RDS endpoint>:5432/taskman`. ECS gives a secret to the container as an environment variable, so put the password in `TASKMAN_DB_PASSWORD`.
