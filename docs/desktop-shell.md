# Desktop shell (Tauri v2)

The desktop app is a thin native shell around the same web build that runs in a
browser. There is no second frontend: `src-tauri` owns the window, the tray and
the bridge process, and loads `web/dist` unchanged.

Status: the shell is written and its wiring is checked by
`packaging/check_desktop_shell.py`, but it has **not been compiled or launched**.
The box it was written in has no Rust toolchain and no WebKitGTK, so
`cargo check` never ran. Everything below the "Build" heading is untested code
until someone builds it on a host with the toolchain.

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

## Tray

Show/hide, New chat, Quit. Left click toggles the window. New chat emits
`aira:new-chat` into the webview, which the router turns into a navigation to
`/`.

Single instance: a second launch focuses the window that is already running
instead of starting a second bridge.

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
  and injected into the webview as `window.__AIRA_BRIDGE__ = { baseUrl, token }`
  before the web app loads. `bridgeConfig()` in the web app already prefers
  that global over the query string.
- Shutdown: the process is killed on `ExitRequested` and in `Drop`, so a
  crashed shell does not leave an orphaned uvicorn holding the port.

### Packaging handoff

The sandbox/packaging work owns the release layout. The shell expects the
bridge sources at `<install root>/usr/share/aira-desktop/bridge`
(`aira_backend.py` and its package), which is what
`packaging/check_packaged_layout.py` already describes, so a package that keeps
that path needs no change here. `AIRA_BRIDGE_DIR` exists to point a package at
another location without a rebuild.

## Known gaps

- Never compiled here; treat first `cargo tauri build` as the real smoke test.
- Tray icon reuses `app.default_window_icon()`, which is the placeholder icon.
  The user is picking a real icon; do not replace it before then.
- No auto-update, no code signing, no Windows installer smoke test.
