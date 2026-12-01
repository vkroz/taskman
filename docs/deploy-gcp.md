# Run the Taskman server on Google Cloud

Each push to `staging`, including each merged pull request, can deploy the Taskman server to one Google Cloud project, through a private deployment repository of your own. [ADR (Architecture Decision Record) 0001](adrs/0001-deploy-the-server-to-google-cloud.md) gives the design. [ADR 0002](adrs/0002-keep-deployment-configuration-out-of-the-repository.md) keeps the names of your project, and the deployment logs, out of this public repository. Agents and people use the `taskman` command-line interface (CLI) with a Taskman token. They need no Google Cloud credentials.

## The private deployment repository

This public repository holds the scripts, the reusable workflow and templates, never the values of your deployment. You keep those values in a private GitHub repository of your own, for example `my-org/taskman-deploy`. Its workflow runs each deployment, so its logs stay private too: the logs of a public repository are public, and `gcloud` prints the project ID and the service address.

The private repository holds two files:

- **Your configuration file**, a copy of [`deploy/gcp/example.env`](../deploy/gcp/example.env), for example `gcp/production.env`. It names every resource of your environment: the project, the region, the database, the service accounts, the service, and the settings of browser login. Its comments describe each value. It holds names and addresses, never passwords: the passwords are in Secret Manager. Set `GITHUB_REPOSITORY` to the private repository and `DEPLOY_BRANCH` to its default branch. Keep `PROJECT_NUMBER` and `PUBLIC_URL` empty until the setup prints them.
- **The deployment workflow**, a copy of [`deploy/gcp/example-workflow.yml`](../deploy/gcp/example-workflow.yml) in `.github/workflows/`. It calls the reusable workflow [`deploy-gcp.yml`](../.github/workflows/deploy-gcp.yml) of this repository with the path of your configuration file.

The commands below read the values of your configuration file as shell variables, for example `$PROJECT_ID`, and use `~/taskman-deploy/gcp/production.env` as its path in a checkout of the private repository. `bootstrap.sh` and `deploy.sh` take the path as their first argument.

## Choose a setup path

A project owner sets up the project one time, before the first deployment. Two paths create the same Google Cloud resources:

- **The steps of [Set up the environment once](#set-up-the-environment-once).** The maintainers did these steps on a real project on Nov 14 and 15, 2026. Use this path.
- **The script [`bootstrap.sh`](#set-up-with-bootstrapsh).** It does the Google Cloud steps in one run. Nobody has run it against a real project yet.

## How a deployment runs

1. A change lands on `staging` of this repository. The workflow [`staging.yml`](../.github/workflows/staging.yml) runs the checks of [`ci.yml`](../.github/workflows/ci.yml): the tests with a PostgreSQL 16 service container, a check of the deployment scripts, and the image build.
2. When the checks pass, `staging.yml` sends the commit to your private repository (a `repository_dispatch` event `taskman-staging`). The repository secrets `DEPLOY_REPOSITORY` and `DEPLOY_DISPATCH_TOKEN` name the private repository and give access to it. GitHub hides secret values in the public log. Without the secrets, `staging.yml` only checks.
3. The workflow of your private repository calls `deploy-gcp.yml`. It checks out your configuration file and the Taskman commit.
4. It signs in to Google Cloud as the deployer service account (`DEPLOYER_SA`) through Workload Identity Federation. The provider admits only `GITHUB_REPOSITORY` on `DEPLOY_BRANCH`. GitHub stores no service account key.
5. It builds the image of [`taskman/Dockerfile`](../taskman/Dockerfile) and pushes it to `REGION-docker.pkg.dev/PROJECT_ID/REPOSITORY/IMAGE_NAME`, tagged with the Taskman commit.
6. It runs [`deploy/gcp/deploy.sh`](../deploy/gcp/deploy.sh) with your configuration file and the image digest. The Cloud Run job `UPGRADE_JOB` runs `taskman db upgrade`, and the script waits for it. Then the script deploys the Cloud Run service `SERVICE`.

One deployment runs at a time, in order. A new request does not cancel a running deployment. A failure at any step stops the deployment. A failed check or build changes nothing in Google Cloud. A failed schema upgrade leaves the new image on the job only: the service keeps its previous image. The server listens only after it connects to the database and finds the current schema. Thus `gcloud run deploy` fails when the new revision cannot start, and the previous revision continues to serve.

After a fix, push to `staging`. To deploy without a new commit, open the deployment workflow in the Actions tab of your private repository, select **Run workflow**, and name a branch, tag or commit of Taskman.

The service runs `taskman serve` on port 8080, with 1 CPU (central processing unit), 512 MiB (mebibytes) of memory, 0 to 3 instances and a request timeout of 120 seconds. Each instance keeps one database connection. When the connection breaks, for example after a Cloud SQL restart, the next call opens a new connection. A connection that drops with no signal is found within 5 seconds. The first `/readyz` after such a drop can fail one probe. `/readyz` answers 503 only while the database is away. A liveness probe calls `/readyz` every 30 seconds, and after 3 failures Cloud Run replaces the instance.

## Set up the environment once

You need the Owner role on the project, admin access to the GitHub repository `GITHUB_REPOSITORY`, your configuration file, and a computer with a browser. Do the steps in this order. Paste each command alone, and wait until it stops.

The steps reuse a resource that already exists in the project: the Cloud SQL instance, the Artifact Registry repository, the deployer service account, and the Workload Identity pool. Each of these steps checks the resource first and creates it only when it is missing.

### Google Cloud (Cloud Shell)

Cloud Shell is a terminal in the Google Cloud console. It has `gcloud` and `python3`. The role commands change IAM (Identity and Access Management) policies.

1. Open Cloud Shell. Open https://console.cloud.google.com/, select your project, and click the Cloud Shell icon (`>_`) at the top right. If Cloud Shell asks you to authorize `gcloud`, click **Authorize**.

   Result: a terminal opens at the bottom of the page.

2. Load your configuration file. In Cloud Shell, click **More** (⋮), then **Upload**, and upload the file. Then read its values into the shell. Replace `production.env` with the name of the file.

   ```bash
   source ~/production.env && echo "$PROJECT_ID $REGION"
   ```

   Output: your project ID and region. If you open a new Cloud Shell tab, run this command again.

3. Select the project for the next commands.

   ```bash
   gcloud config set project "$PROJECT_ID"
   ```

   Output: `Updated property [core/project].`

4. Read the project number. Later steps use it.

   ```bash
   PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format 'value(projectNumber)') && echo "$PROJECT_NUMBER"
   ```

   Output: a number with 12 digits. Set `PROJECT_NUMBER` to it in your configuration file.

5. Turn on the APIs (application programming interfaces) that Taskman uses. This takes up to 1 minute.

   ```bash
   gcloud services enable run.googleapis.com sqladmin.googleapis.com secretmanager.googleapis.com artifactregistry.googleapis.com iam.googleapis.com iamcredentials.googleapis.com sts.googleapis.com cloudresourcemanager.googleapis.com
   ```

   Output: `Operation "operations/…" finished successfully.`

6. Check the Cloud SQL instance.

   ```bash
   gcloud sql instances describe "$SQL_INSTANCE" --format 'value(databaseVersion,state)'
   ```

   Output: `POSTGRES_16 RUNNABLE`. If the output has `NOT_FOUND` or "does not exist", create the instance. This takes several minutes. The instance has no authorized networks: Cloud Run connects through the Cloud SQL connector, which encrypts every connection.

   ```bash
   gcloud sql instances create "$SQL_INSTANCE" --database-version POSTGRES_16 --edition ENTERPRISE --tier "$SQL_TIER" --region "$REGION" --storage-auto-increase --backup-start-time 02:00 --ssl-mode ENCRYPTED_ONLY
   ```

7. Check that no database has the name `DB_NAME`.

   ```bash
   gcloud sql databases list --instance "$SQL_INSTANCE"
   ```

   Output: the databases of the instance. If the list has `DB_NAME`, stop: the name belongs to another application. Choose another `DB_NAME` in your configuration file, and load the file again.

8. Check that no user has the name `DB_USER`.

   ```bash
   gcloud sql users list --instance "$SQL_INSTANCE"
   ```

   Output: the users of the instance. If the list has `DB_USER`, stop, and choose another `DB_USER`.

9. Check that the two secret names are free.

   ```bash
   gcloud secrets list
   ```

   Output: the secrets of the project. If the list has `SECRET_DB_PASSWORD` or `SECRET_GOOGLE_CLIENT`, stop, and choose other names.

10. Create the server service account, which runs the schema job and the service.

    ```bash
    gcloud iam service-accounts create "$SERVER_SA" --display-name "Taskman server"
    ```

    Output: `Created service account [taskman-server].`, with the name of `SERVER_SA`.

11. Check the deployer service account.

    ```bash
    gcloud iam service-accounts describe "$DEPLOYER_SA@$PROJECT_ID.iam.gserviceaccount.com"
    ```

    Output: the details of the account. If the output has `NOT_FOUND`, create it:

    ```bash
    gcloud iam service-accounts create "$DEPLOYER_SA" --display-name "Taskman deployer"
    ```

12. Check the image repository.

    ```bash
    gcloud artifacts repositories describe "$REPOSITORY" --location "$REGION"
    ```

    Output: the details of the repository, with `format: DOCKER`. If the output has `NOT_FOUND`, create it:

    ```bash
    gcloud artifacts repositories create "$REPOSITORY" --location "$REGION" --repository-format docker --description "Taskman images"
    ```

13. Create the database password secret with a random password. The password does not show.

    ```bash
    python3 -c 'import secrets; print(secrets.token_urlsafe(32), end="")' | gcloud secrets create "$SECRET_DB_PASSWORD" --replication-policy automatic --data-file -
    ```

    Output: `Created version [1] of the secret [taskman-db-password].`, with the name of `SECRET_DB_PASSWORD`.

14. Create the database. This takes up to 1 minute.

    ```bash
    gcloud sql databases create "$DB_NAME" --instance "$SQL_INSTANCE"
    ```

    Output: `Created database [taskman].`, with the name of `DB_NAME`.

15. Create the user with the password of the secret. `CLOUDSDK_CORE_DISABLE_FILE_LOGGING=1` keeps the password out of the log files of `gcloud`, as in `bootstrap.sh`. This takes up to 1 minute.

    ```bash
    CLOUDSDK_CORE_DISABLE_FILE_LOGGING=1 gcloud sql users create "$DB_USER" --instance "$SQL_INSTANCE" --password="$(gcloud secrets versions access latest --secret "$SECRET_DB_PASSWORD")"
    ```

    Output: `Created user [taskman].`, with the name of `DB_USER`.

    Cloud SQL gives the user the `cloudsqlsuperuser` role, with `CREATEROLE` and `CREATEDB` on the whole instance ([About PostgreSQL users and roles](https://cloud.google.com/sql/docs/postgres/users)). This matters when other applications share the instance.

16. Create the secret for the client secret of browser login. It has no value until [Google sign-in client and secret](#google-sign-in-client-and-secret).

    ```bash
    gcloud secrets create "$SECRET_GOOGLE_CLIENT" --replication-policy automatic
    ```

    Output: `Created secret [taskman-google-client-secret].`, with the name of `SECRET_GOOGLE_CLIENT`.

17. Let the server read the database password. If the command says that the service account does not exist, wait 1 minute and run it again. A new service account can take 1 minute to become usable.

    ```bash
    gcloud secrets add-iam-policy-binding "$SECRET_DB_PASSWORD" --member "serviceAccount:$SERVER_SA@$PROJECT_ID.iam.gserviceaccount.com" --role roles/secretmanager.secretAccessor
    ```

    Output: `Updated IAM policy for secret [...]`, then the policy.

18. Let the server read the client secret.

    ```bash
    gcloud secrets add-iam-policy-binding "$SECRET_GOOGLE_CLIENT" --member "serviceAccount:$SERVER_SA@$PROJECT_ID.iam.gserviceaccount.com" --role roles/secretmanager.secretAccessor
    ```

    Output: `Updated IAM policy for secret [...]`.

19. Let the server connect to Cloud SQL.

    ```bash
    gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$SERVER_SA@$PROJECT_ID.iam.gserviceaccount.com" --role roles/cloudsql.client --condition None
    ```

    Output: `Updated IAM policy for project [...]`, then the policy of the project.

20. Let the deployer deploy Cloud Run jobs and services.

    ```bash
    gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$DEPLOYER_SA@$PROJECT_ID.iam.gserviceaccount.com" --role roles/run.developer --condition None
    ```

    Output: `Updated IAM policy for project [...]`.

21. Let the deployer read the settings of the Cloud SQL instance.

    ```bash
    gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$DEPLOYER_SA@$PROJECT_ID.iam.gserviceaccount.com" --role roles/cloudsql.viewer --condition None
    ```

    Output: `Updated IAM policy for project [...]`.

22. Let the deployer push images to the image repository.

    ```bash
    gcloud artifacts repositories add-iam-policy-binding "$REPOSITORY" --location "$REGION" --member "serviceAccount:$DEPLOYER_SA@$PROJECT_ID.iam.gserviceaccount.com" --role roles/artifactregistry.writer
    ```

    Output: `Updated IAM policy for repository [...]`.

23. Let the deployer run the job and the service as the server service account.

    ```bash
    gcloud iam service-accounts add-iam-policy-binding "$SERVER_SA@$PROJECT_ID.iam.gserviceaccount.com" --member "serviceAccount:$DEPLOYER_SA@$PROJECT_ID.iam.gserviceaccount.com" --role roles/iam.serviceAccountUser
    ```

    Output: `Updated IAM policy for serviceAccount [...]`.

24. Check the Workload Identity pool.

    ```bash
    gcloud iam workload-identity-pools describe "$WIF_POOL" --location global
    ```

    Output: the details of the pool, with `state: ACTIVE`. If the output has `NOT_FOUND`, create it:

    ```bash
    gcloud iam workload-identity-pools create "$WIF_POOL" --location global --display-name "GitHub Actions"
    ```

25. Create the provider, which admits only `GITHUB_REPOSITORY` on branch `DEPLOY_BRANCH`.

    ```bash
    gcloud iam workload-identity-pools providers create-oidc "$WIF_PROVIDER" --location global --workload-identity-pool "$WIF_POOL" --display-name "Taskman deployment" --issuer-uri https://token.actions.githubusercontent.com --attribute-mapping "google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref" --attribute-condition "assertion.repository == '$GITHUB_REPOSITORY' && assertion.ref == 'refs/heads/$DEPLOY_BRANCH'"
    ```

    Output: `Created workload identity pool provider [...]`.

26. Let GitHub runs of `GITHUB_REPOSITORY` sign in as the deployer.

    ```bash
    gcloud iam service-accounts add-iam-policy-binding "$DEPLOYER_SA@$PROJECT_ID.iam.gserviceaccount.com" --role roles/iam.workloadIdentityUser --member "principalSet://iam.googleapis.com/projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/$WIF_POOL/attribute.repository/$GITHUB_REPOSITORY"
    ```

    Output: `Updated IAM policy for serviceAccount [...]`.

27. List the providers of the pool. The deployer trusts every provider of this pool that maps `attribute.repository`, also providers that existed before.

    ```bash
    gcloud iam workload-identity-pools providers list --workload-identity-pool "$WIF_POOL" --location global --format 'table(name.basename(),attributeCondition)'
    ```

    Output: each provider with its condition, for example:

    ```text
    NAME: taskman
    ATTRIBUTE_CONDITION: assertion.repository == 'my-org/taskman-deploy' && assertion.ref == 'refs/heads/main'
    ```

    Check that each condition admits only branches that you trust. `gcloud iam service-accounts get-iam-policy "$DEPLOYER_SA@$PROJECT_ID.iam.gserviceaccount.com"` shows who can use the deployer.

28. Create the public service with a placeholder image. The first deployment replaces the placeholder. This takes up to 2 minutes. Do this step only when the service does not exist. On an existing service, the placeholder replaces the server until the next deployment.

    ```bash
    gcloud run deploy "$SERVICE" --region "$REGION" --image us-docker.pkg.dev/cloudrun/container/hello --service-account "$SERVER_SA@$PROJECT_ID.iam.gserviceaccount.com" --no-invoker-iam-check --labels app=taskman
    ```

    Output: `Service [...] revision [...] has been deployed and is serving 100 percent of traffic.`, then `Service URL: https://SERVICE-PROJECT_NUMBER.REGION.run.app`. This is [the service address](#the-service-address). Set `PUBLIC_URL` to it in your configuration file.

    The service accepts calls without a Google identity: Cloud Run does not check the invoker, and Taskman checks the token of each call. If the command fails with an error that names an organization policy, ask an organization administrator to allow `constraints/run.managed.requireInvokerIam` for the service.

### Private repository and first deployment

1. Create the private repository. On GitHub, create a **private** repository, for example `my-org/taskman-deploy`. It must be the `GITHUB_REPOSITORY` of your configuration file.

2. Add the two files. Commit your configuration file, with `PROJECT_NUMBER` and `PUBLIC_URL` set, and a copy of [`deploy/gcp/example-workflow.yml`](../deploy/gcp/example-workflow.yml) as `.github/workflows/deploy.yml`. In the copy, set `config` to the path of your configuration file. Push to `DEPLOY_BRANCH`.

3. Start the first deployment. When `GOOGLE_CLIENT_ID` has a value, first create the client and store its secret, with steps 1 to 4 of [Google sign-in client and secret](#google-sign-in-client-and-secret): a deployment with a client ID fails while the client secret has no value. Then open **Actions** of the private repository, select **Deploy Taskman**, then **Run workflow**, and keep `staging`.

   Result: every step of the run passes. The schema job creates the tables, and the service replaces the placeholder.

4. Check the server. Open `PUBLIC_URL/readyz` in a browser. [Check deployments](#check-deployments) tells why you use only `/readyz`.

   Result: `{"ok":true}`.

5. Deploy each change of `staging` automatically. This step needs admin access to the Taskman repository that you deploy from, `vkroz/taskman` or your fork. Create a [fine-grained personal access token](https://github.com/settings/personal-access-tokens/new) with access only to the private repository and the permission **Contents: Read and write**. Then add two repository secrets to the Taskman repository, as [GitHub secrets](https://docs.github.com/en/actions/security-for-github-actions/security-guides/using-secrets-in-github-actions) shows:

   - `DEPLOY_REPOSITORY`: the private repository, for example `my-org/taskman-deploy`.
   - `DEPLOY_DISPATCH_TOKEN`: the token.

   Use secrets, not variables: GitHub hides secret values in the public log. The token expires; set a reminder to renew it.

   Result: the next run of **Staging** ends with "Requested deployment of …", and a run of **Deploy Taskman** starts in the private repository.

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

   Result: the run of **Deploy Taskman** passes, and browser login is on.

Cloud Run gives the service a second address, `https://SERVICE-<hash>-<region code>.a.run.app`. Do not add its redirect URI to the client: the server sends only `PUBLIC_URL` to Google.

### First login from a computer

Each person does these steps on a computer with a browser. They need [uv](https://docs.astral.sh/uv/).

1. Check that uv is installed.

   ```bash
   uv --version
   ```

   Output: a version. If the shell cannot find the command, install uv as its [installation page](https://docs.astral.sh/uv/getting-started/installation/) shows.

2. Install the CLI from `staging`. The CLI on `main` has no `auth` command.

   ```bash
   uv tool install --force 'git+https://github.com/vkroz/taskman.git@staging#subdirectory=taskman'
   ```

   Output: the installed packages, then `Installed 2 executables: taskman, tm`.

3. Log in. Replace `<PUBLIC_URL>` with the service address. The command opens the Google sign-in page in the browser. Select an account that [may sign in](#who-may-sign-in). When the page shows "You are logged in to Taskman. You can close this tab.", close the tab.

   ```bash
   taskman auth login --server <PUBLIC_URL>
   ```

   Output: `Open this address in a browser on this computer to log in:` and the address, then `Logged in to <PUBLIC_URL> as <your email address>.` If the login fails, see [Fix a failed login](#fix-a-failed-login).

4. Check the login.

   ```bash
   taskman auth status
   ```

   Output: `Logged in to <PUBLIC_URL> as <your email address>. Token from <your home folder>/.config/taskman/credentials.json.`

5. Make one call to the server.

   ```bash
   taskman list
   ```

   Output: `(no items)` while the database has no items, else the items.

### Set up with bootstrap.sh

[`deploy/gcp/bootstrap.sh`](../deploy/gcp/bootstrap.sh) does the [Google Cloud steps](#google-cloud-cloud-shell) in one run. You need `gcloud`, signed in as an Owner, and `python3`, for example in Cloud Shell. Run the script from the root of a checkout of `staging`, with the path of your configuration file:

```bash
deploy/gcp/bootstrap.sh ~/taskman-deploy/gcp/production.env
```

A repeated run creates only what is missing and never replaces a password. When the secret `SECRET_DB_PASSWORD` has no value but the database `DB_NAME` or the user `DB_USER` exists on `SQL_INSTANCE`, the script stops. At that point, it has turned on the APIs and set up no resource. These names belong to another application: choose other `DB_NAME` and `DB_USER` values in your configuration file, and run the script again. If an organization policy blocks the public service, the script prints what to ask of an organization administrator.

The script lists the providers of the pool `WIF_POOL`: check their conditions, as the provider list of the Google Cloud steps shows. At the end, it prints the values of `PROJECT_NUMBER` and `PUBLIC_URL` and the redirect URI. Set both values in your configuration file, then continue with [Private repository and first deployment](#private-repository-and-first-deployment).

The script differs from the Google Cloud steps in these points:

- It gives `--project` to each command, and `--quiet` to the deployment of the placeholder. The steps select the project one time.
- It stops at a taken database or user name only when the password secret has no value. Thus a repeated run continues.
- It creates the password secret and its first version with two commands. When the user `DB_USER` exists, it sets the password of the user from the secret.
- It gives the service accounts the display name `Taskman <name>`.
- When the service `SERVICE` exists, it does not deploy the placeholder. It only makes the service public.

## Change the configuration

To change a setting, for example who may sign in, change your configuration file in the private repository and push the change to `DEPLOY_BRANCH`. Then deploy: select **Run workflow** in the Actions tab of the private repository, or wait for the next change of `staging`. The private repository keeps the history of each change.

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

A server instance reads the secret only when it starts. When browser login is on, a new version thus needs a new deployment. Run the deployment workflow of the private repository again. Then find the old version, and disable it:

```bash
gcloud secrets versions list "$SECRET_GOOGLE_CLIENT" --project "$PROJECT_ID"
```

```bash
gcloud secrets versions disable <old version> --secret "$SECRET_GOOGLE_CLIENT" --project "$PROJECT_ID"
```

### Who may sign in

Set `ALLOWED_DOMAINS`, `ALLOWED_EMAILS`, or both, in your configuration file, as comma-separated lists without spaces. `ALLOWED_DOMAINS` admits the members of a Google Workspace organization. A personal Gmail account has no Workspace domain: put its address in `ALLOWED_EMAILS`. To change who may sign in, change the lists and [apply the change](#change-the-configuration). `deploy.sh` stops before it changes anything when `GOOGLE_CLIENT_ID` is set and `PUBLIC_URL` is empty, or both lists are empty. To turn browser login off, empty `GOOGLE_CLIENT_ID` and apply the change.

When browser login is on, anyone can open `/auth/token` and `/auth/cli` on the public service. Each request adds a row to the `logins` table under the database write lock, and Taskman does not limit the rate of these requests. Each new request deletes a row after 1 day when Google signed in a person who may use the server, and after 1 hour in all other cases, also when the sign-in returned with an error.

### Fix a failed login

When a login fails, the Taskman page or the Google page names an OAuth error code:

- `invalid_client`: the client ID or the client secret is wrong. Compare `GOOGLE_CLIENT_ID` with the client in Google Auth Platform. Add the correct client secret as a new version, then re-run the last deployment.
- `invalid_grant`: the sign-in code expired, or Taskman used it before. Start the login again.
- `redirect_uri_mismatch`: `PUBLIC_URL/auth/callback` is not an authorized redirect URI of the client. Add it, and wait until Google applies the change.

## Use the server

Each person logs in from a computer with a browser, as [First login from a computer](#first-login-from-a-computer) shows. On a machine without a browser, open `PUBLIC_URL/auth/token` on any computer and sign in. The page shows a personal access token one time. On the machine, run `taskman auth login --server <PUBLIC_URL> --with-token` and paste the token. To connect an agent cloud environment, follow [Connect an agent cloud environment](../README.md#connect-an-agent-cloud-environment) in the README. Without browser login, an operator creates the token, as "Run operator commands" shows.

Each person lists and revokes their own tokens with `taskman token list` and `taskman token revoke ID` against the server, or on the `/auth/token` page after the sign-in. [Manage your tokens](../README.md#manage-your-tokens) in the README gives the steps.

## Run operator commands

`taskman token list --database`, `taskman token revoke --database` and `taskman token create --database` open the database directly and reach the tokens of every person. Without `--database`, `token list` and `token revoke` use the server of your login and reach only your own tokens. Run them on your computer through the [Cloud SQL Auth Proxy version 2](https://github.com/GoogleCloudPlatform/cloud-sql-proxy), with [uv](https://docs.astral.sh/uv/), a checkout of this repository and your configuration file. You need the roles Cloud SQL Client and Secret Manager Secret Accessor; the Owner role has them. The proxy uses your Application Default Credentials: run `gcloud auth application-default login` one time.

```bash
source ~/taskman-deploy/gcp/production.env
cloud-sql-proxy --port 15432 "$PROJECT_ID:$REGION:$SQL_INSTANCE" &
export TASKMAN_BACKEND=postgres
export TASKMAN_DATABASE_URL="postgresql://$DB_USER@127.0.0.1:15432/$DB_NAME"
export TASKMAN_DB_PASSWORD="$(gcloud secrets versions access latest --secret "$SECRET_DB_PASSWORD" --project "$PROJECT_ID")"
cd taskman
uv run --extra postgres taskman token list --database
```

In the same terminal, `uv run --extra postgres taskman token revoke ID --database` stops a token of any person. `uv run --extra postgres taskman token create --person "ada@example.com" --database` creates a token in an emergency. When you are done:

```bash
cd ..
unset TASKMAN_BACKEND TASKMAN_DATABASE_URL TASKMAN_DB_PASSWORD
kill %1
```

- `uv run` uses the Taskman code of this checkout. Check out the commit of the deployed image: Taskman refuses a database with a different schema version.
- Do not run `token create` as a Cloud Run job. Cloud Logging keeps the output of a job, and the token would stay there.

## Check deployments

Each deployment is a run of the deployment workflow in the Actions tab of your private repository. The run of **Staging** in this repository shows only the checks and the request. The summary of a successful deployment names the project, the Taskman commit and the image digest. A failed run names the failed step: the configuration, the sign-in, the build, or the deploy. The log of the schema upgrade job is in Cloud Logging:

```bash
gcloud logging read "resource.type=\"cloud_run_job\" AND resource.labels.job_name=\"$UPGRADE_JOB\"" --project "$PROJECT_ID" --limit 50 --format 'value(textPayload)'
```

The Cloud Run page of the Google Cloud console shows the image of the job and of the service. `curl -fsS "$PUBLIC_URL/readyz"` prints `{"ok":true}` when the server can query the database. `/readyz` needs no token. Do not use `/healthz` on Cloud Run: Google's front end reserves some paths that end in `z`, and it answers `/healthz` with its own 404 page. The request does not reach Taskman.

## Deploy by hand or roll back

`deploy.sh` deploys one image with your own `gcloud` sign-in. You need the roles of the deployer: Cloud Run Developer, Cloud SQL Viewer, and Service Account User on the server service account. The Owner role has them. The script takes every setting from your configuration file. Use the committed file of the private repository, so that a hand deployment and the next workflow run agree.

To roll back, deploy an earlier image by its digest. The summary of each workflow run names the image as a full `...@sha256:...` reference. The column `IMAGE_DIGEST` of the revisions shows the same reference:

```bash
gcloud run revisions list --service "$SERVICE" --project "$PROJECT_ID" --region "$REGION" --format 'table(metadata.name,status.imageDigest,metadata.creationTimestamp)'
deploy/gcp/deploy.sh ~/taskman-deploy/gcp/production.env <image reference>
```

Schema upgrades go forward only. With an image that has an older schema version than the database, the upgrade job fails, and the service keeps its image. Roll back only to an image with the current schema version. The next push to `staging` deploys its own image again.

## Another project or cloud

Another Google Cloud project needs its own configuration file in the private repository: copy the template again. Add a second job to the deployment workflow that calls `deploy-gcp.yml` with the new file. Each project needs its own Workload Identity Federation provider that admits the private repository.

The same image runs on another platform that gives:

- One container from the image, with environment variables.
- Secrets as files or as environment variables. Taskman reads both.
- PostgreSQL 16, through a connection URL (Uniform Resource Locator) or a unix socket.
- A one-time task that runs `taskman db upgrade` before a new image serves traffic.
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
