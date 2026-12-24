#!/usr/bin/env bash
# AWS 자격 증명이나 활성 원격 상태 없이 저장소 루트 외부에서도 실행할 수 있다.
set -euo pipefail
cd "$(dirname "$0")/.."

case "${1:-}" in
  ""|--layout-only|--no-provider) ;;
  *) echo "Usage: $0 [--layout-only|--no-provider]" >&2; exit 2 ;;
esac

export TF_IN_AUTOMATION=1 AWS_EC2_METADATA_DISABLED=true CHECKPOINT_DISABLE=1
export AWS_CONFIG_FILE=/dev/null AWS_SHARED_CREDENTIALS_FILE=/dev/null
unset AWS_PROFILE AWS_DEFAULT_PROFILE AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
# 기존 .terraform 디렉터리에 저장된 원격 상태 설정과 분리한다.
scratch="$(mktemp -d "${TMPDIR:-/tmp}/moduta-tf.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT

terraform fmt -check -recursive -diff terraform
check_local_module() {
  local root="$1"
  export TF_DATA_DIR="$scratch/${root##*/}"
  terraform -chdir="$root" init -backend=false -input=false
  terraform -chdir="$root" validate
  terraform -chdir="$root" test
}

layout=terraform/modules/network/layout
check_local_module "$layout"

if [[ "${1:-}" == --layout-only ]]; then
  echo '주소 계산 검증 완료. AWS 모듈과 두 환경의 검증은 생략했습니다.'
  exit 0
fi

# 역할과 서비스 정책은 공급자나 원격 상태 없이 독립적으로 검사한다.
check_local_module terraform/modules/node-access

# 합성 JSON으로 EKS 교체, 노드 SG 참조, RDS·Kafka 변경과 Kafka 수신 규칙을 검사한다.
result=0
if py -3 -c 'import dataclasses' 2>/dev/null; then
  runner=(py -3)
elif python3 -c 'import dataclasses' 2>/dev/null; then
  runner=(python3)
elif python -c 'import dataclasses' 2>/dev/null; then
  runner=(python)
else
  echo '변경 계획 회귀 검사에는 Python 3.7 이상이 필요합니다.' >&2
  result=1
fi
if [[ "$result" == 0 ]]; then
  "${runner[@]}" -B scripts/test_eks_replacement.py || result=1
  "${runner[@]}" -B scripts/test_node_access_changes.py || result=1
  "${runner[@]}" -B scripts/test_rds_changes.py || result=1
  "${runner[@]}" -B scripts/test_kafka_changes.py || result=1
  "${runner[@]}" -B scripts/test_kafka_ingress.py || result=1
fi

if [[ "${1:-}" == --no-provider ]]; then
  echo '주소 계산, 노드 접근 정책과 Python 회귀 검사만 실행했습니다.'
  exit "$result"
fi

# 각 모듈도 환경과 같은 잠금 파일로 검사하되 저장소에 별도 잠금을 만들지 않는다.
export TF_PLUGIN_CACHE_DIR="${TF_PLUGIN_CACHE_DIR:-$scratch/cache}"
mkdir -p "$TF_PLUGIN_CACHE_DIR"
for target in network iam eks alb-controller ecr github-oidc-ecr s3 migration-s3 rds redis kafka sandbox demo; do
  echo "[$target] Terraform"
  export TF_DATA_DIR="$scratch/data-$target"
  case "$target" in
    sandbox|demo) root="terraform/environments/$target" ;;
    *)
      module="terraform/modules/$target"
      root="$scratch/$target"
      mkdir -p "$root/tests"
      cp "$module"/*.tf terraform/environments/demo/.terraform.lock.hcl "$root/"
      # Kafka 테스트는 두 환경과 동일한 AMI 모의 데이터를 사용한다.
      cp "$module"/tests/*.hcl "$root/tests/"
      if [[ "$target" == network ]]; then
        mkdir -p "$root/layout"
        cp "$layout"/*.tf "$root/layout/"
      fi
      ;;
  esac

  if ! terraform -chdir="$root" init -backend=false -input=false -lockfile=readonly ||
     ! terraform -chdir="$root" validate ||
     ! terraform -chdir="$root" test; then
    echo "[$target] 초기화, 검증 또는 테스트 실패" >&2
    result=1
  fi
done
exit "$result"
