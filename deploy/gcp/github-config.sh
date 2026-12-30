#!/usr/bin/env bash
# The first step of .github/workflows/deploy-gcp.yml:
#
#   deploy/gcp/github-config.sh CONFIG
#
# It writes the secret DEPLOY_CONFIG to the file CONFIG, masks the private values in the
# log of the job, and sets the step outputs "provider" and "deployer", with which the
# workflow signs in to Google Cloud.
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 CONFIG" >&2
  exit 2
fi
config=$1
printf '%s\n' "${DEPLOY_CONFIG:-}" >"$config"
# shellcheck source=deploy/gcp/example.env
source "$config"

# GitHub hides a secret only where its whole value shows, so mask each value. The log
# still shows general names, for example the region and the service.
IFS=, read -ra private <<<"${PROJECT_ID:-},${PROJECT_NUMBER:-},${PUBLIC_URL:-},${SQL_INSTANCE:-},${GOOGLE_CLIENT_ID:-},${ALLOWED_DOMAINS:-},${ALLOWED_EMAILS:-},${ADMINS:-}"
for value in "${private[@]}"; do
  [[ -z $value ]] || echo "::add-mask::$value"
done

missing=()
for name in PROJECT_ID PROJECT_NUMBER DEPLOYER_SA; do
  [[ -n ${!name:-} ]] || missing+=("$name")
done
if [[ ${#missing[@]} -gt 0 ]]; then
  echo "Set ${missing[*]} in the secret DEPLOY_CONFIG of the GitHub environment gcp." >&2
  exit 2
fi
{
  # The pool and the provider that bootstrap.sh creates.
  echo "provider=projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/taskman-github/providers/github"
  echo "deployer=$DEPLOYER_SA@$PROJECT_ID.iam.gserviceaccount.com"
} >>"$GITHUB_OUTPUT"
