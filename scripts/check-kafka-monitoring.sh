#!/usr/bin/env bash
# Local fixtures only. Prepare the same pinned schemas as GitOps first.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${ALB_SCHEMA_DIR:?prepare the Kubernetes schemas}"
: "${GITOPS_SCHEMA_DIR:?prepare the Argo CD schemas}"
unset AWS_PROFILE AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN ARGOCD_AUTH_TOKEN
unset COMPOSE_PROFILES COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_ENV_FILES
export AWS_EC2_METADATA_DISABLED=true AWS_CONFIG_FILE=/dev/null AWS_SHARED_CREDENTIALS_FILE=/dev/null
export PYTHONDONTWRITEBYTECODE=1 KUBECONFIG=/dev/null COMPOSE_DISABLE_ENV_FILE=1
unset PYTHONOPTIMIZE
[[ -z "${DOCKER_HOST:-}" && "$(docker context inspect --format '{{.Endpoints.docker.Host}}')" == unix://* ]]
export PYTHONPATH="$PWD/scripts/monitoring/metrics"
python3 -B -m unittest discover -s "$PYTHONPATH/stream" -v
python3 -Bu -m stream.expectations
python3 -Bu -m stream.exercise
