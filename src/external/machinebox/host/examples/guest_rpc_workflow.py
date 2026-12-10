"""Exercise Machinebox protocol-v2 guest RPC through a configured managed VM.

Prepare a Debian 13 guest with mbox-guest-utils 0.4.0 or later, define a
protocol-v2 [machine.guest_utils] section in machine.toml, then run:

    PYTHONPATH=src python3 examples/guest_rpc_workflow.py machine.toml
"""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from machinebox import ManagedMachineManager, load_machine_spec


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a managed protocol-v2 guest RPC workflow.")
    parser.add_argument("config", type=Path, help="Machinebox TOML or JSON configuration with machine_id")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path.home() / ".local" / "share" / "machinebox",
        help="Machinebox private data directory",
    )
    args = parser.parse_args()
    spec = load_machine_spec(args.config)
    if spec.machine_id is None:
        raise SystemExit("The configuration must declare [machine].machine_id.")

    manager = ManagedMachineManager(args.data_dir)
    manager.create(spec)
    record = manager.start_id(spec.machine_id, wait_ready=True, timeout_seconds=180)
    print(f"Machine ID: {record.machine_id}")
    try:
        result = manager.exec(record.machine_id, ["uname", "-a"])
        print(result.stdout, end="")

        with tempfile.TemporaryDirectory(prefix="machinebox-example-") as temporary:
            local_source = Path(temporary) / "hello.txt"
            local_copy = Path(temporary) / "returned.txt"
            local_source.write_text("hello from Machinebox protocol v2\n", encoding="utf-8")
            metadata = manager.put_file(record.machine_id, local_source, "/home/agent/hello.txt")
            print(f"Uploaded {metadata.path} ({metadata.size_bytes} bytes, sha256={metadata.sha256})")
            returned = manager.get_file(record.machine_id, "/home/agent/hello.txt", local_copy)
            print(f"Downloaded {returned.path}: {local_copy.read_text(encoding='utf-8').strip()}")

        print("Readiness:", manager.readiness(record.machine_id).to_dict())
        print("Recent events:", manager.events(record.machine_id, limit=10))
    finally:
        manager.stop(record.machine_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
