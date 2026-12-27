#!/bin/bash
# Thin client for the hatch-fs API service. No daemon, no mount: each command
# is a single HTTPS call to the Worker. Reads CFFS_API_BASE / CFFS_API_KEY
# from ~/hatch-os-lab/.env (or the environment).
set -euo pipefail
ENV_FILE="${ENV_FILE:-$HOME/hatch-os-lab/.env}"
if [ -f "$ENV_FILE" ]; then
  CFFS_API_BASE="${CFFS_API_BASE:-$(grep '^CFFS_API_BASE=' "$ENV_FILE" | cut -d= -f2-)}"
  CFFS_API_KEY="${CFFS_API_KEY:-$(grep '^CFFS_API_KEY=' "$ENV_FILE" | cut -d= -f2-)}"
fi
: "${CFFS_API_BASE:?CFFS_API_BASE not set}"
: "${CFFS_API_KEY:?CFFS_API_KEY not set}"
AUTH="Authorization: Bearer $CFFS_API_KEY"
api() { curl -sS -H "$AUTH" "$@"; }

cmd="${1:-}"; vol="${2:-}"
case "$cmd" in
  create)     api -X POST "$CFFS_API_BASE/v1/volumes/$vol" ;;
  info)       api "$CFFS_API_BASE/v1/volumes/$vol/info" ;;
  ls)         api "$CFFS_API_BASE/v1/volumes/$vol/list?prefix=${3:-/}${4:+&gen=$4}" ;;
  put)        api -X PUT --data-binary @"$3" "$CFFS_API_BASE/v1/volumes/$vol/file?path=$4" ;;
  get)        if [ -n "${5:-}" ]; then GEN="&gen=$5"; else GEN=""; fi
              api "$CFFS_API_BASE/v1/volumes/$vol/file?path=$3$GEN" -o "${4:-/dev/stdout}" ;;
  checkpoint) api -X POST -H 'content-type: application/json' \
                -d "{\"name\":\"$3\"}" "$CFFS_API_BASE/v1/volumes/$vol/checkpoint" ;;
  checkpoints) api "$CFFS_API_BASE/v1/volumes/$vol/checkpoints" ;;
  rollback)   api -X POST -H 'content-type: application/json' \
                -d "{\"checkpoint\":\"$3\"}" "$CFFS_API_BASE/v1/volumes/$vol/rollback" ;;
  *) echo "usage: $0 {create|info|ls|put|get|checkpoint|checkpoints|rollback} <volume> [args]" >&2; exit 2 ;;
esac
echo
