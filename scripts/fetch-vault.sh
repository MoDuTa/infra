#!/usr/bin/env bash
# 공개 배포물 취득 전용. 검증과 렌더링은 이 스크립트를 호출하지 않는다.
set -euo pipefail
umask 077
: "${VAULT_CHART_DIR:?use an external temporary directory}"
mkdir -p "$VAULT_CHART_DIR"
cd "$VAULT_CHART_DIR"

download_verified() {
  local url="$1" digest="$2" file="${1##*/}"
  [[ ! -L "$file" ]] || exit 2
  if [[ ! -e "$file" ]]; then
    curl -q --proto '=https' --proto-redir '=https' -fsSL --retry 3 --max-time 120 \
      --output "$file" "$url"
  fi
  [[ -f "$file" ]] || exit 2
  echo "$digest  $file" | shasum -a 256 -c -
}

download_verified https://helm.releases.hashicorp.com/vault-0.35.0.tgz \
  af113ee85a97e425dabd2c6a92f04cd46716a370c0dc4e66034d456647ada1de
download_verified https://helm.releases.hashicorp.com/vault-secrets-operator-1.6.2.tgz \
  0753310fc2d40f089fded7d1040e838994c8799ae7c59bd5f961ebf6361a1aa5

if [[ "$(helm version --template '{{.Version}}' 2>/dev/null || true)" != v3.22.2 ]]; then
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64) arch=linux-amd64; sha=ceb5ab7ba9f8e973a79c23fe68b5932dbf4f943cb2de0679aaf54e68794a9ffd ;;
    Linux-aarch64) arch=linux-arm64; sha=1206981b10ab2ec836a94c9b9041712baf465d58bf89841d57366d4e04c80e7d ;;
    Darwin-arm64) arch=darwin-arm64; sha=b27f240a5dd58a5a13173b90427fcd6a231f99dc8f3a5ae0246bac3766d0f189 ;;
    Darwin-x86_64) arch=darwin-amd64; sha=207f2af3587941c4556e78ed8ef00ec6cefd0c4bb9e467aed7e468c2038b7896 ;;
    *) echo "지원하지 않는 Helm 설치 환경" >&2; exit 2 ;;
  esac
  archive="helm-v3.22.2-$arch.tar.gz"
  download_verified "https://get.helm.sh/$archive" "$sha"
  [[ ! -L bin && ! -L bin/helm ]] || exit 2
  mkdir -p bin
  if [[ -e bin/helm ]]; then
    tar -xzOf "$archive" "$arch/helm" | cmp - bin/helm
  else
    tar -xzOf "$archive" "$arch/helm" > bin/helm
    chmod 700 bin/helm
  fi
  [[ "$(bin/helm version --template '{{.Version}}')" == v3.22.2 ]]
fi
