"""Run an agent-oriented SSH workflow inside a QEMU Linux guest.

Before running, replace the example paths and ensure the guest image is
bootable, exposes SSH, and recognizes the configured key.
"""

from pathlib import Path

from machinebox import (
    AccelerationMode,
    DisplayConfig,
    MachineSpec,
    SSHConfig,
    VirtualMachine,
)

SPEC = MachineSpec(
    name="agent-linux",
    disk_image=Path("/srv/images/agent-linux.qcow2"),
    work_dir=Path("/srv/vm-runs/agent-linux"),
    memory_mb=2048,
    cpus=2,
    acceleration=AccelerationMode.AUTO,
    display=DisplayConfig(port=5905, width=1280, height=720),
    ssh=SSHConfig(
        host="127.0.0.1",
        port=2225,
        user="agent",
        private_key_path=Path("/srv/keys/agent_vm_ed25519"),
        known_hosts_path=Path("/srv/keys/agent_vm_known_hosts"),
    ),
)


def main() -> None:
    with VirtualMachine.create(SPEC) as vm:
        vm.wait_until_ready(timeout_seconds=180)
        result = vm.run(["uname", "-a"], timeout_seconds=30)
        if not result.succeeded:
            raise RuntimeError(f"Guest command failed ({result.exit_code}): {result.stderr}")
        print(result.stdout, end="")

        screenshot = vm.capture_screen()
        output = SPEC.work_dir / "latest-guest-screen.png"
        output.write_bytes(screenshot.png_bytes)
        print(f"Saved {screenshot.width}x{screenshot.height} guest screenshot to {output}")


if __name__ == "__main__":
    main()
