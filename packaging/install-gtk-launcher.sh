#!/usr/bin/env bash
# Install GTK-native Aira Desktop integration for this user from a source checkout.
set -Eeuo pipefail
IFS=$'\n\t'

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LAUNCHER_SOURCE="$ROOT/bin/aira-desktop-gtk"
ICON_SOURCE="$ROOT/assets/aira-desktop.png"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
APPLICATIONS_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor/128x128/apps"
LAUNCHER_TARGET="$BIN_DIR/aira-desktop-gtk"
DESKTOP_FILE="$APPLICATIONS_DIR/io.github.aira_desktop.Gtk.desktop"
ICON_TARGET="$ICON_DIR/io.github.aira_desktop.Gtk.png"

[[ -x "$LAUNCHER_SOURCE" ]] || { printf 'GTK launcher missing or not executable: %s\n' "$LAUNCHER_SOURCE" >&2; exit 1; }
[[ -r "$ICON_SOURCE" ]] || { printf 'GTK application icon missing: %s\n' "$ICON_SOURCE" >&2; exit 1; }
mkdir -p "$BIN_DIR" "$APPLICATIONS_DIR" "$ICON_DIR"
ln -sfn "$LAUNCHER_SOURCE" "$LAUNCHER_TARGET"
install -m 0644 "$ICON_SOURCE" "$ICON_TARGET"
cat >"$DESKTOP_FILE" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=Aira Desktop
Comment=Local-first agentic workbench
Exec=$LAUNCHER_TARGET %U
Icon=io.github.aira_desktop.Gtk
Terminal=false
Categories=Development;Utility;
Keywords=AI;assistant;agent;MCP;terminal;
StartupNotify=true
StartupWMClass=io.github.aira_desktop.Gtk
EOF
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPLICATIONS_DIR" >/dev/null 2>&1 || true
fi
printf 'Installed GTK-native Aira Desktop launcher: %s\n' "$LAUNCHER_TARGET"
printf 'Installed desktop entry: %s\n' "$DESKTOP_FILE"
printf 'If %s is not on PATH, add it before launching `aira-desktop-gtk`.\n' "$BIN_DIR"
