#!/usr/bin/env bash
# Deploy Taskman to a Google Cloud environment.
#
#   deploy/gcp/deploy.sh CONFIG          build the current commit, push it, deploy it
#   deploy/gcp/deploy.sh CONFIG IMAGE    deploy a pushed image, for example to roll back
#
# CONFIG is your copy of deploy/gcp/example.env. Run the script with your own gcloud
# sign-in. Without IMAGE, the script needs a clean checkout and Docker with buildx: it
# builds taskman/Dockerfile for linux/amd64, pushes it to Artifact Registry with the
# commit as its tag, and deploys it by digest. The steps:
#
# 1. Update the schema job and run it: taskman db upgrade creates or upgrades the
#    schema. When it fails, the deployment stops: the job has the new image, and the
#    service keeps its current image.
# 2. Deploy the service. It is public: Cloud Run does not check IAM for callers, and
#    every request needs a Taskman token or a browser login. bootstrap.sh created the
#    service and made it public.
#
# A failure in step 2 leaves the job on the new image and the service on its current
# image. Deploy again, with the new image after a fix or with the previous image.
# gcloud run deploy fails when the new revision does not start.
set -euo pipefail

if [[ $# -lt 1 || $# -gt 2 ]]; then
  echo "usage: $0 CONFIG [IMAGE]" >&2
  exit 2
fi
config=$1
image=${2:-}
root=$(cd "$(dirname "$0")/../.." && pwd)
# shellcheck source=deploy/gcp/example.env
source "$config"

connection="$PROJECT_ID:$REGION:$SQL_INSTANCE"
account() { echo "$1@$PROJECT_ID.iam.gserviceaccount.com"; }
# env_vars KEY=VALUE...: one --set-env-vars value. The delimiter is ";" (gcloud's
# ^;^ syntax, gcloud topic escaping), because the allow-lists hold commas.
env_vars() {
  local IFS=';'
  echo "^;^$*"
}

common=(--project "$PROJECT_ID" --region "$REGION" --quiet)
# The database settings of the job and the service. Cloud Run sets the password from
# Secret Manager as an environment variable.
database_env=(
  TASKMAN_BACKEND=postgres
  "TASKMAN_DB_SOCKET=/cloudsql/$connection"
  "TASKMAN_DB_NAME=$DB_NAME"
  "TASKMAN_DB_USER=$DB_USER"
)
database_secret="TASKMAN_DB_PASSWORD=$SECRET_DB_PASSWORD:latest"
runtime=(
  --service-account "$(account "$SERVER_SA")"
  --set-cloudsql-instances "$connection"
  --labels app=taskman
)

# Browser login is on when GOOGLE_CLIENT_ID is set. Check it before any change.
service_env=("${database_env[@]}")
service_secrets=$database_secret
if [[ -n ${GOOGLE_CLIENT_ID:-} ]]; then
  if [[ -z ${ALLOWED_DOMAINS:-} && -z ${ALLOWED_EMAILS:-} ]]; then
    echo "Browser login needs ALLOWED_DOMAINS or ALLOWED_EMAILS in $config." >&2
    exit 2
  fi
  if [[ -z ${PUBLIC_URL:-} ]]; then
    echo "Browser login needs PUBLIC_URL in $config: the service address that bootstrap.sh prints." >&2
    exit 2
  fi
  service_env+=("TASKMAN_GOOGLE_CLIENT_ID=$GOOGLE_CLIENT_ID" "TASKMAN_PUBLIC_URL=$PUBLIC_URL")
  if [[ -n ${ALLOWED_DOMAINS:-} ]]; then
    service_env+=("TASKMAN_ALLOWED_DOMAINS=$ALLOWED_DOMAINS")
  fi
  if [[ -n ${ALLOWED_EMAILS:-} ]]; then
    service_env+=("TASKMAN_ALLOWED_EMAILS=$ALLOWED_EMAILS")
  fi
  service_secrets+=",TASKMAN_GOOGLE_CLIENT_SECRET=$SECRET_GOOGLE_CLIENT:latest"
fi

if [[ -z $image ]]; then
  if [[ -n $(git -C "$root" status --porcelain) ]]; then
    echo "The checkout $root has uncommitted changes. Commit or stash them: the image tag names one commit." >&2
    exit 2
  fi
  registry="$REGION-docker.pkg.dev"
  repository="$registry/$PROJECT_ID/$REPOSITORY/$IMAGE_NAME"
  commit=$(git -C "$root" rev-parse HEAD)
  metadata=$(mktemp)
  trap 'rm -f "$metadata"' EXIT
  echo "Building $repository:$commit"
  gcloud auth configure-docker "$registry" --quiet
  # linux/amd64: Cloud Run runs amd64 images, also when the build runs on an arm64 Mac.
  docker buildx build --platform linux/amd64 --push --tag "$repository:$commit" \
    --label "org.opencontainers.image.revision=$commit" \
    --metadata-file "$metadata" "$root/taskman"
  digest=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["containerimage.digest"])' "$metadata")
  image="$repository@$digest"
fi

echo "Upgrading the schema with $image"
gcloud run jobs deploy "$UPGRADE_JOB" "${common[@]}" --image "$image" "${runtime[@]}" \
  --set-env-vars "$(env_vars "${database_env[@]}")" \
  --set-secrets "$database_secret" \
  --args db,upgrade \
  --tasks 1 --max-retries 0 --task-timeout 10m
gcloud run jobs execute "$UPGRADE_JOB" "${common[@]}" --wait

echo "Deploying $SERVICE"
# Without --[no-]allow-unauthenticated and --[no-]invoker-iam-check, gcloud changes no
# IAM setting: the service keeps the public setting of bootstrap.sh.
gcloud run deploy "$SERVICE" "${common[@]}" --image "$image" "${runtime[@]}" \
  --set-env-vars "$(env_vars "${service_env[@]}")" \
  --set-secrets "$service_secrets" \
  --port 8080 --ingress all --cpu 1 --memory 512Mi --min-instances 0 --max-instances 3 \
  --timeout 120 \
  --liveness-probe httpGet.path=/readyz,httpGet.port=8080,periodSeconds=30,timeoutSeconds=5,failureThreshold=3

echo "Deployed $image to $PROJECT_ID"
