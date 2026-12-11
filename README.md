<div align="center">

```text
     █████╗ ██╗██████╗  █████╗
    ██╔══██╗██║██╔══██╗██╔══██╗
    ███████║██║██████╔╝███████║
    ██╔══██║██║██╔══██╗██╔══██║
    ██║  ██║██║██║  ██║██║  ██║
    ╚═╝  ╚═╝╚═╝╚═╝  ╚═╝╚═╝  ╚═╝
```

### A local-first agentic workbench for Linux.

**Conversations · Projects · Skills · Computer use**

[Repository](https://github.com/auroxion/rika-agent)

</div>

---

> **Status: experimental.** Aira works and is used every day, but it is not a
> stable release: features change, and the sandbox is isolation rather than a
> security boundary. Do not point it at untrusted workloads.

Aira is a desktop application. A Tauri window holds a React interface, and a
Python bridge on the same machine holds the work: conversations, projects,
skills, memory, provider credentials and the sandbox. Your agent state stays on
your disk, and the window is a view over it.

Three parts:

- **Desktop shell** (`src-tauri/`) — Tauri v2. Starts the bridge as a sidecar and
  loads the built web interface in a native window.
- **Web interface** (`web/`) — React and Vite. Chats, projects, skills, bots,
  settings, the computer panel, the terminal.
- **Bridge** (`src/bridge/`, with the runtime packages in `src/micro/`) — FastAPI
  on `127.0.0.1:8765`. Agent loop, tool gateway, approvals, providers, memory,
  scheduling, workspace services.

The GTK 4 / libadwaita client that older versions shipped has been removed. The
Tauri shell above is the only desktop app now; `aira.py gtk` says so and exits.

## What you get

### Conversations and projects

- Persistent chats with history, generated titles, branching and export.
- Projects group chats and carry instructions the agent reads.
- Per-conversation goals, plans and approvals.
- Background and scheduled work with job status, cancellation and retry.

### Providers

- Provider profiles and model selection, with remote model discovery where the
  adapter supports it.
- API keys go to the OS keyring, through `secret-tool` from libsecret. Aira
  stores a reference to the credential, never the key itself, in its own settings.
- No inference of its own: you bring a provider, or a local endpoint that speaks
  the same API.

### Tools, skills and MCP

- A tool gateway with per-conversation policy, so a category of tool is allowed or
  refused for one chat rather than for everything.
- Bundled skills in `src/skills/`, and a registry to list, draft, save and
  activate your own.
- MCP servers can be registered, and their tools gated like any other tool.
- Installing a package inside the sandbox is itself a skill, and it asks first: it
  names the packages, the download size and the package manager it detected on the
  image, and a refusal ends the attempt.

### Memory

- A local memory API with approval, deletion, restoration and history.
- Memory writes can be turned off in settings, and a memory the agent proposes is
  shown to you before it is kept.

### Computer use: a container sandbox

- A disposable Linux desktop in a rootless container, driven through the Docker
  Engine API. [Kiri](https://github.com/libracoder/kiri) is the default runtime;
  podman and docker serve the same API and work as drop-in fallbacks. There is no
  virtual machine.
- The image is built from `src/external/desktopbox/Containerfile` on first use, as
  `aira/desktop:latest`, so there is nothing to pull by hand.
- Xvfb, a minimal window manager and Chromium with its DevTools endpoint, so GUI
  work and web work happen on the same desktop.
- One bind-mounted unix socket is the entire channel: display frames, synthetic
  input, commands, files and terminals. No published ports, no engine socket
  inside the sandbox, and no host workspace mounted.
- The machine panel streams display frames while the agent is actually using the
  GUI. An idle conversation does not capture the display at all.
- Snapshots capture the container filesystem. Restoring one starts a cold desktop,
  not a session with its memory state.
- Clipboard text moves between the sandbox and your desktop in both directions.

### Chat-app bots

A Telegram conversation with a bot runs the same router, agent loop, tools and
approvals as the window, and is stored as a normal Aira conversation. It is long
polling only: no inbound port, no webhook, no public URL. The BotFather token goes
to the OS keyring. See `docs/bots.md`.

## Install

Linux x86_64.

**AppImage or deb.** The AppImage release workflow (Actions → Build and publish
AppImage, with a version input) builds the shell and publishes the AppImage, the
deb, their SHA-256 checksums and a build manifest to
[Releases](https://github.com/auroxion/rika-agent/releases). The AppImage runs
without installing. The deb installs the shell, the bridge and the launcher entry.

**Arch and CachyOS.** The package is in `packaging/aur/aira-desktop`:

```bash
cd packaging/aur/aira-desktop
makepkg -si
```

It installs the shell to `/usr/bin/aira-desktop`, and the bridge, the skills and
the reviewed runtime packages to `/usr/lib/aira-desktop`, which is where the shell
looks for them.

**A container engine**, for computer use only: Kiri by default, or podman or
docker. Without one, everything except the sandbox works, and the machine panel
says what is missing instead of showing an empty desktop.

## Build from source

Requirements:

- Python 3.11 or newer (3.12 is the development target) and
  [uv](https://docs.astral.sh/uv/).
- Node.js 20 or newer and npm, for the web interface.
- Rust, and the Tauri system libraries: `libwebkit2gtk-4.1-dev`, `libgtk-3-dev`,
  `libayatana-appindicator3-dev`, `librsvg2-dev`.
- A container engine, if you want computer use.

```bash
git clone https://github.com/auroxion/rika-agent.git
cd rika-agent
uv run aira.py init
```

`init` creates `.venv` with uv, installs the backend and development
dependencies, runs `npm ci` against the committed lockfile, and builds the offline
Python wheelhouse the bundle carries. Use `--skip-dev`, `--skip-web` or
`--skip-wheels` to leave a stage out.

### Run the development UI

```bash
uv run --no-sync aira.py web             # bridge plus Vite, opens http://127.0.0.1:5173/
uv run --no-sync aira.py web --no-open   # same, without opening a browser
uv run --no-sync aira.py backend         # bridge only, no interface
```

`aira.py run` is the historical default and does what `web` does. None of this is
how the installed app starts: the Tauri shell starts its own bridge, and does not
need the launcher.

### Check the installation

```bash
uv run --no-sync aira.py doctor          # includes a real sandbox start
uv run --no-sync aira.py status
uv run --no-sync aira.py logs --follow
uv run --no-sync aira.py paths
```

### Build the bundles

```bash
npm ci --prefix web
npm run build --prefix web
cargo tauri build --bundles deb appimage
```

`.github/workflows/desktop-shell.yml` does exactly this on a Linux runner, then
installs the deb in a container and checks the runtime starts. `packaging/` holds
the Arch package and the release checks.

## Tests

```bash
python3 check.py             # unit, live, static and web checks
python3 check.py --slow      # also the sandbox suites, which boot a container
python3 check.py --list      # what would run, and what would be skipped
python3 check.py --only bot  # suites whose name contains "bot"
```

A suite that cannot run on this machine is listed as skipped with the reason (no
container engine, no cargo toolchain, no built frontend) rather than quietly
dropping out of the run.

The bridge has a harness that boots the real service against a local provider and
needs no network:

```bash
python3 src/bridge/tests/live_bridge.py
```

See `docs/bridge-harness.md`.

## Architecture

```text
┌───────────────────────────────────────────────────────────────┐
│                    Aira desktop shell (Tauri)                  │
│                React web interface in a native window          │
└──────────────────────────────┬────────────────────────────────┘
                               │ HTTP and WebSocket, 127.0.0.1:8765
┌──────────────────────────────▼────────────────────────────────┐
│                         Python bridge                          │
│  conversations · providers · approvals · memory · workspaces   │
│              skills · MCP · bots · jobs · artifacts            │
└──────────────────────────────┬────────────────────────────────┘
                               │
┌──────────────────────────────▼────────────────────────────────┐
│                       modular runtime                          │
│     agent loop · tool gateway · policy · scheduler · memory    │
│             workspace services · projections                   │
└──────────────────────────────┬────────────────────────────────┘
                               │ unix socket control channel
┌──────────────────────────────▼────────────────────────────────┐
│                     container sandbox                          │
│  Docker Engine API · rootless container · headless X desktop   │
│     display frames · input · files · terminals · snapshots     │
└───────────────────────────────────────────────────────────────┘
```

### Repository layout

```text
rika-agent/
├── aira.py                 # development launcher and bootstrap
├── check.py                # one command that runs every suite in the tree
├── docs/                   # sandbox, desktop shell, bots, bridge harness
├── packaging/              # Arch package, release checks, wheelhouse
├── src/
│   ├── bridge/             # the local FastAPI bridge
│   ├── micro/              # modular runtime packages
│   ├── skills/             # bundled skills
│   └── external/
│       └── desktopbox/     # container sandbox: engine client, control channel
├── src-tauri/              # the desktop shell
└── web/                    # the React interface
```

## Limitations

- **Experimental.** Expect breaking changes, and do not treat Aira as a security
  boundary for untrusted work.
- **The sandbox shares the host kernel.** That is isolation, not a virtual
  machine, and a kernel bug is an escape. The machine interface is pluggable so a
  microVM backend can replace the container for work that needs a stronger
  boundary; none ships today.
- **Memory and CPU limits need a delegated cgroup.** Where the host cannot give the
  container its own cgroup, nothing is capped. The machine panel reports what it
  found rather than claiming a limit it is not enforcing.
- **Snapshots are filesystem only.** A restore gives you a cold desktop.
- **Linux only.** The deb, the AppImage and the Arch package are built and tested
  on Linux x86_64. There is no Windows or macOS package.
- **No tray parity claims.** What the shell does with the window, the tray and
  notifications is listed in `docs/desktop-shell.md`.

## Docs

- `docs/container-sandbox.md` — the sandbox, the control channel, isolation stated plainly
- `docs/desktop-shell.md` — the Tauri shell, its sidecar bridge, packaging
- `docs/bots.md` — chat-app bots, tokens, commands
- `docs/bridge-harness.md` — the live bridge harness

Contributions, bug reports and focused technical feedback are welcome. When you
report a problem, include your distribution, Python version, container engine and
version, and the relevant redacted logs.

## License

Aira is licensed under the Apache License 2.0. See [COPYING](COPYING).
