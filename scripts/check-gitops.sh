#!/usr/bin/env bash
# Local, credential-free validation. Schema acquisition is separate.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${ALB_SCHEMA_DIR:?prepare the OpenAPI schemas first}"
: "${GITOPS_SCHEMA_DIR:?prepare the pinned Argo CD release first}"
: "${VAULT_CHART_DIR:?prepare pinned charts with scripts/fetch-vault.sh first}"
export PYTHONDONTWRITEBYTECODE=1 KUBECONFIG=/dev/null
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_PROFILE ARGOCD_SERVER ARGOCD_AUTH_TOKEN
export AWS_EC2_METADATA_DISABLED=true AWS_CONFIG_FILE=/dev/null AWS_SHARED_CREDENTIALS_FILE=/dev/null
python3 -B scripts/gitops/cli.py validate
python3 -B -m unittest discover -s scripts/gitops -p 'test_*.py' -v
