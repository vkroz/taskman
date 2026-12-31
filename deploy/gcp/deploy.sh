#!/usr/bin/env bash
# Deploy Taskman to a Google Cloud environment.
#
#   deploy/gcp/deploy.sh CONFIG          build the current commit, push it, deploy it
#   deploy/gcp/deploy.sh CONFIG IMAGE    deploy a pushed image, for example to roll back
#
# CONFIG is your copy of deploy/gcp/example.env, or "-": the values are then
# environment variables with the names of example.env, as in a development
# environment that deploys. Run the script with your own gcloud sign-in;
# deploy-gcp.yml uses the deployer service account. Without
# IMAGE, the script needs a clean checkout: it builds taskman/Dockerfile for
# linux/amd64, pushes it to Artifact Registry with the commit as its tag, and deploys
# it by digest. BUILD_WITH selects the build: docker (the default) needs Docker with
# buildx; cloud-build builds the committed files of taskman/ with Cloud Build. The
# steps:
#
# 1. Update the schema job and run it: taskmanctl db upgrade creates or upgrades the
#    schema. When it fails, the deployment stops: the job has the new image, and the
#    service keeps its current image.
# 2. Deploy the service. It is public: Cloud Run does not check IAM for callers, and
#    every request needs a Taskman token or a Google sign-in. bootstrap.sh created the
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
if [[ $config == - ]]; then
  config="the environment"
else
  # shellcheck source=deploy/gcp/example.env
  source "$config"
fi
missing=()
for name in PROJECT_ID REGION REPOSITORY IMAGE_NAME SQL_INSTANCE DB_NAME DB_USER \
  SECRET_DB_PASSWORD SERVER_SA UPGRADE_JOB SERVICE; do
  [[ -n ${!name:-} ]] || missing+=("$name")
done
if [[ ${#missing[@]} -gt 0 ]]; then
  echo "Set ${missing[*]} in $config." >&2
  exit 2
fi
build_with=${BUILD_WITH:-docker}
if [[ $build_with != docker && $build_with != cloud-build ]]; then
  echo "BUILD_WITH must be docker or cloud-build, not $build_with." >&2
  exit 2
fi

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

# Google sign-in is on when GOOGLE_CLIENT_ID is set. Check it before any change.
service_env=("${database_env[@]}")
service_secrets=$database_secret
if [[ -n ${GOOGLE_CLIENT_ID:-} ]]; then
  if [[ -z ${ALLOWED_DOMAINS:-} && -z ${ALLOWED_EMAILS:-} ]]; then
    echo "Google sign-in needs ALLOWED_DOMAINS or ALLOWED_EMAILS in $config." >&2
    exit 2
  fi
  if [[ -z ${SECRET_GOOGLE_CLIENT:-} ]]; then
    echo "Google sign-in needs SECRET_GOOGLE_CLIENT in $config." >&2
    exit 2
  fi
  if [[ -z ${PUBLIC_URL:-} && -z ${PROJECT_NUMBER:-} ]]; then
    echo "Google sign-in needs PROJECT_NUMBER or PUBLIC_URL in $config." >&2
    exit 2
  fi
  # The same address as in bootstrap.sh.
  url=${PUBLIC_URL:-https://$SERVICE-${PROJECT_NUMBER:-}.$REGION.run.app}
  service_env+=("TASKMAN_GOOGLE_CLIENT_ID=$GOOGLE_CLIENT_ID" "TASKMAN_PUBLIC_URL=$url")
  if [[ -n ${ALLOWED_DOMAINS:-} ]]; then
    service_env+=("TASKMAN_ALLOWED_DOMAINS=$ALLOWED_DOMAINS")
  fi
  if [[ -n ${ALLOWED_EMAILS:-} ]]; then
    service_env+=("TASKMAN_ALLOWED_EMAILS=$ALLOWED_EMAILS")
  fi
  service_secrets+=",TASKMAN_GOOGLE_CLIENT_SECRET=$SECRET_GOOGLE_CLIENT:latest"
fi
# The administrators manage the tokens of all people. Without ADMINS, the server has none.
if [[ -n ${ADMINS:-} ]]; then
  service_env+=("TASKMAN_ADMINS=$ADMINS")
fi

# No command may wait for input. gcloud asks for a password only when standard input is a
# terminal, and with this variable it answers "no" when it offers to enable an API.
exec </dev/null
export CLOUDSDK_CORE_DISABLE_PROMPTS=1
if ! gcloud auth print-access-token >/dev/null 2>&1; then
  echo 'The Google Cloud sign-in is missing or expired. Run "gcloud auth login", then run this script again.' >&2
  exit 1
fi

if [[ -z $image ]]; then
  if [[ -n $(git -C "$root" status --porcelain) ]]; then
    echo "The checkout $root has uncommitted changes. Commit or stash them: the image tag names one commit." >&2
    exit 2
  fi
  registry="$REGION-docker.pkg.dev"
  repository="$registry/$PROJECT_ID/$REPOSITORY/$IMAGE_NAME"
  commit=$(git -C "$root" rev-parse HEAD)
  work=$(mktemp -d)
  trap 'rm -rf "$work"' EXIT
  echo "Building $repository:$commit with $build_with"
  if [[ $build_with == docker ]]; then
    gcloud auth configure-docker "$registry" --quiet
    # linux/amd64: Cloud Run runs amd64 images, also when the build runs on an arm64 Mac.
    docker buildx build --platform linux/amd64 --push --tag "$repository:$commit" \
      --label "org.opencontainers.image.revision=$commit" \
      --metadata-file "$work/metadata.json" "$root/taskman"
    digest=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["containerimage.digest"])' "$work/metadata.json")
  else
    # Cloud Build runs on linux/amd64. It gets the files of the commit only, so that
    # no ignored or local file goes into the image.
    git -C "$root" archive "$commit" taskman | tar -x -C "$work"
    gcloud builds submit "$work/taskman" --project "$PROJECT_ID" --tag "$repository:$commit" --quiet
    digest=$(gcloud artifacts docker images describe "$repository:$commit" --project "$PROJECT_ID" \
      --format 'value(image_summary.digest)')
  fi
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
