#!/usr/bin/env bash
# Build Aira Desktop's self-contained GTK 4.22.4 runtime from pinned upstream tags.
# It never installs or replaces host desktop libraries.
set -Eeuo pipefail
IFS=$'\n\t'

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_ROOT="${AIRA_GTK_RUNTIME_BUILD_ROOT:-$ROOT/build/gtk-422-runtime}"
SOURCE_ROOT="$BUILD_ROOT/sources"
PREFIX="$BUILD_ROOT/prefix"
MANIFEST="$PREFIX/aira-runtime-versions.txt"
JOBS="${AIRA_GTK_RUNTIME_JOBS:-$(nproc)}"

fail() { printf 'GTK 4.22 runtime build error: %s\n' "$*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || fail "missing required command: $1"; }

for command in git meson ninja pkg-config gcc g++ python3 curl tar; do need "$command"; done
MESON_VERSION="$(meson --version)"
IFS=. read -r MESON_MAJOR MESON_MINOR _MESON_PATCH <<<"$MESON_VERSION"
if (( MESON_MAJOR < 1 || (MESON_MAJOR == 1 && MESON_MINOR < 5) )); then
  fail "Meson 1.5 or newer is required (found $MESON_VERSION)"
fi

# This stack is the newest coherent line available to GTK 4.22.4. GTK requires
# GLib and gobject-introspection 2.84; libadwaita 1.9.3 requires GTK >= 4.21.1.
declare -a COMPONENTS=(
  "glib|https://gitlab.gnome.org/GNOME/glib.git|2.84.4"
  "gobject-introspection|https://gitlab.gnome.org/GNOME/gobject-introspection.git|1.84.0"
  "wayland|https://gitlab.freedesktop.org/wayland/wayland.git|1.24.0"
  "wayland-protocols|https://gitlab.freedesktop.org/wayland/wayland-protocols.git|1.44"
  "harfbuzz|https://github.com/harfbuzz/harfbuzz.git|8.4.0"
  "pango|https://gitlab.gnome.org/GNOME/pango.git|1.56.4"
  "gtk|https://gitlab.gnome.org/GNOME/gtk.git|4.22.4"
  "libadwaita|https://gitlab.gnome.org/GNOME/libadwaita.git|1.9.3"
  "pygobject|https://gitlab.gnome.org/GNOME/pygobject.git|3.52.1"
)

mkdir -p "$SOURCE_ROOT" "$PREFIX"

checkout_tag() {
  local name="$1" url="$2" tag="$3" directory="$SOURCE_ROOT/$name"
  if [[ ! -d "$directory/.git" ]]; then
    git init -q "$directory"
    git -C "$directory" remote add origin "$url"
  fi
  git -C "$directory" fetch --depth=1 origin "refs/tags/$tag"
  git -C "$directory" checkout -q --detach FETCH_HEAD
}

for component in "${COMPONENTS[@]}"; do
  IFS='|' read -r name url tag <<<"$component"
  checkout_tag "$name" "$url" "$tag"
done

# Cairo's official versioned source archive is used as a resilient fallback for
# a large upstream transfer; its directory name is normalized to the component
# convention used by the build function below.
CAIRO_VERSION="1.18.4"
CAIRO_ARCHIVE="$SOURCE_ROOT/cairo-${CAIRO_VERSION}.tar.xz"
CAIRO_SOURCE="$SOURCE_ROOT/cairo"
if [[ ! -f "$CAIRO_ARCHIVE" ]]; then
  curl --fail --location --retry 3 --retry-delay 2 --output "$CAIRO_ARCHIVE" \
    "https://cairographics.org/releases/cairo-${CAIRO_VERSION}.tar.xz"
fi
if [[ ! -f "$CAIRO_SOURCE/meson.build" ]]; then
  rm -rf "$CAIRO_SOURCE" "$SOURCE_ROOT/cairo-${CAIRO_VERSION}"
  tar -C "$SOURCE_ROOT" -xf "$CAIRO_ARCHIVE"
  mv "$SOURCE_ROOT/cairo-${CAIRO_VERSION}" "$CAIRO_SOURCE"
fi

export PATH="$PREFIX/bin:$PATH"
export PKG_CONFIG_PATH="$PREFIX/lib/pkgconfig:$PREFIX/share/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
export LD_LIBRARY_PATH="$PREFIX/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export GI_TYPELIB_PATH="$PREFIX/lib/girepository-1.0${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
export XDG_DATA_DIRS="$PREFIX/share${XDG_DATA_DIRS:+:$XDG_DATA_DIRS}"
export GI_SCANNER_DISABLE_CACHE=1

configure_build_install() {
  local name="$1"; shift
  local source="$SOURCE_ROOT/$name" build="$BUILD_ROOT/build-$name"
  if [[ -d "$build" ]]; then
    meson setup --reconfigure "$build" "$source" "$@"
  else
    meson setup "$build" "$source" --prefix "$PREFIX" --libdir lib --buildtype release "$@"
  fi
  meson compile -C "$build" -j "$JOBS"
  meson install -C "$build"
}

# GLib and its scanner infrastructure must be local so GTK's 2.84 ABI floor is
# actually fulfilled inside the AppImage, not borrowed from a host installation.
configure_build_install glib -Dtests=false -Dinstalled_tests=false -Dintrospection=disabled -Dman=false
configure_build_install gobject-introspection -Dtests=false -Ddoctool=disabled
# Reconfigure GLib once the matching scanner exists. This emits the core GLib,
# GObject, Gio and GModule typelibs that GTK and PyGObject require at runtime.
configure_build_install glib -Dtests=false -Dinstalled_tests=false -Dintrospection=enabled -Dman=false
configure_build_install wayland -Ddocumentation=false -Dtests=false
configure_build_install wayland-protocols
configure_build_install harfbuzz -Dtests=disabled -Ddocs=disabled -Dutilities=disabled -Dintrospection=enabled
configure_build_install cairo -Dtests=disabled -Dgtk_doc=false -Dspectre=disabled
configure_build_install pango -Dbuild-testsuite=false -Dintrospection=enabled
configure_build_install gtk -Dbuild-tests=false -Dbuild-examples=false -Dbuild-demos=false -Dmedia-gstreamer=disabled -Dprint-cups=disabled -Dcloudproviders=disabled -Dtracker=disabled -Dcolord=disabled -Dvulkan=disabled -Dsysprof=disabled -Daccesskit=disabled -Dintrospection=enabled
configure_build_install libadwaita -Dtests=false -Dexamples=false -Ddocumentation=false -Dintrospection=enabled -Dvapi=false

# Build current Python bindings against the upgraded local gobject-introspection
# library. This prevents loading system PyGObject against a different GI ABI.
configure_build_install pygobject -Dtests=false -Dpycairo=disabled

cat >"$MANIFEST" <<EOF
GTK_RUNTIME_GTK=$(pkg-config --modversion gtk4)
GTK_RUNTIME_ADWAITA=$(pkg-config --modversion libadwaita-1)
GTK_RUNTIME_GLIB=$(pkg-config --modversion glib-2.0)
GTK_RUNTIME_GOBJECT_INTROSPECTION=$(pkg-config --modversion gobject-introspection-1.0)
EOF
for component in "${COMPONENTS[@]}"; do
  IFS='|' read -r name _url _tag <<<"$component"
  printf 'SOURCE_%s=%s\n' "${name^^}" "$(git -C "$SOURCE_ROOT/$name" rev-parse HEAD)" >>"$MANIFEST"
done
printf 'SOURCE_CAIRO_ARCHIVE_SHA256=%s\n' "$(sha256sum "$CAIRO_ARCHIVE" | awk '{print $1}')" >>"$MANIFEST"

grep -Fx 'GTK_RUNTIME_GTK=4.22.4' "$MANIFEST" >/dev/null || fail "GTK 4.22.4 was not built"
printf 'Built self-contained GTK runtime at %s\n' "$PREFIX"
