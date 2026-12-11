#!/bin/sh
# Container init for the aira desktop sandbox.
#
# Order matters: the X server has to answer before the window manager, the
# browser and the control agent start, or they exit on a dead display.
set -eu

WIDTH="${AIRA_DISPLAY_WIDTH:-1280}"
HEIGHT="${AIRA_DISPLAY_HEIGHT:-800}"
SOCKET_DIR="${AIRA_SOCKET_DIR:-/run/aira}"
SOCKET="$SOCKET_DIR/desktop.sock"
CHROMIUM_PORT="${AIRA_CHROMIUM_PORT:-9222}"

mkdir -p "$SOCKET_DIR"
rm -f "$SOCKET"

# A snapshot is the filesystem of a running desktop, so a cold boot can meet
# the previous session's display lock. This boot owns the display.
rm -f "/tmp/.X${DISPLAY#:}-lock" "/tmp/.X11-unix/X${DISPLAY#:}"

echo "[aira-desktop] starting Xvfb ${WIDTH}x${HEIGHT}"
Xvfb "$DISPLAY" -screen 0 "${WIDTH}x${HEIGHT}x24" -nolisten tcp -dpi 96 -ac +extension RANDR >/tmp/xvfb.log 2>&1 &

# Wait for the display to accept connections rather than sleeping a fixed time.
i=0
while [ "$i" -lt 100 ]; do
    if xdpyinfo -display "$DISPLAY" >/dev/null 2>&1; then break; fi
    i=$((i + 1))
    sleep 0.1
done
if ! xdpyinfo -display "$DISPLAY" >/dev/null 2>&1; then
    echo "[aira-desktop] Xvfb never came up" >&2
    cat /tmp/xvfb.log >&2 || true
    exit 1
fi

echo "[aira-desktop] starting openbox"
openbox --sm-disable >/tmp/openbox.log 2>&1 &
OPENBOX_PID=$!

# A desktop with no window manager maps nothing: the browser's window stays
# unmapped, every screenshot is the empty root, and clicks and keys have no
# target while the control agent still answers. Refuse instead of serving a
# blank desktop that looks healthy from the socket side.
sleep 1
if ! kill -0 "$OPENBOX_PID" 2>/dev/null; then
    echo "[aira-desktop] openbox did not stay up; the desktop would have no window manager" >&2
    tail -5 /tmp/openbox.log >&2 2>/dev/null || true
    exit 78
fi

echo "[aira-desktop] starting chromium (devtools on ${CHROMIUM_PORT})"
# Chromium refuses to run as root with its own sandbox on. Dropping that sandbox
# is a real reduction in what protects the desktop, so it only happens when the
# caller says so: the sandbox manager sets AIRA_ALLOW_ROOT_BROWSER=1 when the
# host could not map the image's unprivileged user.
SANDBOX_FLAG=""
if [ "$(id -u)" = "0" ]; then
    if [ "${AIRA_ALLOW_ROOT_BROWSER:-0}" != "1" ]; then
        echo "[aira-desktop] refusing to run as root: Chromium would have to drop its own sandbox." >&2
        echo "[aira-desktop] run the desktop as an unprivileged user, or set AIRA_ALLOW_ROOT_BROWSER=1 to accept that inside the container." >&2
        exit 78
    fi
    echo "[aira-desktop] running as root; Chromium's sandbox is off because AIRA_ALLOW_ROOT_BROWSER=1" >&2
    SANDBOX_FLAG="--no-sandbox"
fi
start_chromium() {
chromium \
    $SANDBOX_FLAG \
    --disable-gpu \
    --disable-dev-shm-usage \
    --disable-software-rasterizer \
    --user-data-dir=/home/agent/.chromium \
    --remote-debugging-port="$CHROMIUM_PORT" \
    --remote-allow-origins='*' \
    --no-first-run \
    --no-default-browser-check \
    --disable-features=Translate,MediaRouter \
    --window-size=$((WIDTH)),$((HEIGHT - 40)) \
    --window-position=0,0 \
    --start-maximized \
    "${AIRA_START_URL:-about:blank}" >/tmp/chromium.log 2>&1 &
}

# Which mode the browser is in, for anything that needs to say it out loud
# rather than leave it in a log. The control agent reports this on ping.
BROWSER_SANDBOX_STATE="on"
if [ -n "$SANDBOX_FLAG" ] && [ "$(id -u)" = "0" ]; then
    BROWSER_SANDBOX_STATE="off: the desktop runs as root"
fi
printf '%s' "$BROWSER_SANDBOX_STATE" >"${SOCKET_DIR}/browser-sandbox" 2>/dev/null || true

start_chromium

# Chromium's own sandbox needs unprivileged user namespaces. A runtime that
# blocks them (docker's default seccomp profile on many hosts) kills the browser
# at startup with "No usable sandbox", and the desktop then answers the control
# channel while drawing nothing at all: a blank screen with a healthy socket.
# Retry without Chromium's sandbox, loudly, and only when that is the reason.
if [ -z "$SANDBOX_FLAG" ]; then
    sleep 3
    if ! pgrep -f 'chromium.*--remote-debugging-port' >/dev/null 2>&1; then
        if grep -q "No usable sandbox" /tmp/chromium.log 2>/dev/null; then
            echo "[aira-desktop] this runtime blocks unprivileged user namespaces, so Chromium's own sandbox is off inside the container; the container is the isolation boundary" >&2
            SANDBOX_FLAG="--no-sandbox"
            printf '%s' "off: this runtime blocks unprivileged user namespaces, so the container is the isolation boundary" \
                >"${SOCKET_DIR}/browser-sandbox" 2>/dev/null || true
            start_chromium
            sleep 3
        else
            echo "[aira-desktop] chromium is not running; see /tmp/chromium.log" >&2
            tail -5 /tmp/chromium.log >&2 || true
        fi
    fi
fi

echo "[aira-desktop] starting control agent on $SOCKET"
exec python3 /opt/aira/desktopd.py --socket "$SOCKET" --display "$DISPLAY"
