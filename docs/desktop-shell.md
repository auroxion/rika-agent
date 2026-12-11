# Desktop shell (Tauri v2)

The desktop app is a thin native shell around the same web build that runs in a
browser. There is no second frontend: `src-tauri` owns the window, the tray and
the bridge process, and loads `web/dist` unchanged.

Status: the shell compiles and its unit tests run in CI
(`.github/workflows/desktop-shell.yml`, on a runner with WebKitGTK and the Rust
toolchain). It has not been launched on a desktop: CI proves the crate builds
and the tests pass, not that the window feels right.

## Layout

```
src-tauri/
  Cargo.toml            tauri 2 + tray-icon, single-instance plugin
  build.rs
  tauri.conf.json       window, CSP, bundle targets, icons
  capabilities/default.json   window permissions the web may call
  icons/                32, 128, 128@2x, 512 (downscaled from the GTK icon)
  src/main.rs           app setup, commands, lifecycle
  src/bridge.rs         sidecar: spawn, health wait, token, kill
  src/tray.rs           tray menu and click behaviour
  src/window_state.rs   geometry persistence
web/src/components/shell/TitleBar.tsx   in-app titlebar (web side)
```

## Build

Requires Rust, `libwebkit2gtk-4.1-dev`, `libgtk-3-dev`, `libayatana-appindicator3-dev`
and `librsvg2-dev` (Debian/Ubuntu names), plus the web build.

```sh
cd web && npm ci && npm run build
cargo install tauri-cli --version '^2'
cargo tauri build            # bundles under src-tauri/target/release/bundle/
cargo tauri dev              # dev window against the vite dev server on 5173
```

Check the wiring without a toolchain:

```sh
python3 packaging/check_desktop_shell.py
```

It needs a built frontend: one of its checks is that the build the shell loads
exists at `web/dist`, so run `cd web && npm ci && npm run build` first, or that
check fails with "the frontend build the shell loads exists".

## Window

- Undecorated window; the web draws its own bar (`TitleBar.tsx`) with
  `data-tauri-drag-region` on the bar and the title, so a double-click there
  toggles maximize through the window manager.
- Minimize, maximize/restore and close are web buttons that `invoke` the
  shell's own commands (`minimize`, `toggle_maximize`, `hide_window`). Close
  hides to tray instead of exiting; quit is in the tray menu.
- Size and position are saved to `<appdata>/window-state.json` on move/resize
  and on exit, and restored on launch after being clamped to the monitors that
  exist now (a window dragged to a disconnected display comes back on screen).
  Minimum size is 720x520.
- The bar only renders when `window.__TAURI_INTERNALS__` is present, so a
  browser tab and the static build are unchanged.
- Window shortcuts live in the shell only: Ctrl+W hides to the tray, Ctrl+Q
  quits, Ctrl+N starts a chat, F11 toggles maximize. A browser tab keeps its own
  meaning for the first three.
- Build hooks resolve the web directory through git, so `cargo tauri build`
  works whether it runs from the repo root or from `src-tauri`.

## Tray

Show/hide, New chat, Quit. Left click toggles the window. New chat emits
`aira:new-chat` into the webview, which the router turns into a navigation to
`/`.

The tooltip carries state, because the icon stays the placeholder until the real
artwork is chosen: `Aira Desktop`, `Aira Desktop: working` while a run is in
flight, and `Aira Desktop: N finished replies` once replies land while the window
is hidden. The page calls `set_tray_status` when a backgrounded run finishes
(the same moment it raises the notification); focusing the window clears the
count.

Single instance: a second launch focuses the window that is already running
instead of starting a second bridge.

### Where the packaged shell looks for the bridge

In order: `AIRA_BRIDGE_DIR`, the Tauri resource directory, `<prefix>/share/aira-desktop/bridge`
derived from the executable (`/usr/bin/aira-desktop` gives `/usr/share/aira-desktop/bridge`,
for a distribution package that installs there), then the source tree for a dev build.
The deb and the AppImage put the bridge in the Tauri resource directory instead,
`/usr/lib/aira-desktop/bridge`, which the resource-dir step above finds first.

### What the deb carries

`bundle.linux.deb` installs `share/aira-desktop/bridge`, `external` and `micro`
from `src/`, and declares `python3` and `xdg-utils` next to the WebKit, GTK and
appindicator libraries. The product name is `aira-desktop` (no space) with
`mainBinaryName` set, so the binary, the launcher and `/usr/lib/aira-desktop`
are all space-free; `packaging/aira-desktop.desktop` names the window class
`io.github.airadesktop`. The bridge's Python dependencies come from the `wheelhouse` job:
`prepare-wheelhouse.sh` resolves them for the oldest supported interpreter (3.10,
`x86_64-manylinux_2_28`) rather than the runner's, the bundle job copies
`resources/wheels` in, and the deb installs `site-packages` at
`/usr/lib/aira-desktop/python`, which the shell puts on `PYTHONPATH`. The
install job then installs the deb, starts it under xvfb and waits for `/health`.

## Bridge sidecar

The shell starts the bridge and points the web at it.

- Interpreter: `$AIRA_BRIDGE_PYTHON`, default `python3`.
- Bridge directory: `$AIRA_BRIDGE_DIR`, else `<resource_dir>/bridge`, else
  `../src/bridge` from the crate (dev runs).
- Command: `python3 -m uvicorn aira_backend:app --host 127.0.0.1 --port N`, N
  chosen from a free port.
- Readiness: polls `GET /health` on the chosen port for up to 45s; a failure to
  come up is surfaced, not swallowed.
- Token: read from `<data_dir>/bridge.token` (the file the bridge writes, 0600)
  and injected into the webview as `window.__AIRA_BRIDGE__ = { baseUrl, token,
  launch }` before the web app loads. `bridgeConfig()` in the web app prefers
  that global over the query string. The `launch` id names this run of the app:
  a runtime restarted during the session saves its new endpoint under the same
  id, and the injected script prefers a saved endpoint with a matching id, so a
  reload lands on the live runtime instead of the pair the window was created
  with.
- Shutdown: the process is killed on `ExitRequested` and in `Drop`, so a
  crashed shell does not leave an orphaned uvicorn holding the port.

### Packaging handoff

The sandbox/packaging work owns the release layout. The shell expects the
bridge sources at `<install root>/usr/lib/aira-desktop/bridge`, the resource
directory Tauri derives from `/usr/bin/aira-desktop`
(`aira_backend.py` and its package), which is what
`packaging/check_packaged_layout.py` already describes, so a package that keeps
that path needs no change here. `AIRA_BRIDGE_DIR` exists to point a package at
another location without a rebuild.

## Background work

`background_work.enabled` is off by default, and it changes where a chat turn
runs. With it off, a chat message streams inline on the socket that asked, and
that socket waits for the answer. With it on, the turn is queued as a durable
job instead: the window is told the work was queued (`background_queued`), the
chat is free immediately and accepts the next message, the job appears in
`/api/jobs` with an identifier that can be cancelled or retried, and its answer
lands in the conversation when the work finishes.

Agentic runs (`/agent`) are not detached, by design: a tool may stop mid-run and
ask the person to approve something, and that needs the socket the run started
on. The setting governs chat turns, which are the ones that can outlive a window.

`live:bridge-background-work` proves the four things a person would notice: the
turn detaches, the chat is free at once, the job is listed and cancellable, and
the answer arrives.

## Links

The window shows one app. A navigation to any other host is cancelled and handed
to the desktop (`xdg-open` on Linux, `open` on macOS, `start` on Windows), so a
link in a chat opens in the browser the user already has instead of replacing
Aira with a web page. In-app routing is client-side and never triggers this.

## Dropping a file

A file dropped on the window is read by the shell and handed to the page
(`aira:files-dropped`), which puts it in the open chat's composer as an
attachment.

- Text and code arrive as `text`, up to 1 MB, by extension.
- Images (png, jpg/jpeg, gif, webp) and PDFs arrive as `base64` bytes, up to 2 MB
  each, with their `mime`. The composer sends those bytes to the bridge's
  `POST /api/attachments/upload` with that media type, so a screenshot stays an
  image and a PDF stays a document the runtime can convert.

Anything else comes back as `aira:files-refused` with the reason, and the window
shows it. A drop on a page with no composer says to open a chat first. Nothing is
accepted and then ignored.

## When the runtime dies

The bridge is a separate process, so it can exit while the window lives. A
watcher thread checks it every two seconds; when it is gone the window is told
once per process (`aira:bridge-down`) and the bar under the titlebar says the
runtime stopped and offers a restart. `bridge_status` reports whether it is
running and, when the shell knows, why it is not; `restart_bridge` starts a new
process, returns the new endpoint, and the page saves it and reloads.

## Notifications

A finished run notifies through the Tauri notification plugin when the window is
in the background (`notification:default` permission, `web/src/lib/bridge/notifications.ts`).
The body stays redacted: it names the chat, never the reply. In a browser tab
the page falls back to the Notification API.

## Known gaps

- CI builds it; nobody has launched it on a desktop yet, so window feel, tray
  behaviour under GNOME and the notification prompt are unverified.
- Tray icon reuses `app.default_window_icon()`, which is the placeholder icon.
  The user is picking a real icon; do not replace it before then.
- No auto-update, no code signing, no Windows installer smoke test.
