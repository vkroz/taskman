# Deploy the Taskman server

This public repository gives the deployment scripts and templates. You keep the values of your environment, and run your deployments, in a private repository of your own, as with `.env` and `.env.example`. The logs of a public repository are public, so a deployment from here would show your project names. Git ignores `deploy/*/*.env` except the templates.

| Target | What this repository gives | What you keep private | Guide |
| --- | --- | --- | --- |
| Localhost | [`taskman/compose.yaml`](../taskman/compose.yaml): Postgres 16, the schema upgrade and the server on `127.0.0.1:8080` | A generated database password in `taskman/.secrets/` | [Run the server in a container](../README.md#run-the-server-in-a-container) |
| Google Cloud | [`gcp/bootstrap.sh`](gcp/bootstrap.sh), [`gcp/deploy.sh`](gcp/deploy.sh), the reusable workflow [`deploy-gcp.yml`](../.github/workflows/deploy-gcp.yml), and the templates [`gcp/example.env`](gcp/example.env) and [`gcp/example-workflow.yml`](gcp/example-workflow.yml) | A private repository with your copies of both templates | [Run the Taskman server on Google Cloud](../docs/deploy-gcp.md) |
| AWS (Amazon Web Services) | No scripts yet | — | [Another project or cloud](../docs/deploy-gcp.md#another-project-or-cloud) lists the equivalent AWS services |

Google Cloud, in short:

```bash
cp deploy/gcp/example.env ~/taskman-deploy/gcp/production.env   # in your private repository; set your values
deploy/gcp/bootstrap.sh ~/taskman-deploy/gcp/production.env      # once, as a project owner
cp deploy/gcp/example-workflow.yml ~/taskman-deploy/.github/workflows/deploy.yml
```

Commit both files to the private repository and run its workflow. To deploy each push to `staging` automatically, set the secrets `DEPLOY_REPOSITORY` and `DEPLOY_DISPATCH_TOKEN` on this repository.
