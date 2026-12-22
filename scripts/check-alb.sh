#!/usr/bin/env bash
# 두 Kustomize 구성과 로컬 Service 계약을 오프라인으로 검사한다.
set -euo pipefail
cd "$(dirname "$0")/.."
export KUBECONFIG=/dev/null PYTHONDONTWRITEBYTECODE=1
: "${ALB_SCHEMA_DIR:?kubernetes/controller/README.md의 스키마 준비 절차를 확인하세요.}"
kubectl version --client
python3 -B scripts/alb_schema.py
python3 -B -m unittest discover -s scripts -p 'test_alb_*.py' -v
