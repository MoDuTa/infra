#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
case "${1:-}" in
  --unit) [[ $# == 1 ]]; exec python3 -B -m unittest discover -v ;;
  --station|--admin)
    [[ $# == 1 ]]
    exec python3 -B run.py "${1#--}"
    ;;
  *) echo "usage: $0 --unit | --station | --admin" >&2; exit 2 ;;
esac
