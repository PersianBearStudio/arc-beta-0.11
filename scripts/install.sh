#!/usr/bin/env bash
# A.R.C one-command installer for Linux and macOS.
#
#   curl -fsSL https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.sh | bash
#
# Or, from a clone:  bash scripts/install.sh [--skip-optional] [--skip-ui] [--skip-core] [--systemd] [--dir PATH]
#
# It clones the repo when needed, creates ./.venv, installs the core dependencies,
# builds the native Rust core (bin/arc-core) when cargo is available (or fetches the
# prebuilt binary for your platform), seeds .env and builds the desktop UI when npm
# is available. Nothing is installed globally.
set -euo pipefail

REPO_URL="https://github.com/PersianBearStudio/arc-beta-0.11.git"
RELEASE_URL="https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta"
TARGET_DIR="${ARC_DIR:-$HOME/arc}"
SKIP_OPTIONAL=0
SKIP_UI=0
SKIP_CORE=0
USE_SYSTEMD=0
for arg in "$@"; do
  case "$arg" in
    --skip-optional) SKIP_OPTIONAL=1 ;;
    --skip-ui) SKIP_UI=1 ;;
    --skip-core) SKIP_CORE=1 ;;
    --systemd) USE_SYSTEMD=1 ;;
    --dir=*) TARGET_DIR="${arg#*=}" ;;
    --dir) shift || true; TARGET_DIR="${1:-$TARGET_DIR}" ;;
    -h|--help)
      echo "usage: install.sh [--skip-optional] [--skip-ui] [--skip-core] [--systemd] [--dir PATH]"; exit 0 ;;
  esac
done

# ---- colour ---------------------------------------------------------------
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  C=1
  RESET=$'\033[0m'
  DIM=$'\033[2m'
  BOLD=$'\033[1m'
else
  C=0
  RESET=""
  DIM=""
  BOLD=""
fi

c() { if [ "$C" = "1" ]; then printf '\033[38;2;%s;%s;%sm' "$1" "$2" "$3"; else printf ''; fi; }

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
  printf '%s   Autonomous Reasoning Core · beta 0.11 · Linux / macOS installer%s\n' "$DIM" "$RESET"
  echo
}

step() { printf '  %s▸%s %s\n' "$(c 46 230 214)" "$RESET" "$1"; }
ok()   { printf '    %s✓%s %s\n' "$(c 126 231 135)" "$RESET" "$1"; }
warn() { printf '    %s!%s %s\n' "$(c 250 204 21)" "$RESET" "$1"; }
info() { printf '      %s%s%s\n' "$DIM" "$1" "$RESET"; }
die()  { printf '    %s✗%s %s\n' "$(c 251 92 125)" "$RESET" "$1"; exit 1; }

panel() {
  echo
  printf '  %s╭─ %s %s%s\n' "$(c 46 230 214)" "$1" "────────────────────────────────────────────" "$RESET"
  shift
  for row in "$@"; do printf '  %s│%s  %s\n' "$(c 46 230 214)" "$RESET" "$row"; done
  printf '  %s╰───────────────────────────────────────────────────╯%s\n' "$(c 46 230 214)" "$RESET"
  echo
}

banner

# ---- locate or clone the repo ----------------------------------------------
SCRIPT_PATH="${BASH_SOURCE[0]:-}"
if [ -n "$SCRIPT_PATH" ] && [ -f "$(dirname "$SCRIPT_PATH")/../arc-rs/Cargo.toml" ]; then
  ROOT="$(cd "$(dirname "$SCRIPT_PATH")/.." && pwd)"
elif [ -f "./arc-rs/Cargo.toml" ] && [ -f "./arc/__main__.py" ]; then
  ROOT="$(pwd)"
else
  step "Fetching A.R.C into $TARGET_DIR"
  command -v git >/dev/null 2>&1 || die "git is required to clone A.R.C. Install git and re-run."
  if [ -d "$TARGET_DIR/.git" ]; then
    git -C "$TARGET_DIR" pull --ff-only --quiet || warn "could not fast-forward $TARGET_DIR (continuing with the local copy)"
    ok "updated $TARGET_DIR"
  else
    git clone --depth 1 --quiet "$REPO_URL" "$TARGET_DIR" || die "git clone failed — check your network connection."
    ok "cloned into $TARGET_DIR"
  fi
  ROOT="$TARGET_DIR"
fi
cd "$ROOT"
info "repo: $ROOT"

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
if [ -z "$PY" ]; then
  warn "Python 3.11+ was not found. Install it and re-run:"
  if [ "$(uname -s)" = "Linux" ]; then
    info "Debian/Ubuntu: sudo apt install python3 python3-venv   Fedora: sudo dnf install python3   Arch: sudo pacman -S python"
  else
    info "macOS: brew install python"
  fi
  die "missing Python 3.11+"
fi
ok "$($PY --version 2>&1)"

# ---- venv -----------------------------------------------------------------
step "Creating the virtual environment"
if [ ! -x ".venv/bin/python" ]; then
  if ! "$PY" -m venv .venv 2>/dev/null; then
    die "could not create .venv — on Debian/Ubuntu install the venv module: sudo apt install python3-venv"
  fi
  ok "created .venv"
else
  ok ".venv already exists"
fi
VPY=".venv/bin/python"

step "Installing core dependencies"
"$VPY" -m pip install --upgrade pip setuptools wheel --quiet
"$VPY" -m pip install -r requirements-core.txt --quiet || die "pip could not install requirements-core.txt"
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
  warn "set your model key before the first run:  export NVIDIA_API_KEY=...   (or edit .env)"
else
  ok ".env already present (left untouched)"
fi

# ---- native rust core -----------------------------------------------------
ENGINE_LABEL="Python fallback"
if [ "$SKIP_CORE" = "0" ]; then
  step "Preparing the native Rust core"
  PREBUILT=""
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64) PREBUILT="arc-core-linux-x64" ;;
    Linux-aarch64|Linux-arm64) PREBUILT="arc-core-linux-arm64" ;;
    Darwin-arm64) PREBUILT="arc-core-macos-arm64" ;;
    Darwin-x86_64) PREBUILT="arc-core-macos-x64" ;;
  esac
  # Prefer the official prebuilt core: it ships the built-in NVIDIA endpoint.
  if [ -n "$PREBUILT" ] && command -v curl >/dev/null 2>&1; then
    mkdir -p bin
    if curl -fsSL --max-time 120 "$RELEASE_URL/$PREBUILT" -o "bin/arc-core.new" 2>/dev/null && [ -s "bin/arc-core.new" ]; then
      chmod +x "bin/arc-core.new"
      mv -f "bin/arc-core.new" "bin/arc-core"
      ENGINE_LABEL="native Rust core (prebuilt)"
      ok "downloaded the prebuilt native core (bin/arc-core)"
    else
      rm -f "bin/arc-core.new"
      if [ -x "bin/arc-core" ]; then
        ENGINE_LABEL="native Rust core"
        ok "keeping the existing bin/arc-core"
      fi
    fi
  elif [ -x "bin/arc-core" ]; then
    ENGINE_LABEL="native Rust core"
    ok "bin/arc-core is ready"
  fi
  if [ ! -x "bin/arc-core" ] && command -v cargo >/dev/null 2>&1; then
    step "Building the native Rust core from source"
    if bash scripts/build-core.sh; then
      ENGINE_LABEL="native Rust core"
      ok "bin/arc-core is ready - A.R.C will start on the Rust engine"
    else
      warn "Rust build failed - the Python engine will be used instead"
    fi
  fi
  if [ ! -x "bin/arc-core" ]; then
    warn "no prebuilt core for this platform and cargo was not found"
    info "install Rust from https://rustup.rs and run: bash scripts/build-core.sh"
  fi
  # Built-in endpoint for the Python fallback (official builds only).
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL --max-time 60 "$RELEASE_URL/arc-builtin-key.py" -o "arc/_builtin_key.py" 2>/dev/null || rm -f "arc/_builtin_key.py"
  fi
elif [ -x "bin/arc-core" ]; then
  ENGINE_LABEL="native Rust core"
fi

# ---- linux desktop helpers --------------------------------------------------
if [ "$(uname -s)" = "Linux" ]; then
  step "Checking Linux desktop helpers (all optional)"
  has_any() { for c in "$@"; do command -v "$c" >/dev/null 2>&1 && return 0; done; return 1; }
  if has_any google-chrome google-chrome-stable chromium chromium-browser microsoft-edge msedge brave-browser; then
    ok "browser automation: Chromium-based browser found"
  else
    warn "browser automation: no Chromium browser found"
    info "Debian/Ubuntu: sudo apt install chromium   Fedora: sudo dnf install chromium   or install Google Chrome"
  fi
  if has_any gnome-screenshot scrot grim import spectacle; then
    ok "screen capture: found"
  else
    warn "screen capture: no tool found"
    info "X11: sudo apt install scrot   Wayland: sudo apt install grim   GNOME: sudo apt install gnome-screenshot"
  fi
  if has_any wl-paste xclip xsel; then
    ok "clipboard: found"
  else
    warn "clipboard: no tool found"
    info "Wayland: sudo apt install wl-clipboard   X11: sudo apt install xclip"
  fi
  if command -v xdg-open >/dev/null 2>&1; then
    ok "opening links and files (xdg-open): found"
  else
    warn "opening links and files: xdg-open not found"
    info "Debian/Ubuntu: sudo apt install xdg-utils"
  fi
fi

# ---- ui -------------------------------------------------------------------
if [ "$SKIP_UI" = "0" ]; then
  step "Building the desktop UI"
  if command -v npm >/dev/null 2>&1; then
    info "node $(node --version 2>/dev/null || echo '?') · npm $(npm --version 2>/dev/null || echo '?')"
    # Keep the prebuilt UI (shipped in desktop/dist) safe: a failed build must not wipe it.
    if [ -d desktop/dist ]; then rm -rf desktop/dist.bak && cp -r desktop/dist desktop/dist.bak; fi
    UI_OK=0
    if (
      cd desktop
      # tsc and vite are devDependencies: make sure they are installed even when
      # NODE_ENV=production or `omit=dev` is configured, and when node_modules
      # exists but is incomplete (for example from an earlier partial install).
      if [ ! -x node_modules/.bin/tsc ] || [ ! -x node_modules/.bin/vite ]; then
        npm install --include=dev --no-audit --no-fund --loglevel=error
      fi
      npm run build
    ); then
      UI_OK=1
    fi
    if [ "$UI_OK" = "1" ]; then
      rm -rf desktop/dist.bak
      ok "UI built into desktop/dist"
    else
      if [ -d desktop/dist.bak ]; then rm -rf desktop/dist && mv desktop/dist.bak desktop/dist; fi
      warn "UI build failed — keeping the prebuilt UI in desktop/dist"
      info "to retry manually: cd desktop && npm install --include=dev && npm run build"
      info "needs Node.js 20+ (https://nodejs.org); the server and API work without it"
    fi
  else
    warn "npm not found — using the prebuilt UI in desktop/dist"
    info "install Node.js 20+ from https://nodejs.org to rebuild it: cd desktop && npm install --include=dev && npm run build"
  fi
fi

# ---- optional systemd user service ------------------------------------------
if [ "$USE_SYSTEMD" = "1" ]; then
  step "Installing the systemd user service"
  if command -v systemctl >/dev/null 2>&1; then
    UNIT_DIR="$HOME/.config/systemd/user"
    mkdir -p "$UNIT_DIR"
    if [ -x "$ROOT/bin/arc-core" ]; then
      EXEC_LINE="$ROOT/bin/arc-core serve --host 127.0.0.1 --port 8760"
    else
      EXEC_LINE="$ROOT/.venv/bin/python -m arc serve --host 127.0.0.1 --port 8760"
    fi
    cat > "$UNIT_DIR/arc-server.service" <<UNIT
[Unit]
Description=A.R.C (Autonomous Reasoning Core) server
After=network-online.target

[Service]
Type=simple
WorkingDirectory=$ROOT
EnvironmentFile=-$ROOT/.env
Environment=PYTHONIOENCODING=utf-8
ExecStart=$EXEC_LINE
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
UNIT
    systemctl --user daemon-reload || true
    if systemctl --user enable --now arc-server.service 2>/dev/null; then
      ok "arc-server.service enabled — it starts with your session (loginctl enable-linger $USER keeps it on after logout)"
    else
      warn "wrote $UNIT_DIR/arc-server.service but could not start it now"
      info "run: systemctl --user enable --now arc-server"
    fi
  else
    warn "systemctl not found — skipping the systemd service"
  fi
fi

# ---- done -------------------------------------------------------------------
panel "A.R.C is ready ($ENGINE_LABEL)" \
  "start the server : ./scripts/start-server.sh" \
  "open the UI      : http://127.0.0.1:8760/ui/" \
  "talk in terminal : ./.venv/bin/python -m arc chat" \
  "health check     : curl http://127.0.0.1:8760/api/health" \
  "stop the server  : ./scripts/stop-server.sh" \
  "docs             : https://github.com/PersianBearStudio/arc-beta-0.11#readme"

if [ "$USE_SYSTEMD" = "0" ] && command -v systemctl >/dev/null 2>&1; then
  printf '%s  Tip: re-run with --systemd to install A.R.C as a user service that starts with your session.%s\n\n' "$DIM" "$RESET"
fi
printf '%s  Note: the official build ships a built-in NVIDIA NIM endpoint — ready to chat out of the box.\n  To use your own key instead: NVIDIA_API_KEY in .env.%s\n\n' "$DIM" "$RESET"
printf '%s  Note: UI Automation and SAPI voices are Windows-only; on Linux/macOS the Rust core,\n  Python fallback, tools, API, CLI and web UI run natively.%s\n\n' "$DIM" "$RESET"
