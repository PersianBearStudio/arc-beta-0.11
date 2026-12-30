#!/usr/bin/env bash
# Build the native A.R.C core (Rust) and place it in bin/arc-core.
#
#   bash scripts/build-core.sh
#
# The agent runtime is a Rust binary (arc-rs). This compiles it in release mode
# and copies the result to bin/arc-core, which is what start-server.sh launches.
# Needs the Rust toolchain (https://rustup.rs) and a C compiler for the bundled
# SQLite and TLS crates (gcc or clang on Linux, Xcode command line tools on macOS).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." && pwd)"
cd "$ROOT"

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then C=1; RESET=$'\033[0m'; DIM=$'\033[2m'; else C=0; RESET=""; DIM=""; fi
c() { if [ "$C" = "1" ]; then printf '\033[38;2;%s;%s;%sm' "$1" "$2" "$3"; else printf ''; fi; }
step() { printf '  %s▸%s %s\n' "$(c 46 230 214)" "$RESET" "$1"; }
ok()   { printf '    %s✓%s %s\n' "$(c 126 231 135)" "$RESET" "$1"; }
warn() { printf '    %s!%s %s\n' "$(c 250 204 21)" "$RESET" "$1"; }
die()  { printf '    %s✗%s %s\n' "$(c 251 92 125)" "$RESET" "$1"; exit 1; }

CRATE="$ROOT/arc-rs"
[ -f "$CRATE/Cargo.toml" ] || die "The Rust core crate was not found at $CRATE"
command -v cargo >/dev/null 2>&1 || die "Rust (cargo) is required. Install it from https://rustup.rs and re-run."

if ! command -v cc >/dev/null 2>&1 && ! command -v gcc >/dev/null 2>&1 && ! command -v clang >/dev/null 2>&1; then
  warn "No C compiler (gcc/clang) found — the bundled SQLite and TLS crates need one."
  if [ "$(uname -s)" = "Linux" ]; then
    warn "  Debian/Ubuntu: sudo apt install build-essential   Fedora: sudo dnf install gcc   Arch: sudo pacman -S base-devel"
  fi
fi

step "Building the native Rust core (release)"
( cd "$CRATE" && cargo build --release ) || die "cargo build failed"
ok "$(cargo --version 2>/dev/null || echo cargo)"

mkdir -p "$ROOT/bin"
# Copy next to the target and rename, so a running server keeps its inode and the
# new binary replaces it atomically.
cp "$CRATE/target/release/arc-core" "$ROOT/bin/arc-core.new"
chmod +x "$ROOT/bin/arc-core.new"
mv -f "$ROOT/bin/arc-core.new" "$ROOT/bin/arc-core"
SIZE="$(du -h "$ROOT/bin/arc-core" | cut -f1 | tr -d ' ')"
ok "Native core built: bin/arc-core ($SIZE)"
