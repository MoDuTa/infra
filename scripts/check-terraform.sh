#!/usr/bin/env bash
# 저장소 루트 외부에서도 실행 가능하다. AWS 자격 증명이나 활성 원격 상태가 필요 없다.
set -euo pipefail
cd "$(dirname "$0")/.."

case "${1:-}" in
  ""|--layout-only) ;;
  *) echo "Usage: $0 [--layout-only]" >&2; exit 2 ;;
esac

export TF_IN_AUTOMATION=1 AWS_EC2_METADATA_DISABLED=true CHECKPOINT_DISABLE=1
# 기존 .terraform 디렉터리에 저장된 원격 상태 설정과 분리한다.
scratch="$(mktemp -d "${TMPDIR:-/tmp}/moduta-tf.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT

terraform fmt -check -recursive -diff terraform
layout=terraform/modules/network/layout
export TF_DATA_DIR="$scratch/layout"
terraform -chdir="$layout" init -backend=false -input=false
terraform -chdir="$layout" validate
terraform -chdir="$layout" test

if [[ "${1:-}" == --layout-only ]]; then
  echo '주소 계산 검증 완료. 두 AWS 환경의 검증은 생략했습니다.'
  exit 0
fi

result=0
for target in sandbox demo; do
  echo "[$target] Terraform"
  root="terraform/environments/$target"
  export TF_DATA_DIR="$scratch/$target"
  if ! terraform -chdir="$root" init -backend=false -input=false -lockfile=readonly ||
     ! terraform -chdir="$root" validate; then
    echo "[$target] 초기화 또는 검증 실패" >&2
    result=1
  fi
done
exit "$result"
