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

**Conversations · Tools · Workspaces · Computer use**

[Repository](https://github.com/piratheon/aira-desktop)

</div>

---

> **Status: Experimental / pre-release.** Aira is under active development. The
> repository contains substantial working infrastructure, but the complete
> desktop experience and real-world sandbox workflows have not yet been validated
> enough to call it stable. Expect incomplete features, rough edges, and
> breaking changes. Do not use it as a security boundary for untrusted workloads.

Aira is a local-first agentic workbench designed to keep the agent runtime,
conversation state, tools, and computer-use environment under your control.
It combines a local Python service with a native Linux interface and a modular
runtime. Instead of treating an agent as a chat window, Aira gives work a
persistent place: conversations, plans, approvals, memory, skills, artifacts,
and isolated computer sessions.

## What Aira does

Aira connects a provider-backed agent to a local workspace and a set of
explicitly managed capabilities. A conversation can accumulate context and
work state, use enabled tools, request approval for sensitive operations, and
leave behind inspectable results rather than only a final chat response.

The current implementation includes:

- A local FastAPI bridge for conversations, providers, model selection,
  workspace attachments, artifacts, settings, and runtime status.
- A GTK 4 / libadwaita desktop client with onboarding, conversation views,
  settings, provider configuration, and computer-session surfaces.
- A React web interface that runs against the same local bridge, in a browser
  tab or inside the desktop shell.
- A modular Python runtime split into focused packages for orchestration,
  tool routing, policy, memory, scheduling, workspace services, and related
  capabilities.
- A container sandbox for computer use: a headless Linux desktop in a rootless
  container, driven through the Docker Engine API.
- An Agent Lens stream for observing sandbox display frames during active GUI work;
  it is demand-driven rather than an always-on desktop recorder.

## Features

### Agent runtime and work state

- Persistent conversations with message history, branching, duplication,
  import, and export.
- Per-conversation goals, plans, tool policies, approvals, and execution state.
- Background and scheduled task APIs, with job status, cancellation, and retry
  operations.
- Workspace attachments, Git attachments, declared artifacts, and reversible
  workspace-change records where supported by the active backend.
- A modular runtime rather than one monolithic agent implementation.

### Providers and credentials

- Provider profiles and model selection through the local bridge.
- Remote model discovery and provider/model management where supported by the
  provider adapter.
- API credentials are handed to the operating-system keyring; Aira stores a
  credential reference rather than the raw key in its application settings.
- Provider setup is optional during onboarding and can be completed later.

Aira does not provide model inference itself. You need credentials for a
supported remote provider, or a compatible local provider integration.

### Tools, skills, and integrations

- A tool gateway and per-conversation tool policies.
- MCP server registration and approval surfaces.
- A skill registry with per-conversation skill listing, drafting, saving, and
  activation endpoints.
- Explicit capability reporting so unavailable integrations can be surfaced
  rather than silently assumed to work.

### Memory and recovery

- A local memory API with approval, deletion, restoration, and history
  operations.
- Application recovery and backup/export endpoints.
- Local settings and state are stored separately from provider secrets.

### Computer use with the container sandbox

Computer work runs in a disposable Linux container, driven through the Docker
Engine API. [Kiri](https://github.com/libracoder/kiri) is the default runtime;
podman and docker are drop-in fallbacks because they serve the same API. There
is no runtime-specific code path, and no virtual machine.

- A headless desktop inside the container: Xvfb, a minimal window manager, and
  Chromium with its DevTools endpoint for ordinary web work.
- One private host/container channel over a bind-mounted unix socket carrying
  display frames, synthetic input, commands, files, and terminals. No published
  ports, no engine socket inside the sandbox, and no host workspace mounted.
- Managed lifecycle, snapshots, command and file operations, and display
  inspection through the in-tree `desktopbox` package at
  `src/external/desktopbox`.
- Agent Lens display frames while an agent is performing GUI work. Idle
  conversations do not capture the display at all.
- Snapshots capture the container filesystem only. Restoring one starts a cold
  desktop rather than resuming a session with its memory state.

The sandbox shares the host kernel. That is isolation, not a virtual machine: a
kernel bug is an escape. The machine interface stays pluggable, so a microVM
backend can replace the container for workloads that need a stronger boundary.

## Quick start

### Requirements

- Linux x86_64.
- Python 3.11 or newer (Python 3.12 is the primary development target).
- [uv](https://docs.astral.sh/uv/) for Python environments and dependency management.
- Git.
- Node.js 20+ and npm for the React Web UI development server.
- Build tools and development headers required by GTK, PyGObject, and the
  bundled native runtime. The AppImage workflow documents the Ubuntu 24.04
  build environment.
- A container engine serving the Docker Engine API on a local socket: Kiri by
  default, or podman (`podman system service`) or docker as drop-in fallbacks.
  QEMU is no longer required.

GTK is optional when running the backend alone. Building the GTK runtime and
AppImage requires the native build dependencies; `aira --init` installs the
Meson Python package (1.5+) into Aira's uv-managed `.venv` and places that
environment first on `PATH` for the GTK build. It does not install system
packages through your package manager; tools such as Ninja and the native
compiler toolchain must already be available on the host.

### Get the source

```bash
git clone https://github.com/piratheon/aira-desktop.git
cd aira-desktop
```

### Prepare the development checkout

```bash
uv run aira.py --init
```

This uses **uv** (not `venv`/`pip`) to create `.venv` and install backend and
development dependencies. It also runs `npm ci` in `web/` using the committed
lockfile, prepares the offline runtime wheelhouse, builds the pinned GTK
runtime, and downloads the AppImage builder. Generated dependencies and build
outputs are kept in ignored local paths; they are not intended to be committed.

You can skip individual stages:

```bash
uv run aira.py --init --skip-gtk-runtime
uv run aira.py --init --skip-gtk-runtime --skip-wheels --skip-appimagetool
uv run aira.py --init --skip-web  # omit frontend dependencies
```

### Run Aira

```bash
uv run --no-sync aira.py run       # Start the backend and open GTK when available
uv run --no-sync aira.py --web     # Start the backend and React Web UI; open browser
uv run --no-sync aira.py web --no-open  # Same, without opening a browser
uv run --no-sync aira.py backend   # Run the local API without a graphical UI
uv run --no-sync aira.py gtk       # Launch the GTK frontend explicitly
uv run --no-sync aira.py doctor    # Inspect runtime and installation readiness
```

`run` falls back to backend-only mode when GTK is unavailable. The GTK client
can also be opened in demo mode with `aira.py gtk --demo`.

#### Web UI development

Frontend dependencies are installed automatically by `aira init` with
`npm ci`; no separate manual frontend setup is needed. Then launch it through
Aira:

```bash
uv run --no-sync aira.py --web
```

Aira starts the local bridge (unless one is already running), launches Vite
bound to `127.0.0.1`, waits for the frontend to become ready, and opens
`http://127.0.0.1:5173/`. Press **Ctrl+C** to stop the Web UI and any backend
instance started by that launcher. An already-running backend is left alone.
Set `AIRA_WEB_PORT` to change the Vite port. Use `--no-open` to keep the URL
from opening automatically.

The React interface reads and writes through the bridge's HTTP API: chats,
projects, skills, chatbots, settings, the machine panel and the terminal all go
to the Python runtime. Opened without a bridge token (a static build on its
own), it falls back to a browser-local demo store for looking around, not for
real work.

## Build an AppImage

Builds prepare missing project-managed dependencies automatically. Supply the
release version explicitly:

```bash
uv run --no-sync python aira.py build-appimage --version 0.2.1
```

The current release workflow targets x86_64 and publishes the AppImage,
SHA-256 checksum, and build manifest to a GitHub Release. It is manually
triggered from **Actions → Build and publish AppImage** with a version input.
A successful local build is not, by itself, a guarantee that every target Linux
distribution has been tested.

## Development commands

```bash
uv run --no-sync python aira.py --help
uv run --no-sync python aira.py status
uv run --no-sync python aira.py logs --follow
uv run --no-sync python aira.py doctor --json
uv run --no-sync python aira.py version
uv run --no-sync python aira.py paths
```

The React interface lives in `web/`. Its package scripts include `dev`,
`build`, and `typecheck`; `aira init` prepares its locked Node dependencies.
The GTK/AppImage release still launches the GTK client. The desktop shell wraps
the web build in a native window and is built separately; see
`docs/desktop-shell.md`.

## Architecture

```text
┌───────────────────────────────────────────────────────────────┐
│                         Aira interfaces                        │
│             GTK 4 / libadwaita         React web                │
└──────────────────────────────┬────────────────────────────────┘
                               │ local API / WebSocket
┌──────────────────────────────▼────────────────────────────────┐
│                         Python bridge                           │
│  conversations · providers · approvals · memory · workspaces   │
│              skills · MCP · jobs · artifacts                    │
└──────────────────────────────┬────────────────────────────────┘
                               │
┌──────────────────────────────▼────────────────────────────────┐
│                       Modular runtime                           │
│     agent loop · tool gateway · policy · scheduler · memory     │
│             workspace services · projections                   │
└──────────────────────────────┬────────────────────────────────┘
                               │ managed computer sessions
┌──────────────────────────────▼────────────────────────────────┐
│ container sandbox                                               │
│ Docker Engine API · rootless container · headless X              │
│ control channel · snapshots · Chromium DevTools                 │
└───────────────────────────────────────────────────────────────┘
```

### Repository layout

```text
aira-desktop/
├── aira.py                    # Launcher, development bootstrap, build entry point
├── bin/                       # Source-checkout launchers
├── packaging/                 # GTK runtime, wheels, AppImage, distro packaging
├── src/
│   ├── bridge/                 # Local FastAPI bridge
│   ├── gtk/                    # GTK 4 / libadwaita client
│   ├── micro/                  # Modular runtime and services
│   ├── skills/                 # Bundled skill definitions
│   └── external/
│       └── desktopbox/         # container sandbox and control channel
├── web/                        # React interface and desktop shell
├── .github/workflows/          # Manual AppImage release workflow
└── .work/                      # Ignored local notes, tests, and work scripts
```

## Security model and limitations

Aira is designed to keep its control plane local and to avoid putting provider
API keys in ordinary application settings or frontend state. Computer work is
intended to run through a managed sandbox rather than granting the agent
unrestricted access to the host desktop.

That design is not a security certification. Aira is experimental, and its
isolation depends on the active container runtime, the container configuration,
the host kernel, and the tools enabled for a conversation. The sandbox shares
the host kernel: it is isolation, not a virtual machine, and a kernel bug is an
escape. Review tool permissions and do not connect it to sensitive data or
expose its local API to untrusted networks.

## Project status and release readiness

Aira is an active engineering project, not a stable general-purpose release.
The local bridge is the current backend path. The GTK client is still the
packaged desktop entry point, with the web client in a desktop shell being built
alongside it. Before calling a release stable, the project still needs:

- A verified end-to-end run against a real sandbox container, including Agent
  Lens refresh, reconnect, and GUI-only capture behavior.
- A packaged desktop shell that has been built, launched and tested on Linux and
  Windows; the web client is connected, the shell around it is new.
- Broader integration and security testing of approvals, authorization,
  workspace isolation, recovery, and interrupted operations.
- A successful full AppImage build and smoke test on a clean supported Linux
  environment, followed by testing on additional distributions.
- Coverage, not a way to run what exists. One command runs every suite in the
  tree:

  ```bash
  python3 check.py            # unit, live, static and web checks
  python3 check.py --slow     # also the sandbox suites, which boot a container
  python3 check.py --list     # what would run, and what would be skipped
  python3 check.py --only bot # suites whose name contains "bot"
  ```

  It finds a tests directory one level deep under `src` and also directly under
  `src/bridge`, which is where the bridge's own tests live: before that, a whole
  directory of tests silently was not in the run, and a green run was a lie about
  them. It exits non-zero on any failure, and every suite it cannot run here is listed
  as skipped with the reason (no container engine, no cargo toolchain, no built
  frontend) instead of quietly dropping out of the run. The suites it finds are
  `src/micro/*/tests` (store migrations, provider adapters, bot hosts),
  `src/bridge/tests` (the live bridge harness and the capability probe) and
  `src/external/desktopbox/tests` (the sandbox).

Chat-app bots run on the same Aira runtime as the desktop window: a Telegram bot
conversation drives the same router, provider stream, agent loop, tools and
approvals, and is stored as a normal Aira conversation. See `docs/bots.md`.

To check the bridge itself rather than a stand-in, run the live harness:

```bash
python3 src/bridge/tests/live_bridge.py
```

It boots the real bridge, serves its REST routes, opens the chat socket and runs
a turn against a local fake provider, with no environment setup and no network.
It needs a Python that has `fastapi`, `uvicorn` and `websockets` installed; the
box this was written on uses a venv at `/tmp/airaenv`. See
`docs/bridge-harness.md`.

Features described above may also be incomplete or backend-dependent; consult
the issue tracker and release notes before relying on a particular workflow.

Contributions, bug reports, and focused technical feedback are welcome. Please
include your Linux distribution, Python version, container engine and version,
and relevant redacted logs when reporting a problem.

## License

Aira is licensed under the Apache License 2.0. See [COPYING](COPYING).
