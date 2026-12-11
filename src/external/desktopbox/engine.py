"""A Docker Engine API client with no runtime-specific code in it.

Kiri, podman and docker all serve this API. The only thing that differs between
them is the socket path, so the sandbox selects a runtime by pointing here at a
different socket and nothing else changes.
"""

from __future__ import annotations

import http.client
import io
import json
import socket
import struct
import tarfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any


class EngineError(RuntimeError):
    """The engine refused a call."""

    def __init__(self, status: int, message: str, *, method: str = "", path: str = "") -> None:
        super().__init__(f"{method} {path}: {status} {message}")
        self.status = status
        self.message = message


class DockerEngine:
    def __init__(self, socket_path: str, *, api_version: str = "v1.47", timeout: float = 120.0) -> None:
        self.socket_path = socket_path
        self.api_version = api_version
        self.timeout = timeout

    # -- transport ------------------------------------------------------
    def _connection(self) -> http.client.HTTPConnection:
        engine = self

        class _UnixConnection(http.client.HTTPConnection):
            def connect(self) -> None:
                connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                connection.settimeout(engine.timeout)
                connection.connect(engine.socket_path)
                self.sock = connection

        return _UnixConnection("localhost", timeout=self.timeout)

    def _url(self, path: str) -> str:
        if path.startswith("/v") or path.startswith("/_ping"):
            return path
        return f"/{self.api_version}{path}"

    def call(self, method: str, path: str, *, body: Any = None, raw: bytes | None = None,
             headers: dict[str, str] | None = None, timeout: float | None = None) -> tuple[int, bytes]:
        connection = self._connection()
        if timeout is not None:
            connection.timeout = timeout
        payload = raw
        request_headers = dict(headers or {})
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        if payload is not None:
            request_headers["Content-Length"] = str(len(payload))
        try:
            connection.request(method, self._url(path), body=payload, headers=request_headers)
            response = connection.getresponse()
            data = response.read()
            status = response.status
        finally:
            connection.close()
        if status >= 400:
            message = data.decode("utf-8", "replace")
            try:
                message = json.loads(message).get("message", message)
            except Exception:
                pass
            raise EngineError(status, message, method=method, path=path)
        return status, data

    def stream(self, method: str, path: str, *, body: Any = None, raw: bytes | None = None,
               headers: dict[str, str] | None = None,
               timeout: float | None = None) -> Iterator[bytes]:
        connection = self._connection()
        if timeout is not None:
            connection.timeout = timeout
        payload = raw
        request_headers = dict(headers or {})
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        if payload is not None:
            request_headers["Content-Length"] = str(len(payload))
        headers = request_headers
        try:
            connection.request(method, self._url(path), body=payload, headers=headers)
            response = connection.getresponse()
            if response.status >= 400:
                raise EngineError(response.status, response.read().decode("utf-8", "replace"),
                                  method=method, path=path)
            while True:
                chunk = response.read(8192)
                if not chunk:
                    break
                yield chunk
        finally:
            connection.close()

    # -- engine ---------------------------------------------------------
    def version(self) -> dict[str, Any]:
        return json.loads(self.call("GET", "/version")[1])

    def info(self) -> dict[str, Any]:
        return json.loads(self.call("GET", "/info")[1])

    def ping(self) -> bool:
        try:
            self.call("GET", "/_ping", timeout=5.0)
            return True
        except Exception:
            return False

    # -- images ---------------------------------------------------------
    def pull(self, reference: str, *, timeout: float = 900.0) -> None:
        image, _, tag = reference.partition(":")
        if "/" in tag:
            image, tag = reference, "latest"
        tag = tag or "latest"
        for chunk in self.stream("POST", f"/images/create?fromImage={image}&tag={tag}", timeout=timeout):
            if b'"error"' in chunk:
                raise EngineError(500, chunk.decode("utf-8", "replace"), path="images/create")

    def build_image(self, context: "Path", *, tag: str, dockerfile: str = "Containerfile",
                    timeout: float = 1800.0, on_progress: "Any | None" = None) -> str:
        """Build an image from a directory, the way `docker build` would.

        The sandbox image is built from this repository's Containerfile, so a
        machine that has an engine but no image yet can make one instead of
        pulling a reference no registry serves. The context is the
        Containerfile's own directory, which is what its COPY lines expect.
        """
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            for path in sorted(context.rglob("*")):
                if path.is_file():
                    archive.add(path, arcname=str(path.relative_to(context)))
        payload = buffer.getvalue()
        query = f"?t={tag}&dockerfile={dockerfile}&rm=1&forcerm=1"
        last = ""
        for chunk in self.stream("POST", f"/build{query}", raw=payload,
                                 headers={"Content-Type": "application/x-tar"}, timeout=timeout):
            text = chunk.decode("utf-8", "replace")
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    last = line
                    continue
                if event.get("error"):
                    detail = event.get("errorDetail") or {}
                    raise EngineError(500, str(detail.get("message") or event["error"]), path="build")
                message = event.get("stream") or event.get("status") or ""
                if message.strip():
                    last = message.strip()
                    if on_progress is not None:
                        on_progress(last)
        if not self.image_present(tag):
            raise EngineError(500, f"the build finished without producing {tag}: {last}", path="build")
        return tag

    def export_container(self, container_id: str, *, timeout: float = 900.0) -> bytes:
        return b"".join(self.stream("GET", f"/containers/{container_id}/export", timeout=timeout))

    def import_image(self, archive: bytes, *, repo: str, tag: str) -> None:
        self.call("POST", f"/images/create?fromSrc=-&repo={repo}&tag={tag}", raw=archive,
                  headers={"Content-Type": "application/x-tar"}, timeout=900.0)

    def image_config(self, reference: str) -> dict:
        return json.loads(self.call("GET", f"/images/{reference}/json")[1]).get("Config") or {}

    def images(self) -> list[dict]:
        return json.loads(self.call("GET", "/images/json?all=0")[1])

    @staticmethod
    def _bare_reference(tag: str, repo: str) -> str | None:
        """Return ``<name>`` when ``tag`` names ``repo:<name>`` on any registry prefix.

        Docker keeps ``aira-snapshot/x:snap`` as given, while podman qualifies
        short names with ``localhost/``. Matching the tail keeps snapshots
        addressable on every engine that serves this API.
        """
        marker = f"{repo}:"
        index = tag.find(marker)
        if index == -1 or (index and tag[index - 1] != "/"):
            return None
        return tag[index + len(marker):]

    def image_present(self, reference: str) -> bool:
        try:
            self.call("GET", f"/images/{reference}/json")
            return True
        except EngineError as error:
            if error.status == 404:
                return False
            raise

    # -- containers -----------------------------------------------------
    def create_container(self, *, name: str, image: str, cmd: list[str] | None = None,
                         env: dict[str, str] | None = None, labels: dict[str, str] | None = None,
                         memory_mb: int | None = None, cpus: int | None = None,
                         network_mode: str | None = None, shm_size_mb: int | None = None,
                         binds: list[tuple[str, str]] | None = None,
                         working_dir: str | None = None, user: str | None = None,
                         tmpfs: dict[str, str] | None = None,
                         ports: dict[str, str] | None = None,
                         auto_remove: bool = False) -> str:
        host_config: dict[str, Any] = {}
        if memory_mb:
            host_config["Memory"] = int(memory_mb) * 1024 * 1024
        if cpus:
            host_config["NanoCpus"] = int(float(cpus) * 1_000_000_000)
        if network_mode:
            host_config["NetworkMode"] = network_mode
        if shm_size_mb:
            host_config["ShmSize"] = int(shm_size_mb) * 1024 * 1024
        if binds:
            host_config["Binds"] = [f"{source}:{target}" for source, target in binds]
        if auto_remove:
            host_config["AutoRemove"] = True
        if tmpfs:
            host_config["Tmpfs"] = dict(tmpfs)
        if ports:
            host_config["PortBindings"] = {
                f"{container_port}/tcp": [{"HostIp": "127.0.0.1", "HostPort": host_port}]
                for container_port, host_port in ports.items()
            }
        body: dict[str, Any] = {
            "Image": image,
            "Labels": labels or {},
            "HostConfig": host_config,
        }
        if cmd:
            body["Cmd"] = cmd
        if env:
            body["Env"] = [f"{key}={value}" for key, value in env.items()]
        if working_dir:
            body["WorkingDir"] = working_dir
        if user:
            body["User"] = user
        status, data = self.call("POST", f"/containers/create?name={name}", body=body)
        return json.loads(data)["Id"]

    def start(self, container_id: str) -> None:
        self.call("POST", f"/containers/{container_id}/start", timeout=180.0)

    def stop(self, container_id: str, *, timeout_seconds: float = 15.0) -> None:
        try:
            self.call("POST", f"/containers/{container_id}/stop?t={int(timeout_seconds)}", timeout=timeout_seconds + 30)
        except EngineError as error:
            if error.status != 304:  # already stopped
                raise

    def kill(self, container_id: str, signal: str = "SIGKILL") -> None:
        self.call("POST", f"/containers/{container_id}/kill?signal={signal}")

    def pause(self, container_id: str) -> None:
        self.call("POST", f"/containers/{container_id}/pause")

    def unpause(self, container_id: str) -> None:
        self.call("POST", f"/containers/{container_id}/unpause")

    def remove(self, container_id: str, *, force: bool = True) -> None:
        try:
            self.call("DELETE", f"/containers/{container_id}?force={str(force).lower()}&v=1")
        except EngineError as error:
            if error.status != 404:
                raise

    def inspect(self, container_id: str) -> dict[str, Any]:
        return json.loads(self.call("GET", f"/containers/{container_id}/json")[1])

    def logs(self, container_id: str, *, tail: int = 200) -> str:
        data = self.call("GET", f"/containers/{container_id}/logs?stdout=1&stderr=1&tail={tail}")[1]
        return _demultiplex(data)

    def list_containers(self, *, label: str | None = None, all_containers: bool = True) -> list[dict[str, Any]]:
        filters = {}
        if label:
            filters["label"] = [label]
        query = f"?all={str(all_containers).lower()}"
        if filters:
            import urllib.parse
            query += "&filters=" + urllib.parse.quote(json.dumps(filters))
        return json.loads(self.call("GET", f"/containers/json{query}")[1])

    def commit(self, container_id: str, repository: str, tag: str) -> str:
        status, data = self.call("POST", f"/commit?container={container_id}&repo={repository}&tag={tag}",
                                 timeout=300.0)
        return json.loads(data).get("Id", "")

    # -- exec -----------------------------------------------------------
    def exec_create(self, container_id: str, argv: list[str], *, env: dict[str, str] | None = None,
                    working_dir: str | None = None, user: str | None = None) -> str:
        body: dict[str, Any] = {"AttachStdout": True, "AttachStderr": True, "Tty": False, "Cmd": list(argv)}
        if user:
            # Installing a package needs root *inside* the container, which is
            # the sandbox's own root and not the machine's. The desktop itself
            # keeps running as its unprivileged user; only this exec is root.
            body["User"] = str(user)
        if env:
            body["Env"] = [f"{key}={value}" for key, value in env.items()]
        if working_dir:
            body["WorkingDir"] = working_dir
        status, data = self.call("POST", f"/containers/{container_id}/exec", body=body)
        return json.loads(data)["Id"]

    def exec_start(self, exec_id: str, *, timeout: float = 600.0) -> tuple[str, str]:
        chunks = b"".join(self.stream("POST", f"/exec/{exec_id}/start", body={"Detach": False, "Tty": False},
                                      timeout=timeout))
        return _split_streams(chunks)

    def exec_inspect(self, exec_id: str) -> dict[str, Any]:
        return json.loads(self.call("GET", f"/exec/{exec_id}/json")[1])

    # -- files ----------------------------------------------------------
    def put_archive(self, container_id: str, target_dir: str, entries: dict[str, bytes]) -> None:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            for name, payload in entries.items():
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                info.mode = 0o644
                archive.addfile(info, io.BytesIO(payload))
        self.call("PUT", f"/containers/{container_id}/archive?path={target_dir}", raw=buffer.getvalue(),
                  headers={"Content-Type": "application/x-tar"}, timeout=300.0)

    def get_archive(self, container_id: str, path: str) -> dict[str, bytes]:
        raw = self.call("GET", f"/containers/{container_id}/archive?path={path}", timeout=300.0)[1]
        files: dict[str, bytes] = {}
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as archive:
            for member in archive.getmembers():
                if member.isfile():
                    handle = archive.extractfile(member)
                    files[member.name] = handle.read() if handle else b""
        return files


def _demultiplex(data: bytes) -> str:
    """Docker's multiplexed stream: 8-byte header, then the payload."""
    out: list[bytes] = []
    offset = 0
    while offset + 8 <= len(data):
        _, size = struct.unpack(">BxxxL", data[offset:offset + 8])
        offset += 8
        out.append(data[offset:offset + size])
        offset += size
    if not out and data:
        return data.decode("utf-8", "replace")
    return b"".join(out).decode("utf-8", "replace")


def _split_streams(data: bytes) -> tuple[str, str]:
    stdout: list[bytes] = []
    stderr: list[bytes] = []
    offset = 0
    saw_header = False
    while offset + 8 <= len(data):
        stream_type = data[offset]
        _, size = struct.unpack(">BxxxL", data[offset:offset + 8])
        offset += 8
        chunk = data[offset:offset + size]
        offset += size
        saw_header = True
        (stdout if stream_type == 1 else stderr).append(chunk)
    if not saw_header:
        return data.decode("utf-8", "replace"), ""
    return b"".join(stdout).decode("utf-8", "replace"), b"".join(stderr).decode("utf-8", "replace")
