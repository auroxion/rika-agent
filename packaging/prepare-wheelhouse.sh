#!/usr/bin/env bash
# Rebuild all shipped Aira micro-library wheels from this checkout before packaging.
set -Eeuo pipefail
IFS=$'\n\t'

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WHEELS="$ROOT/resources/wheels"
PYTHON="${PYTHON:-$ROOT/.venv/bin/python}"
UV="${UV:-$(command -v uv || true)}"
if [[ ! -x "$PYTHON" ]]; then
  # `-x python3` tests a file in the current directory, not the command on PATH.
  PYTHON="$(command -v "${PYTHON_FALLBACK:-python3}" || true)"
fi
[[ -n "$UV" && -x "$UV" ]] || { printf 'uv is required to prepare the wheelhouse\n' >&2; exit 1; }

# Ship only the reviewed runtime wheels; scaffolding stubs must never be
# packaged just because a pyproject.toml exists (audit S2). This list is
# verified against the bridge's direct imports by packaging/verify_release_surface.py.
AIRA_RUNTIME_WHEEL_NAMES=(
  "activity_journal"
  "agent_loop"
  "background_worker"
  "bot_hosts"
  "chat_machine_coordinator"
  "command_router"
  "computer_session"
  "context_compact"
  "conversation_runtime"
  "desktop_store"
  "global_memory"
  "local_vault"
  "mcp_bridge"
  "mcp_runtime"
  "prompt_kit"
  "provider_orchestrator"
  "resilience_kit"
  "scheduler"
  "settings_console"
  "skill_registry"
  "tool_gateway"
  "work_trace_projection"
  "workspace_service"
)

[[ -x "$PYTHON" ]] || { printf 'Python interpreter unavailable: %s\n' "$PYTHON" >&2; exit 1; }
# The wheelhouse is a build artifact (gitignored); create it when absent so
# fresh CI checkouts can populate it from scratch.
mkdir -p "$WHEELS"
project_count="$(find "$ROOT/src/micro" -mindepth 2 -maxdepth 2 -name pyproject.toml | wc -l)"
[[ "$project_count" -gt 0 ]] || { printf 'no micro-library projects found under %s\n' "$ROOT/src/micro" >&2; exit 1; }

# This directory is a generated offline build artifact. Start clean so stale
# third-party dependency wheels cannot silently affect a later release build.
find "$WHEELS" -maxdepth 1 -type f -name '*.whl' -delete

for name in "${AIRA_RUNTIME_WHEEL_NAMES[@]}"; do
  rm -f "$WHEELS/${name}"-*.whl
done

PROJECTS=()
for name in "${AIRA_RUNTIME_WHEEL_NAMES[@]}"; do
  project="$ROOT/src/micro/${name//_/-}"
  [[ -f "$project/pyproject.toml" ]] || { printf 'missing reviewed micro project: %s\n' "$project" >&2; exit 1; }
  PROJECTS+=("$project")
done
# All reviewed micro-libraries use setuptools as their PEP 517 backend.
# Provision it once in the selected interpreter, then reuse that environment
# for every local build instead of resolving setuptools in 22 isolated envs.
"$UV" pip install --python "$PYTHON" 'setuptools>=68'
BUILD_VENV="$(cd "$(dirname "$PYTHON")/.." && pwd)"
export VIRTUAL_ENV="$BUILD_VENV"
export PATH="$BUILD_VENV/bin:$PATH"

printf 'Building %s reviewed Aira runtime wheels with uv...\n' "${#PROJECTS[@]}"
for project in "${PROJECTS[@]}"; do
  "$UV" build --no-build-isolation --wheel --out-dir "$WHEELS" "$project"
done

: > "$WHEELS/local-wheels.txt"
shopt -s nullglob
for name in "${AIRA_RUNTIME_WHEEL_NAMES[@]}"; do
  matches=("$WHEELS/${name}"-*.whl)
  [[ "${#matches[@]}" -eq 1 ]] || {
    printf 'expected exactly one wheel for %s, found %s\n' "$name" "${#matches[@]}" >&2
    exit 1
  }
  basename "${matches[0]}" >> "$WHEELS/local-wheels.txt"
done
sort -o "$WHEELS/local-wheels.txt" "$WHEELS/local-wheels.txt"

cat > "$WHEELS/runtime-requirements.txt" <<'EOF'
fastapi>=0.110,<1
uvicorn>=0.27,<1
websockets>=12,<16
pydantic>=2,<3
argon2-cffi>=23,<26
cryptography>=42,<51
PyYAML>=6,<7
EOF

# Resolve and install the complete runtime dependency set into a generated,
# relocatable staging directory. AppImage assembly then copies this prepared
# tree; it never invokes pip or resolves dependencies itself.
RUNTIME_SITE="$WHEELS/site-packages"
rm -rf "$RUNTIME_SITE"
mkdir -p "$RUNTIME_SITE"
LOCAL_WHEELS=()
for name in "${AIRA_RUNTIME_WHEEL_NAMES[@]}"; do
  matches=("$WHEELS/${name}"-*.whl)
  [[ "${#matches[@]}" -eq 1 ]] || { printf 'missing local wheel for %s\n' "$name" >&2; exit 1; }
  LOCAL_WHEELS+=("${matches[0]}")
done
# Third-party dependencies only. The reviewed Aira packages ship as source at
# share/aira-desktop/micro in both packages, so installing them here as well
# would put two copies of the same module on the path and let the wheel win.
# Resolve for the interpreter the packages actually ship, on the oldest glibc the
# wheels may assume. Resolving with the builder's own Python produces wheels tied
# to that ABI, which is a package that only works on the machine that built it.
#
# The target version must be the bundled interpreter's version, not merely a
# supported one: extension modules are tagged per version, and a cp310
# pydantic_core silently fails to load on the 3.12 interpreter beside it. That
# leaves pydantic_core's stub directory importable as a namespace package, so the
# failure surfaces far away as "cannot import name ... (unknown location)".
AIRA_TARGET_PYTHON="${AIRA_TARGET_PYTHON:-3.12}"
AIRA_TARGET_PLATFORM="${AIRA_TARGET_PLATFORM:-x86_64-manylinux_2_28}"
"$UV" pip install --target "$RUNTIME_SITE" \
  --python-version "$AIRA_TARGET_PYTHON" \
  --python-platform "$AIRA_TARGET_PLATFORM" \
  -r "$WHEELS/runtime-requirements.txt"

(
  cd "$WHEELS"
  find . -maxdepth 1 -type f \( -name '*.whl' -o -name 'local-wheels.txt' -o -name 'runtime-requirements.txt' \) -printf '%f\n' | sort | xargs sha256sum > SHA256SUMS
  sha256sum -c SHA256SUMS
  find site-packages -type f -print0 | sort -z | xargs -0 sha256sum > SITE-PACKAGES-SHA256SUMS
  sha256sum -c SITE-PACKAGES-SHA256SUMS
)

printf 'Local wheelhouse refresh complete.\n'
