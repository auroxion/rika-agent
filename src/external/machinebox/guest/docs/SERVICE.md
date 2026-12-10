# Guest Service Operations

`mbox-guest-utils` installs two independent services. `mbox-guest-execd` is the default Machinebox protocol-v2 command and structured-file endpoint. `mbox-guest-sessiond` optionally publishes X11 readiness for guest-resident GUI agents.

> **Operational status:** Debian 13 with systemd is the only stable and tested service configuration. Devuan, RPM-family, Arch, Alpine, Void, and FreeBSD OpenRC adapters are generated preview integrations and must be verified in a real guest before they are relied upon.

| Service | Purpose | Execution identity | Channel |
|---|---|---|---|
| `mbox-guest-execd` | Versioned command, file-transfer, and filesystem RPC | Opens the virtio port as root; executes commands and owns written files as the selected guest account | `/dev/virtio-ports/org.machinebox.guest-utils.exec.0` |
| `mbox-guest-sessiond` | Publishes X11 readiness state | Selected guest desktop account where the supervisor supports user execution | Local JSON state record and service logs |

The command service may start before Machinebox exposes its dedicated virtio port. That is expected: it logs the unavailable port, retries, and becomes ready after the VM starts through Machinebox 0.7 or later.

## Init adapters

The installer uses `--init auto` by default. It detects the active supervisor where possible and writes native service definitions. An explicit adapter may be selected with `--init` while preparing an image.

| Adapter | Command-service installation | Session-service behavior | Verification command |
|---|---|---|---|
| `systemd` | Templated `mbox-guest-execd@<user>.service` | Templated user service with `/run/mbox-guest-utils` runtime directory | `systemctl status mbox-guest-execd@agent.service` |
| `openrc` | Linux: `/etc/init.d/mbox-guest-execd`; FreeBSD preview: `/usr/local/etc/init.d/mbox-guest-execd` | Generates a user-scoped OpenRC service when a desktop is selected | `rc-service mbox-guest-execd status` |
| `dinit` | `/etc/dinit.d/mbox-guest-execd` plus boot activation link | Generates a `run-as` session service when a desktop is selected | `dinitctl status mbox-guest-execd` |
| `runit` | `/etc/sv/mbox-guest-execd/run` linked into `/var/service` | Uses `chpst` for the optional guest-account session service | `sv status mbox-guest-execd` |
| `sysv` | `/etc/init.d/mbox-guest-execd` using `start-stop-daemon` | Command service only; desktop readiness supervision remains manual | `/etc/init.d/mbox-guest-execd status` |

The SysV session-service limitation is intentional. SysV lacks a portable, safe user-supervision primitive across the target distributions, so the installer does not claim that foreground display readiness is fully supervised there. Use systemd, OpenRC, dinit, or runit for automatic X11 readiness; otherwise launch `mbox-guest-sessiond` as the desktop user manually.

## X11 readiness service

The session daemon evaluates Xauthority, `DISPLAY=:0`, and `xset q` every five seconds. It atomically writes a JSON document containing `x11_ready`, `user`, `display`, `xauthority`, `observed_at`, and diagnostic detail. The document is a readiness signal, not a remote-control interface.

```bash
sudo -u agent mbox-guest-status --wait 60 --json
```

The status command returns `0` for a ready desktop session, `1` for a current not-ready state after the requested wait, and `2` when no readable state exists. Debug observations are appended to `/tmp/mbox-guest-utils/sessiond.log`, rotate at 1 MiB, and use owner-only permissions.

## Protocol-v2 guest RPC service

Machinebox starts QEMU with a private host Unix socket and a named virtio serial port. Inside the guest, `mbox-guest-execd` reads that device and processes bounded newline-framed JSON requests. Protocol v1 remains available for command-only compatibility. Protocol v2 adds a capability handshake and the following bounded operations.

| Operation | Purpose | Boundary |
|---|---|---|
| `exec` | Direct-argv guest command with optional environment, working directory, timeout, and output cap | Host manager enforces configured command policy. |
| `read_file` | Reads bytes and returns base64 plus metadata | Requires an approved absolute path and file-size cap. |
| `write_file` | Writes base64 bytes through an atomic replacement | Requires an approved path; service changes written ownership to the configured guest user when root. |
| `stat` | Returns type, size, modification time, and optional SHA-256 | Requires an approved absolute path. |
| `listdir` | Returns sorted structured entries | Requires an approved directory and caps the response at 1,024 entries. |
| `mkdir` | Creates an approved directory | Requires an approved absolute path. |

The service has no TCP listener, guest-network dependency, or host-shell fallback. The host socket lives in Machinebox’s private VM runtime directory. Although the daemon itself must open the root-owned virtio device, it resolves the configured guest account and executes each command under that account’s UID and GID.

```bash
ls -l /dev/virtio-ports/org.machinebox.guest-utils.exec.0
machinebox start --config machine.toml --wait-ready
machinebox put --id a1b2c3d4e5f6 ./task.py /home/agent/task.py
machinebox fs stat --id a1b2c3d4e5f6 /home/agent/task.py --checksum
```

Do not start `mbox-guest-execd` manually as the desktop account. That account normally lacks permission to open the virtio device; use the adapter generated by the installer.

## Package-manager-first dependency policy

The installer installs operating-system dependencies and PyAutoGUI through the selected package manager: `apt-get`, `dnf`/`yum`, `pacman`, `apk`, `xbps-install`, or `pkg`. It does not create a virtual environment or call pip. Before it asks the package manager for PyAutoGUI, it checks whether the selected Python interpreter can already import `pyautogui`. An existing pip installation therefore remains valid and is not replaced.

On a preview profile, run the installer with `--dry-run` first and verify package mappings. If the profile’s PyAutoGUI package cannot be found, use `--without-pyautogui`, install the correct native package yourself, run `python3 -m mbox_guest_utils.probe pyautogui`, and then rerun the installer.

## Troubleshooting

If `machinebox start --wait-ready` times out, verify the selected init adapter, confirm the QEMU virtio device exists, and inspect the native service status. If `machinebox exec` reports the guest command service unavailable, install or upgrade the protocol-v2 guest utilities release. A legacy image that intentionally uses QEMU Guest Agent or SSH must explicitly select `command_transport = "qemu-guest-agent"` or `"ssh"` in Machinebox configuration.

If `put`, `get`, or `fs` reports a policy rejection, inspect `guest_policy.allowed_paths`, the maximum file size, and the guest service’s own allowed roots. If the guest policy intentionally expands beyond `/home/agent` and `/tmp`, update the generated guest service arguments accordingly before treating that image as supported.

For X11 problems, verify the desktop user can access its actual display:

```bash
sudo -u agent mbox-guest-status --json
sudo -u agent env DISPLAY=:0 XAUTHORITY=/home/agent/.Xauthority xset q
sudo tail -n 100 /tmp/mbox-guest-utils/install.log
```

The optional `NOPASSWD` sudo rule belongs to the disposable guest account, not to either service. Use it only within an isolated, resettable, or Ghost-mode VM sandbox.
