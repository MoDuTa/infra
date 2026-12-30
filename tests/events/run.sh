#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export STATION_IMAGE=unused
export STATS_SALT="$(openssl rand -base64 32)"
export PREFIX="events-$(openssl rand -hex 10)"
export BACKEND_DIR="$(mktemp -d)"
dc() { docker compose --env-file /dev/null -p "$PREFIX" -f compose.yaml "$@"; }
probe() { dc exec -T probe python -Bu /suite/check.py "$1"; }
cleanup() {
  rc=$?
  trap - EXIT
  if (( rc )); then
    dc ps -a || true
    for app in mileage statistics history; do
      echo "Diagnostics $app"
      dc logs --tail 300 "$app" 2>/dev/null |
        grep -Eo '[a-zA-Z0-9_.]+(Exception|Error)|APPLICATION FAILED TO START|Started [A-Za-z]+Application|SQLState: [0-9A-Z]{5}' |
        sort | uniq -c | tail -25 || true
    done
  fi
  dc down -v --remove-orphans || rc=1
  for app in mileage statistics rental-central probe; do
    if docker image inspect "$PREFIX-$app" >/dev/null 2>&1; then
      docker image rm "$PREFIX-$app" >/dev/null || rc=1
    fi
  done
  rm -rf -- "$BACKEND_DIR"
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
dc config -q
python3 -B build_services.py
docker build -t "$PREFIX-probe" ../../scripts/kafka-outbox
dc up -d --wait --wait-timeout 150 db redis kafka probe
probe init
dc up -d mileage statistics history
probe baseline
dc stop -t 35 mileage
probe lag
dc start mileage
probe catchup
dc stop -t 35 kafka
probe outage
dc start kafka
probe recovery
