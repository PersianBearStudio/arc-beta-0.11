#!/usr/bin/env bash
# A.R.C relay — one-command installer for a Linux server (VPS).
#
#   curl -fsSL https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install-relay.sh | bash
#
# What it does
#   1. installs the relay (relay/server.py) into ~/arc-relay with its own venv
#   2. generates a public client token and stores the secrets in ~/arc-relay/relay.env (chmod 600)
#   3. registers a systemd service (system or user unit) so the relay survives reboots
#   4. prints the relay URL + client token and the exact configure_relay.py command
#
# Options
#   --port N          port to listen on (default 8787)
#   --token TOKEN     public client token (default: generated arc_pub_<random>, kept across re-runs)
#   --no-systemd      do not install a service; start the relay with nohup instead
#   --uninstall       stop and remove the service and the install directory
#   --dir PATH        install directory (default ~/arc-relay)
#
# The real NVIDIA_API_KEY is read from (in order): the environment, ~/arc/.env,
# ~/arc-relay/relay.env, or an interactive prompt. It is never printed and never
# leaves this server.
set -euo pipefail

DIR="${ARC_RELAY_DIR:-$HOME/arc-relay}"
PORT=8787
TOKEN=""
USE_SYSTEMD=1
UNINSTALL=0
RAW="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main"

while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="${2:?--port needs a number}"; shift 2 ;;
    --port=*) PORT="${1#*=}"; shift ;;
    --token) TOKEN="${2:?--token needs a value}"; shift 2 ;;
    --token=*) TOKEN="${1#*=}"; shift ;;
    --no-systemd) USE_SYSTEMD=0; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    --dir) DIR="${2:?--dir needs a path}"; shift 2 ;;
    --dir=*) DIR="${1#*=}"; shift ;;
    -h|--help)
      echo "usage: install-relay.sh [--port 8787] [--token TOKEN] [--no-systemd] [--uninstall] [--dir PATH]"
      exit 0 ;;
    *) echo "unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
done

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then C=1; RESET=$'\033[0m'; DIM=$'\033[2m'; else C=0; RESET=""; DIM=""; fi
c() { if [ "$C" = "1" ]; then printf '\033[38;2;%s;%s;%sm' "$1" "$2" "$3"; else printf ''; fi; }
step() { printf '  %s▸%s %s\n' "$(c 46 230 214)" "$RESET" "$1"; }
ok()   { printf '    %s✓%s %s\n' "$(c 126 231 135)" "$RESET" "$1"; }
warn() { printf '    %s!%s %s\n' "$(c 250 204 21)" "$RESET" "$1"; }
info() { printf '      %s%s%s\n' "$DIM" "$1" "$RESET"; }
die()  { printf '    %s✗%s %s\n' "$(c 251 92 125)" "$RESET" "$1"; exit 1; }

env_value() {
  # env_value <file> <key> — print the value of KEY in a KEY=VALUE file
  [ -f "$1" ] || return 0
  sed -n "s/^[[:space:]]*$2[[:space:]]*=[[:space:]]*//p" "$1" | tail -n 1 | tr -d '\r' | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//"
}

stop_service() {
  if command -v systemctl >/dev/null 2>&1; then
    systemctl stop arc-relay.service 2>/dev/null || true
    systemctl --user stop arc-relay.service 2>/dev/null || true
  fi
  if [ -f "$DIR/relay.pid" ]; then
    kill "$(cat "$DIR/relay.pid")" 2>/dev/null || true
    rm -f "$DIR/relay.pid"
  fi
  local p
  p="$(env_value "$DIR/relay.env" ARC_PORT)"
  p="${p:-$PORT}"
  pkill -f "uvicorn server:app --host 0.0.0.0 --port $p" 2>/dev/null || true
  sleep 1
}

if [ "$UNINSTALL" = "1" ]; then
  step "Removing the A.R.C relay"
  stop_service
  if [ -f /etc/systemd/system/arc-relay.service ]; then
    sudo rm -f /etc/systemd/system/arc-relay.service && sudo systemctl daemon-reload 2>/dev/null || true
  fi
  rm -f "$HOME/.config/systemd/user/arc-relay.service"
  command -v systemctl >/dev/null 2>&1 && systemctl --user daemon-reload 2>/dev/null || true
  rm -rf "$DIR"
  ok "relay removed (service, unit files and $DIR)"
  exit 0
fi

printf '\n'
printf '  %sA.R.C relay installer%s — keeps your model key server-side\n\n' "$(c 46 230 214)" "$RESET"

# ---- python ----------------------------------------------------------------
step "Looking for Python 3.11+"
PY=""
for cand in python3.13 python3.12 python3.11 python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      PY="$cand"; break
    fi
  fi
done
[ -n "$PY" ] || die "Python 3.11+ was not found. Debian/Ubuntu: sudo apt install python3 python3-venv"
ok "$($PY --version 2>&1)"

# ---- relay source ----------------------------------------------------------
step "Installing the relay into $DIR"
mkdir -p "$DIR"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/../relay/server.py" ]; then
  cp "$SCRIPT_DIR/../relay/server.py" "$DIR/server.py"
  cp "$SCRIPT_DIR/../relay/requirements.txt" "$DIR/requirements.txt"
  ok "copied from the local checkout"
else
  command -v curl >/dev/null 2>&1 || die "curl is required to download the relay"
  curl -fsSL --max-time 60 "$RAW/relay/server.py" -o "$DIR/server.py" || die "could not download relay/server.py"
  curl -fsSL --max-time 60 "$RAW/relay/requirements.txt" -o "$DIR/requirements.txt" || die "could not download relay/requirements.txt"
  ok "downloaded from GitHub"
fi

if [ -n "${ARC_RELAY_PYTHON:-}" ]; then
  RUNPY="$ARC_RELAY_PYTHON"
  ok "using the provided Python ($RUNPY)"
else
  step "Creating the virtual environment"
  if [ ! -x "$DIR/.venv/bin/python" ]; then
    if ! "$PY" -m venv "$DIR/.venv" 2>/dev/null; then
      die "could not create a venv — on Debian/Ubuntu install python3-venv: sudo apt install python3-venv"
    fi
    ok "created $DIR/.venv"
  else
    ok "$DIR/.venv already exists"
  fi
  RUNPY="$DIR/.venv/bin/python"
  step "Installing relay dependencies"
  "$RUNPY" -m pip install --upgrade pip --quiet 2>/dev/null || true
  "$RUNPY" -m pip install -r "$DIR/requirements.txt" --quiet || die "pip could not install the relay dependencies"
  ok "fastapi + uvicorn + httpx ready"
fi

# ---- secrets ---------------------------------------------------------------
step "Preparing the relay secrets"
ENV_FILE="$DIR/relay.env"
KEY="${NVIDIA_API_KEY:-}"
if [ -z "$KEY" ]; then KEY="$(env_value "$ENV_FILE" NVIDIA_API_KEY)"; fi
if [ -z "$KEY" ]; then KEY="$(env_value "$HOME/arc/.env" NVIDIA_API_KEY)"; fi
if [ -z "$KEY" ] && [ -t 0 ]; then
  printf '    NVIDIA API key (nvapi-..., hidden): '
  IFS= read -r -s KEY
  printf '\n'
fi
if [ -z "$KEY" ]; then
  die "no NVIDIA_API_KEY found. Export it first:  export NVIDIA_API_KEY=nvapi-...  then re-run"
fi
if [ -z "$TOKEN" ]; then TOKEN="${ARC_CLIENT_TOKEN:-}"; fi
if [ -z "$TOKEN" ]; then TOKEN="$(env_value "$ENV_FILE" ARC_CLIENT_TOKEN)"; fi
if [ -z "$TOKEN" ]; then TOKEN="arc_pub_$("$RUNPY" -c 'import secrets; print(secrets.token_hex(12))')"; fi

RATE_PER_MIN="$(env_value "$ENV_FILE" ARC_RATE_PER_MIN)"; RATE_PER_MIN="${RATE_PER_MIN:-20}"
DAILY_PER_IP="$(env_value "$ENV_FILE" ARC_DAILY_PER_IP)"; DAILY_PER_IP="${DAILY_PER_IP:-200}"
DAILY_GLOBAL="$(env_value "$ENV_FILE" ARC_DAILY_GLOBAL)"; DAILY_GLOBAL="${DAILY_GLOBAL:-2000}"

umask 077
cat > "$ENV_FILE" <<ENV
NVIDIA_API_KEY=$KEY
ARC_CLIENT_TOKEN=$TOKEN
ARC_PORT=$PORT
ARC_RATE_PER_MIN=$RATE_PER_MIN
ARC_DAILY_PER_IP=$DAILY_PER_IP
ARC_DAILY_GLOBAL=$DAILY_GLOBAL
ENV
chmod 600 "$ENV_FILE"
ok "secrets saved to $ENV_FILE (mode 600)"
info "the NVIDIA key stays on this server and is never printed"

# ---- service ---------------------------------------------------------------
stop_service
STARTED=""
if [ "$USE_SYSTEMD" = "1" ] && command -v systemctl >/dev/null 2>&1; then
  step "Registering the relay service"
  UNIT="[Unit]
Description=A.R.C relay (keeps the model key server-side)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$DIR
EnvironmentFile=$ENV_FILE
ExecStart=$RUNPY -m uvicorn server:app --host 0.0.0.0 --port $PORT
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
"
  if [ "$(id -u)" = "0" ] || sudo -n true 2>/dev/null; then
    printf '%s' "$UNIT" | sudo tee /etc/systemd/system/arc-relay.service >/dev/null
    sudo systemctl daemon-reload
    if sudo systemctl enable --now arc-relay.service >/dev/null 2>&1; then STARTED="systemd"; ok "arc-relay.service enabled (system)"; fi
  fi
  if [ -z "$STARTED" ]; then
    mkdir -p "$HOME/.config/systemd/user"
    printf '%s' "$UNIT" | sed 's/WantedBy=multi-user.target/WantedBy=default.target/' > "$HOME/.config/systemd/user/arc-relay.service"
    systemctl --user daemon-reload 2>/dev/null || true
    if systemctl --user enable --now arc-relay.service >/dev/null 2>&1; then
      STARTED="systemd-user"
      ok "arc-relay.service enabled (user unit)"
      info "run: loginctl enable-linger $USER   to keep it running after logout"
    fi
  fi
fi

if [ -z "$STARTED" ]; then
  step "Starting the relay in the background"
  if curl -s --max-time 2 -o /dev/null "http://127.0.0.1:$PORT/health"; then
    die "port $PORT is already in use by another process — stop it or pass --port <other>"
  fi
  ( cd "$DIR" && set -a && . "$ENV_FILE" && set +a && setsid "$RUNPY" -m uvicorn server:app --host 0.0.0.0 --port "$PORT" >> "$DIR/relay.log" 2>&1 < /dev/null & echo $! > "$DIR/relay.pid" )
  sleep 2
  REAL_PID=""
  if command -v pgrep >/dev/null 2>&1; then
    REAL_PID="$(pgrep -f "uvicorn server:app --host 0.0.0.0 --port $PORT" | head -n 1 || true)"
  fi
  if [ -z "$REAL_PID" ] && command -v ss >/dev/null 2>&1; then
    REAL_PID="$(ss -ltnp 2>/dev/null | awk -v p=":$PORT" '$4 ~ p"$" { if (match($0, /pid=[0-9]+/)) print substr($0, RSTART+4, RLENGTH-4) }' | head -n 1 || true)"
  fi
  if [ -n "$REAL_PID" ]; then echo "$REAL_PID" > "$DIR/relay.pid"; fi
  if [ -z "$REAL_PID" ] || ! kill -0 "$REAL_PID" 2>/dev/null; then
    warn "the relay exited immediately — last log lines:"
    tail -n 15 "$DIR/relay.log" 2>/dev/null || true
    die "relay failed to start"
  fi
  ok "started (pid $REAL_PID, log $DIR/relay.log)"
fi

step "Waiting for the relay to answer"
HEALTH=""
for _ in $(seq 1 30); do
  HEALTH="$(curl -fsS --max-time 2 "http://127.0.0.1:$PORT/health" 2>/dev/null || true)"
  [ -n "$HEALTH" ] && break
  sleep 1
done
[ -n "$HEALTH" ] || die "the relay did not answer on port $PORT — check $DIR/relay.log or journalctl -u arc-relay"
ok "health: $HEALTH"
CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 -X POST "http://127.0.0.1:$PORT/v1/chat/completions" -H 'Content-Type: application/json' -d '{}' || true)"
[ "$CODE" = "401" ] && ok "token check: requests without the client token get 401"

# ---- summary ---------------------------------------------------------------
PUBLIC_IP="$(curl -fsS --max-time 5 https://api.ipify.org 2>/dev/null || true)"
if [ -z "$PUBLIC_IP" ]; then PUBLIC_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"; fi
RELAY_URL="http://${PUBLIC_IP:-YOUR_SERVER_IP}:$PORT"

printf '\n'
printf '  %s╭─ A.R.C relay is ready %s\n' "$(c 46 230 214)" "────────────────────────────────────────────$RESET"
printf '  %s│%s  relay URL     : %s\n' "$(c 46 230 214)" "$RESET" "$RELAY_URL"
printf '  %s│%s  client token  : %s\n' "$(c 46 230 214)" "$RESET" "$TOKEN"
printf '  %s│%s  health        : %s/health\n' "$(c 46 230 214)" "$RESET" "$RELAY_URL"
printf '  %s│%s  limits        : %s/min per IP · %s/day per IP · %s/day total\n' "$(c 46 230 214)" "$RESET" "$RATE_PER_MIN" "$DAILY_PER_IP" "$DAILY_GLOBAL"
printf '  %s│%s  edit limits   : %s  (then restart the service)\n' "$(c 46 230 214)" "$RESET" "$ENV_FILE"
printf '  %s╰───────────────────────────────────────────────────────────────╯%s\n' "$(c 46 230 214)" "$RESET"
printf '\n'
printf '  %sNext, on the machine with the A.R.C repo (so downloaders use the relay):%s\n' "$DIM" "$RESET"
printf '    python scripts/configure_relay.py --url %s --token %s\n' "$RELAY_URL" "$TOKEN"
printf '    git add config/arc.toml && git commit -m "config: route through the A.R.C relay" && git push\n\n'
printf '  %sTest from anywhere (replace the URL):%s\n' "$DIM" "$RESET"
printf '    curl %s/health\n' "$RELAY_URL"
printf '    curl -s -o /dev/null -w "%%{http_code}\\n" -X POST %s/v1/chat/completions -d "{}"   # -> 401\n\n' "$RELAY_URL"
printf '  %sFirewall: if the URL is not reachable from outside, open the port — e.g. sudo ufw allow %s/tcp%s\n' "$DIM" "$PORT" "$RESET"
printf '  %sHTTPS: put a domain in front of it with Caddy (see relay/Caddyfile.example) and use https://your-domain as the URL.%s\n' "$DIM" "$RESET"
printf '  %sIf this server is behind NAT (a home PC), the public IP will not work — forward the port or use a tunnel/domain.%s\n' "$DIM" "$RESET"
if [ "$STARTED" = "systemd" ]; then
  printf '  %sManage: sudo systemctl status arc-relay · sudo journalctl -u arc-relay -f%s\n' "$DIM" "$RESET"
elif [ "$STARTED" = "systemd-user" ]; then
  printf '  %sManage: systemctl --user status arc-relay · journalctl --user -u arc-relay -f%s\n' "$DIM" "$RESET"
else
  printf '  %sManage: kill $(cat %s/relay.pid) · tail -f %s/relay.log%s\n' "$DIM" "$DIR" "$DIR" "$RESET"
fi
printf '  %sRotate the token later: edit ARC_CLIENT_TOKEN in %s, restart, re-run configure_relay.py%s\n\n' "$DIM" "$ENV_FILE" "$RESET"
