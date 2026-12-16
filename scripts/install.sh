#!/usr/bin/env bash
# A.R.C one-command installer for Linux and macOS.
#
#   curl -fsSL https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.sh | bash
#
# Or, from a clone:  bash scripts/install.sh
#
# It creates ./.venv, installs the core dependencies, seeds .env and (when npm is
# available) builds the desktop UI. Nothing is installed globally.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." && pwd)"
cd "$ROOT"

SKIP_OPTIONAL=0
SKIP_UI=0
for arg in "$@"; do
  case "$arg" in
    --skip-optional) SKIP_OPTIONAL=1 ;;
    --skip-ui) SKIP_UI=1 ;;
    -h|--help)
      echo "usage: install.sh [--skip-optional] [--skip-ui]"; exit 0 ;;
  esac
done

# ---- colour ---------------------------------------------------------------
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  C=1
else
  C=0
fi
RESET=$'\033[0m'
DIM=$'\033[2m'
BOLD=$'\033[1m'

grad_line() {
  local text="$1" i=0 n=${#1}
  local denom=$(( n > 1 ? n - 1 : 1 ))
  while [ "$i" -lt "$n" ]; do
    local ch="${text:$i:1}"
    if [ "$ch" = " " ]; then printf ' '; else
      local t=$(( i * 100 / denom ))
      local r=$(( 46 + (139 - 46) * t / 100 ))
      local g=$(( 230 + (92 - 230) * t / 100 ))
      local b=$(( 214 + (246 - 214) * t / 100 ))
      if [ "$C" = "1" ]; then printf '\033[1;38;2;%d;%d;%dm%s%s' "$r" "$g" "$b" "$ch" "$RESET";
      else printf '%s' "$ch"; fi
    fi
    i=$(( i + 1 ))
  done
  printf '\n'
}

banner() {
  echo
  grad_line "    _    ____   ____"
  grad_line "   / \\  |  _ \\ / ___|"
  grad_line "  / _ \\ | |_) | |"
  grad_line " / ___ \\|  _ <| |___"
  grad_line "/_/   \\_\\_| \\_\\\\____|"
  printf '%s   Autonomous Reasoning Core%s\n' "$DIM" "$RESET"
  echo
}

step() { printf '  %s▸%s %s\n' "$(c 46 230 214)" "$RESET" "$1"; }
ok()   { printf '    %s✓%s %s\n' "$(c 126 231 135)" "$RESET" "$1"; }
warn() { printf '    %s!%s %s\n' "$(c 250 204 21)" "$RESET" "$1"; }
die()  { printf '    %s✗%s %s\n' "$(c 251 92 125)" "$RESET" "$1"; exit 1; }
c() { if [ "$C" = "1" ]; then printf '\033[38;2;%s;%s;%sm' "$1" "$2" "$3"; else printf ''; fi; }

panel() {
  echo
  printf '  %s╭─ %s %s%s\n' "$(c 46 230 214)" "$1" "────────────────────────────────────────" "$RESET"
  shift
  for row in "$@"; do printf '  %s│%s  %s\n' "$(c 46 230 214)" "$RESET" "$row"; done
  printf '  %s╰──────────────────────────────────────────────╯%s\n' "$(c 46 230 214)" "$RESET"
  echo
}

banner

# ---- python ---------------------------------------------------------------
step "Looking for Python 3.11+"
PY=""
for cand in python3.13 python3.12 python3.11 python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      PY="$cand"; break
    fi
  fi
done
[ -n "$PY" ] || die "Python 3.11+ was not found. Install it (macOS: brew install python; Linux: your package manager) and re-run."
ok "$($PY --version 2>&1)"

# ---- venv -----------------------------------------------------------------
step "Creating the virtual environment"
if [ ! -x ".venv/bin/python" ]; then
  "$PY" -m venv .venv
  ok "created .venv"
else
  ok ".venv already exists"
fi
VPY=".venv/bin/python"

step "Installing core dependencies"
"$VPY" -m pip install --upgrade pip setuptools wheel --quiet
"$VPY" -m pip install -r requirements-core.txt --quiet
ok "core dependencies installed"

if [ "$SKIP_OPTIONAL" = "0" ]; then
  step "Installing optional vision + audio packs"
  "$VPY" -m pip install "mss" "Pillow" "sounddevice" "numpy" "pyttsx3" --quiet || warn "some optional packs failed (they are optional)"
  ok "optional packs done"
fi

step "Installing the package in editable mode"
"$VPY" -m pip install -e . --quiet
ok "arc is importable"

# ---- config ---------------------------------------------------------------
step "Seeding configuration"
if [ ! -f ".env" ]; then
  cp .env.example .env
  ok "created .env from .env.example"
  warn "edit .env (or run: arc secrets set nvidia) to point at your model endpoint"
else
  ok ".env already present (left untouched)"
fi

# ---- ui -------------------------------------------------------------------
if [ "$SKIP_UI" = "0" ]; then
  step "Building the desktop UI"
  if command -v npm >/dev/null 2>&1; then
    ( cd desktop && { [ -d node_modules ] || npm install --no-audit --no-fund; } && npm run build )
    ok "UI built into desktop/dist"
  else
    warn "npm not found — skipping the UI (the API works without it)"
  fi
fi

panel "Ready" \
  "start the server : ./.venv/bin/python -m arc serve" \
  "open the UI      : http://127.0.0.1:8760/ui/" \
  "talk in terminal : ./.venv/bin/python -m arc chat" \
  "health check     : ./.venv/bin/python -m arc doctor"

printf '%s  Note: UI Automation, the virtual cursor and SAPI voices are Windows-only;\n  on Linux/macOS the kernel, tools, API and CLI run normally.%s\n\n' "$DIM" "$RESET"