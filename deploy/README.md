# Deploy the Taskman server

The repository gives the deployment scripts and templates. You give the values of your environment in a configuration file outside version control, as with `.env` and `.env.example`. Git ignores `deploy/*/*.env` except the templates `example.env`.

| Target | What the repository gives | Your configuration | Guide |
| --- | --- | --- | --- |
| Localhost | [`taskman/compose.yaml`](../taskman/compose.yaml): Postgres 16, the schema upgrade and the server on `127.0.0.1:8080` | A generated database password in `taskman/.secrets/` | [Run the server in a container](../README.md#run-the-server-in-a-container) |
| Google Cloud | [`gcp/bootstrap.sh`](gcp/bootstrap.sh), [`gcp/deploy.sh`](gcp/deploy.sh) and the workflow [`deploy-gcp.yml`](../.github/workflows/deploy-gcp.yml) | A copy of [`gcp/example.env`](gcp/example.env), and the same content in the variable `DEPLOY_CONFIG` of the GitHub environment `gcp` | [Run the Taskman server on Google Cloud](../docs/deploy-gcp.md) |
| AWS (Amazon Web Services) | No scripts yet | — | [Another project or cloud](../docs/deploy-gcp.md#another-project-or-cloud) lists the equivalent AWS services |

Google Cloud, in short:

```bash
cp deploy/gcp/example.env ~/.config/taskman/gcp.env   # then set your values
deploy/gcp/bootstrap.sh ~/.config/taskman/gcp.env      # once, as a project owner
deploy/gcp/deploy.sh ~/.config/taskman/gcp.env IMAGE   # by hand; the workflow does this on each push to staging
```
