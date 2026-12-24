#!/usr/bin/env bash
# Download the fixed public release only. The offline validator checks these digests again.
set -euo pipefail
: "${GITOPS_SCHEMA_DIR:?use an empty temporary directory}"
mkdir -p "$GITOPS_SCHEMA_DIR"
cd "$GITOPS_SCHEMA_DIR"
download() {
  local rel="$1" pin="$2" dest
  dest="${rel##*/}"
  [[ ! -e "$dest" && ! -L "$dest" ]] || exit 2
  if [[ "${GITHUB_ACTIONS:-}" == true ]]; then
    curl --proto '=https' -fsS --retry 3 --max-time 90 \
      "https://raw.githubusercontent.com/argoproj/argo-cd/v3.6.7/manifests/$rel" -o "$dest"
  else
    gh api "repos/argoproj/argo-cd/contents/manifests/$rel?ref=v3.6.7" \
      -H 'Accept: application/vnd.github.raw+json' > "$dest"
  fi
  echo "$pin  $dest" | shasum -a 256 -c -
}
download crds/application-crd.yaml 9fd0da3e7097ad6d1af614fabd5c960bc7ddb00d768c3ef485a2fda6e9460df8
download crds/appproject-crd.yaml 084150a2feccd188a1dee09cd8a3a259dfacecdfb7e10037df78900f60816482
download namespace-install.yaml 4085696c4a88727a8e7c3c8b6c847b34c894faf4fff01ec2c8f573474f17bdb7
