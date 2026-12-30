#!/usr/bin/env bash
# First step of deploy-gcp.yml: write the secret TASKMAN_GCP_CONFIG to the file CONFIG,
# mask its private values in the public log, and set the sign-in outputs.
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 CONFIG" >&2
  exit 2
fi
config=$1
printf '%s\n' "${TASKMAN_GCP_CONFIG:-}" >"$config"
# shellcheck source=deploy/gcp/example.env
source "$config"

# GitHub masks only whole secrets, so mask each private value.
IFS=, read -ra private <<<"${PROJECT_ID:-},${PROJECT_NUMBER:-},${PUBLIC_URL:-},${SQL_INSTANCE:-},${GOOGLE_CLIENT_ID:-},${ALLOWED_DOMAINS:-},${ALLOWED_EMAILS:-},${ADMINS:-}"
for value in "${private[@]}"; do
  [[ -z $value ]] || echo "::add-mask::$value"
done

missing=()
for name in PROJECT_ID PROJECT_NUMBER DEPLOYER_SA GITHUB_BRANCH; do
  [[ -n ${!name:-} ]] || missing+=("$name")
done
if [[ ${#missing[@]} -gt 0 ]]; then
  echo "Set ${missing[*]} in the secret TASKMAN_GCP_CONFIG of the GitHub environment taskman-${GITHUB_REF_NAME:-}." >&2
  exit 2
fi
# GitHub sets GITHUB_REF_NAME to the branch of the run.
if [[ $GITHUB_BRANCH != "${GITHUB_REF_NAME:-}" ]]; then
  echo "Stopped: the secret TASKMAN_GCP_CONFIG has GITHUB_BRANCH=$GITHUB_BRANCH, but this run deploys the branch ${GITHUB_REF_NAME:-}." >&2
  exit 1
fi
{
  # The pool and the provider that bootstrap.sh creates.
  echo "provider=projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/taskman-github/providers/taskman-$GITHUB_BRANCH"
  echo "deployer=$DEPLOYER_SA@$PROJECT_ID.iam.gserviceaccount.com"
} >>"$GITHUB_OUTPUT"
