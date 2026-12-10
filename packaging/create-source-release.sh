#!/usr/bin/env bash
# Create release-ready source artifacts without executing any application code.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUTPUT_DIR="${1:-$ROOT/release}"
SOURCE_REPO="$OUTPUT_DIR/aira-desktop-github-ready"
SOURCE_ZIP="$OUTPUT_DIR/aira-desktop-github-ready.zip"

require_path() {
  [[ -e "$1" ]] || { printf 'Required path is missing: %s\n' "$1" >&2; exit 1; }
}

copy_clean_tree() {
  local destination="$1"
  rm -rf "$destination"
  mkdir -p "$destination"

  tar -C "$ROOT" \
    --exclude='__pycache__' \
    --exclude='.pytest_cache' \
    --exclude='.mypy_cache' \
    --exclude='.verify-venv' \
    --exclude='.release-venv' \
    --exclude='.work' \
    --exclude='resources/wheels' \
    --exclude='node_modules' \
    --exclude='.pnpm-store' \
    --exclude='target' \
    --exclude='build' \
    --exclude='release' \
    --exclude='backups' \
    --exclude='third_party' \
    --exclude='src/app' \
    --exclude='src/dist' \
    --exclude='src/external/machinebox-guest' \
    --exclude='src/micro/machinebox' \
    -cf - \
    .gitignore COPYING README.md aira.py requirements.txt requirements-dev.txt requirements-gtk.txt pyproject.toml backend.toml.example packaging bin src/bridge src/gtk src/micro src/skills src/external resources VERSION \
    | tar -xf - -C "$destination"

  find "$destination" -type d \( -name '__pycache__' -o -name '.pytest_cache' -o -name '.mypy_cache' -o -name 'node_modules' -o -name '.verify-venv' -o -name '.release-venv' -o -name wheels \) -prune -exec rm -rf {} +
  find "$destination" -type f \( -name '*.pyc' -o -name '*.pyo' \) -delete
  rm -rf "$destination/src/micro/machinebox" "$destination/src/external/machinebox-guest"
}

archive_component() {
  local source="$1"
  local directory_name="$2"
  local archive="$3"
  local temporary
  temporary="$(mktemp -d)"
  mkdir -p "$temporary/$directory_name"
  tar -C "$source" \
    --exclude='__pycache__' \
    --exclude='.pytest_cache' \
    --exclude='.mypy_cache' \
    --exclude='.git' \
    --exclude='*.pyc' \
    -cf - . | tar -xf - -C "$temporary/$directory_name"
  (cd "$temporary" && zip -qr "$archive" "$directory_name")
  rm -rf "$temporary"
}

require_path "$ROOT/src/external/machinebox/host/pyproject.toml"
require_path "$ROOT/src/external/machinebox/guest/pyproject.toml"
require_path "$ROOT/src/external/machinebox/guest/pyproject.toml"
mkdir -p "$OUTPUT_DIR"

copy_clean_tree "$SOURCE_REPO"
(
  cd "$SOURCE_REPO"
  git init --initial-branch=main >/dev/null
  git config user.name "Chafiq El IBRAHIMI"
  git config user.email "piratheon@users.noreply.github.com"
  git remote add origin https://github.com/piratheon/aira-desktop.git
  git add -A
  git commit -m "Prepare GTK source release" >/dev/null
)
rm -f "$SOURCE_ZIP"
(cd "$OUTPUT_DIR" && zip -qr "$(basename "$SOURCE_ZIP")" "$(basename "$SOURCE_REPO")" -x '*/.git/*')

# MachineBox ships as its own combined repository (host + guest).
printf "MachineBox ships from the separate machinebox repository; skipping component archives.\n"

printf 'Created clean GitHub repository: %s\n' "$SOURCE_REPO"
printf 'Created GitHub source archive: %s\n' "$SOURCE_ZIP"
