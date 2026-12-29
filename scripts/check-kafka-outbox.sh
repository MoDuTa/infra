#!/usr/bin/env bash
# Use only a local Docker daemon and an isolated, disposable Compose project.
set -euo pipefail
cd "$(dirname "$0")/kafka-outbox"
[[ $# -le 1 ]] || exit 2
case "${1:-}" in
  --all)
    "$PWD/../check-kafka-outbox.sh" --legacy
    exec "$PWD/../check-kafka-outbox.sh" --recovery
    ;;
  ""|--legacy) python3 -B -m unittest discover -s tests -p 'test_contract.py' -v
              python3 -B -m unittest discover -s tests -p 'test_summary.py' -v ;;
  --unit) exec python3 -B -m unittest discover -s tests -v ;;
  --consumer|--broker|--recovery)
    mode=${1#--}
    if [[ $mode == recovery ]]; then mode=all; fi
    python3 -B -m unittest discover -s tests -p 'test_recovery*.py' -v
    python3 -B -m unittest discover -s tests -p 'test_lab.py' -v
    sha=${KAFKA_TEST_SHA:-$(git rev-parse HEAD)}
    exec python3 -B lab.py "$mode" "$sha"
    ;;
  *) echo "usage: $0 [--unit|--legacy|--consumer|--broker|--recovery|--all]" >&2; exit 2 ;;
esac

docker compose version
endpoint=${DOCKER_HOST:-$(docker context inspect --format '{{.Endpoints.docker.Host}}')}
[[ $endpoint == unix://* ]] || { echo "Local Unix socket required" >&2; exit 1; }
unset DOCKER_CONTEXT COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_PROFILES COMPOSE_ENV_FILES
export DOCKER_HOST="$endpoint" COMPOSE_DISABLE_ENV_FILE=1
docker info --format 'Docker engine {{.ServerVersion}}'
results=$(mktemp -d "${TMPDIR:-/tmp}/moduta-outbox.XXXXXXXX")
echo "Evidence directory: $results"
project="moduta-return-$(python3 -c 'import secrets;print(secrets.token_hex(10))')"
compose=(docker compose --env-file /dev/null -p "$project" -f compose.yaml)
label="com.docker.compose.project=$project"
echo "Project: $project"

check_empty() {
  local containers networks volumes
  containers=$(docker ps -aq --filter "label=$label") || return 1
  networks=$(docker network ls -q --filter "label=$label") || return 1
  volumes=$(docker volume ls -q --filter "label=$label") || return 1
  [[ -z "$containers$networks$volumes" ]]
}
cleanup() {
  local status=$?
  trap - EXIT
  trap '' INT TERM
  "${compose[@]}" down --volumes --timeout 10 || status=1
  # Only the project-specific probe image belongs to this run.
  if docker image inspect "$project-probe" >/dev/null 2>&1; then
    docker image rm "$project-probe" >/dev/null || status=1
  fi
  if check_empty; then
    echo "No containers, networks or volumes remain for $project"
  else
    echo "Check remaining resources for $project" >&2
    status=1
  fi
  exit "$status"
}
"${compose[@]}" config --quiet
check_empty
if docker image inspect "$project-probe" >/dev/null 2>&1; then exit 1; fi
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
"${compose[@]}" build probe
"${compose[@]}" up -d db kafka
[[ $(docker network inspect "${project}_default" --format '{{.Internal}}') == true ]]
"${compose[@]}" exec -T kafka /opt/kafka/bin/kafka-topics.sh --version | tee "$results/kafka-version"
grep -Eq '^4\.4\.0([[:space:]]|$)' "$results/kafka-version"
"${compose[@]}" up -d --no-deps probe
probe=$("${compose[@]}" ps -aq probe)
[[ -n "$probe" ]]
docker wait "$probe" > "$results/exit-code" &
wait "$!"
docker logs "$probe" > "$results/report.json"
[[ $(cat "$results/exit-code") == 0 ]]
python3 -B summary.py "$results/report.json"
