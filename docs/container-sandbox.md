# Container sandbox: replacing the aira VM

Status: design + working slice. The VM layer is replaced by a container served over the
Docker Engine API. Kiri is the default runtime; podman and docker are the same code path.

## What was there

`src/external/machinebox` (a submodule pointing at `piratheon/machinebox`, which now 404s)
boots a QEMU guest per chat: a disk image, a QMP control socket, a virtio-serial channel to a
guest agent (`execd`), SSH as an alternate transport, VNC for the display, and snapshot/restore
through QMP. The bridge's `ensure_chat_machine` builds a `MachineSpec`, the manager starts a
guest, and `ManagedChatMachine` wraps `VirtualMachine` + `ComputerSession`.

Roughly 4,000 lines exist only to cross a VM boundary: QMP, virtio-serial framing, disk
overlays, guest bootstrap, KVM probing, SSH fallback.

## Decision: replaced, not wrapped

The submodule goes. The *interface* stays: `MachineSpec`, `MachineState`, `ManagedMachineManager`,
`VirtualMachine`, `DisplayPreview`, `PreviewFrame`, and the error types keep their names and
shapes in `src/external/desktopbox/compat.py`. `aira_backend.py` changes two blocks: the import
and the adopt step (`vm = record.machine`). Everything else in the bridge keeps working.

Wrapping machinebox instead would have kept QEMU's abstractions alive for no consumer. The
repo it points at is gone, and none of those abstractions describe a container.

## Isolation, stated plainly

This is host-kernel isolation: namespaces, cgroups, seccomp, a rootless user namespace. It is
**not** a VM boundary. A kernel bug is an escape, and a shared kernel means a container escape
is a host compromise. The QEMU guest was a stronger boundary and this replaces it with a weaker
one, deliberately, because the VM was too hard to keep working.

The boundary is pluggable: `ContainerMachine` is one implementation of the machine surface, so
a microVM runtime (libkrun, Firecracker, or Kiri's own VM mode) can be added behind the same
interface without touching the bridge. That is the escape hatch if a workload needs real
isolation.

What keeps the container contained:

- rootless, no `--privileged`, default seccomp, no new privileges
- **no engine socket inside the container** (that would be root on the host)
- exactly one host path mounted: the channel directory holding `desktop.sock`
- no host home, no workspace, no SSH keys, no vault
- `--network` defaults to bridge with no published ports; the browser is reached over the channel

## The image

`src/external/desktopbox/Containerfile`, one image, Debian `bookworm-slim`:

- Debian bookworm-slim; the earlier Alpine variant is gone, because an image nobody
  built or tested drifts from the one that ships
- Xvfb at 1280x800x24, openbox as window manager
- Chromium with DevTools on 127.0.0.1:9222
- `desktopd`, the in-container control agent (Python + python-xlib + Pillow)
- unprivileged `agent` user (uid 1000); Chromium keeps its own sandbox

Where it comes from: the manager builds it, from this Containerfile, the first time a
sandbox starts on a machine that does not have it. A local reference (`aira/desktop:latest`,
`localhost/...`) is built with the engine's build API and the Containerfile's own directory as
the build context, which is what its `COPY desktopd/...` lines expect. Before that change the
only path was `pull`, and nothing publishes this image, so a machine with an engine and no image
could not start a sandbox at all. A reference that names a registry (`ghcr.io/...`) still pulls:
that is a deliberate choice of somebody else's image. The first build installs Chromium and takes
minutes; later starts reuse the image.

The image declares `USER agent` and the manager asks the engine for that user rather
than assuming it, so the desktop runs unprivileged whenever the host can map uid 1000.
A host that cannot (a single-uid userns, for example) still gets a sandbox, but only by
asking for it: the entrypoint exits with status 78 if it finds itself as root without
`AIRA_ALLOW_ROOT_BROWSER=1`, and the manager sets that flag and records the reason on the
machine when it falls back. Chromium's sandbox is never dropped silently.

Three things the first run proved are mandatory, not optional:

1. **`/dev/shm` at 1GB.** The engine default of 64MB hangs Chromium's renderer: the window
   chrome paints, the page never does, and Chromium raises "Page Unresponsive" on `about:blank`.
2. **Software rendering pinned** (`--disable-gpu --disable-software-rasterizer`). Without it the
   GPU process dies on ANGLE/Vulkan (no `/dev/dri` in a container) and the content area stays white.
3. **CJK fonts.** `ttf-dejavu` alone renders non-Latin pages as boxes.

## When the engine cannot build a network

Every sandbox asks for a private network: internet without touching the host's stack.
An engine with no working network driver cannot create one. Measured on the development
host (podman 6.2.1 with a stubbed netavark):

| mode | result |
| --- | --- |
| `bridge` (what the sandbox asks for) | start fails: `netavark: : EOF` |
| `host` | starts, `curl https://example.com` gives 200 |
| `none` | starts, nothing reaches the network |
| `slirp4netns` | not supported by this build: `make cli opts(): slirp4netns support...` |
| `pasta` | start fails: `pasta failed with exit code 1` (`/dev/net/tun` permission) |

So there is exactly one mode that keeps the internet here, and it costs the isolation:
on the host's stack the sandbox can reach services on the machine's loopback and is not
separated from the other sandboxes. The manager therefore steps down on its own, and the
machine records what happened:

- `computer.sandbox_network_fallback = "none"` (default): the sandbox starts, stays
  isolated, and has no internet. Nothing dies because the default setting cannot work.
- `computer.sandbox_network_fallback = "host"`: the sandbox starts on the host's network
  and keeps the internet. Each sandbox gets its own DevTools port in this mode, because
  loopback is shared.

`machine_status.network` reports `requested`, `in_use`, `internet`, `isolated`, the note
above, and the engine's own refusal under `engine_error`. A restore reuses the mode the
machine actually ran on. `tests/live_network_fallback.py` covers all three paths on a host
where the default genuinely fails.

## Limits, and whether anything enforces them

The panel offers a memory size and a CPU count for each new sandbox. Both reach the
engine (`HostConfig.Memory`, `HostConfig.NanoCpus`), but a container limit only exists
if the host can give the container a cgroup of its own. Where it cannot, the container
shares the host's cgroup: `/sys/fs/cgroup/memory.max` is absent, `/proc/meminfo` shows
the whole machine, and nothing is capped.

Measured on the development host with a 256 MiB, 2-CPU sandbox: the engine recorded
`Memory=268435456` and `NanoCpus=2000000000`, the sandbox saw `MemTotal: 2041292 kB`,
and an allocation of 600 MiB succeeded. The container's `cgroup.procs` held 99 processes,
the host's.

So the machine reports what it found: `limits_report()` runs once the desktop answers and
records `memory_enforced` / `cpu_enforced` plus a note naming what is not enforced. The
bridge passes that through `machine_status` next to `restore_note`, and the settings
descriptions say the cap depends on the host. `tests/live_limits.py` checks the report
against the sandbox's own view rather than trusting either one.

`computer.vm_kvm_mode` has no container meaning at all (there is no virtual hardware),
so `machine_status` lists it under `ignored_settings` instead of pretending.

## The control channel (replaces virtio-serial + execd + QMP)

One unix socket, bind-mounted into the container at `/run/aira/desktop.sock`. The host connects
as a client; the container never listens on a network interface.

Why a socket and not a port: no published ports, no tokens on the wire, no CORS, no TLS to
manage, identical under kiri/podman/docker, and it dies with the container.

Framing: one JSON header line per reply, then an optional raw payload whose length the header
carries. Binary only for frames and files.

| Method | Replaces |
|---|---|
| `ping` | guest readiness / `wait_until_ready` |
| `exec` | virtio-serial `execd` command channel |
| `put_file` / `get_file` / `stat_file` | guest file transfer |
| `screenshot` | QMP `screendump` + VNC frame grab |
| `click` / `move` / `type` / `key` / `scroll` | QMP `input-send-event` |
| `windows` | guest window enumeration |
| `cdp_targets` / `cdp` | the DevTools plane below: list pages, run one CDP command |
| `open_terminal` / `read_terminal` / `write_terminal` / `resize_terminal` | guest PTY sessions |
| `launch` | guest process spawn |

Chromium's DevTools endpoint is a second plane for browsing, so ordinary web work never touches
pixels: navigate, click, read DOM and take element screenshots over CDP. The channel proxies to
`127.0.0.1:9222` inside the container, so CDP is not published either.

`cdp` speaks the protocol over a websocket the container opens to itself, because no websocket
client ships in the image and a protocol this small is not worth a dependency an agent cannot
see: handshake, one text frame out, frames in until the reply with our id arrives. The bridge's
`browser` tool is the caller: `targets`, `navigate`, `url`, `text`, `eval`. This is the difference
between an agent that reads a page and one that guesses from a screenshot.

What the agent can do with it: `shell`, `read_file` / `write_file` / `list_dir`, `screenshot`,
`gui_observe`, `gui_focus`, `gui_click`, `gui_drag`, `gui_type`, `gui_key`, `gui_scroll`,
`gui_launch`, `clipboard` and `browser`.
The clipboard has two ends, and they are not the same clipboard. The sandbox's lives inside
the container, so a copy made there is not a copy the person can paste into their own editor, and a
copy they make on their desktop never reached the sandbox. The `clipboard` tool therefore takes a
`target` (`sandbox` or `host`) and, more usefully, `action=sync` with a `direction`: `to_sandbox`
takes what the person copied on their machine into the sandbox, `to_host` takes what was copied in
the sandbox out to their machine, and neither passes the text through the conversation. The host
side drives whichever tool the session provides (wl-clipboard on Wayland, xclip or xsel on X11) and
refuses to pretend when there is none: a machine with xclip installed but no `DISPLAY` has no
clipboard to reach, and `machine_status.host_clipboard` says exactly that instead of offering a
paste that cannot work. Text over 1 MiB is refused with its size rather than truncated into
something that pastes wrong. `src/bridge/tests/check_host_clipboard.py` proves both directions
against a fake tool, including the refusals.

Installing software: the image is small on purpose, so a task that needs a PDF tool, a font or a
viewer adds one. `sandbox_install` asks the image which package manager it has (apt, dnf, apk,
pacman or zypper) rather than assuming apt, quotes the install without running it, and puts the
packages, the manager and the approximate download size in the same confirm card the other
permission prompts use. Only after a yes does it install, as root *inside* the container, which is
the sandbox's own root and not the machine's. A refusal is final: the tool fails as denied with the
words to say what could not be done, and the skill that ships with it (`sandbox-packages`) tells the
agent not to ask again or work around it. Where a manager cannot say what a download costs, the card
says the size is unknown instead of inventing one. `capability_install` uses the same path now: it
used to shell out to `sudo apt-get`, and this image has no sudo, so it failed before it started.

`screenshot` is the agent's eyes, not a resolution report: the frame goes through the same vision
model that describes an attached picture, and the agent gets words about the screen it is driving
(windows and titles, dialogs, the text that matters, where the focus is). A request cannot carry
image bytes, which is why this is the only way a GUI-driving agent can see anything. With no vision
model connected, or with picture description turned off in Settings, it says that instead of
returning a bare size. The user keeps the live view in the GUI tab either way.

`gui_observe` asks the window manager for its client list and returns the display size plus every
window with its size and position, so a click is aimed at something rather than guessed from a
picture. `gui_key` presses the keys that are not text (Return, Escape, Tab, ctrl+l). `gui_scroll`
takes dx and dy and scrolls horizontally with X buttons 6 and 7; it used to accept dx and throw it
away, which read as a successful scroll that never happened. `gui_launch` starts a program in the desktop's own session, so its window appears on the display
the agent can look at; the `shell` tool runs without that display and would leave nothing to see.
`gui_drag` presses at one point, moves
with the button held and releases at another, interpolated rather than teleported so a canvas or a
drag-and-drop target sees a motion; it releases in a `finally`, because a button left down turns
every later pointer move into a selection nobody asked for. Without it the agent could click and
scroll but not select text, move a window, drag a slider or drop a file on a target. `gui_click`
takes `clicks` (2 opens a file or selects a word) and `gui_scroll` takes the point to scroll at:
both were read by the handler and missing from the schema a model sees, so neither could be asked
for. `check_gui_channel.py` now fails when a handler reads a parameter its schema does not declare,
and when a tool calls a channel method the container's agent does not implement. Typing and chords focus the active
window first: XTEST keys follow input focus, and a channel that types with no focus reports success
and delivers nothing. With several windows open that is not enough, because "active" is whatever was
clicked last: `gui_focus` takes a substring of a window's title or class, focuses that window and
tells the manager it is active, and `gui_observe` marks which window currently holds the keys.

A restart replaces that socket inside the container, so a cached connection is dead while the
machine is healthy. `ContainerMachine.client()` pings before it hands the channel out and
reconnects once if the ping fails, and a channel error closes the connection so the next call
makes a new one. Verified live: files written before a restart are still there after it, the
display and DevTools both answer, and CDP still drives the page (`tests/live_agent_ready.py`).

## Lifecycle

- **start**: create → start → wait for `ping`. 11.7s cold on this machine, 1.3s warm.
- **stop**: engine stop with a 15s grace, then remove.
- **pause/resume**: `docker pause`/`unpause` (freezer cgroup).
- **snapshot**: `export` the container filesystem, `import` it as `aira-snapshot/<machine>:<name>`.
  Deliberately not `commit`: that pauses through cgroups, which fails on hosts without cgroup
  delegation. Export/import works on any Docker-API engine. **A snapshot carries the filesystem
  only**; the VM's memory snapshots are gone, so a restore resumes with a cold desktop. Verified
  on a real engine: snapshot 8.8s, a file written before it survives a restore, a file written
  after it does not.
- **restore**: remove, create from the snapshot image (addressed by image ID, because engines
  disagree about the registry prefix they give a short name), wait for `ping`. 11.9s on this
  machine.
- Two things make a restored desktop boot rather than fail:
  - An imported image carries **no config**. The image's `ENV` and `USER` do not survive the
    export/import round trip, so `create_kwargs` states everything the desktop needs
    (`DISPLAY`, `LANG`, `HOME`, the size and start URL) instead of inheriting it. A base image
    that declares a `USER` has it re-applied; a host with no uid range for that user cannot
    start it, so the container falls back to root and the machine records
    `restore_note` instead of hiding it.
  - `/tmp` is a tmpfs. A snapshot of a running desktop otherwise captures `/tmp/.X99-lock` and
    the X socket, and the restored desktop refuses to start a display it believes is already
    running. Every boot gets an empty `/tmp`; `entrypoint.sh` also clears a stale lock.

## Runtime selection

No runtime-specific code. `ContainerMachineManager` takes a socket path:

- Kiri: `unix:///run/kiri/docker.sock` (its systemd unit also links `/var/run/docker.sock`)
- podman: `podman system service --time=0 unix:///run/podman/podman.sock`
- docker: `/var/run/docker.sock`

Default order is Kiri, then docker/podman; `AIRA_SANDBOX_SOCKET` overrides. Switching runtimes
changes nothing else.

### Kiri, verified by hand (v0.3.2)

- `kiri daemon` serves the API: `/version` → ApiVersion 1.47, Engine 27.5.1, KiriVersion 0.3.2;
  `/info` → overlayfs, cgroupfs v2, seccomp builtin, runtime `kiri-init`.
- `docker pull alpine:3.20` through it: 0.7s.
- Container **create** fails inside this sandbox: Kiri boots its guest VM and there is no
  `/dev/kvm` (`guest stopped before connecting`, engine log `VM did not boot`). Its Linux
  host-kernel path needs root, which this sandbox does not have.
- So: Kiri's API surface and image handling are verified; container start on his machine is not,
  and is his to confirm. The podman path is the fallback and is proven end to end here.

## Migration of the bridge's machine endpoints

The HTTP shapes stay; only the backend changes.

| Endpoint | Change |
|---|---|
| `GET /api/machine/status/{chat_id}` | `machine_running` reads container state; `kvm_mode` becomes `runtime` |
| `GET /api/machine/preview/{chat_id}` | unchanged shape; frames come from `desktopd` |
| `WS /ws/machine-lens` | `display_stream()` is a capture loop with change detection, same frame fields |
| `POST /api/machine/snapshots/{chat_id}` | export/import instead of QMP; no memory state |
| `POST .../restore` | recreate from the snapshot image |
| `ensure_chat_machine` | same call; the base-image setting becomes an OCI reference |

The "VM must be running" gate becomes "container must be running". Per his instruction, agentic
routing no longer depends on a machine existing at all: a sandbox comes up when a tool needs one.

## Open questions

1. **Kiri beta.** Five weeks old. The fallback is real and selectable, but somebody has to run
   the kernel path on CachyOS before we call Kiri the default.
2. **Snapshot semantics.** Filesystem only. If memory state matters, that is a microVM feature.
3. **GUI apps without X.** TUI work needs no desktop at all; the sandbox should start a
   headless variant (no Xvfb, no Chromium) for those chats to save memory.
4. **Browser profile.** `/home/agent/.chromium` is container-local today; a named volume would
   keep logins across restarts, at the cost of persisting session material.
5. **Egress policy.** Containers currently reach the internet freely. A per-chat allowlist is
   the next boundary to build, not the next feature.
