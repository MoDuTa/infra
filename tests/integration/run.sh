#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
: "${BACKEND_REPO:?set absolute path of backend checkout}"
ref=${BACKEND_REF:-HEAD}
sha=$(git -C "$BACKEND_REPO" rev-parse --verify "$ref^{commit}")
docker compose version
docker info >/dev/null
tmp=$(mktemp -d)
export BACKEND_DIR="$tmp/backend"
project="station-$(basename "$tmp" | tr -cd '[:alnum:]' | tr '[:upper:]' '[:lower:]')"
export STATION_IMAGE="moduta/$project:local"
dc() { docker compose -p "$project" -f compose.yaml "$@"; }
cleanup() {
  rc=$?
  trap - EXIT
  if (( rc )); then
    dc ps -a || true
    # Only emit known lifecycle markers and Java exception types, never log payloads.
    for svc in db redis kafka seoul daejeon; do
      echo "[$svc] recent diagnostics"
      dc logs --no-color --tail 100 "$svc" 2>/dev/null |
        grep -Eo '([A-Za-z0-9_.]+Exception|[A-Za-z0-9_.]+Error|Started StationApplication|APPLICATION FAILED TO START|Successfully applied [0-9]+ migrations?|database system is ready|Ready to accept connections|SQL State +: [0-9A-Z]{5})' |
        tail -15 || true
    done
  fi
  dc down -v --remove-orphans || rc=1
  docker image rm "$STATION_IMAGE" >/dev/null 2>&1 || true
  filter="label=com.docker.compose.project=$project"
  for resource in container volume network; do
    args=()
    if [[ $resource == container ]]; then args+=(--all); fi
    ids=$(docker "$resource" ls -q --filter "$filter" "${args[@]}") || rc=1
    if [[ -n $ids ]]; then echo "Residual $resource" >&2; rc=1; fi
  done
  if docker image inspect "$STATION_IMAGE" >/dev/null 2>&1; then rc=1; fi
  if (( rc == 0 )); then echo "Cleanup verified: no project resources or Station image"; fi
  rm -rf -- "$tmp"
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
mkdir "$BACKEND_DIR"
echo "infra $(git rev-parse HEAD) backend $sha"
git -C "$BACKEND_REPO" archive "$sha" | tar -x -C "$BACKEND_DIR"
dc config -q
docker run --rm --user "$(id -u):$(id -g)" -e GRADLE_USER_HOME=/tmp/gradle -e JAVA_TOOL_OPTIONS=-Duser.home=/tmp -v "$BACKEND_DIR:/src" -w /src eclipse-temurin:21-jdk \
  sh gradlew --no-daemon :services:station:bootJar
docker build --build-arg MODULE_DIR=services/station -t "$STATION_IMAGE" "$BACKEND_DIR"
dc up -d --wait --wait-timeout 180 db redis kafka
dc up -d seoul daejeon
sql() { dc exec -T db psql -X -U postgres -d moduta -v ON_ERROR_STOP=1 "$@"; }
seed() {
  local tenant=$1 schema="r${1}_station"
  for ((i=0;i<90;i++)); do
    if [[ $(sql -Atc "SELECT to_regclass('$schema.tenant_snapshot') IS NOT NULL") == t ]]; then
      sql -v schema="$schema" -v tenant="$tenant" -v city="$2" -v id="$3" -v name="$4" \
        -v lat="$5" -v lon="$6" -v stock="$7" -v district="$8" -v dong="$9" < seed.sql
      dc exec -T redis redis-cli -e SET "tenant:status:$tenant" \
        "{\"tenantId\":\"$tenant\",\"operationStatus\":\"ACTIVE\",\"flags\":{\"isMapVisible\":true},\"appliedNo\":3,\"latestChangeNo\":3}"
      return
    fi
    if [[ -n $(dc ps --status exited -q seoul daejeon) ]]; then return 1; fi
    sleep 2
  done
  echo "$schema migration timeout" >&2
  return 1
}
seed 001 서울 001-0193d4e7-1da0-7fa4-a501-f4c7b1632001 '시청 시험소' 37.565 126.985 4 11140 1114052000
seed 002 대전 002-0193d4e7-1da0-7fa4-a501-f4c7b1632002 '둔산 시험소' 36.355 127.385 2 30170 3017055000
dc run --rm --no-deps probe
