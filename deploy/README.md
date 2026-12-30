# Deploy the Taskman server

This repository gives the deployment scripts and templates. You keep the values of your environment in a configuration file outside version control, as with `.env` and `.env.example`. Git ignores `deploy/*/*.env` except the templates `example.env`. You deploy by hand or from GitHub Actions, with the same script.

| Target | What this repository gives | What you keep private | Guide |
| --- | --- | --- | --- |
| Localhost | `taskmanctl init` and its Compose file [`taskman/src/taskman/local/compose.yaml`](../taskman/src/taskman/local/compose.yaml): Postgres 16, the schema upgrade and the server on `127.0.0.1:8080` | A generated database password in `~/.local/share/taskman/server/secrets/` | [Install and start](../README.md#install-and-start) |
| Google Cloud | [`gcp/bootstrap.sh`](gcp/bootstrap.sh), [`gcp/deploy.sh`](gcp/deploy.sh), the workflow [`deploy-gcp.yml`](../.github/workflows/deploy-gcp.yml) and the template [`gcp/example.env`](gcp/example.env) | Your copy of the template | [Run the Taskman server on Google Cloud](../docs/deploy-gcp.md) |
| AWS (Amazon Web Services) | No scripts yet | — | [Another project or cloud](../docs/deploy-gcp.md#another-project-or-cloud) lists the equivalent AWS services |

A development environment, for example the cloud environment of an agent, can also deploy to Google Cloud. It gets the values as environment variables, as [Deploy from a development environment](../docs/deploy-gcp.md#deploy-from-a-development-environment) shows.

To deploy each push to `main` from GitHub Actions, follow [Deploy from GitHub Actions](../docs/deploy-gcp.md#deploy-from-github-actions).

Google Cloud, in short:

```bash
mkdir -p ~/.config/taskman
cp deploy/gcp/example.env ~/.config/taskman/gcp.env   # then set your values
deploy/gcp/bootstrap.sh ~/.config/taskman/gcp.env      # once, as a project owner
deploy/gcp/deploy.sh ~/.config/taskman/gcp.env         # build, push and deploy this commit
deploy/gcp/deploy.sh ~/.config/taskman/gcp.env IMAGE   # deploy a pushed image, for example to roll back
```
