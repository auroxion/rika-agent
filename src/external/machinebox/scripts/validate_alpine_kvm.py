#!/usr/bin/env python3
"""Real-KVM MachineBox validation pass against the prepared Alpine guest.

Exercises the leg required by DEV_PROGRESS gap H1 and QEMU_VALIDATION_LOG:
boot -> exec (private virtio-serial RPC) -> structured file round-trip ->
wedged-hypervisor stop escalation -> recovery, and (on a persistent disk)
snapshot create/restore verified durably through a stop/start cycle.
The pristine base image is checksummed before and after: a GHOST overlay must
never write through to it.

Run with the repo venv (needs /dev/kvm and qemu-system-x86_64):
  .venv/bin/python src/external/machinebox/scripts/validate_alpine_kvm.py

Environment:
  MACHINEBOX_ALPINE_IMAGE  prepared guest image (default: the shared
                           alpine-3.24.1-mbox-prepared.qcow2 under
                           /mnt/sdb2/boxes/data/images)
  MACHINEBOX_E2E_WORKDIR   scratch dir for overlays/records
                           (default: ~/.cache/aira-machinebox-e2e)

The image must already carry the guest plumbing (see QEMU_VALIDATION_LOG.md
Session 4 for the prep recipe): mbox-guest-execd on the private virtio port,
plus the guest-prep findings baked into this run:
  * mbox-guest-execd hardcodes /bin/bash; the Alpine image must carry bash.
  * cloud-init must be disabled in the image: a bare boot with no datasource
    blocks the default runlevel before getty/execd start.
  * GHOST overlays are discarded by stop(), so snapshot durability is proven
    on a PERSISTENT disk where the overlay survives stop/start.
  * MachineBox stop() is a QMP quit (hard power-off), so the persistent legs
    sync guest page cache before snapshotting.
"""
import hashlib
import os
import signal
import sys
import threading
import time
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
sys.path.insert(0, str(ROOT / "src" / "external" / "machinebox" / "host" / "src"))

from machinebox import (  # noqa: E402, I001
    CommandTransport,
    DiskMode,
    GuestUtilsConfig,
    MachineSpec,
    MachineStateError,
    ManagedMachineManager,
    NetworkMode,
)
from machinebox.control import QemuControl  # noqa: E402

FAILURES: list[str] = []


def check(condition: bool, label: str, detail: str = "") -> None:
    if condition:
        print(f"PASS {label} {detail}".rstrip())
    else:
        FAILURES.append(label)
        print(f"FAIL {label} {detail}".rstrip())


BASE = Path(
    os.environ.get(
        "MACHINEBOX_ALPINE_IMAGE",
        "/mnt/sdb2/boxes/data/images/alpine-3.24.1-mbox-prepared.qcow2",
    )
)
DATA = Path(
    os.environ.get("MACHINEBOX_E2E_WORKDIR", "~/.cache/aira-machinebox-e2e")
).expanduser()
GHOST_ID = "a11ce0b00a01"
PERSIST_ID = "a11ce0b00a02"


def process_gone(pid: int) -> bool:
    """True when the PID is absent or already a zombie (holds no descriptors)."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, IndexError):
        return True
    return state == "Z"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1 << 22), b""):
            digest.update(block)
    return digest.hexdigest()


def spec_for(name: str, machine_id: str, mode: DiskMode) -> MachineSpec:
    return MachineSpec(
        name=name,
        machine_id=machine_id,
        disk_image=BASE,
        work_dir=DATA / "run",
        disk_mode=mode,
        memory_mb=1024,
        cpus=2,
        network=NetworkMode.NONE,
        command_transport=CommandTransport.GUEST_UTILS,
        guest_utils=GuestUtilsConfig(protocol_version=4),
    )


def main() -> int:
    base_before = sha256(BASE)
    DATA.mkdir(parents=True, exist_ok=True)
    manager = ManagedMachineManager(DATA)

    # ---------------------------------------------------------------- boot
    spec = spec_for("aira-alpine-ghost", GHOST_ID, DiskMode.GHOST)
    began = time.monotonic()
    record = manager.start(spec, machine_id=GHOST_ID, wait_ready=True, timeout_seconds=240)
    boot_seconds = time.monotonic() - began
    check(record.pid > 0, "boot-ready", f"pid={record.pid} boot_s={boot_seconds:.1f}")
    print(f"detail ghost_overlay={record.effective_disk}")

    # ---------------------------------------------------------------- exec
    result = manager.exec(
        GHOST_ID,
        ["sh", "-lc", "cat /etc/alpine-release; uname -m; whoami; ls -l /bin/bash"],
        timeout_seconds=60,
    )
    check(
        result.exit_code == 0
        and "3.24" in result.stdout
        and "x86_64" in result.stdout
        and "agent" in result.stdout,
        "exec",
        f"exit={result.exit_code} stdout={result.stdout!r} stderr={result.stderr!r}",
    )
    bash_probe = manager.exec(
        GHOST_ID,
        ["/bin/bash", "--noprofile", "--norc", "-c", "echo BASH_LIVES_$BASH_VERSION"],
        timeout_seconds=60,
    )
    check(
        bash_probe.exit_code == 0 and "BASH_LIVES_" in bash_probe.stdout,
        "exec-bash",
        f"exit={bash_probe.exit_code} stdout={bash_probe.stdout!r} stderr={bash_probe.stderr!r}",
    )
    exit_code_probe = manager.exec(GHOST_ID, ["sh", "-c", "exit 7"], timeout_seconds=60)
    check(exit_code_probe.exit_code == 7, "exec-exit-code", f"exit={exit_code_probe.exit_code}")
    stderr_probe = manager.exec(
        GHOST_ID, ["sh", "-c", "echo to-stderr >&2; exit 3"], timeout_seconds=60
    )
    check(
        stderr_probe.exit_code == 3 and "to-stderr" in stderr_probe.stderr,
        "exec-stderr-and-status",
        f"exit={stderr_probe.exit_code} stderr={stderr_probe.stderr!r}",
    )
    denied = manager.exec(GHOST_ID, ["sh", "-c", "cat /etc/shadow"], timeout_seconds=60)
    print(f"detail unprivileged-uid={result.stdout.splitlines()[-1]!r} shadow_read_exit={denied.exit_code}")

    # ------------------------------------------------------- file roundtrip
    payload = os.urandom(64 * 1024) + bytes(range(256))
    local_in = DATA / "probe-in.bin"
    local_out = DATA / "probe-out.bin"
    local_in.write_bytes(payload)
    expected = hashlib.sha256(payload).hexdigest()
    sent = manager.put_file(GHOST_ID, local_in, "/home/agent/e2e-probe.bin")
    got = manager.get_file(GHOST_ID, "/home/agent/e2e-probe.bin", local_out)
    check(
        sent.sha256 == expected
        and got.sha256 == expected
        and local_out.read_bytes() == payload,
        "file-roundtrip",
        f"sent={(sent.sha256 or '')[:16]} got={(got.sha256 or '')[:16]} "
        f"local={expected[:16]} bytes={len(payload)}",
    )

    # ------------------------------------ snapshot create/list (ghost disk)
    control = QemuControl(record.qmp_socket_path)
    control.snapshot("aira-ghost-e2e")
    names = [entry.get("name") for entry in control.list_snapshots()]
    check("aira-ghost-e2e" in names, "snapshot-create-ghost", f"snapshots={names!r}")
    after_snap_exec = manager.exec(GHOST_ID, ["sh", "-c", "uname -m"], timeout_seconds=60)
    check(
        after_snap_exec.exit_code == 0,
        "guest-alive-after-snapshot",
        f"stdout={after_snap_exec.stdout!r}",
    )

    # ----------------------------------------------- wedged-hypervisor stop
    wedged_pid = record.pid
    os.kill(wedged_pid, signal.SIGSTOP)
    time.sleep(1.0)
    outcome: dict[str, object] = {}

    def wedged_stop() -> None:
        started = time.monotonic()
        try:
            manager.stop(GHOST_ID, timeout_seconds=2)
            outcome["raised"] = None
        except Exception as error:  # the harness must observe, not mask, this
            outcome["raised"] = repr(error)
        outcome["elapsed"] = round(time.monotonic() - started, 2)

    stopper = threading.Thread(target=wedged_stop, daemon=True)
    stopper.start()
    stopper.join(120)
    check(not stopper.is_alive(), "wedged-stop-returned", f"outcome={outcome!r}")
    if stopper.is_alive():
        print("FAIL wedged-stop-hung — aborting before further legs")
        return 1
    check(outcome.get("raised") is None, "wedged-stop-escalation", f"outcome={outcome!r}")
    check(process_gone(wedged_pid), "wedged-stop-process-dead", f"pid={wedged_pid}")
    try:
        manager.get(GHOST_ID)
        active_after = True
    except MachineStateError:
        active_after = False
    check(not active_after, "wedged-stop-record-discarded", f"active={active_after}")
    check(
        not record.effective_disk.exists(),
        "wedged-stop-ghost-overlay-discarded",
        f"overlay={record.effective_disk}",
    )

    # ------------------------------------------------- recovery from wedge
    record = manager.start_id(GHOST_ID, wait_ready=True, timeout_seconds=240)
    check(record.pid != wedged_pid, "recovery-boot", f"pid={record.pid}")
    again = manager.exec(GHOST_ID, ["sh", "-c", "uname -m"], timeout_seconds=60)
    check(
        again.exit_code == 0 and "x86_64" in again.stdout,
        "recovery-exec",
        f"stdout={again.stdout!r}",
    )
    manager.stop(GHOST_ID, timeout_seconds=30)
    check(True, "recovery-clean-stop")

    # ------------------------------- snapshot durability on a persistent disk
    pspec = spec_for("aira-alpine-persist", PERSIST_ID, DiskMode.PERSISTENT)
    precord = manager.start(pspec, machine_id=PERSIST_ID, wait_ready=True, timeout_seconds=240)
    print(f"detail persistent_disk={precord.effective_disk}")
    manager.exec(
        PERSIST_ID,
        ["sh", "-c", "echo snap-before > /home/agent/snap-marker.txt"],
        timeout_seconds=60,
    )
    persist_payload = b"snapshot-survivor" * 4096
    local_p = DATA / "persist-in.bin"
    local_p.write_bytes(persist_payload)
    persist_sha = hashlib.sha256(persist_payload).hexdigest()
    manager.put_file(PERSIST_ID, local_p, "/home/agent/persist-probe.bin")
    # MachineBox stop() is a QMP quit (hard power-off), so flush guest page
    # cache before snapshotting: unflushed writes would not survive the stop.
    manager.exec(PERSIST_ID, ["sh", "-c", "sync"], timeout_seconds=60)

    pcontrol = QemuControl(precord.qmp_socket_path)
    pcontrol.snapshot("aira-e2e")
    pnames = [entry.get("name") for entry in pcontrol.list_snapshots()]
    check("aira-e2e" in pnames, "snapshot-create-persistent", f"snapshots={pnames!r}")

    manager.exec(
        PERSIST_ID,
        ["sh", "-c", "echo after > /home/agent/after-snap.txt; sync"],
        timeout_seconds=60,
    )
    pcontrol.restore("aira-e2e")
    check(True, "snapshot-restore-issued")
    manager.stop(PERSIST_ID, timeout_seconds=30)
    check(precord.effective_disk.exists(), "persistent-overlay-retained")

    precord = manager.start_id(PERSIST_ID, wait_ready=True, timeout_seconds=240)
    marker = manager.exec(
        PERSIST_ID, ["sh", "-c", "cat /home/agent/snap-marker.txt"], timeout_seconds=60
    )
    check(
        marker.exit_code == 0 and "snap-before" in marker.stdout,
        "snapshot-rollback-marker-present",
        f"exit={marker.exit_code} stdout={marker.stdout!r}",
    )
    divergence = manager.exec(
        PERSIST_ID,
        ["sh", "-c", "test -e /home/agent/after-snap.txt; echo rc=$?"],
        timeout_seconds=60,
    )
    check(
        "rc=1" in divergence.stdout,
        "snapshot-rollback-divergence-gone",
        f"stdout={divergence.stdout!r}",
    )
    persist_check = manager.exec(
        PERSIST_ID, ["sh", "-c", "sha256sum /home/agent/persist-probe.bin"], timeout_seconds=60
    )
    check(
        persist_sha in persist_check.stdout,
        "snapshot-rollback-file-intact",
        f"stdout={persist_check.stdout!r}",
    )
    manager.stop(PERSIST_ID, timeout_seconds=30)
    check(True, "persistent-clean-stop")

    # --------------------------------------------------- origin immutability
    base_after = sha256(BASE)
    check(
        base_before == base_after,
        "base-image-pristine",
        f"before={base_before[:16]} after={base_after[:16]}",
    )

    leftovers = sorted(str(path) for path in DATA.rglob("*.qcow2"))
    print(f"detail leftover-overlays={leftovers!r}")
    print(f"summary failures={len(FAILURES)} {' '.join(FAILURES)}".rstrip())
    return 1 if FAILURES else 0


if __name__ == "__main__":
    watchdog = threading.Timer(
        1500, lambda: (print("FAIL watchdog-timeout — script hung"), os._exit(2))
    )
    watchdog.daemon = True
    watchdog.start()
    sys.exit(main())
