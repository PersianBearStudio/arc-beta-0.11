#!/usr/bin/env bash
# Start the A.R.C server detached, so it keeps running after the terminal closes.
#
#   ./scripts/start-server.sh                 # native Rust core when built, else Python
#   ./scripts/start-server.sh --restart       # replace a server already on the port
#   ./scripts/start-server.sh --engine python --port 8761
#
# By default the native Rust core (bin/arc-core or arc-rs/target/release/arc-core)
# is used when it has been built; otherwise the Python core (.venv/bin/python -m arc)
# is started. Output is appended to data/logs/server.out.log and server.err.log.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." && pwd)"
cd "$ROOT"

PORT=8760
HOST="127.0.0.1"
ENGINE="auto"
RESTART=0
while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="${2:?--port needs a number}"; shift 2 ;;
    --port=*) PORT="${1#*=}"; shift ;;
    --host) HOST="${2:?--host needs an address}"; shift 2 ;;
    --host=*) HOST="${1#*=}"; shift ;;
    --engine) ENGINE="${2:?--engine needs auto, rust or python}"; shift 2 ;;
    --engine=*) ENGINE="${1#*=}"; shift ;;
    --restart) RESTART=1; shift ;;
    -h|--help)
      echo "usage: start-server.sh [--port 8760] [--host 127.0.0.1] [--engine auto|rust|python] [--restart]"
      exit 0 ;;
    *) echo "unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
done

case "$ENGINE" in auto|rust|python) ;; *) echo "--engine must be auto, rust or python" >&2; exit 2 ;; esac

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then C=1; RESET=$'\033[0m'; else C=0; RESET=""; fi
c() { if [ "$C" = "1" ]; then printf '\033[38;2;%s;%s;%sm' "$1" "$2" "$3"; else printf ''; fi; }
ok()   { printf '  %s✓%s %s\n' "$(c 126 231 135)" "$RESET" "$1"; }
warn() { printf '  %s!%s %s\n' "$(c 250 204 21)" "$RESET" "$1"; }
die()  { printf '  %s✗%s %s\n' "$(c 251 92 125)" "$RESET" "$1"; exit 1; }

RUST_BIN=""
for candidate in "$ROOT/bin/arc-core" "$ROOT/arc-rs/target/release/arc-core"; do
  if [ -x "$candidate" ]; then RUST_BIN="$candidate"; break; fi
done
PY_BIN="$ROOT/.venv/bin/python"

if [ "$ENGINE" = "auto" ]; then
  if [ -n "$RUST_BIN" ]; then ENGINE="rust"; else ENGINE="python"; fi
fi
if [ "$ENGINE" = "rust" ] && [ -z "$RUST_BIN" ]; then
  die "The Rust core is not built. Run ./scripts/build-core.sh first (or pass --engine python)."
fi
if [ "$ENGINE" = "python" ] && [ ! -x "$PY_BIN" ]; then
  die "The virtual environment is missing. Run bash scripts/install.sh first."
fi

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

EXISTING="$(listener_pids)"
if [ -n "$EXISTING" ]; then
  if [ "$RESTART" = "0" ]; then
    warn "A.R.C is already listening on port $PORT (pid $(echo "$EXISTING" | tr '\n' ' ' | sed 's/ $//'))."
    printf '    Use --restart to replace it.\n'
    exit 0
  fi
  for pid in $EXISTING; do kill -TERM "$pid" 2>/dev/null || true; done
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    [ -z "$(listener_pids)" ] && break
    sleep 0.5
  done
  for pid in $(listener_pids); do kill -KILL "$pid" 2>/dev/null || true; done
  sleep 0.5
fi

LOG_DIR="$ROOT/data/logs"
mkdir -p "$LOG_DIR"
OUT="$LOG_DIR/server.out.log"
ERR="$LOG_DIR/server.err.log"
PID_FILE="$LOG_DIR/server.pid"
: > "$ERR"

if [ "$ENGINE" = "rust" ]; then
  nohup "$RUST_BIN" serve --host "$HOST" --port "$PORT" >>"$OUT" 2>>"$ERR" </dev/null &
  PID=$!
  disown "$PID" 2>/dev/null || true
  echo "$PID" > "$PID_FILE"
  printf '  %sA.R.C native core (Rust) starting%s (pid %s) …\n' "$(c 46 230 214)" "$RESET" "$PID"
else
  export PYTHONIOENCODING=utf-8 PYTHONUTF8=1
  nohup "$PY_BIN" -m arc serve --host "$HOST" --port "$PORT" >>"$OUT" 2>>"$ERR" </dev/null &
  PID=$!
  disown "$PID" 2>/dev/null || true
  echo "$PID" > "$PID_FILE"
  printf '  %sA.R.C starting%s (pid %s) …\n' "$(c 46 230 214)" "$RESET" "$PID"
fi

HEALTH_URL="http://$HOST:$PORT/api/health"
for _ in $(seq 1 60); do
  BODY="$(curl -fsS --max-time 3 "$HEALTH_URL" 2>/dev/null || true)"
  if [ -n "$BODY" ]; then
    ENGINE_UP="$(printf '%s' "$BODY" | sed -n 's/.*"engine"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')"
    TOOLS_UP="$(printf '%s' "$BODY" | sed -n 's/.*"tools"[[:space:]]*:[[:space:]]*\([0-9][0-9]*\).*/\1/p')"
    ok "A.R.C is up: http://$HOST:$PORT/ui/  (tools: ${TOOLS_UP:-?}, engine: ${ENGINE_UP:-?})"
    printf '    logs: %s\n' "$OUT"
    exit 0
  fi
  if ! kill -0 "$PID" 2>/dev/null; then
    printf '  %s✗%s The server exited immediately. Last lines of the error log:\n' "$(c 251 92 125)" "$RESET"
    tail -n 20 "$ERR" 2>/dev/null || true
    exit 1
  fi
  sleep 1
done

die "The server did not become healthy within 60s. Check $OUT and $ERR"
exit 1
