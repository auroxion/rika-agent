# machinebox guest utilities (mbox-guest-utils)

The guest-side half of [MachineBox Host](../host/README.md). Installs `mbox-guest-execd`, the command and structured-file RPC service reached through a private QEMU virtio-serial channel, plus an optional X11 readiness service for guest-resident PyAutoGUI automation.

## Platform and init-system support

The installer detects a package-manager profile and init system by default. Both can be selected explicitly with `--profile` and `--init`, which is useful when preparing a minimal image. Package names and service locations in preview profiles are best-effort mappings; review the dry-run output before applying changes.

| Platform family | Profile | Package manager | Intended init adapter | Support tier |
|---|---|---|---|---|
| **Debian 13** | `debian` | `apt-get` | `systemd` | **Stable and tested** |
| Devuan | `devuan` | `apt-get` | `sysv` or `openrc` | Preview, untested |
| RPM distributions | `rpm` | `dnf` or `yum` | `systemd` or `sysv` | Preview, untested |
| Arch Linux | `arch` | `pacman` | `systemd`, `dinit`, or OpenRC derivative | Preview, untested |
| Alpine Linux | `alpine` | `apk` | `openrc` | Preview, untested |
| Void Linux | `void` | `xbps-install` | `runit`; dinit remains selectable when installed | Preview, untested |
| FreeBSD | `freebsd` | `pkg` | `openrc` | Preview, untested |


## Guest components

| Component | Role | Execution context |
|---|---|---|
| `mbox-guest-execd` | Protocol-v2 request-correlated guest command, file-transfer, and filesystem RPC service | Opens the QEMU port as root; executes payloads and owns written files as the selected guest user |
| `mbox-guest-sessiond` | Publishes X11 readiness through a local JSON state file | Selected guest desktop user |
| `mbox-guest-status` | Reads and waits for the X11 readiness state | Guest agent process |
| QEMU Guest Agent | Optional legacy transport when explicitly selected in Machinebox config | Root-owned guest service |
| PyAutoGUI | Screenshots and X11 UI control from inside the guest | Guest agent process |

## Install inside the guest

Copy or mount the repository inside the guest. To clone the canonical source when guest networking is temporarily enabled, use this repo and run the installer as root or through sudo:

```bash
git clone https://github.com/piratheon/machinebox-guest-utils
cd machinebox-guest-utils
chmod +x bin/install-mbox-guest-utils
```
*The interactive installer* : 
> will asks for the account, desktop, automatic login, sandbox sudo, and PyAutoGUI options.

```bash
sudo ./bin/install-mbox-guest-utils
```

*or*

*The noninteractive installer*:
> by defaults it enable a disposable-sandbox setup with the `agent` account, LXDE, automatic local login, passwordless sudo, and system-packaged PyAutoGUI.

```bash
sudo ./bin/install-mbox-guest-utils --silent --user agent
```

> Use `--dry-run` before installing on an untested profile. It prints the selected package manager, init adapter, account, and desktop without changing the guest.

```bash
# Debian 13: the only currently tested path.
./bin/install-mbox-guest-utils --silent --user agent --dry-run --no-debug

# Preview examples; inspect the output and package mapping before proceeding.
./bin/install-mbox-guest-utils --profile alpine --init openrc --desktop i3 --dry-run
./bin/install-mbox-guest-utils --profile void --init runit --desktop xfce --dry-run
./bin/install-mbox-guest-utils --profile devuan --init sysv --desktop openbox --dry-run
./bin/install-mbox-guest-utils --profile freebsd --init openrc --desktop openbox --dry-run
```

## Package-manager deps

> The installer uses the selected guest package manager for operating-system dependencies and PyAutoGUI. Before requesting the profile’s Python package, it test whether `pyautogui` is already installed or not.

| Profile | PyAutoGUI package requested only when import fails |
|---|---|
| Debian / Devuan / RPM | `python3-pyautogui` |
| Arch | `python-pyautogui` |
| Alpine | `py3-pyautogui` |
| Void | `python3-PyAutoGUI` |
| FreeBSD | The first matching `py*-pyautogui` package from `pkg` |

## Lightweight X11 desktop selector

The installer accepts exactly the following X11-oriented choices. and of course, It intentionally does **not** offer GNOME or Plasma, because this project currently targets a straightforward X11 automation environment rather than a Wayland desktop session.

| Selector | Intended stack | Example |
|---|---|---|
| `lxde` | LXDE/Openbox, panel, file manager | `--desktop lxde` |
| `openbox` | Pure Openbox with a lightweight panel and file manager | `--desktop openbox` |
| `i3` | i3 tiling window manager with status bar and launcher | `--desktop i3` |
| `xfce` | XFCE X11 desktop and terminal | `--desktop xfce` |
| `none` | No desktop stack; command service only | `--desktop none` or `--no-desktop` |


## Service checks

After the VM is started through Machinebox, the private virtio port becomes available, so you can use status command below (systemd-specific) or selected supervisor’s status command for OpenRC, dinit, runit, or SysV.

```bash
systemctl status mbox-guest-execd@agent.service --no-pager
systemctl status mbox-guest-sessiond@agent.service --no-pager
sudo -u agent mbox-guest-status --wait 60 --json
```

> For non-systemd profiles, inspect the generated service files under the native service directory and use the adapter command: `rc-service`, `dinitctl`, `sv`, or `/etc/init.d/<service>`. The FreeBSD OpenRC preview profile writes generated adapters under `/usr/local/etc/init.d/`.

## Machinebox integration
See Machinebox [README.md](https://github.com/piratheon/machinebox/blob/main/host/README.md) file.

## Repository layout

| Path | Purpose |
|---|---|
| `bin/install-mbox-guest-utils` | Profile-driven guest installer and native init-adapter generator |
| `src/mbox_guest_utils/execd.py` | Private virtio-serial command daemon |
| `src/mbox_guest_utils/sessiond.py` | X11 readiness daemon |
| `src/mbox_guest_utils/status.py` | Readiness status reader |
| `src/mbox_guest_utils/probe.py` | Safe import probe for package-manager-first dependency checks |
| `systemd/` | Native systemd templates; other adapters are generated by the installer |
| `docs/SERVICE.md` | Service operations and security details |

## References

[1] [QEMU Guest Agent Protocol Reference](https://qemu-project.gitlab.io/qemu/interop/qemu-ga-ref.html)
