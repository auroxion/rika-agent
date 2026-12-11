"""One container sandbox, exposed through the machine surface the bridge uses."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from .client import DesktopClient, DesktopChannelError
from .engine import DockerEngine, EngineError
from .models import (
    CommandResult,
    DisplayStream,
    GuestFileInfo,
    MachineSpec,
    MachineState,
    PreviewFrame,
    Screenshot,
)


class MachineStateError(RuntimeError):
    """The machine is not in a state that can serve the call."""


class GuestNotReadyError(RuntimeError):
    """The sandbox never answered on its control channel."""


class DisplayError(RuntimeError):
    """No frame could be captured."""


@dataclass(frozen=True, slots=True)
class TerminalFrame:
    """What one read of a terminal session returned.

    The bridge asks for ``.data`` and ``.closed`` because that is what the VM
    backend returned. This used to hand back bare bytes, so the bridge's
    terminal pump raised AttributeError on its first read: the GUI terminal
    connected and then never printed anything.
    """

    data: bytes
    closed: bool


def chromium_port(spec: MachineSpec) -> int:
    """The DevTools port this sandbox's Chromium listens on.

    Only matters when the sandbox shares the host's network stack, where the
    default 9222 would be taken by whichever sandbox started first.
    """
    import zlib
    seed = f"{spec.machine_id or spec.name}".encode()
    return 9222 + zlib.crc32(seed) % 400


def create_kwargs(spec: MachineSpec, image: str | None = None, *,
                  allow_root_browser: bool = False,
                  network_override: str | None = None) -> dict[str, Any]:
    """Map a MachineSpec onto engine create arguments.

    The socket directory is the only host path that enters the sandbox. Nothing
    else is mounted: no workspace, no engine socket, no home directory.
    """
    spec.socket_dir.mkdir(parents=True, exist_ok=True)
    # The desktop runs as the image's own unprivileged user, and the host cannot
    # map that uid to itself without root, so the channel directory has to be
    # writable by a uid this process does not own. Sticky, like /tmp: whoever can
    # reach it can use the control channel, which is the same trust as the
    # desktop itself. Without this the desktop dies at startup with
    # "PermissionError: [Errno 13] Permission denied" binding its socket, which
    # is exactly what the first real image did in CI.
    try:
        spec.socket_dir.chmod(0o1777)
    except OSError:
        pass
    requested = network_override or str(spec.network.value)
    network = {
        "none": "none",
        "host": "host",
        # QEMU user networking was NAT; a container's bridge network is the
        # same idea, so the old name maps onto it rather than being rejected.
        "user": "bridge",
    }.get(requested, "bridge")
    # A snapshot is a filesystem only, so a container created from one carries
    # none of the image's own config. Everything the desktop needs is stated
    # here instead of being inherited from the image.
    env = {
        "DISPLAY": ":99",
        "LANG": "C.UTF-8",
        "HOME": "/home/agent",
        "AIRA_DISPLAY_WIDTH": str(spec.display.width),
        "AIRA_DISPLAY_HEIGHT": str(spec.display.height),
        "AIRA_START_URL": spec.start_url,
    }
    if allow_root_browser:
        # The entrypoint refuses to disable Chromium's own sandbox otherwise.
        env["AIRA_ALLOW_ROOT_BROWSER"] = "1"
    if network == "host":
        # On the host's network stack every sandbox shares loopback, so a fixed
        # DevTools port would collide with the second one. Derive one per
        # machine instead; inside a private namespace 9222 is already unique.
        env["AIRA_CHROMIUM_PORT"] = str(chromium_port(spec))
    env.update({str(key): str(value) for key, value in spec.env.items()})
    return {
        "name": spec.name,
        "image": image or spec.image,
        "cmd": ["/opt/aira/entrypoint.sh"],
        "env": env,
        "labels": dict(spec.labels) | {"aira.machine_id": spec.machine_id or spec.name,
                                       "aira.sandbox": "desktop"},
        "memory_mb": spec.memory_mb,
        "cpus": spec.cpus,
        "network_mode": network,
        "shm_size_mb": spec.shm_size_mb,
        "binds": [(str(spec.socket_dir), "/run/aira")],
        # /tmp is scratch, and a snapshot must not carry X locks and sockets from
        # the desktop it captured: every boot gets an empty one.
        "tmpfs": {"/tmp": "rw,size=512m"},
        "working_dir": "/home/agent",
    }


class ContainerMachine:
    """A running sandbox container plus its control channel."""

    def __init__(self, spec: MachineSpec, engine: DockerEngine, container_id: str) -> None:
        self.spec = spec
        self.engine = engine
        self.container_id = container_id
        self.machine_id = spec.machine_id or spec.name
        self._client: DesktopClient | None = None
        self._display_stream: DisplayStream | None = None
        self.restore_note: str | None = None
        # Filled in by limits_report() once the desktop answers: which of the
        # requested limits this host can actually enforce.
        self.limits: dict[str, Any] | None = None
        # Which network the sandbox actually runs on, and what that costs.
        self.network_report: dict[str, Any] | None = None
        # The labels the image was built with. Empty means the image did not say
        # what it is, which only happens when the spec accepted an unverified one.
        self.image_labels: dict[str, str] = {}
        # Whether Chromium keeps its own sandbox inside the container. "on" is the
        # normal state; anything else means the browser's own sandbox is off and
        # the container is the isolation boundary.
        self.browser_sandbox: str = "unknown"

    # -- lifecycle ------------------------------------------------------
    @property
    def state(self) -> MachineState:
        try:
            info = self.engine.inspect(self.container_id)
        except EngineError as error:
            if error.status == 404:
                return MachineState.ABSENT
            return MachineState.FAILED
        status = info.get("State", {}).get("Status", "")
        return {
            "created": MachineState.STOPPED,
            "running": MachineState.RUNNING,
            "paused": MachineState.PAUSED,
            "exited": MachineState.STOPPED,
            "dead": MachineState.FAILED,
        }.get(status, MachineState.STOPPED)

    def limits_report(self) -> dict[str, Any]:
        """Which of the requested limits this host actually enforces.

        A container's memory and CPU limits live in a cgroup. Where the host
        cannot give the sandbox one, the container shares the host's cgroup:
        the engine records the limits, and nothing caps the process. That is
        worth saying out loud, because the settings panel offers a memory size
        and a CPU count as if they applied.
        """
        script = (
            "printf 'memory=%s\\n' \"$(cat /sys/fs/cgroup/memory.max 2>/dev/null || echo missing)\"; "
            "printf 'cpu=%s\\n' \"$(cat /sys/fs/cgroup/cpu.max 2>/dev/null || echo missing)\"; "
            "printf 'procs=%s\\n' \"$(cat /sys/fs/cgroup/cgroup.procs 2>/dev/null | wc -l)\""
        )
        try:
            result = self.run(["sh", "-c", script], timeout_seconds=20.0)
        except Exception as error:  # the channel answered readiness but not this
            return {"known": False, "detail": f"{type(error).__name__}: {error}"}
        values: dict[str, str] = {}
        for line in (result.stdout or "").splitlines():
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
        memory = values.get("memory", "missing")
        cpu = values.get("cpu", "missing")
        memory_enforced = memory not in ("", "missing", "max")
        cpu_enforced = bool(cpu) and cpu != "missing" and cpu.split()[0] != "max"
        unenforced = [
            name for name, ok in (("memory", memory_enforced), ("CPU", cpu_enforced)) if not ok
        ]
        note = ""
        if unenforced:
            shared = values.get("procs", "")
            note = (
                f"this host does not enforce the sandbox's {' and '.join(unenforced)} limit"
                f"{'s' if len(unenforced) > 1 else ''}: the container has no cgroup of its own"
                + (f" (its cgroup holds {shared} processes, the host's)" if shared else "")
            )
        return {
            "known": True,
            "memory_mb_requested": self.spec.memory_mb,
            "memory_enforced": memory_enforced,
            "memory_max": memory,
            "cpus_requested": self.spec.cpus,
            "cpu_enforced": cpu_enforced,
            "cpu_max": cpu,
            "note": note,
        }

    def wait_until_ready(self, *, timeout_seconds: float = 120.0) -> None:
        deadline = time.monotonic() + timeout_seconds
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            try:
                ping = self.client().ping()
                self.browser_sandbox = str(ping.get("browser_sandbox") or "unknown")
                self.limits = self.limits_report()
                # The channel answering is not the desktop being drawn: give the
                # window manager and the browser a moment to map something before
                # anyone decides the display is blank.
                mapped = int(ping.get("windows", -1))
                drawn_by = time.monotonic() + 15.0
                while mapped == 0 and time.monotonic() < drawn_by:
                    time.sleep(0.5)
                    mapped = int(self.client().ping().get("windows", -1))
                return
            except Exception as error:  # not up yet
                last_error = error
                time.sleep(0.25)
        raise GuestNotReadyError(f"sandbox control channel never answered: {last_error}")

    def stop(self, *, timeout_seconds: float = 15.0) -> None:
        if self._display_stream is not None:
            self._display_stream.close()
            self._display_stream = None
        if self._client is not None:
            self._client.close()
            self._client = None
        self.engine.stop(self.container_id, timeout_seconds=timeout_seconds)

    def pause(self) -> None:
        """Freeze the container through the freezer cgroup.

        A host that runs the container without a cgroup cannot freeze it. That is
        a capability gap rather than a bug, so it is reported as one, with the
        reason the engine gave, instead of a raw engine error.
        """
        try:
            self.engine.pause(self.container_id)
        except EngineError as error:
            if "cgroup" in str(error).lower():
                raise MachineStateError(
                    "This host runs the sandbox without a cgroup, so it cannot be frozen. "
                    "Pause needs cgroup delegation for the container runtime."
                ) from error
            raise

    def resume(self) -> None:
        try:
            self.engine.unpause(self.container_id)
        except EngineError as error:
            if "cgroup" in str(error).lower():
                raise MachineStateError(
                    "This host runs the sandbox without a cgroup, so it cannot be resumed."
                ) from error
            raise

    def status(self) -> dict[str, Any]:
        info = self.engine.inspect(self.container_id)
        state = info.get("State", {})
        return {
            "machine_id": self.machine_id,
            "container_id": self.container_id,
            "state": state.get("Status"),
            "running": bool(state.get("Running")),
            "exit_code": state.get("ExitCode"),
            "started_at": state.get("StartedAt"),
            "image": info.get("Config", {}).get("Image"),
            "socket": str(self.spec.socket_path),
            "browser_sandbox": self.browser_sandbox,
            "image_labels": dict(self.image_labels),
            "image_verified": self.image_labels.get("aira.sandbox.api") == "1",
        }

    # -- control channel ------------------------------------------------
    def client(self) -> DesktopClient:
        """The control channel, reconnected if the desktop was restarted under it.

        A restart replaces the socket inside the container, so a cached
        connection is dead even though the machine is healthy. One cheap ping
        costs less than a caller discovering this halfway through a task.
        """
        if self._client is not None:
            try:
                self._client.ping()
                return self._client
            except Exception:
                self._client.close()
                self._client = None
        self._client = DesktopClient(self.spec.socket_path, timeout=120.0).connect()
        return self._client

    # -- commands -------------------------------------------------------
    def run(self, argv: list[str], *, timeout_seconds: float = 300.0, cwd: str | None = None,
            user: str | None = None) -> CommandResult:
        started = time.time()
        exec_id = self.engine.exec_create(self.container_id, [str(part) for part in argv],
                                          working_dir=cwd, user=user)
        stdout, stderr = self.engine.exec_start(exec_id, timeout=timeout_seconds)
        details = self.engine.exec_inspect(exec_id)
        exit_code = details.get("ExitCode")
        return CommandResult(
            command=tuple(str(part) for part in argv),
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            started_at=started,
            finished_at=time.time(),
        )

    def run_iter(self, argv: list[str], *, timeout_seconds: float = 300.0) -> Iterator[tuple[str, str]]:
        result = self.run(argv, timeout_seconds=timeout_seconds)
        if result.stdout:
            yield ("stdout", result.stdout)
        if result.stderr:
            yield ("stderr", result.stderr)

    # -- files ----------------------------------------------------------
    def read_guest_file(self, guest_path: str, *, maximum_bytes: int | None = None) -> bytes:
        files = self.engine.get_archive(self.container_id, guest_path)
        if not files:
            raise FileNotFoundError(guest_path)
        payload = next(iter(files.values()))
        return payload[:maximum_bytes] if maximum_bytes else payload

    def write_guest_file(self, guest_path: str, data: bytes) -> None:
        target = str(Path(guest_path).parent)
        self.engine.put_archive(self.container_id, target, {Path(guest_path).name: data})

    def guest_file_info(self, guest_path: str) -> GuestFileInfo:
        result = self.run(["sh", "-c", f"stat -c '%s %a %Y' {guest_path}"])
        if result.exit_code != 0:
            raise FileNotFoundError(guest_path)
        size, mode, mtime = result.stdout.split()
        return GuestFileInfo(path=guest_path, size=int(size), mode=mode, mtime=float(mtime))

    # -- display --------------------------------------------------------
    def display_preview(self, *, minimum_interval_seconds: float = 0.2) -> "DisplayPreview":
        """The VM-era preview handle the bridge asks for, over this container."""
        return DisplayPreview(self, minimum_interval_seconds=minimum_interval_seconds)

    def capture_screen(self) -> Screenshot:
        try:
            png, header = self.client().screenshot()
        except (DesktopChannelError, OSError) as error:
            raise DisplayError(str(error)) from error
        return Screenshot(png_bytes=png, width=int(header["width"]), height=int(header["height"]),
                          captured_at=float(header.get("captured_at", time.time())))

    def display_stream(self, *, minimum_interval_seconds: float = 0.2) -> DisplayStream:
        if self._display_stream is None:
            self._display_stream = DisplayStream(
                lambda: (lambda shot: (shot.png_bytes, shot.width, shot.height))(self.capture_screen()),
                minimum_interval_seconds=minimum_interval_seconds,
            )
        return self._display_stream

    def next_frame(self, timeout: float = 1.0) -> PreviewFrame:
        return self.display_stream().subscribe().get(timeout)

    # -- terminals ------------------------------------------------------
    def open_guest_terminal(self, *, shell: str = "/bin/sh") -> str:
        reply = self.client().call("open_terminal", {"shell": shell})[0]
        return str(reply["session_id"])

    def read_guest_terminal(self, session_id: str, *, timeout_seconds: float = 15.0) -> TerminalFrame:
        header, payload = self.client().call("read_terminal", {"session_id": session_id,
                                                               "timeout_seconds": timeout_seconds})
        # ``alive`` comes from the session in the container, so a shell that
        # exited ends the pump instead of leaving a dead terminal on screen.
        return TerminalFrame(data=payload or b"", closed=not bool(header.get("alive", True)))

    def write_guest_terminal(self, session_id: str, data: bytes, *, timeout_seconds: float = 15.0) -> None:
        self.client().call("write_terminal", {"session_id": session_id, "timeout_seconds": timeout_seconds},
                           payload=data)

    def resize_guest_terminal(self, session_id: str, *, columns: int, rows: int) -> None:
        self.client().call("resize_terminal", {"session_id": session_id, "columns": columns, "rows": rows})

    def close_guest_terminal(self, session_id: str) -> None:
        self.client().call("close_terminal", {"session_id": session_id})

    # -- snapshots ------------------------------------------------------
    def _snapshot_repo(self) -> str:
        return f"aira-snapshot/{self.machine_id}"

    def snapshot(self, name: str) -> None:
        """Filesystem snapshot via export/import.

        Deliberately not ``commit``: that pauses the container through cgroups,
        which a host without cgroup delegation cannot do. Export/import works on
        any engine that serves the Docker API.
        """
        archive = self.engine.export_container(self.container_id)
        self.engine.import_image(archive, repo=self._snapshot_repo(), tag=name)
        if not any(item["name"] == name for item in self.list_snapshots()):
            raise EngineError(500, f"the engine did not keep the snapshot {name!r}",
                              path="images/create")

    def list_snapshots(self) -> tuple[dict[str, Any], ...]:
        repo = self._snapshot_repo()
        snapshots: list[dict[str, Any]] = []
        for image in self.engine.images():
            for tag in image.get("RepoTags") or []:
                name = self.engine._bare_reference(tag, repo)
                if name is not None:
                    snapshots.append({"name": name, "id": image.get("Id", ""),
                                      "created": image.get("Created"), "size": image.get("Size")})
        return tuple(snapshots)

    def restore(self, name: str) -> None:
        """Recreate the sandbox from a snapshot image.

        A snapshot carries the filesystem only. Memory state is not part of it,
        so a restore resumes with a cold desktop.
        """
        known = {item["name"]: item["id"] for item in self.list_snapshots()}
        if name not in known:
            raise EngineError(404, f"no snapshot named {name!r} for this sandbox", path="images/json")
        # Address the image by ID: engines disagree about the registry prefix
        # they give a short name.
        image = known[name] or f"{self._snapshot_repo()}:{name}"
        self.stop(timeout_seconds=10.0)
        self.engine.remove(self.container_id, force=True)
        # An imported snapshot image carries no config, so the user the base
        # image declares is re-applied here. No user means root, and root costs
        # Chromium its sandbox, which the entrypoint only accepts on request.
        user = self._sandbox_user()
        # A restore keeps the network the machine actually ran on: a host that
        # could not create a private network for the first boot cannot for this
        # one either, and stepping down again would be a second guess.
        kwargs = create_kwargs(self.spec, image, allow_root_browser=not user,
                               network_override=self.resolved_network())
        if user:
            kwargs["user"] = user
        try:
            self.container_id = self.engine.create_container(**kwargs)
            self.engine.start(self.container_id)
        except EngineError as error:
            if "user" not in kwargs or "user" not in str(error).lower():
                raise
            # A host with no uid range for that user cannot start it. The
            # desktop still comes up, as the container's root, and the machine
            # records it rather than hiding it.
            self.restore_note = (
                f"engine could not map user {kwargs['user']!r}; the restored desktop runs as root"
            )
            try:
                self.engine.remove(self.container_id, force=True)
            except EngineError:
                pass
            self.container_id = self.engine.create_container(
                **create_kwargs(self.spec, image, allow_root_browser=True))
            self.engine.start(self.container_id)
        self.wait_until_ready()

    def resolved_network(self) -> str | None:
        """The network mode this machine actually runs on, once known."""
        report = self.network_report or {}
        return str(report.get("in_use") or "") or None

    def _sandbox_user(self) -> str | None:
        try:
            return self.engine.image_config(self.spec.image).get("User") or None
        except EngineError:
            return None

    def close(self) -> None:
        if self._display_stream is not None:
            self._display_stream.close()
            self._display_stream = None
        if self._client is not None:
            self._client.close()
            self._client = None


class DisplayPreview:
    """Capture-on-demand preview handle with the shape the bridge expects."""

    def __init__(self, machine: ContainerMachine, *, minimum_interval_seconds: float = 0.2) -> None:
        self._machine = machine
        self._interval = minimum_interval_seconds

    def capture(self, *, include_unchanged: bool = True) -> PreviewFrame | None:
        shot = self._machine.capture_screen()
        return PreviewFrame(png_bytes=shot.png_bytes, width=shot.width, height=shot.height,
                            captured_at=shot.captured_at, changed=True, sequence=0)
