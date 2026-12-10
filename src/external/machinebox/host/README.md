# Machinebox host library

`machinebox` is a typed Python library with an included `machinebox` CLI for building **local Linux VM sandboxes** with QEMU. It is designed for agent workflows, CTF-style sandboxes, and development tooling that need a strict distinction between QEMU control, in-guest execution, and optional GUI inspection.

> **Secure default:** An ad-hoc VM is **headless**, has **no virtual network device**, and executes guest commands through the guest-resident `mbox-guest-execd` service over a private QEMU virtio-serial channel. QEMU Guest Agent and SSH are explicit compatibility transports.

| Area | Main interfaces | Default behavior |
|---|---|---|
| Machine lifecycle | `VirtualMachine`, `ManagedMachineManager`, `ManagedMachineDefinition`, `QemuControl` | Durable definitions, verified active IDs, separate QMP control socket, optional KVM |
| Guest commands and files | `Session`, `ManagedMachineManager.exec`, `put_file`, `get_file`, `stat_file`, `list_files` | Versioned `mbox-guest-utils` RPC over private QEMU virtio-serial; QGA and SSH remain explicit compatibility transports |
| CLI | `create`, `run`, `start`, `ps`, `exec`, `put`, `get`, `fs`, `readiness`, `events`, `artifacts`, `provenance` | Docker-shaped VM lifecycle with typed managed-state observability |
| Display | QMP screenshot/input, `machinebox inspect` | Local loopback noVNC browser inspection by default; `--gui` explicitly selects QEMU GTK |
| Images and disks | `ImageStore`, `DataDirectory` | Checksum metadata and private data directories; COW overlays via `qemu-img` |
| Networking | `NetworkMode.NONE`, `USER`, `BRIDGED` | `none` omits all QEMU network arguments |
| Reuse | `WarmPool` | Optional caller-owned prestarted machines |

## Install

Install the built wheel locally, or install the checkout in editable mode:

```bash
python3 -m pip install <built wheel>.whl

# Or clone the canonical repository and install an editable checkout.
git clone https://github.com/piratheon/machinebox
cd machinebox
python3 -m pip install -e .
```

The host needs `qemu-system-x86_64` to boot a guest. `qemu-img` is required for image validation and QCOW2 overlay creation. KVM is selected only when `/dev/kvm` is accessible; set `AccelerationMode.REQUIRE_KVM` to make its absence a start-time error. With KVM disabled, MachineBox explicitly selects QEMU TCG plus the `max` CPU feature profile for compatible current cloud kernels. Use `machinebox doctor` before starting a guest to report required QEMU tooling and optional browser-inspection dependencies without making any host changes.

For a verified disposable Debian cloud guest with the protocol-v3 service provisioned through NoCloud, use [`scripts/prepare-debian-cloud-guest.sh`](scripts/prepare-debian-cloud-guest.sh) and follow [`docs/QCOW2_GUEST_SETUP.md`](docs/QCOW2_GUEST_SETUP.md). The helper validates Debian's SHA-512 manifest, keeps the base immutable, creates an overlay, and writes a matching MachineBox configuration.

## Fast CLI workflow

Start from the template: copy [`../machine.toml.template`](../machine.toml.template) to `machine.toml` and adjust the paths.

Define a stable machine ID once, start the managed guest, and execute any number of commands inside that same VM. The guest must have the matching `mbox-guest-utils` command service installed.

```bash
machinebox create --config machine.toml
machinebox start --id a1b2c3d4e5f6 --wait-ready
machinebox exec --config machine.toml -- uname -a
machinebox exec --config machine.toml -- sh -lc 'cat /etc/os-release && id'
machinebox ps --all
machinebox stop --id a1b2c3d4e5f6
```

`exec --config` resolves the configuration’s `machine_id` and connects only if that machine is active. It never boots a VM. Use `machinebox run --config machine.toml --wait-ready` for a create-or-start convenience command; use `restart`, `logs`, `reset`, and `rm` for Docker-shaped lifecycle management.

Browser inspection is the default for source-based inspection. It starts a local noVNC/websockify bridge that binds only to `127.0.0.1` and prints an `http://127.0.0.1:.../vnc.html` URL. Install `novnc_proxy`, or `websockify` plus noVNC static assets, on the host first. Use QEMU GTK only when required:

```bash
machinebox inspect --disk ./agent-linux.qcow2 --duration 30
machinebox inspect --disk ./agent-linux.qcow2 --gui --duration 30
machinebox doctor
```

The full CLI reference, including `--config`, image registration, SSH fallback, JSON output, policy-aware guest execution, and browser inspection behavior, is in [docs/CLI.md](docs/CLI.md).

## Declarative configuration

Use TOML or JSON for repeatable configurations. File paths resolve relative to the configuration file and specifications reject unknown fields.

```toml
[machine]
machine_id = "a1b2c3d4e5f6"
name = "agent-linux"
disk_image = "images/agent-linux.qcow2"
work_dir = "runtime/agent-linux"
memory_mb = 2048
cpus = 2
network = "none"
command_transport = "guest-utils"
max_output_bytes = 1048576
description = "Ephemeral browser and automation sandbox"
labels = { project = "demo", role = "browser" }

[machine.guest_utils]
protocol_version = 3

[machine.guest_policy]
allowed_paths = ["/home/agent", "/tmp"]
allowed_working_directories = ["/home/agent", "/tmp"]
max_file_bytes = 16777216
max_command_seconds = 300
allow_sudo = false
allowed_environment_keys = ["DISPLAY", "XAUTHORITY"]

[machine.guest_bootstrap]
packages = ["curl"]
services = ["mbox-guest-execd"]
desktop = "openbox"
marker_name = "base"
```

```bash
machinebox start --config machine.toml --wait-ready
machinebox exec --config machine.toml -- cat /etc/os-release
machinebox put --id a1b2c3d4e5f6 ./script.py /home/agent/script.py
machinebox fs list --id a1b2c3d4e5f6 /home/agent
machinebox readiness --id a1b2c3d4e5f6
machinebox events --id a1b2c3d4e5f6
machinebox ps --all --label role=browser
machinebox stop --id a1b2c3d4e5f6
```

The `guest_policy` section is host-enforced. It limits command duration, guest file size, file roots, working directories, sudo use, and caller-supplied environment-variable keys. `guest_bootstrap` is an **explicit declarative marker**: Machinebox persists it under that VM’s artifacts but does not silently perform privileged package or service installation inside a guest.

## Python API

The library exposes a straightforward synchronous interface, a bounded session API, and a durable Docker-shaped `ManagedMachineManager` API. A string passed to `run` or managed `exec` is a shell command **inside the guest**. A sequence is executed directly by the selected guest transport.

```python
from pathlib import Path
from machinebox import ManagedMachineManager, MachineSpec

spec = MachineSpec(
    name="agent-linux",
    machine_id="a1b2c3d4e5f6",
    disk_image=Path("agent-linux.qcow2"),
    work_dir=Path("runtime/agent-linux"),
)
manager = ManagedMachineManager(Path.home() / ".local/share/machinebox")
manager.create(spec)                 # no QEMU process yet
record = manager.start_id(spec.machine_id, wait_ready=True)
result = manager.exec(record.machine_id, ["uname", "-a"])
print(result.stdout)
manager.put_file(record.machine_id, Path("script.py"), "/home/agent/script.py")
metadata = manager.get_file(record.machine_id, "/home/agent/screenshot.png", Path("screenshot.png"))
print(metadata.sha256)
print(manager.readiness(record.machine_id).to_dict())
print(manager.events(record.machine_id))
manager.stop(record.machine_id)
```

For a daemon-style Python workflow, see [examples/managed_lifecycle_test.py](examples/managed_lifecycle_test.py). It loads a machine configuration, starts QEMU, prints the durable machine ID, executes `uname -a` and `cat /etc/os-release && id` through that ID, and then stops the VM in a `finally` block. [examples/guest_rpc_workflow.py](examples/guest_rpc_workflow.py) additionally demonstrates protocol-v2 file transfer, structured metadata, readiness, and retained events.

The output cap is intentional: agent-controlled guest commands can produce unbounded data. `Session` marks a completed result with `output_truncated=True` when the configured cap is exceeded.

## Security boundaries

The library does not expose a generic host-shell fallback from `vm.run` or `session.exec`. Managed data and machine directories use owner-only permissions. QEMU is started from an argument vector rather than a shell, Guest Agent and QMP use separate Unix sockets, and `network="none"` structurally omits QEMU network arguments rather than relying on a firewall rule. The default guest-utils service accepts only versioned, correlated requests on a VM-private virtio-serial channel; policy-approved file operations are confined to configured absolute guest roots.

When opting into SSH, use a dedicated unprivileged guest account, key-based authentication, `NetworkMode.USER`, and strict host-key checking. The CLI never enables host-wide PyAutoGUI control automatically.

## Validation and roadmap coverage

The package contains standard-library unit and contract tests:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Use the sibling **mbox-guest-utils** repository for the interactive or `--silent` Debian guest installation, the default `mbox-guest-execd` QEMU-channel command service, the guest X11 readiness service, and in-guest PyAutoGUI provisioning. Machinebox remains responsible for VM lifecycle, private channel allocation, Ghost mode, and reset-to-origin behavior. See [docs/CLI.md](docs/CLI.md) for the complete lifecycle and transport contract.

## References

The Guest Agent transport implements the published `guest-exec` and `guest-exec-status` flow. [1] The VM control path follows QMP’s command-and-capability model. [2]

[1] [QEMU Guest Agent Protocol Reference](https://qemu-project.gitlab.io/qemu/interop/qemu-ga-ref.html)

[2] [QEMU Monitor Protocol Python library documentation](https://qemu-project.gitlab.io/python-qemu-qmp/)

[3] [noVNC project](https://novnc.com/noVNC/)

### Background display streaming

For browser-facing observation, use the demand-driven `VirtualMachine.display_stream()`
API rather than building an independent screenshot polling loop. The stream starts
capturing only while one or more consumers are subscribed, shares one capture worker
between consumers, suppresses unchanged frames, and uses a one-frame mailbox per
consumer so a slow client cannot accumulate unbounded image data. It is read-only;
keyboard and pointer control remain separate operations governed by the caller's
approval policy.

```python
stream = vm.display_stream(minimum_interval_seconds=0.2)  # up to 5 captures/sec
subscription = stream.subscribe()
try:
    while connected:
        frame = subscription.get(timeout=5.0)
        send_frame(frame.png_bytes, sequence=frame.sequence,
                   width=frame.width, height=frame.height,
                   captured_at=frame.captured_at)
finally:
    subscription.close()  # suspends capture when this was the last consumer
```

`vm.stop()` closes the stream and wakes outstanding consumers. The stream is intended
to be opened only while an agent is actively using a GUI, not for terminal-only work.

### Generic display sources and background streams

`DisplaySource` is the read-only capture contract shared by VM and future container
backends. Implement `capture() -> Screenshot`, then pass the source to
`display_stream_from_source()` to obtain the same demand-driven stream used by VM
displays. The stream starts its worker on the first subscription and suspends capture
after the last subscriber disconnects. The owner is responsible for closing the stream
when its VM/container stops; the stream does not own or manage the source lifecycle.

`CallableDisplaySource` adapts an existing capture callable. `CommandPngDisplaySource`
provides a lower-level adapter for a trusted fixed argv that writes a PNG to stdout;
it does not invoke a shell. It validates the PNG signature/IHDR dimensions and applies
time/output limits. This adapter is only a capture primitive: it does not create a
container, configure Xvfb/Wayland, or prove that a container has a usable display.

Display streaming is observation-only. Do not add keyboard/pointer injection to this
protocol; input requires a separate explicitly authorized interface.

## External runtime display streams

`DisplayStreamLifecycle` owns the read-only display stream associated with one
external runtime (for example, a future managed container). Call `attach(source)`
once its display endpoint is ready. Call `stream()` when a viewer requests frames;
the underlying worker remains demand-driven and starts only on subscription. Call
`stop()` before stopping/removing the runtime so subscriptions are closed and the
source association is released. The owner itself does not start or stop containers
and does not provide a capture implementation; runtime managers must supply a
trusted `DisplaySource` and own its endpoint lifecycle.
