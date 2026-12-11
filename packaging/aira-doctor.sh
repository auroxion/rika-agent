#!/usr/bin/env bash
# aira-doctor.sh - one run, read-only, says why aira-desktop's local runtime is not up.
#
#   bash aira-doctor.sh
#
# No arguments, no root, nothing is installed, deleted or modified: it reads the
# installed package, probes your data directory read-only, and works on a copy of
# it in a temp directory. Every line is tagged PASS, FAIL or UNKNOWN, and the last
# line is a verdict. Paste the whole thing back.

set -u
LIB=${AIRA_LIB:-/usr/lib/aira-desktop}
PY=$LIB/python-runtime/bin/python3
SITE=$LIB/python
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/io.github.airadesktop/bridge-data"
DB=$DATA/aira.sqlite3
ME=${AIRA_DOCTOR_USER:-$(id -un)}
TMP=$(mktemp -d 2>/dev/null) || { printf 'FAIL    temp         cannot create a temp directory\n'; exit 1; }
trap 'rm -rf "$TMP"' EXIT
VERDICT_TAGS=()
VERDICT_REASONS=()

line() { printf '%-7s %-13s %s\n' "$1" "$2" "$3"; }
# Anything captured from a command goes on one line, so a traceback or a Python
# path dump cannot turn one check into twenty lines.
one() { tr '\n' ' ' | tr -s ' ' | cut -c1-140; }
ok() { line PASS "$1" "$2"; }
unknown() { line UNKNOWN "$1" "$2"; }
bad() { line FAIL "$1" "$2"; VERDICT_TAGS+=("$1"); VERDICT_REASONS+=("$3"); }

printf 'aira-doctor on %s as %s\n' "$(hostname 2>/dev/null || echo unknown)" "$ME"

# 1. the machine
if [ -r /etc/os-release ]; then
  . /etc/os-release
  ok system "${PRETTY_NAME:-unknown} / glibc $(ldd --version 2>/dev/null | head -1 | awk '{print $NF}') / kernel $(uname -r)"
else
  unknown system "no /etc/os-release to read"
fi

# 2. the package
if command -v pacman >/dev/null 2>&1; then
  if installed=$(pacman -Q aira-desktop 2>/dev/null); then ok package "$installed"; else bad package "aira-desktop is not installed" "the package is not installed: pacman -Q finds no aira-desktop"; fi
else
  unknown package "pacman not found, so the package database cannot be checked"
fi

# 3. anything exported that breaks a bundled interpreter before it reads a file
polluted=""
for name in PYTHONHOME PYTHONPLATLIBDIR PYTHONEXECUTABLE; do
  value=${!name:-}
  [ -n "$value" ] && polluted="$polluted $name=$value"
done
[ -n "${LD_LIBRARY_PATH:-}" ] && polluted="$polluted LD_LIBRARY_PATH=${LD_LIBRARY_PATH}"
if [ -n "$polluted" ]; then
  bad environment "set:$polluted" "an exported$polluted changes where the packaged interpreter looks for its standard library; unset it in the shell that starts the app"
else
  ok environment "no PYTHONHOME, PYTHONPLATLIBDIR or LD_LIBRARY_PATH exported"
fi
[ -n "${PYTHONPATH:-}" ] && line NOTE pythonpath "PYTHONPATH is set in this shell; the app puts its own first, so this is informational"

# 4. what the package actually installed
missing=""
[ -x "$PY" ] || missing="$missing interpreter"
[ -d "$SITE" ] || missing="$missing python-tree"
[ -f "$LIB/bridge/aira_backend.py" ] || missing="$missing bridge"
if [ -z "$missing" ]; then ok layout "interpreter, python tree and bridge all present under $LIB"; else bad layout "missing:$missing" "the installed package is incomplete:$missing under $LIB, reinstall it"; fi

# 5. the interpreter itself
INTERPRETER_OK=1
if output=$("$PY" -c 'import sys; print(sys.version.split()[0], sys.executable)' 2>&1); then
  ok interpreter "$(printf '%s' "$output" | one)"
else
  INTERPRETER_OK=0
  bad interpreter "$(printf '%s' "$output" | one)" "the packaged interpreter does not run: $(printf '%s' "$output" | one)"
fi

# 6. the data directory and who owns it
if [ ! -d "$DATA" ]; then
  bad datadir "$DATA is missing" "the app has never started as $ME, so $DATA does not exist yet"
else
  owner=$(stat -c '%U' "$DATA" 2>/dev/null)
  mode=$(stat -c '%a' "$DATA" 2>/dev/null)
  if [ "$owner" = "$ME" ]; then ok datadir "$DATA owner $owner mode $mode"; else bad datadir "$DATA owner $owner mode $mode, you are $ME" "the data directory belongs to $owner, not to $ME: another user created it, most likely by running the app with sudo"; fi
  foreign=$(find "$DATA" ! -user "$ME" -print -quit 2>/dev/null)
  if [ -n "$foreign" ]; then bad ownership "not yours: $foreign" "a file in the data directory belongs to another user: $foreign, most likely left by running the app with sudo"; else ok ownership "every file in the data directory belongs to $ME"; fi
fi

# 7. the local database, read-only
if [ "$INTERPRETER_OK" -eq 0 ]; then
  # The probe needs the interpreter; without it a failure here would blame the
  # database for a broken interpreter.
  unknown database "not probed: the packaged interpreter does not run, see interpreter above"
elif [ -f "$DB" ]; then
  kind=$(command -v file >/dev/null 2>&1 && file -b "$DB" | cut -c1-46 || echo "file(1) not available")
  probe=$("$PY" - "$DB" <<'PROBE' 2>&1
import sqlite3, sys
try:
    connection = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
    integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    print(f"integrity {integrity} user_version {version}")
except Exception as error:
    print(f"{type(error).__name__}: {error}")
PROBE
)
  flat=$(printf '%s' "$probe" | one)
  case "$probe" in
    integrity\ ok*) ok database "$kind / $flat" ;;
    *) bad database "$kind / $flat" "the local database cannot be read ($flat); start with a fresh one: mv '$DB' '$DB.broken' (the moved file still holds your chats)" ;;
  esac
else
  ok database "no aira.sqlite3 yet; the app creates one on first start"
fi

# 8. what the bridge said last time, if the shell kept it
if [ -f "$DATA/bridge.log" ]; then
  ok log "$DATA/bridge.log, $(grep -c 'starting:' "$DATA/bridge.log" 2>/dev/null) launch(es) recorded"
  line NOTE logtail "$(tail -2 "$DATA/bridge.log" | tr '\n' ' ' | cut -c1-150)"
else
  unknown log "no bridge.log yet, which means no shell launch has recorded one on this machine"
fi
if [ -f "$DATA/bridge.startup-error" ]; then
  reported=$(head -3 "$DATA/bridge.startup-error" | one)
  bad startup "$reported" "the bridge refused to start and said: $reported"
fi

# 9. can the bridge import at all, with a fresh data directory and with yours
# The shell starts the bridge with its working directory inside the installed
# bridge folder, and that folder is on sys.path because of it.
import_bridge() {
  ( cd "$LIB/bridge" 2>/dev/null || exit 127
    env -i PATH=/usr/bin:/bin HOME="$HOME" AIRA_DATA_DIR="$1" PYTHONPATH="$SITE" PYTHONUNBUFFERED=1 \
      "$PY" -c 'import aira_backend' 2>&1 )
}
mkdir -p "$TMP/fresh"
if output=$(import_bridge "$TMP/fresh"); then
  ok import-fresh "the bridge imports with an empty data directory"
else
  bad import-fresh "$(printf '%s' "$output" | one)" "the package itself cannot import its bridge: $(printf '%s' "$output" | one)"
fi
IMPORT_REAL_OK=0
if [ -d "$DATA" ] && mkdir -p "$TMP/copy" && cp -a "$DATA/." "$TMP/copy/" 2>"$TMP/copy.err"; then
  if output=$(import_bridge "$TMP/copy"); then
    IMPORT_REAL_OK=1
    ok import-real "the bridge imports against a copy of your data directory"
  else
    bad import-real "$(printf '%s' "$output" | one)" "your data directory is what stops the bridge: $(printf '%s' "$output" | one)"
  fi
elif [ -d "$DATA" ]; then
  unknown import-real "could not copy the data directory to test it: $(tail -1 "$TMP/copy.err" 2>/dev/null | one)"
else
  unknown import-real "there is no data directory to test against yet"
fi

# Read the loopback listeners before this script starts one of its own.
LISTENERS=""
if command -v ss >/dev/null 2>&1; then
  LISTENERS=$(ss -ltn 2>/dev/null | awk '$4 ~ /^127\.0\.0\.1:/ {print $4}' | sed 's/.*://' | sort -un | tr '\n' ' ')
fi

# 9b. and does it actually bind and answer, with your data in place? An import
# proves the modules load; only this proves the port is ever opened, which is what
# the shell waits 45 seconds for.
if [ "$INTERPRETER_OK" -eq 1 ] && [ "$IMPORT_REAL_OK" -eq 1 ]; then
  cat > "$TMP/wait_health.py" <<'PROBE'
import sys, time, urllib.request
port, seconds = sys.argv[1], float(sys.argv[2])
start = time.time()
while time.time() - start < seconds:
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1).read()
        print(f"{int((time.time() - start) * 1000)} ms")
        raise SystemExit(0)
    except SystemExit:
        raise
    except Exception:
        time.sleep(0.25)
print("no answer")
raise SystemExit(1)
PROBE
  port=$("$PY" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()' 2>/dev/null)
  if [ -n "${port:-}" ]; then
    # exec, so $! is the interpreter and kill reaches it rather than a subshell.
    ( cd "$LIB/bridge" && exec env -i PATH=/usr/bin:/bin HOME="$HOME" AIRA_DATA_DIR="$TMP/copy" PYTHONPATH="$SITE" PYTHONUNBUFFERED=1 \
        "$PY" -m uvicorn aira_backend:app --host 127.0.0.1 --port "$port" --log-level warning ) > "$TMP/serve.log" 2>&1 &
    serve_pid=$!
    if elapsed=$("$PY" "$TMP/wait_health.py" "$port" 30); then
      ok bridge-start "bound and answered /health in $elapsed, with your data in place"
    else
      bad bridge-start "no /health within 30 s ($elapsed)" "the bridge never opened its port: it blocks before binding, which is what the shell's 45 s timeout kills. Last thing it printed: $(tail -2 "$TMP/serve.log" | one)"
    fi
    # A process blocked before it serves can ignore SIGTERM, so bound the cleanup.
    kill "$serve_pid" 2>/dev/null
    sleep 1
    kill -9 "$serve_pid" 2>/dev/null
    wait "$serve_pid" 2>/dev/null
  else
    unknown bridge-start "could not pick a free loopback port to test with"
  fi
else
  unknown bridge-start "not tested: it needs a working interpreter and a data directory that imports"
fi

# 10. session and space (the listener list was read before the test above, so it
# describes his machine rather than this script)
if [ -n "$LISTENERS" ]; then
  ok ports "loopback listeners when this started: $LISTENERS"
else
  ok ports "nothing was listening on loopback when this started, which is normal with the app closed"
fi
ok session "type=${XDG_SESSION_TYPE:-unknown} wayland=${WAYLAND_DISPLAY:-none} display=${DISPLAY:-none} dbus=$([ -n "${DBUS_SESSION_BUS_ADDRESS:-}" ] && echo set || echo unset) runtime_dir=${XDG_RUNTIME_DIR:-unset}"
ok disk "home filesystem free: $(df -Pk "$HOME" 2>/dev/null | awk 'NR==2 {printf "%d MB", $4/1024}')"

# 11. one verdict
printf '\n'
if [ ${#VERDICT_TAGS[@]} -eq 0 ]; then
  printf 'VERDICT everything here passes: the package, the interpreter and your data are fine, so the fault is in how the shell starts or reaches the bridge. Send this output as it is.\n'
else
  printf 'VERDICT most likely: %s\n' "${VERDICT_REASONS[0]}"
  index=1
  while [ "$index" -lt ${#VERDICT_TAGS[@]} ]; do
    printf 'ALSO    %s\n' "${VERDICT_REASONS[$index]}"
    index=$((index + 1))
  done
fi
exit 0
