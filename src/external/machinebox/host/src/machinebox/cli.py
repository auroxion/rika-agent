"""Thin argparse client for the public Linux virtual computer API."""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from .capabilities import check_host_dependencies, detect_host_capabilities
from .config import load_machine_spec
from .errors import ConfigurationError, MachineStateError, VirtualComputerError
from .machine import VirtualMachine
from .managed import ManagedMachineInfo, ManagedMachineManager, ManagedMachineRecord
from .models import (
    CommandTransport,
    DiskMode,
    DisplayConfig,
    GuestAgentConfig,
    MachineSpec,
    NetworkMode,
    SSHConfig,
)
from .novnc import NoVNCProxy
from .storage import DataDirectory, ImageStore


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser without performing host-side actions."""
    parser = argparse.ArgumentParser(
        prog="machinebox",
        description="Run and inspect local Linux VM sandboxes through Machinebox.",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path.home() / ".local" / "share" / "machinebox",
        help="private registry and runtime data directory (default: %(default)s)",
    )
    parser.add_argument("--json", action="store_true", help="emit structured JSON where applicable")
    parser.add_argument(
        "--generate-id",
        action="store_true",
        help="print one random valid 12-character managed-machine ID and exit",
    )
    commands = parser.add_subparsers(dest="operation")

    capabilities = commands.add_parser(
        "capabilities", help="show detected QEMU/KVM/X11 capabilities"
    )
    capabilities.set_defaults(handler=_capabilities)
    doctor = commands.add_parser("doctor", help="check required and optional host dependencies")
    doctor.set_defaults(handler=_doctor)

    image = commands.add_parser("image", help="manage named base-image metadata")
    image_commands = image.add_subparsers(dest="image_operation", required=True)
    image_add = image_commands.add_parser("add", help="register a read-only base image")
    image_add.add_argument("name")
    image_add.add_argument("path", type=Path)
    image_add.add_argument("--format", choices=("qcow2", "iso", "img", "raw"))
    image_add.add_argument(
        "--skip-validation", action="store_true", help="skip qemu-img format validation"
    )
    image_add.set_defaults(handler=_image_add)
    image_list = image_commands.add_parser("list", help="list registered image metadata")
    image_list.set_defaults(handler=_image_list)
    image_remove = image_commands.add_parser(
        "rm", help="remove an image registry record, not its file"
    )
    image_remove.add_argument("name")
    image_remove.set_defaults(handler=_image_remove)

    start_command = commands.add_parser(
        "start", help="start a defined managed VM or create and start one from a source specification"
    )
    _add_machine_source_arguments(start_command, required=False)
    start_command.add_argument("--id", dest="machine_id", help="existing definition ID, or an explicit ID for a source")
    start_command.add_argument(
        "--wait-ready", action="store_true", help="wait until the configured guest transport accepts commands"
    )
    start_command.add_argument(
        "--timeout", type=float, default=180.0, help="readiness timeout when --wait-ready is used"
    )
    start_command.set_defaults(handler=_start)

    create_command = commands.add_parser("create", help="persist a managed VM definition without starting QEMU")
    _add_machine_source_arguments(create_command)
    create_command.add_argument("--id", dest="machine_id", help="explicit stable machine ID")
    create_command.set_defaults(handler=_create)

    run_command = commands.add_parser("run", help="create or resolve a VM definition and start it")
    _add_machine_source_arguments(run_command)
    run_command.add_argument("--id", dest="machine_id", help="explicit stable machine ID")
    run_command.add_argument("--wait-ready", action="store_true", help="wait until guest commands are available")
    run_command.add_argument("--timeout", type=float, default=180.0, help="readiness timeout when --wait-ready is used")
    run_command.set_defaults(handler=_run)

    exec_command = commands.add_parser(
        "exec", help="run an in-guest command on an already active managed machine"
    )
    exec_target = exec_command.add_mutually_exclusive_group(required=True)
    exec_target.add_argument("--id", dest="machine_id", help="active managed machine ID")
    exec_target.add_argument("--config", type=Path, help="configuration whose machine_id selects an active machine")
    exec_command.add_argument(
        "--timeout", type=float, default=120.0, help="guest command timeout in seconds"
    )
    exec_command.add_argument("--env", action="append", default=[], help="guest environment KEY=VALUE; may be repeated")
    exec_command.add_argument("--cwd", help="guest working directory allowed by guest_policy")
    exec_command.add_argument("command", nargs=argparse.REMAINDER, help="guest command after --")
    exec_command.set_defaults(handler=_exec)

    status_command = commands.add_parser("status", help="show QMP status for an active managed machine")
    status_command.add_argument("--id", dest="machine_id", required=True, help="active machine ID")
    status_command.set_defaults(handler=_status)

    list_command = commands.add_parser("list", help="list active managed machines")
    list_command.set_defaults(handler=_list)

    ps_command = commands.add_parser("ps", help="list managed VMs, like Docker ps")
    ps_command.add_argument("--all", action="store_true", help="include persisted stopped VM definitions")
    ps_command.add_argument(
        "--label", action="append", default=[], help="exact label filter KEY=VALUE; may be repeated"
    )
    ps_command.set_defaults(handler=_ps)

    readiness_command = commands.add_parser("readiness", help="show typed runtime readiness for an active VM")
    readiness_command.add_argument("--id", dest="machine_id", required=True, help="active machine ID")
    readiness_command.set_defaults(handler=_readiness)

    ping_command = commands.add_parser(
        "ping", help="one fast boot-status observation for an active VM (never blocks on the guest)"
    )
    ping_command.add_argument("--id", dest="machine_id", required=True, help="active machine ID")
    ping_command.set_defaults(handler=_ping)

    watch_command = commands.add_parser(
        "watch", help="stream boot progress until guest commands execute, then exit 0"
    )
    watch_command.add_argument("--id", dest="machine_id", required=True, help="active machine ID")
    watch_command.add_argument("--timeout", type=float, default=180.0, help="maximum seconds to wait for boot")
    watch_command.add_argument("--interval", type=float, default=3.0, help="seconds between status observations")
    watch_command.set_defaults(handler=_watch)

    events_command = commands.add_parser("events", help="show a managed VM event timeline")
    events_command.add_argument("--id", dest="machine_id", required=True, help="managed machine ID")
    events_command.add_argument("--limit", type=int, default=200, help="maximum event rows to return")
    events_command.set_defaults(handler=_events)

    artifacts_command = commands.add_parser("artifacts", help="list Machinebox-owned VM artifact files")
    artifacts_command.add_argument("--id", dest="machine_id", required=True, help="managed machine ID")
    artifacts_command.set_defaults(handler=_artifacts)

    provenance_command = commands.add_parser("provenance", help="show image, label, transport, and bootstrap provenance")
    provenance_command.add_argument("--id", dest="machine_id", required=True, help="managed machine ID")
    provenance_command.set_defaults(handler=_provenance)

    put_command = commands.add_parser("put", help="copy a host file into an active guest through guest-utils")
    put_command.add_argument("--id", dest="machine_id", required=True, help="active machine ID")
    put_command.add_argument("local_path", type=Path)
    put_command.add_argument("guest_path")
    put_command.set_defaults(handler=_put)

    get_command = commands.add_parser("get", help="copy an active guest file to the host through guest-utils")
    get_command.add_argument("--id", dest="machine_id", required=True, help="active machine ID")
    get_command.add_argument("guest_path")
    get_command.add_argument("local_path", type=Path)
    get_command.set_defaults(handler=_get)

    fs_command = commands.add_parser("fs", help="structured guest filesystem operations through guest-utils")
    fs_operations = fs_command.add_subparsers(dest="fs_operation", required=True)
    fs_stat = fs_operations.add_parser("stat", help="show guest file metadata")
    fs_stat.add_argument("--id", dest="machine_id", required=True)
    fs_stat.add_argument("path")
    fs_stat.add_argument("--checksum", action="store_true")
    fs_stat.set_defaults(handler=_fs_stat)
    fs_list = fs_operations.add_parser("list", help="list one guest directory")
    fs_list.add_argument("--id", dest="machine_id", required=True)
    fs_list.add_argument("path")
    fs_list.set_defaults(handler=_fs_list)
    fs_mkdir = fs_operations.add_parser("mkdir", help="create one guest directory")
    fs_mkdir.add_argument("--id", dest="machine_id", required=True)
    fs_mkdir.add_argument("path")
    fs_mkdir.add_argument("--no-parents", action="store_true")
    fs_mkdir.set_defaults(handler=_fs_mkdir)

    restart_command = commands.add_parser("restart", help="restart a persisted managed VM definition")
    restart_command.add_argument("--id", dest="machine_id", required=True, help="managed machine ID")
    restart_command.add_argument("--wait-ready", action="store_true", help="wait until guest commands are available")
    restart_command.add_argument("--timeout", type=float, default=180.0, help="readiness timeout when --wait-ready is used")
    restart_command.set_defaults(handler=_restart)

    logs_command = commands.add_parser("logs", help="read retained QEMU stdout and stderr logs")
    logs_command.add_argument("--id", dest="machine_id", required=True, help="managed machine ID")
    logs_command.add_argument("--tail", type=int, default=100, help="number of trailing lines per stream")
    logs_command.set_defaults(handler=_logs)

    remove_command = commands.add_parser("rm", help="remove a stopped managed VM definition and its artifacts")
    remove_command.add_argument("--id", dest="machine_id", required=True, help="managed machine ID")
    remove_command.add_argument("--force", action="store_true", help="stop an active VM before removing its definition")
    remove_command.set_defaults(handler=_remove)

    stop_command = commands.add_parser("stop", help="stop an active managed machine")
    stop_command.add_argument("--id", dest="machine_id", required=True, help="active machine ID")
    stop_command.add_argument("--timeout", type=float, default=15.0, help="graceful stop timeout in seconds")
    stop_command.set_defaults(handler=_stop)

    reset_command = commands.add_parser("reset", help="discard a managed overlay and reset an active machine to its origin")
    reset_command.add_argument("--id", dest="machine_id", required=True, help="active machine ID")
    reset_command.add_argument("--no-restart", action="store_true", help="stop and discard the overlay without restarting")
    reset_command.set_defaults(handler=_reset)

    inspect_command = commands.add_parser(
        "inspect", help="show a managed definition by ID or boot a source VM for visual inspection"
    )
    _add_machine_source_arguments(inspect_command, required=False)
    inspect_command.add_argument("--id", dest="machine_id", help="show a durable managed VM definition")
    inspect_command.add_argument(
        "--gui", action="store_true", help="use QEMU's local GTK inspection window instead of default noVNC"
    )
    inspect_command.add_argument(
        "--duration",
        type=float,
        default=0.0,
        help="seconds to keep the VM open; 0 waits for Ctrl-C",
    )
    inspect_command.set_defaults(handler=_inspect)
    return parser


def _add_machine_source_arguments(parser: argparse.ArgumentParser, *, required: bool = True) -> None:
    source = parser.add_mutually_exclusive_group(required=required)
    source.add_argument("--config", type=Path, help="TOML or JSON MachineSpec configuration file")
    source.add_argument("--disk", type=Path, help="bootable qcow2 disk for an ad-hoc machine")
    parser.add_argument("--name", default="machinebox", help="ad-hoc VM name when --disk is used")
    parser.add_argument(
        "--work-dir", type=Path, help="ad-hoc VM runtime directory when --disk is used"
    )
    parser.add_argument(
        "--network", choices=[mode.value for mode in NetworkMode], help="override network mode"
    )
    parser.add_argument("--bridge", help="bridge interface for --network bridged")
    parser.add_argument("--ssh-user", help="use SSH fallback with this guest username")
    parser.add_argument("--ssh-port", type=int, default=2222, help="loopback SSH forward port")
    parser.add_argument("--ssh-key", type=Path, help="private SSH key path")
    parser.add_argument(
        "--ghost",
        action="store_true",
        help="run from a disposable QCOW2 overlay and discard all guest writes when QEMU stops",
    )


def _machine_spec(args: argparse.Namespace, *, gui: bool = False) -> MachineSpec:
    if args.config:
        spec = load_machine_spec(args.config)
        overrides: dict[str, Any] = {}
        if gui:
            overrides["gui"] = True
        if args.ghost:
            overrides["disk_mode"] = DiskMode.GHOST
        if args.network:
            overrides["network"] = NetworkMode(args.network)
        if args.bridge is not None:
            overrides["bridge_interface"] = args.bridge
        if overrides:
            spec = replace(spec, **overrides)
        return spec

    disk = Path(args.disk).expanduser().resolve()
    work_dir = (
        (args.work_dir or (Path(args.data_dir).expanduser() / "machines" / args.name))
        .expanduser()
        .resolve()
    )
    network = NetworkMode(args.network) if args.network else NetworkMode.NONE
    ssh: SSHConfig | None = None
    if args.ssh_user:
        network = NetworkMode.USER if not args.network else network
        ssh = SSHConfig(
            user=args.ssh_user,
            port=args.ssh_port,
            private_key_path=args.ssh_key.expanduser().resolve() if args.ssh_key else None,
        )
    return MachineSpec(
        name=args.name,
        disk_image=disk,
        work_dir=work_dir,
        disk_mode=DiskMode.GHOST if args.ghost else DiskMode.DIRECT,
        display=DisplayConfig(),
        guest_agent=GuestAgentConfig(socket_path=work_dir / "qga.sock"),
        ssh=ssh,
        command_transport=(CommandTransport.SSH if ssh else CommandTransport.GUEST_UTILS),
        network=network,
        bridge_interface=args.bridge,
        gui=gui,
    )


def _capabilities(args: argparse.Namespace) -> int:
    capabilities = detect_host_capabilities()
    _emit(
        args,
        {
            "qemu_available": capabilities.qemu_available,
            "qemu_binary": capabilities.qemu_binary,
            "kvm_usable": capabilities.kvm_usable,
            "libvirt_available": capabilities.libvirt_available,
            "x11_available": capabilities.x11_available,
            "pyautogui_available": capabilities.pyautogui_available,
            "notes": capabilities.notes,
        },
    )
    return 0


def _doctor(args: argparse.Namespace) -> int:
    report = check_host_dependencies()
    _emit(
        args,
        {
            "ready": report.ready,
            "dependencies": [
                {
                    "name": item.name,
                    "available": item.available,
                    "required": item.required,
                    "path": item.path,
                    "detail": item.detail,
                }
                for item in report.dependencies
            ],
        },
    )
    return 0 if report.ready else 1


def _image_add(args: argparse.Namespace) -> int:
    store = ImageStore(DataDirectory(args.data_dir))
    record = store.register(
        args.name,
        args.path,
        image_format=args.format,
        validate_with_qemu_img=not args.skip_validation,
    )
    _emit(args, _record_dict(record))
    return 0


def _image_list(args: argparse.Namespace) -> int:
    store = ImageStore(DataDirectory(args.data_dir))
    records = [_record_dict(record) for record in store.list()]
    _emit(args, records)
    return 0


def _image_remove(args: argparse.Namespace) -> int:
    store = ImageStore(DataDirectory(args.data_dir))
    record = store.remove(args.name)
    _emit(args, {"removed": _record_dict(record)})
    return 0


def _start(args: argparse.Namespace) -> int:
    manager = ManagedMachineManager(args.data_dir)
    if args.config or args.disk:
        record = manager.start(
            _machine_spec(args),
            machine_id=args.machine_id,
            wait_ready=args.wait_ready,
            timeout_seconds=args.timeout,
        )
    elif args.machine_id:
        record = manager.start_id(
            args.machine_id,
            wait_ready=args.wait_ready,
            timeout_seconds=args.timeout,
        )
    else:
        raise ConfigurationError("machinebox start requires --id, --config, or --disk.")
    _emit(args, _managed_record_dict(record))
    return 0


def _create(args: argparse.Namespace) -> int:
    definition = ManagedMachineManager(args.data_dir).create(
        _machine_spec(args),
        machine_id=args.machine_id,
    )
    _emit(args, _managed_definition_dict(definition))
    return 0


def _run(args: argparse.Namespace) -> int:
    record = ManagedMachineManager(args.data_dir).run(
        _machine_spec(args),
        machine_id=args.machine_id,
        wait_ready=args.wait_ready,
        timeout_seconds=args.timeout,
    )
    _emit(args, _managed_record_dict(record))
    return 0


def _configured_machine_id(config_path: Path) -> str:
    spec = load_machine_spec(config_path)
    if spec.machine_id is None:
        raise ConfigurationError(
            "machinebox exec --config requires machine_id in the configuration; "
            "start the machine with an explicit --id or add machine_id to [machine]."
        )
    return spec.machine_id


def _exec(args: argparse.Namespace) -> int:
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        raise ConfigurationError("machinebox exec requires a guest command after '--'.")
    environment: dict[str, str] = {}
    for expression in args.env:
        key, separator, value = expression.partition("=")
        if not separator or not key:
            raise ConfigurationError("--env must use KEY=VALUE syntax.")
        environment[key] = value
    machine_id = args.machine_id or _configured_machine_id(args.config)
    result = ManagedMachineManager(args.data_dir).exec(
        machine_id,
        command,
        timeout_seconds=args.timeout,
        environment=environment or None,
        cwd=args.cwd,
    )
    payload = {
        "machine_id": machine_id,
        "command": result.command,
        "transport": result.transport,
        "exit_code": result.exit_code,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "duration_seconds": result.duration_seconds,
        "output_truncated": result.output_truncated,
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        if result.stdout:
            print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
        if result.stderr:
            print(result.stderr, end="" if result.stderr.endswith("\n") else "\n", file=sys.stderr)
        print(
            f"[machinebox] id={machine_id} transport={result.transport} exit_code={result.exit_code}",
            file=sys.stderr,
        )
        if result.output_truncated:
            print("[machinebox] output was truncated by the configured cap", file=sys.stderr)
    return result.exit_code if result.exit_code is not None else 1


def _status(args: argparse.Namespace) -> int:
    _emit(args, ManagedMachineManager(args.data_dir).status(args.machine_id))
    return 0


def _list(args: argparse.Namespace) -> int:
    records = [_managed_record_dict(record) for record in ManagedMachineManager(args.data_dir).list()]
    _emit(args, records)
    return 0


def _ps(args: argparse.Namespace) -> int:
    labels: dict[str, str] = {}
    for expression in args.label:
        key, separator, value = expression.partition("=")
        if not separator or not key or not value:
            raise ConfigurationError("--label must use exact KEY=VALUE syntax.")
        labels[key] = value
    infos = ManagedMachineManager(args.data_dir).list_managed(
        include_stopped=args.all, labels=labels or None
    )
    _emit(args, [_managed_info_dict(info) for info in infos])
    return 0


def _readiness(args: argparse.Namespace) -> int:
    _emit(args, ManagedMachineManager(args.data_dir).readiness(args.machine_id).to_dict())
    return 0


def _ping(args: argparse.Namespace) -> int:
    _emit(args, ManagedMachineManager(args.data_dir).ping(args.machine_id).to_dict())
    return 0


def _watch(args: argparse.Namespace) -> int:
    manager = ManagedMachineManager(args.data_dir)

    def progress(ping: object) -> None:
        data = ping.to_dict()
        if args.json:
            print(json.dumps(data, default=str), flush=True)
            return
        stage = "booted" if data["booted"] else "qemu-dead" if not data["qemu_alive"] else "channel" if data["channel_connectable"] else "qemu"
        print(
            f"[{time.strftime('%H:%M:%S')}] uptime={data['uptime_seconds']:.0f}s stage={stage}"
            + (f" detail={data['detail']}" if data["detail"] else ""),
            flush=True,
        )

    ping = manager.watch_boot(
        args.machine_id,
        timeout_seconds=args.timeout,
        poll_interval_seconds=args.interval,
        on_progress=progress,
    )
    _emit(args, ping.to_dict())
    return 0


def _events(args: argparse.Namespace) -> int:
    _emit(args, ManagedMachineManager(args.data_dir).events(args.machine_id, limit=args.limit))
    return 0



def _artifacts(args: argparse.Namespace) -> int:
    _emit(args, {"machine_id": args.machine_id, "artifacts": ManagedMachineManager(args.data_dir).artifacts(args.machine_id)})
    return 0


def _provenance(args: argparse.Namespace) -> int:
    _emit(args, ManagedMachineManager(args.data_dir).provenance(args.machine_id))
    return 0


def _file_info_dict(info: Any) -> dict[str, Any]:
    return {
        "path": info.path,
        "size_bytes": info.size_bytes,
        "is_directory": info.is_directory,
        "modified_at": info.modified_at,
        "sha256": info.sha256,
    }


def _put(args: argparse.Namespace) -> int:
    info = ManagedMachineManager(args.data_dir).put_file(args.machine_id, args.local_path, args.guest_path)
    _emit(args, {"machine_id": args.machine_id, "operation": "put", **_file_info_dict(info)})
    return 0


def _get(args: argparse.Namespace) -> int:
    info = ManagedMachineManager(args.data_dir).get_file(args.machine_id, args.guest_path, args.local_path)
    _emit(args, {"machine_id": args.machine_id, "operation": "get", **_file_info_dict(info)})
    return 0


def _fs_stat(args: argparse.Namespace) -> int:
    info = ManagedMachineManager(args.data_dir).stat_file(args.machine_id, args.path, checksum=args.checksum)
    _emit(args, _file_info_dict(info))
    return 0


def _fs_list(args: argparse.Namespace) -> int:
    infos = ManagedMachineManager(args.data_dir).list_files(args.machine_id, args.path)
    _emit(args, [_file_info_dict(info) for info in infos])
    return 0


def _fs_mkdir(args: argparse.Namespace) -> int:
    info = ManagedMachineManager(args.data_dir).make_directory(
        args.machine_id, args.path, parents=not args.no_parents
    )
    _emit(args, _file_info_dict(info))
    return 0


def _restart(args: argparse.Namespace) -> int:
    record = ManagedMachineManager(args.data_dir).restart(
        args.machine_id,
        wait_ready=args.wait_ready,
        timeout_seconds=args.timeout,
    )
    _emit(args, _managed_record_dict(record))
    return 0


def _logs(args: argparse.Namespace) -> int:
    payload = ManagedMachineManager(args.data_dir).logs(args.machine_id, tail_lines=args.tail)
    if args.json:
        _emit(args, {"machine_id": args.machine_id, **payload})
    else:
        if payload["stdout"]:
            print(payload["stdout"], end="" if payload["stdout"].endswith("\n") else "\n")
        if payload["stderr"]:
            print(payload["stderr"], end="" if payload["stderr"].endswith("\n") else "\n", file=sys.stderr)
    return 0


def _remove(args: argparse.Namespace) -> int:
    ManagedMachineManager(args.data_dir).remove(args.machine_id, force=args.force)
    _emit(args, {"machine_id": args.machine_id, "removed": True})
    return 0


def _stop(args: argparse.Namespace) -> int:
    ManagedMachineManager(args.data_dir).stop(args.machine_id, timeout_seconds=args.timeout)
    _emit(args, {"machine_id": args.machine_id, "stopped": True})
    return 0


def _reset(args: argparse.Namespace) -> int:
    record = ManagedMachineManager(args.data_dir).reset_to_origin(
        args.machine_id,
        restart=not args.no_restart,
    )
    payload: dict[str, Any] = {"machine_id": args.machine_id, "reset": True}
    if record:
        payload["restarted"] = _managed_record_dict(record)
    _emit(args, payload)
    return 0


def _inspect(args: argparse.Namespace) -> int:
    if args.machine_id:
        manager = ManagedMachineManager(args.data_dir)
        definition = manager.get_definition(args.machine_id)
        try:
            record = manager.get(args.machine_id)
        except MachineStateError:
            record = None
        _emit(args, _managed_info_dict(ManagedMachineInfo(definition, record)))
        return 0
    if not args.config and not args.disk:
        raise ConfigurationError("machinebox inspect requires --id, --config, or --disk.")
    spec = _machine_spec(args, gui=args.gui)
    with VirtualMachine.create(spec) as machine:
        machine.start()
        proxy: NoVNCProxy | None = None
        if spec.gui:
            message = f"[machinebox] local QEMU GUI inspection is running for {spec.name}. Press Ctrl-C to stop."
        else:
            runtime = machine.runtime
            if runtime is None or runtime.vnc_port is None:
                raise MachineStateError("Browser inspection requires an allocated VNC endpoint.")
            proxy = NoVNCProxy.start(
                target_host=spec.display.listen_address,
                target_port=runtime.vnc_port,
                artifacts=machine.artifacts,
            )
            message = (
                f"[machinebox] browser inspection is running for {spec.name}: {proxy.inspection.url} "
                "Press Ctrl-C to stop."
            )
        print(message)
        try:
            if args.duration > 0:
                time.sleep(args.duration)
            else:
                while True:
                    time.sleep(1)
        except KeyboardInterrupt:
            print("\n[machinebox] stopping inspection VM.", file=sys.stderr)
        finally:
            if proxy is not None:
                proxy.stop()
    return 0


def _managed_definition_dict(definition: Any) -> dict[str, Any]:
    return {
        "machine_id": definition.machine_id,
        "name": definition.spec.name,
        "disk_mode": definition.spec.disk_mode.value,
        "disk_image": str(definition.spec.disk_image),
        "command_transport": definition.spec.command_transport.value,
        "created_at": definition.created_at,
        "updated_at": definition.updated_at,
    }


def _managed_info_dict(info: ManagedMachineInfo) -> dict[str, Any]:
    record = info.record
    return {
        "machine_id": info.definition.machine_id,
        "pid": record.pid if record else "-",
        "name": info.definition.spec.name,
        "state": info.state,
        "disk_mode": info.definition.spec.disk_mode.value,
        "effective_disk": str(record.effective_disk if record else info.definition.spec.disk_image),
        "command_transport": info.definition.spec.command_transport.value,
        "labels": dict(info.definition.spec.labels),
    }


def _managed_record_dict(record: ManagedMachineRecord) -> dict[str, Any]:
    return {
        "machine_id": record.machine_id,
        "pid": record.pid,
        "started_at": record.started_at,
        "name": record.spec.name,
        "disk_mode": record.spec.disk_mode.value,
        "effective_disk": str(record.effective_disk),
        "qmp_socket_path": str(record.qmp_socket_path),
        "guest_agent_socket_path": (
            str(record.guest_agent_socket_path) if record.guest_agent_socket_path else None
        ),
        "guest_utils_socket_path": (
            str(record.guest_utils_socket_path) if record.guest_utils_socket_path else None
        ),
        "command_transport": record.spec.command_transport.value,
        "labels": dict(record.spec.labels),
    }


def _record_dict(record: Any) -> dict[str, Any]:
    return {
        "name": record.name,
        "path": str(record.path),
        "format": record.image_format,
        "sha256": record.sha256,
        "size_bytes": record.size_bytes,
        "registered_at": record.registered_at,
    }


def _emit(args: argparse.Namespace, value: Any) -> None:
    if args.json:
        print(json.dumps(value, indent=2, sort_keys=True, default=str))
        return
    if isinstance(value, list):
        if not value:
            if args.operation in {"list", "ps"}:
                print("No active managed machines." if args.operation == "list" else "No managed machines.")
            else:
                print("No registered images.")
            return
        headers: tuple[str, ...]
        rows: list[tuple[str, ...]]
        if isinstance(value[0], dict) and "kind" in value[0] and "at" in value[0]:
            headers = ("TIMESTAMP", "KIND", "PAYLOAD")
            rows = [
                (
                    time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(item["at"]))),
                    str(item["kind"]),
                    json.dumps({k: v for k, v in item.items() if k not in {"at", "kind"}}, default=str)[:120],
                )
                for item in value
            ]
        elif isinstance(value[0], dict) and "machine_id" in value[0]:
            include_state = "state" in value[0]
            headers = (
                ("ID", "PID", "NAME", "STATE", "MODE", "EFFECTIVE DISK")
                if include_state
                else ("ID", "PID", "NAME", "MODE", "EFFECTIVE DISK")
            )
            rows = [
                (
                    (
                        str(item["machine_id"]),
                        str(item["pid"]),
                        str(item["name"]),
                        str(item["state"]),
                        str(item["disk_mode"]),
                        str(item["effective_disk"]),
                    )
                    if include_state
                    else (
                        str(item["machine_id"]),
                        str(item["pid"]),
                        str(item["name"]),
                        str(item["disk_mode"]),
                        str(item["effective_disk"]),
                    )
                )
                for item in value
            ]
        else:
            headers = ("NAME", "FORMAT", "SIZE", "PATH")
            rows = [
                (
                    str(item["name"]),
                    str(item["format"]),
                    str(item["size_bytes"]),
                    str(item["path"]),
                )
                for item in value
            ]
        widths = [
            max(len(header), *(len(row[index]) for row in rows))
            for index, header in enumerate(headers)
        ]
        print("  ".join(header.ljust(widths[index]) for index, header in enumerate(headers)))
        for row in rows:
            print("  ".join(cell.ljust(widths[index]) for index, cell in enumerate(row)))
        return
    for key, item in value.items():
        print(f"{key}: {item}")


def main(argv: list[str] | None = None) -> int:
    """Run the CLI and return a process exit code without calling ``sys.exit``."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.generate_id:
        if args.operation is not None:
            parser.error("--generate-id cannot be combined with a subcommand.")
        machine_id = secrets.token_hex(6)
        if args.json:
            print(json.dumps({"machine_id": machine_id}, sort_keys=True))
        else:
            print(machine_id)
        return 0
    if args.operation is None:
        parser.error("a subcommand is required unless --generate-id is used.")
    try:
        return int(args.handler(args))
    except VirtualComputerError as exc:
        print(f"machinebox: error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("machinebox: interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
