#!/usr/bin/env bash
# Stop a running A.R.C server started by start-server.sh.
#
#   ./scripts/stop-server.sh              # port 8760
#   ./scripts/stop-server.sh --port 8761
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." && pwd)"
cd "$ROOT"

PORT=8760
while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="${2:?--port needs a number}"; shift 2 ;;
    --port=*) PORT="${1#*=}"; shift ;;
    -h|--help) echo "usage: stop-server.sh [--port 8760]"; exit 0 ;;
    *) echo "unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
done

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then C=1; RESET=$'\033[0m'; else C=0; RESET=""; fi
c() { if [ "$C" = "1" ]; then printf '\033[38;2;%s;%s;%sm' "$1" "$2" "$3"; else printf ''; fi; }
ok()   { printf '  %s✓%s %s\n' "$(c 126 231 135)" "$RESET" "$1"; }
warn() { printf '  %s!%s %s\n' "$(c 250 204 21)" "$RESET" "$1"; }

listener_pids() {
  local pids=""
  if command -v lsof >/dev/null 2>&1; then
    pids="$(lsof -ti "tcp:$PORT" -sTCP:LISTEN 2>/dev/null || true)"
  fi
  if [ -z "$pids" ] && command -v ss >/dev/null 2>&1; then
    pids="$(ss -ltnp 2>/dev/null | awk -v p=":$PORT" '$4 ~ p"$" { if (match($0, /pid=[0-9]+/)) print substr($0, RSTART+4, RLENGTH-4) }' | sort -u || true)"
  fi
  if [ -z "$pids" ] && command -v fuser >/dev/null 2>&1; then
    pids="$(fuser "${PORT}/tcp" 2>/dev/null | tr -s ' ' '\n' | grep -E '^[0-9]+$' || true)"
  fi
  printf '%s\n' "$pids" | grep -E '^[0-9]+$' | sort -u || true
}

PIDS="$(listener_pids)"
PID_FILE="$ROOT/data/logs/server.pid"
if [ -z "$PIDS" ] && [ -f "$PID_FILE" ]; then
  RECORDED="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [ -n "$RECORDED" ] && kill -0 "$RECORDED" 2>/dev/null; then PIDS="$RECORDED"; fi
fi

if [ -z "$PIDS" ]; then
  warn "Nothing is listening on port $PORT."
  exit 0
fi

for pid in $PIDS; do kill -TERM "$pid" 2>/dev/null || true; done
for _ in 1 2 3 4 5 6 7 8 9 10; do
  [ -z "$(listener_pids)" ] && break
  sleep 0.5
done
for pid in $(listener_pids); do kill -KILL "$pid" 2>/dev/null || true; done
rm -f "$PID_FILE"
ok "A.R.C stopped (pid $(echo "$PIDS" | tr '\n' ' ' | sed 's/ $//') on port $PORT)."
