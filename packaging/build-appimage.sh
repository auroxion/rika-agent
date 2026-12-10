#!/usr/bin/env bash
# Build a dedicated x86_64 AppImage for Aira Desktop's native GTK frontend.
# This script is intentionally separate from build-appimage.sh, which builds
# the archived Tauri/WebKit artifact.
set -Eeuo pipefail
IFS=$'\n\t'

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-$ROOT/.venv/bin/python}"
if [[ ! -x "$PYTHON" ]]; then
  # `-x python3` tests a file in the current directory, not the command on PATH.
  PYTHON="$(command -v "${PYTHON_FALLBACK:-python3}" || true)"
fi
ARCH="${ARCH:-x86_64}"
VERSION="${AIRA_VERSION:-$(cat "$ROOT/VERSION" | tr -d "[:space:]")}"
OUT_DIR="$ROOT/release"
APPDIR="$ROOT/build/gtk-appimage/Aira-Desktop.AppDir"
OUTPUT="$OUT_DIR/aira-desktop-gtk-${VERSION}-${ARCH}.AppImage"
APPIMAGETOOL="${APPIMAGETOOL:-$ROOT/build/deps/appimagetool-x86_64.AppImage}"
WHEELS="$ROOT/resources/wheels"
GTK_RUNTIME_PREFIX="${AIRA_GTK_RUNTIME_PREFIX:-$ROOT/build/gtk-422-runtime/prefix}"
GTK_RUNTIME_MANIFEST="$GTK_RUNTIME_PREFIX/aira-runtime-versions.txt"
GTK_RUNTIME_BUILDER="$ROOT/packaging/build-gtk-runtime.sh"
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

fail() { printf 'GTK AppImage build error: %s\n' "$*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || fail "missing required command: $1"; }
find_one() {
  local pattern="$1" candidate
  candidate="$(find /usr/lib /usr/lib64 -maxdepth 2 \( -type f -o -type l \) -name "$pattern" 2>/dev/null | sort | head -n 1 || true)"
  [[ -n "$candidate" ]] || fail "required system runtime file not found: $pattern"
  printf '%s\n' "$candidate"
}
copy_file() {
  local source="$1" destination="$2"
  [[ -e "$source" || -L "$source" ]] || fail "missing source file: $source"
  mkdir -p "$(dirname "$destination")"
  cp -aL "$source" "$destination"
}
copy_matching() {
  local directory="$1" pattern="$2" file
  [[ -d "$directory" ]] || fail "missing source directory: $directory"
  while IFS= read -r -d '' file; do
    copy_file "$file" "$APPDIR/usr/lib/$(basename "$file")"
  done < <(find "$directory" -maxdepth 1 \( -type f -o -type l \) -name "$pattern" -print0)
}

[[ "$(uname -s)" == "Linux" ]] || fail "AppImage builds require Linux"
[[ "$ARCH" == "x86_64" ]] || fail "only the verified x86_64 GTK bundle is supported"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z.-]+)?$ ]] || fail "invalid product version: $VERSION (expected semantic version, optionally with a prerelease suffix)"
for command in bash find sort cp install sed awk sha256sum tar; do need "$command"; done
[[ -x "$PYTHON" ]] || fail "Python interpreter is unavailable: $PYTHON"
wheelhouse_ready=0
if [[ -r "$WHEELS/SHA256SUMS" && -r "$WHEELS/SITE-PACKAGES-SHA256SUMS" && -r "$WHEELS/runtime-requirements.txt" ]]; then
  if (cd "$WHEELS" && sha256sum -c SHA256SUMS >/dev/null 2>&1 && sha256sum -c SITE-PACKAGES-SHA256SUMS >/dev/null 2>&1) && \
     "$PYTHON" "$ROOT/packaging/verify_release_surface.py" >/dev/null 2>&1; then
    wheelhouse_ready=1
  fi
fi
if [[ "$wheelhouse_ready" != 1 ]]; then
  bash "$ROOT/packaging/prepare-wheelhouse.sh"
fi
if [[ ! -x "$APPIMAGETOOL" ]]; then
  need curl
  mkdir -p "$(dirname "$APPIMAGETOOL")"
  printf 'Downloading AppImage build dependency...\n'
  curl --fail --location --retry 3 \
    https://github.com/AppImage/AppImageKit/releases/download/continuous/appimagetool-x86_64.AppImage \
    -o "$APPIMAGETOOL"
  chmod 0755 "$APPIMAGETOOL"
fi
"$PYTHON" -c 'import sys; assert sys.version_info[:2] in {(3, 12), (3, 13), (3, 14)}, sys.version' || fail "Python 3.12, 3.13, or 3.14 is required"

PY_MAJOR_MINOR="$($PYTHON -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
PY_STDLIB="$($PYTHON -c 'import sysconfig; print(sysconfig.get_path("stdlib"))')"
PY_DYNLOAD="$($PYTHON -c 'import sysconfig; print(sysconfig.get_config_var("DESTSHARED"))')"
PY_SITE_SYSTEM="$($PYTHON -c 'import pathlib, gi; print(pathlib.Path(gi.__file__).resolve().parent.parent)')"
[[ -d "$PY_STDLIB" && -d "$PY_DYNLOAD" && -d "$PY_SITE_SYSTEM/gi" ]] || fail "Python standard library or PyGObject system package is missing"

if [[ ! -f "$GTK_RUNTIME_MANIFEST" ]]; then
  bash "$GTK_RUNTIME_BUILDER"
fi
grep -Fx 'GTK_RUNTIME_GTK=4.22.4' "$GTK_RUNTIME_MANIFEST" >/dev/null || fail "the bundled GTK runtime is not 4.22.4"
grep -Fx 'GTK_RUNTIME_ADWAITA=1.9.3' "$GTK_RUNTIME_MANIFEST" >/dev/null || fail "the bundled libadwaita runtime is not 1.9.3"
RUNTIME_LIBDIR="$GTK_RUNTIME_PREFIX/lib"
GI_SOURCE="$RUNTIME_LIBDIR/girepository-1.0"
RUNTIME_PYGOBJECT="$GTK_RUNTIME_PREFIX/lib/python3/dist-packages/gi"
HOST_GTK_LIBRARY="$(find_one 'libgtk-4.so.1')"
HOST_LIBDIR="$(dirname "$HOST_GTK_LIBRARY")"
[[ -f "$RUNTIME_LIBDIR/libgtk-4.so.1" && -f "$RUNTIME_LIBDIR/libadwaita-1.so.0" ]] || fail "GTK 4.22.4 runtime libraries are missing"
[[ -f "$GI_SOURCE/Gtk-4.0.typelib" && -f "$GI_SOURCE/Adw-1.typelib" ]] || fail "GTK 4.22.4 runtime typelibs are missing"
[[ -d "$RUNTIME_PYGOBJECT" ]] || fail "matching PyGObject binding is missing from the GTK runtime"

rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/lib" "$APPDIR/usr/share" "$APPDIR/usr/lib/girepository-1.0" "$APPDIR/usr/lib/python${PY_MAJOR_MINOR}/site-packages" "$APPDIR/usr/share/aira-desktop"

# Bundle the exact application source and bridge. Tests and generated caches are excluded.
mkdir -p "$APPDIR/usr/share/aira-desktop/gtk"
cp -a "$ROOT/src/gtk/aira_gtk" "$APPDIR/usr/share/aira-desktop/gtk/"
cp -a "$ROOT/src/gtk/run_aira_gtk.py" "$APPDIR/usr/share/aira-desktop/gtk/"
cp -a "$ROOT/src/skills" "$APPDIR/usr/share/aira-desktop/skills"
find "$APPDIR/usr/share/aira-desktop/gtk" -type d -name __pycache__ -prune -exec rm -rf {} +
# The whole bridge, not a file list: a per-file list silently drops a module the
# moment one is added (web_search.py was nearly shipped missing that way), and
# the packaged app then dies on import while every test still passes. Tests and
# caches are excluded; packaging/verify_release_surface.py checks the copy
# against the modules the bridge actually imports.
# One packaged layout, the same one the PKGBUILD installs and the one
# _bootstrap_contract_packages already looks for:
#   share/aira-desktop/bridge               the bridge and its sibling modules
#   share/aira-desktop/micro/<name>/src     the reviewed contract packages
#   share/aira-desktop/external/desktopbox  the sandbox
mkdir -p "$APPDIR/usr/share/aira-desktop/bridge" "$APPDIR/usr/share/aira-desktop/micro" "$APPDIR/usr/share/aira-desktop/external"
cp -a "$ROOT/src/bridge/." "$APPDIR/usr/share/aira-desktop/bridge/"
rm -rf "$APPDIR/usr/share/aira-desktop/bridge/tests"
find "$APPDIR/usr/share/aira-desktop/bridge" -type d -name __pycache__ -prune -exec rm -rf {} +
cp -a "$ROOT/src/external/desktopbox" "$APPDIR/usr/share/aira-desktop/external/"
find "$APPDIR/usr/share/aira-desktop/external" -type d -name __pycache__ -prune -exec rm -rf {} +
# Only the reviewed packages: scaffolding stubs must not ship just because they
# exist in the tree (audit S2).
for package in "${AIRA_RUNTIME_WHEEL_NAMES[@]}"; do
  # The tree names directories with hyphens (activity-journal); the import name
  # and the wheel use underscores. Install under the import name so the layout
  # says what a reader will find on sys.path.
  source_dir="$ROOT/src/micro/$package"
  [[ -d "$source_dir" ]] || source_dir="$ROOT/src/micro/${package//_/-}"
  [[ -d "$source_dir" ]] || fail "reviewed package missing from the tree: $package"
  cp -a "$source_dir" "$APPDIR/usr/share/aira-desktop/micro/$package"
  find "$APPDIR/usr/share/aira-desktop/micro/$package" -type d -name __pycache__ -prune -exec rm -rf {} +
done
find "$APPDIR/usr/share/aira-desktop/external/desktopbox" -type d -name __pycache__ -prune -exec rm -rf {} +

# Install only reviewed, directly integrated Aira micro-libraries. Their declared
# transitive dependencies are resolved offline from the verified wheelhouse.
"$PYTHON" "$ROOT/packaging/verify_release_surface.py"
AIRA_RUNTIME_WHEELS=()
for wheel_name in "${AIRA_RUNTIME_WHEEL_NAMES[@]}"; do
  wheel_matches=("$WHEELS"/"${wheel_name}"-*.whl)
  [[ ${#wheel_matches[@]} -eq 1 && -f "${wheel_matches[0]}" ]] || fail "expected exactly one reviewed wheel for ${wheel_name}"
  AIRA_RUNTIME_WHEELS+=("${wheel_matches[0]}")
done
UV="${UV:-$(command -v uv || true)}"
[[ -n "$UV" && -x "$UV" ]] || fail "uv is required to assemble the AppImage Python dependencies"
RUNTIME_SITE="$WHEELS/site-packages"
[[ -d "$RUNTIME_SITE" ]] || fail "prepared runtime dependencies are missing; run `uv run aira.py init`"
cp -a "$RUNTIME_SITE/." "$APPDIR/usr/lib/python${PY_MAJOR_MINOR}/site-packages/"
"$PYTHON" "$ROOT/packaging/verify_release_surface.py" --appdir "$APPDIR"
(cd "$WHEELS" && sha256sum -c SHA256SUMS && sha256sum -c SITE-PACKAGES-SHA256SUMS)

# Copy the host Python interpreter, standard library, extension modules, and PyGObject bindings.
copy_file "$PYTHON" "$APPDIR/usr/bin/python3"
if [[ -f "${PYTHON}${PY_MAJOR_MINOR}" ]]; then
  copy_file "${PYTHON}${PY_MAJOR_MINOR}" "$APPDIR/usr/bin/python${PY_MAJOR_MINOR}"
fi
cp -a "$PY_STDLIB" "$APPDIR/usr/lib/"
# These interpreter components are not used by the packaged application. Remove
# them before SquashFS generation; Python, GTK and the local bridge remain intact.
rm -rf "$APPDIR/usr/lib/python${PY_MAJOR_MINOR}/ensurepip" \
       "$APPDIR/usr/lib/python${PY_MAJOR_MINOR}/idlelib" \
       "$APPDIR/usr/lib/python${PY_MAJOR_MINOR}/lib2to3" \
       "$APPDIR/usr/lib/python${PY_MAJOR_MINOR}/pydoc_data" \
       "$APPDIR/usr/lib/python${PY_MAJOR_MINOR}/test" \
       "$APPDIR/usr/lib/python${PY_MAJOR_MINOR}/tkinter" \
       "$APPDIR/usr/lib/python${PY_MAJOR_MINOR}/turtledemo" \
       "$APPDIR/usr/lib/python${PY_MAJOR_MINOR}/venv"
find "$APPDIR/usr/lib/python${PY_MAJOR_MINOR}" -type d -name __pycache__ -prune -exec rm -rf {} +
find "$APPDIR/usr/lib/python${PY_MAJOR_MINOR}" -type f \( -name '*.pyc' -o -name '*.pyo' \) -delete
# Use the runtime's PyGObject binding. The former host pycairo binding is
# intentionally not bundled: the application no longer uses Cairo callbacks.
cp -a "$RUNTIME_PYGOBJECT" "$APPDIR/usr/lib/python${PY_MAJOR_MINOR}/site-packages/"

# Copy the source-built GTK 4.22.4 stack first. Its GLib, GObject
# introspection, Pango, Cairo, Wayland, GTK and libadwaita components form one
# ABI-coherent runtime; do not mix these libraries with host copies.
copy_matching "$RUNTIME_LIBDIR" '*.so*'
# VTE and image loaders remain distribution components, but use the newer
# runtime through the AppRun library search path. Fontconfig remains host-owned.
for pattern in \
  'libvte-2.91.so*' 'libgdk_pixbuf-2.0.so*' 'libgraphene-1.0.so*' 'libepoxy.so*' \
  'libmount.so*' 'libblkid.so*' 'libselinux.so*' 'libpcre2-8.so*' 'libffi.so*' 'libz.so*' \
  'libtiff.so*' 'libwebp.so*' 'libsharpyuv.so*' 'libzstd.so*' 'liblzma.so*' 'libLerc.so*' 'libjbig.so*' 'libdeflate.so*' 'libstdc++.so*' 'libgcc_s.so*' \
  'libpng16.so*' 'libjpeg.so*' 'libxkbcommon.so*'; do
  copy_matching "$HOST_LIBDIR" "$pattern"
done

# Package every typelib emitted by the verified GTK 4.22.4 runtime. GTK's
# public `Gtk` namespace imports `Gsk` internally, so maintaining a shorter
# hand-picked list would make AppImage startup depend on host typelibs.
for typelib_path in "$GI_SOURCE"/*.typelib; do
  [[ -f "$typelib_path" ]] || fail "GTK runtime did not emit typelibs"
  copy_file "$typelib_path" "$APPDIR/usr/lib/girepository-1.0/$(basename "$typelib_path")"
done
for required_typelib in GLib-2.0.typelib GObject-2.0.typelib Gio-2.0.typelib GModule-2.0.typelib Gdk-4.0.typelib Gsk-4.0.typelib Gtk-4.0.typelib Adw-1.typelib; do
  [[ -f "$APPDIR/usr/lib/girepository-1.0/$required_typelib" ]] || fail "missing packaged GTK runtime typelib: $required_typelib"
done
HOST_GI_SOURCE="$(dirname "$(find /usr/lib /usr/lib64 -type f -path '*/girepository-1.0/Vte-3.91.typelib' -print -quit 2>/dev/null || true)")"
[[ -f "$HOST_GI_SOURCE/Vte-3.91.typelib" && -f "$HOST_GI_SOURCE/GdkPixbuf-2.0.typelib" && -f "$HOST_GI_SOURCE/Graphene-1.0.typelib" ]] || fail "host VTE, GdkPixbuf, or Graphene typelibs are missing"
copy_file "$HOST_GI_SOURCE/Vte-3.91.typelib" "$APPDIR/usr/lib/girepository-1.0/Vte-3.91.typelib"
copy_file "$HOST_GI_SOURCE/GdkPixbuf-2.0.typelib" "$APPDIR/usr/lib/girepository-1.0/GdkPixbuf-2.0.typelib"
copy_file "$HOST_GI_SOURCE/Graphene-1.0.typelib" "$APPDIR/usr/lib/girepository-1.0/Graphene-1.0.typelib"
# Fontconfig is deliberately host-provided. Pairing an older bundled parser
# with a newer distribution font configuration causes warnings and can hide the
# user's fonts. GTK is still otherwise self-contained below.
for directory in "$GTK_RUNTIME_PREFIX/share/glib-2.0/schemas" "$GTK_RUNTIME_PREFIX/share/gtk-4.0" "$GTK_RUNTIME_PREFIX/share/libadwaita-1" /usr/share/vte-2.91; do
  if [[ -d "$directory" ]]; then
    relative="${directory#"$GTK_RUNTIME_PREFIX"/}"
    relative="${relative#/usr/}"
    mkdir -p "$APPDIR/usr/$(dirname "$relative")"
    cp -a "$directory" "$APPDIR/usr/$(dirname "$relative")/"
  fi
done
mkdir -p "$APPDIR/usr/share/aira-desktop/runtime"
copy_file "$GTK_RUNTIME_MANIFEST" "$APPDIR/usr/share/aira-desktop/runtime/aira-runtime-versions.txt"

# Bundle image decoders and generate a relocatable GDK-Pixbuf module cache.
# Without this explicit cache GTK searches the host loader directory; on Arch
# that can mix the host libtiff with the AppImage libjpeg ABI.
PIXBUF_LOADER_SOURCE="$(dirname "$(find /usr/lib /usr/lib64 "$HOST_LIBDIR" -path '*/gdk-pixbuf-2.0/*/loaders/libpixbufloader-tiff.so' -type f -print -quit 2>/dev/null || true)")"
PIXBUF_QUERY="$(find /usr/lib /usr/lib64 "$HOST_LIBDIR" -path '*/gdk-pixbuf-2.0/gdk-pixbuf-query-loaders' -type f -print -quit 2>/dev/null || true)"
[[ -d "$PIXBUF_LOADER_SOURCE" && -x "$PIXBUF_QUERY" ]] || fail "GDK-Pixbuf loader modules are missing"
PIXBUF_LOADER_DESTINATION="$APPDIR/usr/lib/gdk-pixbuf-2.0/2.10.0/loaders"
mkdir -p "$PIXBUF_LOADER_DESTINATION"
cp -a "$PIXBUF_LOADER_SOURCE"/*.so "$PIXBUF_LOADER_DESTINATION/"
"$PIXBUF_QUERY" "$PIXBUF_LOADER_DESTINATION"/*.so >"$APPDIR/usr/share/aira-desktop/gdk-pixbuf-loaders.cache.template"
sed -i "s|$APPDIR|@APPDIR@|g" "$APPDIR/usr/share/aira-desktop/gdk-pixbuf-loaders.cache.template"

# Standard AppDir desktop metadata. The source-controlled SVG is the canonical launcher icon.
ICON="$ROOT/src/gtk/aira_gtk/resources/io.github.aira_desktop.Gtk.svg"
copy_file "$ICON" "$APPDIR/io.github.aira_desktop.Gtk.svg"
# Preserve the historical launcher name as an alias while GTK and About use APP_ID.
copy_file "$ICON" "$APPDIR/aira-desktop-gtk.svg"
mkdir -p "$APPDIR/usr/share/icons/hicolor/scalable/apps"
copy_file "$ICON" "$APPDIR/usr/share/icons/hicolor/scalable/apps/io.github.aira_desktop.Gtk.svg"
copy_file "$ICON" "$APPDIR/usr/share/icons/hicolor/scalable/apps/aira-desktop-gtk.svg"
cat >"$APPDIR/aira-desktop-gtk.desktop" <<'EOF'
[Desktop Entry]
Version=1.0
Type=Application
Name=Aira Desktop
Comment=Local-first agentic workbench
Exec=aira-desktop-gtk
Icon=io.github.aira_desktop.Gtk
Terminal=false
Categories=Development;
Keywords=AI;assistant;agent;MCP;terminal;
StartupNotify=true
StartupWMClass=io.github.aira_desktop.Gtk
EOF
copy_file "$ROOT/src/gtk/aira_gtk/resources/io.github.aira_desktop.Gtk.metainfo.xml" "$APPDIR/usr/share/metainfo/io.github.aira_desktop.Gtk.metainfo.xml"
copy_file "$ROOT/COPYING" "$APPDIR/usr/share/licenses/aira-desktop/COPYING"
cat >"$APPDIR/AppRun" <<'SH'
#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PATH="$APPDIR/usr/bin:$PATH"
export PYTHONHOME="$APPDIR/usr"
export PYTHONPATH="$APPDIR/usr/lib/python3.12/site-packages:$APPDIR/usr/lib/python3.13/site-packages:$APPDIR/usr/lib/python3.14/site-packages:$APPDIR/usr/share/aira-desktop/bridge:$APPDIR/usr/share/aira-desktop/gtk"
export LD_LIBRARY_PATH="$APPDIR/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export GI_TYPELIB_PATH="$APPDIR/usr/lib/girepository-1.0${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
# Preserve the host schema and icon/theme lookup paths. The AppDir path is
# prepended only for Aira's own desktop metadata and bundled GTK resources.
export GSETTINGS_SCHEMA_DIR="$APPDIR/usr/share/glib-2.0/schemas:${GSETTINGS_SCHEMA_DIR:-/usr/share/glib-2.0/schemas}"
export XDG_DATA_DIRS="$APPDIR/usr/share${XDG_DATA_DIRS:+:$XDG_DATA_DIRS}"
# Preserve the host color preference through a narrow environment handoff.
# Host gtk.css files are intentionally not loaded: they can target a newer GTK
# CSS grammar than the bundled GTK runtime and produced the reported errors.
HOST_GTK_COLOR_SCHEME="$(gsettings get org.gnome.desktop.interface color-scheme 2>/dev/null || true)"
HOST_BUTTON_LAYOUT="$(gsettings get org.gnome.desktop.wm.preferences button-layout 2>/dev/null || true)"
export AIRA_HOST_GTK_COLOR_SCHEME="$HOST_GTK_COLOR_SCHEME"
export AIRA_HOST_BUTTON_LAYOUT="$HOST_BUTTON_LAYOUT"
export AIRA_DATA_DIR="${AIRA_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/io.github.aira-desktop}"
export AIRA_BUILTIN_SKILLS_DIR="$APPDIR/usr/share/aira-desktop/skills"
export AIRA_PORT="${AIRA_PORT:-8765}"
export XDG_CONFIG_HOME="$AIRA_DATA_DIR/config"
unset FONTCONFIG_FILE FONTCONFIG_PATH
# The GTK Cairo renderer avoids EGL/GSK driver issues on older i915 hardware.
# Set AIRA_GSK_RENDERER=ngl to opt into host GPU rendering.
export GSK_RENDERER="${AIRA_GSK_RENDERER:-cairo}"
RESET=0
FORWARD_ARGS=()
for argument in "$@"; do
  if [[ "$argument" == "--reset" ]]; then
    RESET=1
  else
    FORWARD_ARGS+=("$argument")
  fi
done
safe_reset_data() {
  local resolved_home resolved_data
  resolved_home="$(cd "$HOME" && pwd -P)"
  resolved_data="$(realpath -m "$AIRA_DATA_DIR")"
  case "$resolved_data" in
    "$resolved_home"/.local/share/io.github.aira-desktop|"$resolved_home"/.local/share/aira-desktop) ;;
    *) printf '%s\n' 'Aira GTK reset refused an unsafe data directory.' >&2; exit 64 ;;
  esac
  if python3 - <<'PY' >/dev/null 2>&1
import os
import urllib.request
urllib.request.urlopen(f"http://127.0.0.1:{os.environ['AIRA_PORT']}/health", timeout=0.35)
PY
  then
    printf '%s\n' 'Aira GTK reset requires the application to be closed.' >&2
    exit 73
  fi
  rm -rf -- "$resolved_data"
  printf 'Aira GTK reset completed: cleared local application data at %s; OS-keyring entries were retained.\n' "$resolved_data" >&2
}
if [[ "$RESET" == 1 ]]; then
  safe_reset_data
fi
mkdir -p "$AIRA_DATA_DIR/logs" "$AIRA_DATA_DIR/cache" "$XDG_CONFIG_HOME"
PIXBUF_CACHE="$AIRA_DATA_DIR/cache/gdk-pixbuf-loaders.cache"
sed "s|@APPDIR@|$APPDIR|g" "$APPDIR/usr/share/aira-desktop/gdk-pixbuf-loaders.cache.template" >"$PIXBUF_CACHE"
export GDK_PIXBUF_MODULE_FILE="$PIXBUF_CACHE"
BACKEND_PID=""
GUI_PID=""
OWNED_BACKEND=0
health_ready() {
  python3 - <<'PY' >/dev/null 2>&1
import os
import urllib.request
urllib.request.urlopen(f"http://127.0.0.1:{os.environ['AIRA_PORT']}/health", timeout=0.35)
PY
}
start_backend() {
  if health_ready; then return; fi
  python3 -m aira_backend >>"$AIRA_DATA_DIR/logs/gtk-appimage-bridge.log" 2>&1 &
  BACKEND_PID="$!"
  OWNED_BACKEND=1
  for _ in $(seq 1 40); do
    health_ready && return
    kill -0 "$BACKEND_PID" 2>/dev/null || { tail -n 80 "$AIRA_DATA_DIR/logs/gtk-appimage-bridge.log" >&2 || true; return 1; }
    sleep 0.25
  done
  tail -n 80 "$AIRA_DATA_DIR/logs/gtk-appimage-bridge.log" >&2 || true
  return 1
}
cleanup() {
  if [[ -n "$GUI_PID" ]]; then
    kill "$GUI_PID" 2>/dev/null || true
    wait "$GUI_PID" 2>/dev/null || true
  fi
  if [[ "$OWNED_BACKEND" == 1 && -n "$BACKEND_PID" ]]; then
    kill "$BACKEND_PID" 2>/dev/null || true
    wait "$BACKEND_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM
start_backend
python3 "$APPDIR/usr/share/aira-desktop/gtk/run_aira_gtk.py" "${FORWARD_ARGS[@]}" &
GUI_PID="$!"
set +e
wait "$GUI_PID"
GUI_STATUS="$?"
set -e
exit "$GUI_STATUS"
SH
chmod 0755 "$APPDIR/AppRun"

mkdir -p "$OUT_DIR"
rm -f "$OUTPUT" "$OUTPUT.sha256" "$OUT_DIR/aira-desktop-gtk-${VERSION}-${ARCH}-build-manifest.json"
ARCH="$ARCH" "$APPIMAGETOOL" --appimage-extract-and-run "$APPDIR" "$OUTPUT"
chmod 0755 "$OUTPUT"
sha256sum "$OUTPUT" >"$OUTPUT.sha256"
python3 - "$OUTPUT" "$VERSION" "$OUT_DIR/aira-desktop-gtk-${VERSION}-${ARCH}-build-manifest.json" <<'PY'
import hashlib, json, pathlib, sys
artifact = pathlib.Path(sys.argv[1])
manifest = pathlib.Path(sys.argv[3])
manifest.write_text(json.dumps({
    "product": "aira-desktop-gtk",
    "version": sys.argv[2],
    "artifact": artifact.name,
    "bytes": artifact.stat().st_size,
    "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
    "renderer_default": "cairo",
    "signed": False,
}, indent=2) + "\n")
PY
printf 'Built GTK AppImage: %s\n' "$OUTPUT"
