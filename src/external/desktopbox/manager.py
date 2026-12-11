"""Lifecycle for container sandboxes, shaped like the manager the bridge uses."""

from __future__ import annotations

import json
import time
import logging
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterator

from .engine import DockerEngine, EngineError

_LOG = logging.getLogger("aira.desktopbox")

# What an image built from this repo declares in its labels.
SANDBOX_IMAGE_API = "1"
from .machine import ContainerMachine, MachineStateError, create_kwargs
from .models import CommandResult, GuestFileInfo, MachineSpec, MachineState, NetworkMode


class BootTimeoutError(RuntimeError):
    """The sandbox did not answer in time."""


class StaleImageError(RuntimeError):
    """The image is not one this code built, so nothing about it is guaranteed."""


@dataclass
class MachineReadiness:
    machine_id: str
    state: MachineState
    ready: bool
    detail: str = ""
    checked_at: float = field(default_factory=time.time)
    windows: int = -1

    def to_dict(self) -> dict[str, Any]:
        return {"machine_id": self.machine_id, "state": self.state.value,
                "ready": self.ready, "detail": self.detail, "checked_at": self.checked_at,
                "windows": self.windows}


@dataclass
class ManagedMachineRecord:
    machine_id: str
    spec: MachineSpec
    container_id: str
    machine: ContainerMachine

    @property
    def state(self) -> MachineState:
        return self.machine.state

    def to_dict(self) -> dict[str, Any]:
        return {"machine_id": self.machine_id, "container_id": self.container_id,
                "state": self.state.value, "name": self.spec.name, "image": self.spec.image,
                "limits": self.machine.limits}


class ContainerMachineManager:
    """Owns every sandbox container on one engine socket."""

    def __init__(self, data_dir: Path | str, *, socket_path: str | None = None,
                 engine: DockerEngine | None = None, runtime_label: str = "",
                 network_fallback: str = "none") -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.socket_path = socket_path or _default_socket()
        self.engine = engine or DockerEngine(self.socket_path)
        self.runtime_label = runtime_label or self.socket_path
        # What to do when the engine cannot set up the network the sandbox
        # asked for. "none" keeps the sandbox isolated without internet;
        # "host" keeps the internet by sharing the host's network stack, which
        # costs the isolation. Never silently: the machine records which one it
        # got and machine_status reports it.
        # An empty value means "do not fall back": the sandbox gets the network
        # it asked for or the start fails.
        self.network_fallback = network_fallback if network_fallback in {"none", "host"} else ""
        self._machines: dict[str, ContainerMachine] = {}
        self._specs: dict[str, MachineSpec] = {}

    # -- introspection --------------------------------------------------
    def runtime(self) -> dict[str, Any]:
        try:
            return self.engine.version()
        except Exception as error:
            return {"error": str(error), "socket": self.socket_path}

    def start(self, spec: MachineSpec, *, machine_id: str | None = None) -> ManagedMachineRecord:
        machine_id = machine_id or spec.machine_id or spec.name
        spec = _with_machine_id(spec, machine_id)
        existing = self._machines.get(machine_id)
        if existing is not None and existing.state is MachineState.RUNNING:
            return ManagedMachineRecord(machine_id, spec, existing.container_id, existing)

        image = _resolve_image(spec)
        if not self.engine.image_present(image):
            self._obtain_image(image)
        labels = self._check_image(image, spec)

        # A leftover container with this name would collide on create.
        for container in self.engine.list_containers(label=f"aira.machine_id={machine_id}"):
            self.engine.remove(container["Id"], force=True)

        container_id, machine = self._start_with_network(spec, image)
        machine.image_labels = labels
        self._machines[machine_id] = machine
        self._specs[machine_id] = spec
        try:
            machine.wait_until_ready(timeout_seconds=180.0)
        except Exception as error:
            # The container is about to be removed, and its logs are the only
            # account of why the desktop never came up. Keep them with the error
            # instead of deleting the evidence with the container.
            try:
                tail = self.engine.logs(container_id, tail=40)
            except EngineError:
                tail = ""
            self.engine.remove(container_id, force=True)
            self._machines.pop(machine_id, None)
            if tail.strip():
                raise type(error)(f"{error}\n--- container said ---\n{tail.strip()[-4000:]}") from error
            raise
        return ManagedMachineRecord(machine_id, spec, container_id, machine)

    def _obtain_image(self, image: str) -> None:
        """Get the sandbox image, building it here when this machine can.

        The image is built from this repository's Containerfile and lives in the
        local engine. Pulling it only works if somebody published it, and nothing
        does, so on a machine with an engine and no image the old code asked a
        registry for a reference it does not serve and the sandbox never started.
        A reference that names a registry still pulls: that is a deliberate
        choice of somebody else's image.
        """
        containerfile = self._containerfile()
        local = _is_local_reference(image)
        if containerfile is not None and local:
            _LOG.info("sandbox_image_build tag=%s context=%s", image, containerfile.parent)
            try:
                self.engine.build_image(
                    containerfile.parent,
                    tag=image,
                    dockerfile=containerfile.name,
                    on_progress=lambda line: _LOG.debug("sandbox_image_build %s", line),
                )
            except EngineError as error:
                raise EngineError(
                    error.status,
                    f"{image} is not on this machine and building it from {containerfile} "
                    f"failed: {error.message}. Build it by hand with: "
                    f"podman build -t {image} {containerfile.parent}",
                ) from error
            return
        try:
            self.engine.pull(image)
        except EngineError as error:
            if local and containerfile is None:
                raise EngineError(
                    error.status,
                    f"{image} is not on this machine, no registry serves it, and this install "
                    f"carries no Containerfile to build it from: {error.message}",
                ) from error
            raise

    def _containerfile(self) -> Path | None:
        """The Containerfile shipped beside this package, if it is there."""
        candidate = Path(__file__).resolve().with_name("Containerfile")
        return candidate if candidate.is_file() else None

    def _check_image(self, image: str, spec: MachineSpec) -> dict[str, str]:
        """Refuse an image this code did not build, unless the spec says otherwise.

        A container that answers the control channel is not proof of a sandbox:
        the development stand-in answers ping, serves screenshots of the empty
        root and has no window manager at all. The image says what it is in a
        label; anything else is not this sandbox.
        """
        try:
            config = self.engine.image_config(image)
        except EngineError as error:
            raise StaleImageError(f"cannot read the image's labels for {image}: {error}") from error
        labels = dict(config.get("Labels") or {})
        api = labels.get("aira.sandbox.api")
        if api == SANDBOX_IMAGE_API:
            return labels
        if spec.allow_unverified_image:
            _LOG.warning("sandbox image %s is not built from this repo's Containerfile "
                         "(aira.sandbox.api=%r, wanted %r); starting because the spec allows it",
                         image, api, SANDBOX_IMAGE_API)
            return labels
        raise StaleImageError(
            f"{image} is not a sandbox image built from this repo: "
            f"aira.sandbox.api is {api!r}, this code needs {SANDBOX_IMAGE_API!r}. "
            f"Build it with: podman build -t {image} src/external/desktopbox"
        )

    def _start_with_network(self, spec: MachineSpec, image: str) -> tuple[str, ContainerMachine]:
        """Start the sandbox, stepping down the network modes if the engine refuses.

        A host whose engine has no working network driver (no netavark, no
        pasta, a podman built without slirp4netns) cannot create the bridge
        network every sandbox asks for by default. The sandbox still starts:
        the fallback keeps it isolated without internet, or, if the user chose
        that, shares the host's stack to keep the internet. Either way the
        machine says which happened.
        """
        requested = str(spec.network.value)
        attempts = [requested]
        fallback = self.network_fallback
        if requested in {"bridge", "user"} and fallback and fallback != requested:
            attempts.append(fallback)
        last_error: EngineError | None = None
        for index, mode in enumerate(attempts):
            attempt = replace(spec, network=NetworkMode(mode)) if index else spec
            try:
                container_id, machine = self._create_and_start(attempt, image)
            except EngineError as error:
                if not _is_network_setup_error(error):
                    raise
                last_error = error
                _LOG.warning("sandbox network %s unavailable: %s", mode, error)
                continue
            machine.network_report = _network_report(requested, mode, error=last_error)
            if last_error is not None:
                note = machine.network_report["note"]
                machine.restore_note = f"{machine.restore_note}; {note}" if machine.restore_note else note
            return container_id, machine
        raise last_error if last_error is not None else EngineError(
            500, "the sandbox could not start on any network mode")

    def _create_and_start(self, spec: MachineSpec, image: str) -> tuple[str, ContainerMachine]:
        """Create and start the container, preferring the sandbox's own user.

        The desktop is meant to run as the unprivileged user its image declares,
        because Chromium refuses its own sandbox as root. A host that cannot map
        that user still gets a sandbox, as root, but only by asking for it
        explicitly: the entrypoint refuses to disable the browser sandbox
        otherwise, and the machine records why.
        """
        user = self._image_user(image)
        if user:
            kwargs = create_kwargs(spec, image)
            kwargs["user"] = user
            note = ""
        else:
            # An image that declares no user runs as root, and Chromium then has
            # to give up its sandbox. Say so rather than leaving it implicit.
            kwargs = create_kwargs(spec, image, allow_root_browser=True)
            note = ("the image declares no user, so the desktop runs as root "
                    "with the browser sandbox disabled")
        container_id = self.engine.create_container(**kwargs)
        machine = ContainerMachine(spec, self.engine, container_id)
        machine.restore_note = note or None
        try:
            self.engine.start(container_id)
            return container_id, machine
        except EngineError as error:
            # Whatever happens next, this container must not linger: its name is
            # taken, and a network fallback would collide with it on retry.
            try:
                self.engine.remove(container_id, force=True)
            except EngineError:
                pass
            if "user" not in kwargs or "user" not in str(error).lower():
                raise
            note = (
                f"engine could not map user {kwargs['user']!r}; the desktop runs as root "
                "with the browser sandbox disabled"
            )
            container_id = self.engine.create_container(
                **create_kwargs(spec, image, allow_root_browser=True))
            machine = ContainerMachine(spec, self.engine, container_id)
            machine.restore_note = note
            self.engine.start(container_id)
            return container_id, machine

    def _image_user(self, image: str) -> str | None:
        try:
            return self.engine.image_config(image).get("User") or None
        except EngineError:
            return None

    def create(self, spec: MachineSpec, *, machine_id: str | None = None) -> ManagedMachineRecord:
        return self.start(spec, machine_id=machine_id)

    def get(self, machine_id: str) -> ManagedMachineRecord:
        machine = self._machines.get(machine_id)
        if machine is None:
            raise KeyError(machine_id)
        return ManagedMachineRecord(machine_id, machine.spec, machine.container_id, machine)

    def get_definition(self, machine_id: str) -> MachineSpec:
        if machine_id not in self._specs:
            raise KeyError(machine_id)
        return self._specs[machine_id]

    def list_definitions(self) -> list[MachineSpec]:
        return list(self._specs.values())

    def list(self) -> list[ManagedMachineRecord]:
        return [ManagedMachineRecord(key, machine.spec, machine.container_id, machine)
                for key, machine in self._machines.items()]

    def list_managed(self) -> list[ManagedMachineRecord]:
        records = {record.machine_id: record for record in self.list()}
        for container in self.engine.list_containers(label="aira.sandbox=desktop"):
            machine_id = (container.get("Labels") or {}).get("aira.machine_id")
            if machine_id and machine_id not in records:
                spec = self._specs.get(machine_id) or MachineSpec(name=container.get("Names", ["aira"])[0].lstrip("/"),
                                                                 machine_id=machine_id)
                machine = ContainerMachine(spec, self.engine, container["Id"])
                records[machine_id] = ManagedMachineRecord(machine_id, spec, container["Id"], machine)
        return list(records.values())

    def is_active(self, record: ManagedMachineRecord) -> bool:
        return record.state is MachineState.RUNNING

    def status(self, machine_id: str) -> dict[str, Any]:
        machine = self._machines.get(machine_id)
        if machine is None:
            return {"machine_id": machine_id, "state": MachineState.ABSENT.value}
        return machine.status()

    def readiness(self, machine_id: str) -> MachineReadiness:
        machine = self._machines.get(machine_id)
        if machine is None:
            return MachineReadiness(machine_id, MachineState.ABSENT, False, "no such machine")
        try:
            ping = machine.client().ping()
        except Exception as error:
            return MachineReadiness(machine_id, machine.state, False, str(error))
        # An answering channel is not a drawn desktop. Say which one it is: a
        # blank display looks identical to a working one from the socket side,
        # and every click and keystroke lands nowhere on it.
        mapped = int(ping.get("windows", -1))
        if mapped == 0:
            detail = ("control channel answering; no window is mapped, "
                      "so the display is blank and input has no target")
            # The manager's own client list is the next question: a window it
            # knows about but has not mapped is a different fault from no window
            # at all, and the answer should be in the readiness call rather than
            # in a log nobody reads.
            clients = ping.get("clients") or []
            if clients:
                described = ", ".join(
                    f"{entry.get('name') or '(unnamed)'} {entry.get('map_state')} "
                    f"{entry.get('width')}x{entry.get('height')}" for entry in clients[:3])
                detail += f"; the window manager lists {described}"
            return MachineReadiness(machine_id, machine.state, True, detail, windows=0)
        return MachineReadiness(machine_id, machine.state, True, "control channel answering",
                                windows=mapped)

    def wait_ready(self, machine_id: str, *, timeout_seconds: float = 180.0) -> None:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if self.readiness(machine_id).ready:
                return
            time.sleep(0.25)
        raise BootTimeoutError(f"{machine_id} did not become ready in {timeout_seconds}s")

    def logs(self, machine_id: str, *, tail_lines: int = 100) -> dict[str, str]:
        machine = self._machines[machine_id]
        return {"stdout": self.engine.logs(machine.container_id, tail=tail_lines)}

    def restart(self, machine_id: str) -> ManagedMachineRecord:
        record = self.get(machine_id)
        self.engine.stop(record.container_id, timeout_seconds=10.0)
        self.engine.start(record.container_id)
        record.machine.wait_until_ready()
        return record

    def reset_to_origin(self, machine_id: str, *, restart: bool = True) -> ManagedMachineRecord | None:
        record = self.get(machine_id)
        self.engine.remove(record.container_id, force=True)
        self._machines.pop(machine_id, None)
        if not restart:
            return None
        return self.start(record.spec, machine_id=machine_id)

    def stop(self, machine_id: str, *, timeout_seconds: float = 15.0) -> None:
        machine = self._machines.get(machine_id)
        if machine is None:
            for container in self.engine.list_containers(label=f"aira.machine_id={machine_id}"):
                self.engine.stop(container["Id"], timeout_seconds=timeout_seconds)
            return
        machine.stop(timeout_seconds=timeout_seconds)

    def remove(self, machine_id: str, *, force: bool = False) -> None:
        machine = self._machines.pop(machine_id, None)
        self._specs.pop(machine_id, None)
        if machine is not None:
            machine.close()
            self.engine.remove(machine.container_id, force=True)
            return
        for container in self.engine.list_containers(label=f"aira.machine_id={machine_id}"):
            self.engine.remove(container["Id"], force=True)

    # -- execution ------------------------------------------------------
    def exec(self, machine_id: str, argv: list[str], *, timeout_seconds: float = 300.0,
             cwd: str | None = None, user: str | None = None) -> CommandResult:
        machine = self._machines.get(machine_id)
        if machine is None:
            raise KeyError(machine_id)
        return machine.run(argv, timeout_seconds=timeout_seconds, cwd=cwd, user=user)

    def exec_iter(self, machine_id: str, argv: list[str], *,
                  timeout_seconds: float = 300.0) -> Iterator[tuple[str, str]]:
        result = self.exec(machine_id, argv, timeout_seconds=timeout_seconds)
        if result.stdout:
            yield ("stdout", result.stdout)
        if result.stderr:
            yield ("stderr", result.stderr)

    def put_file(self, machine_id: str, local_path: Path, guest_path: str) -> GuestFileInfo:
        machine = self._machines[machine_id]
        payload = Path(local_path).read_bytes()
        machine.write_guest_file(guest_path, payload)
        return GuestFileInfo(path=guest_path, size=len(payload))

    def get_file(self, machine_id: str, guest_path: str, local_path: Path) -> GuestFileInfo:
        machine = self._machines[machine_id]
        payload = machine.read_guest_file(guest_path)
        Path(local_path).write_bytes(payload)
        return GuestFileInfo(path=guest_path, size=len(payload))

    def stat_file(self, machine_id: str, guest_path: str, *, checksum: bool = False) -> GuestFileInfo:
        return self._machines[machine_id].guest_file_info(guest_path)

    def list_files(self, machine_id: str, guest_path: str) -> tuple[GuestFileInfo, ...]:
        result = self.exec(machine_id, ["sh", "-c", f"find {guest_path} -maxdepth 1 -type f -printf '%s %f\\n'"])
        entries = []
        for line in result.stdout.splitlines():
            size, _, name = line.partition(" ")
            if name:
                entries.append(GuestFileInfo(path=f"{guest_path.rstrip('/')}/{name}", size=int(size)))
        return tuple(entries)

    def make_directory(self, machine_id: str, guest_path: str, *, parents: bool = True) -> GuestFileInfo:
        flag = "-p " if parents else ""
        result = self.exec(machine_id, ["sh", "-c", f"mkdir {flag}{guest_path}"])
        if result.exit_code != 0:
            raise RuntimeError(result.stderr.strip() or "mkdir failed")
        return GuestFileInfo(path=guest_path, size=0)

    def provenance(self, machine_id: str) -> dict[str, Any]:
        """What this sandbox actually is, for a report or a support bundle."""
        record = self.get(machine_id)
        info = self.engine.inspect(record.container_id) or {}
        state = info.get("State") or {}
        return {
            "runtime": self.runtime(),
            "socket": self.socket_path,
            "label": self.runtime_label,
            "machine_id": record.machine_id,
            "container_id": record.container_id,
            "image": info.get("Config", {}).get("Image") or record.spec.image,
            "image_id": info.get("Image", ""),
            "created": info.get("Created"),
            "started_at": state.get("StartedAt"),
            "finished_at": state.get("FinishedAt"),
            "exit_code": state.get("ExitCode"),
            "restore_note": record.machine.restore_note,
        }


def _with_machine_id(spec: MachineSpec, machine_id: str) -> MachineSpec:
    if spec.machine_id == machine_id:
        return spec
    from dataclasses import replace
    return replace(spec, machine_id=machine_id)


_DISK_IMAGE_SUFFIXES = (".qcow2", ".img", ".raw", ".iso", ".vmdk")


def _is_local_reference(reference: str) -> bool:
    """Whether this reference means "the image on this machine".

    A first path component with a dot or a port in it is a registry
    (ghcr.io/x, localhost:5000/x); anything else is a local name this engine is
    expected to hold, or to build.
    """
    if "/" not in reference:
        return True
    first = reference.split("/", 1)[0]
    if first == "localhost":
        # The engine's own namespace, not a registry somebody else runs.
        return True
    return not ("." in first or ":" in first)


def _resolve_image(spec: MachineSpec) -> str:
    """The OCI image this sandbox starts from.

    A disk path is refused rather than swapped for something else: silently
    booting a different image than the one asked for is how a user ends up with a
    desktop they cannot explain.
    """
    candidate = (spec.image or "").strip()
    if not candidate:
        raise MachineStateError("the sandbox has no image reference")
    if candidate.endswith(_DISK_IMAGE_SUFFIXES):
        raise MachineStateError(
            f"{candidate!r} is a disk image path; the container sandbox starts from an OCI image "
            "reference such as aira/desktop:latest"
        )
    return candidate


def _default_socket() -> str:
    import os
    for candidate in (os.environ.get("AIRA_SANDBOX_SOCKET"), "/run/kiri/docker.sock",
                      "/var/run/docker.sock"):
        if candidate and Path(candidate).exists():
            return candidate
    return os.environ.get("AIRA_SANDBOX_SOCKET", "/var/run/docker.sock")


#: Engine messages that mean "this host cannot set up the network", not "this
#: sandbox is broken". Only these step down to the fallback; anything else is a
#: real failure and is raised as it is.
_NETWORK_SETUP_MARKERS = (
    "netavark",
    "pasta failed",
    "slirp4netns",
    "failed to set up network",
    "network namespace",
    "cni",
)


def _is_network_setup_error(error: BaseException) -> bool:
    text = str(error).lower()
    return any(marker in text for marker in _NETWORK_SETUP_MARKERS)


def _network_report(requested: str, in_use: str, *, error: EngineError | None) -> dict[str, Any]:
    internet = in_use == "host" or in_use == "bridge"
    report: dict[str, Any] = {
        "requested": requested,
        "in_use": in_use,
        "internet": internet,
        "isolated": in_use != "host",
    }
    if in_use == requested:
        report["note"] = ""
        return report
    if in_use == "host":
        report["note"] = (
            "the engine could not create a private network, so this sandbox shares the host's "
            "network stack: it has internet, but it can reach services on this machine's "
            "loopback and other sandboxes are not separated from it"
        )
    else:
        report["note"] = (
            "the engine could not create a private network, so this sandbox runs with no "
            "network at all: it starts and stays isolated, but nothing in it can reach the "
            "internet until the engine's network driver works (netavark or pasta for podman)"
        )
    if error is not None:
        report["engine_error"] = str(error)[:300]
    return report
