# MachineBox

MachineBox is a local-first virtual-machine stack for agent workflows, made of two
halves that work together:

| Component | Path | What it is |
|---|---|---|
| **Host library** | [`host/`](host/) | `machinebox` — typed Python library + `machinebox` CLI for building local Linux VM sandboxes with QEMU (durable managed lifecycle, private guest channel, snapshots, display inspection). |
| **Guest utilities** | [`guest/`](guest/) | `mbox-guest-utils` — the in-guest companion: `mbox-guest-execd` (versioned command + structured-file RPC over a private QEMU virtio-serial channel) and the optional X11 readiness service. |

Repository: `https://github.com/piratheon/machinebox`

## How the two halves work

The host boots each guest with a **private virtio-serial channel** (no network, no
SSH by default). Inside the guest, `mbox-guest-execd` opens that channel and serves
newline-framed JSON RPC: direct-argv command execution, bounded file
read/write/stat/listdir/mkdir, and terminal sessions. The host side exposes this
through `ManagedMachineManager.exec`, `put_file`, `get_file`, and the `Session` API.

An ad-hoc VM is **headless**, has **no virtual network device**, and executes guest
commands exclusively through this channel. QEMU Guest Agent and SSH are explicit
compatibility transports.

## Install

```bash
# host library
python3 -m pip install -e ./host

# guest utilities (built inside the guest image; see guest/README.md)
python3 -m pip install -e ./guest
```

Host requirements: `qemu-system-x86_64` (KVM when `/dev/kvm` is available, TCG
otherwise), `qemu-img`. Run `machinebox doctor` to check the toolchain.

## Quick start

```bash
machinebox create --config machine.toml
machinebox start --id a1b2c3d4e5f6 --wait-ready
machinebox exec --id a1b2c3d4e5f6 -- bash -lc "uname -a"
machinebox ps
```

Prepare a matching guest image with the Aira helper:
[`scripts/prepare-agent-guest-image.sh`](scripts/prepare-agent-guest-image.sh)
(download a Debian 13 cloud image and provision it unattended), or with the
NoCloud helper at [`host/scripts/prepare-debian-cloud-guest.sh`](host/scripts/prepare-debian-cloud-guest.sh).

## Documentation

- Host CLI and library: [`host/README.md`](host/README.md), [`host/docs/`](host/docs/)
- Guest services, installer, and platform support: [`guest/README.md`](guest/README.md), [`guest/docs/`](guest/docs/)

## License

BSD 3-Clause. See [`LICENSE`](LICENSE).
