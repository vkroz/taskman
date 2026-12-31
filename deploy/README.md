# Deploy the Taskman server

| Where the server runs | How to start | Guide |
| --- | --- | --- |
| Your computer | `taskmanctl init` | [Install and start](../README.md#install-and-start) |
| Google Cloud | `gcp/bootstrap.sh`, then `gcp/deploy.sh` | [Run Taskman on Google Cloud](../docs/deploy-gcp.md) |
| Amazon Web Services (AWS) | No scripts yet | [Equivalent AWS services](../docs/deploy-gcp.md#other-clouds) |

## Files for Google Cloud

| File | Purpose |
| --- | --- |
| [`gcp/example.env`](gcp/example.env) | Template of the configuration file. Copy it to `~/.config/taskman/gcp.env` and set your values there. |
| [`gcp/bootstrap.sh`](gcp/bootstrap.sh) | Creates the infrastructure. Run it once. |
| [`gcp/deploy.sh`](gcp/deploy.sh) | Builds and deploys one version of Taskman. |
| [`gcp/github-config.sh`](gcp/github-config.sh) | Prepares the configuration in GitHub Actions. You do not run it. |

Do not commit your configuration file: this code is public. Git ignores each `.env` file in `deploy/gcp/` except the template.
