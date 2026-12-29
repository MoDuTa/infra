#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
: "${BACKEND_REPO:?absolute path}" "${WEB_REPO:?absolute path}"
tmp=$(mktemp -d)
export BACKEND_DIR="$tmp/backend"
export PREFIX="auth-$(openssl rand -hex 6)"
export LIMIT_KEY="$(openssl rand -hex 32)"
export STATION_IMAGE=unused
dc() { docker compose -p "$PREFIX" -f compose.yaml "$@"; }
cleanup() {
  rc=$?
  trap - EXIT
  if (( rc )); then
    dc ps -a || true
    for svc in account tenant gateway web; do
      echo "Diagnostics $svc"
      dc logs --tail 150 "$svc" 2>/dev/null |
        grep -Eo '[A-Za-z0-9_.]+(Exception|Error)|APPLICATION FAILED TO START|Started [A-Za-z]+Application|SQL State +: [0-9A-Z]{5}' | tail -15 || true
    done
  fi
  dc down -v --remove-orphans || rc=1
  for name in account tenant gateway web probe; do
    if docker image inspect "$PREFIX-$name" >/dev/null 2>&1; then
      docker image rm "$PREFIX-$name" >/dev/null || rc=1
    fi
  done
  rm -rf -- "$tmp"
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
extract() {
  local sha
  sha=$(git -C "$1" rev-parse --verify "$2^{commit}")
  echo "$3: $sha"
  mkdir "$tmp/$3"
  git -C "$1" archive "$sha" | tar -x -C "$tmp/$3"
}
extract "$BACKEND_REPO" "${BACKEND_REF:-HEAD}" backend
extract "$WEB_REPO" "${WEB_REF:-HEAD}" web
dc config -q
docker build -t "$PREFIX-probe" .
docker build -t "$PREFIX-web" "$tmp/web"
docker run --rm --user "$(id -u):$(id -g)" -e GRADLE_USER_HOME=/tmp/gradle -e JAVA_TOOL_OPTIONS=-Duser.home=/tmp \
  -v "$BACKEND_DIR:/src" -w /src eclipse-temurin:21-jdk sh gradlew --no-daemon \
  :services:account:bootJar :services:tenant:bootJar :gateway:bootJar
for module in services/account services/tenant gateway; do
  docker build --build-arg MODULE_DIR="$module" -t "$PREFIX-${module##*/}" "$BACKEND_DIR"
done
dc up -d --wait --wait-timeout 180 db redis kafka
dc run --rm --no-deps probe setup.py
dc up -d account tenant gateway web
dc run --rm --no-deps probe verify.py
