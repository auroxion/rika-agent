"""Private data-directory, image registry, and QCOW2 overlay helpers."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from .errors import BackendUnavailableError, VirtualComputerError

_IMAGE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ALLOWED_FORMATS = {"qcow2", "iso", "img", "raw"}


class StorageError(VirtualComputerError):
    """Raised for safe data-directory, image registry, and overlay failures."""


@dataclass(frozen=True, slots=True)
class ImageRecord:
    """A validated read-only base image in the local registry."""

    name: str
    path: Path
    image_format: str
    sha256: str
    size_bytes: int
    registered_at: float


class DataDirectory:
    """Own a private root where registered images and VM runtime data are kept."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._enforce_private_directory(self.root)
        self.images_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.machines_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    @property
    def images_dir(self) -> Path:
        return self.root / "images"

    @property
    def machines_dir(self) -> Path:
        return self.root / "machines"

    @property
    def registry_path(self) -> Path:
        return self.images_dir / "registry.json"

    def machine_dir(self, machine_id: str, *, create: bool = True) -> Path:
        """Return a validated private directory for a single named machine."""
        self._validate_name(machine_id, field="machine id")
        target = self._inside_root(self.machines_dir / machine_id)
        if create:
            target.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._enforce_private_directory(target)
        return target

    def remove_machine_dir(self, machine_id: str) -> None:
        """Remove only a validated direct child of the managed machine directory."""
        target = self.machine_dir(machine_id, create=False)
        if target.exists():
            shutil.rmtree(target)

    def cleanup_orphaned_machine_dirs(self, active_ids: set[str]) -> list[Path]:
        """Remove machine directories that are not named in ``active_ids``."""
        invalid = [identifier for identifier in active_ids if not _IMAGE_NAME.fullmatch(identifier)]
        if invalid:
            raise StorageError(f"Invalid active machine ids: {invalid!r}")
        removed: list[Path] = []
        for child in self.machines_dir.iterdir():
            if child.is_dir() and child.name not in active_ids:
                self.remove_machine_dir(child.name)
                removed.append(child)
        return removed

    def create_overlay(
        self,
        machine_id: str,
        base_image: Path,
        *,
        base_format: str = "qcow2",
        full_copy: bool = False,
    ) -> Path:
        """Create a per-machine COW overlay; copying is an explicit opt-in.

        QEMU's image utility is required for actual QCOW2 overlay creation;
        the implementation does not emulate disk layering with unsafe file
        copying. A full copy remains available for callers who choose it.
        """
        if base_format not in _ALLOWED_FORMATS:
            raise StorageError(f"Unsupported base format {base_format!r}.")
        if not base_image.is_file():
            raise StorageError(f"Base image does not exist: {base_image}")
        machine_dir = self.machine_dir(machine_id)
        target = machine_dir / ("disk.img" if full_copy else "overlay.qcow2")
        if target.exists():
            raise StorageError(f"Refusing to overwrite existing machine disk: {target}")
        if full_copy:
            shutil.copy2(base_image, target)
            return target
        qemu_img = shutil.which("qemu-img")
        if not qemu_img:
            raise BackendUnavailableError("qemu-img is required to create a QCOW2 overlay.")
        try:
            subprocess.run(
                [
                    qemu_img,
                    "create",
                    "-f",
                    "qcow2",
                    "-b",
                    str(base_image),
                    "-F",
                    base_format,
                    str(target),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=True,
                timeout=30,
            )
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            try:
                target.unlink()
            except FileNotFoundError:
                pass
            raise StorageError(f"Could not create QCOW2 overlay: {exc}") from exc
        return target

    @staticmethod
    def _validate_name(value: str, *, field: str) -> None:
        if not _IMAGE_NAME.fullmatch(value):
            raise StorageError(
                f"Invalid {field} {value!r}; use 1–64 ASCII letters, digits, dot, underscore, or hyphen."
            )

    def _inside_root(self, candidate: Path) -> Path:
        resolved = candidate.resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise StorageError(f"Path escapes configured data directory: {candidate}") from exc
        return resolved

    @staticmethod
    def _enforce_private_directory(path: Path) -> None:
        try:
            path.chmod(0o700)
        except OSError as exc:
            raise StorageError(f"Could not set private permissions on {path}: {exc}") from exc


class ImageStore:
    """Persistent named registry of immutable base image locations and checksums."""

    def __init__(self, data_dir: DataDirectory) -> None:
        self.data_dir = data_dir

    def register(
        self,
        name: str,
        path: Path,
        *,
        image_format: Literal["qcow2", "iso", "img", "raw"] | None = None,
        validate_with_qemu_img: bool = True,
    ) -> ImageRecord:
        """Register a readable base image after checksum and optional QEMU validation."""
        self.data_dir._validate_name(name, field="image name")
        source = Path(path).expanduser().resolve()
        if not source.is_file():
            raise StorageError(f"Image path is not a regular file: {source}")
        detected = image_format or self._format_from_suffix(source)
        if detected not in _ALLOWED_FORMATS:
            raise StorageError(f"Unsupported image format {detected!r}.")
        if validate_with_qemu_img:
            detected = self._validate_with_qemu_img(source, expected=detected)
        record = ImageRecord(
            name=name,
            path=source,
            image_format=detected,
            sha256=self._sha256(source),
            size_bytes=source.stat().st_size,
            registered_at=time.time(),
        )
        records = self._load()
        for existing in records.values():
            if existing.sha256 == record.sha256 and existing.path != record.path:
                raise StorageError(
                    f"Image content is already registered as {existing.name!r}; checksum deduplication refused duplicate."
                )
        records[name] = record
        self._save(records)
        return record

    def list(self) -> list[ImageRecord]:
        """Return registered images sorted by name."""
        return [self._load()[name] for name in sorted(self._load())]

    def get(self, name: str) -> ImageRecord:
        """Return one registered image by its validated name."""
        self.data_dir._validate_name(name, field="image name")
        try:
            return self._load()[name]
        except KeyError as exc:
            raise StorageError(f"No image named {name!r} is registered.") from exc

    def remove(self, name: str) -> ImageRecord:
        """Remove registry metadata but never delete the externally owned image file."""
        records = self._load()
        try:
            record = records.pop(name)
        except KeyError as exc:
            raise StorageError(f"No image named {name!r} is registered.") from exc
        self._save(records)
        return record

    def _load(self) -> dict[str, ImageRecord]:
        if not self.data_dir.registry_path.exists():
            return {}
        try:
            raw = json.loads(self.data_dir.registry_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise StorageError(f"Could not read image registry: {exc}") from exc
        if not isinstance(raw, dict):
            raise StorageError("Image registry root must be an object.")
        records: dict[str, ImageRecord] = {}
        for name, payload in raw.items():
            if not isinstance(payload, dict):
                raise StorageError(f"Image registry record {name!r} is invalid.")
            records[name] = ImageRecord(
                name=name,
                path=Path(payload["path"]),
                image_format=str(payload["image_format"]),
                sha256=str(payload["sha256"]),
                size_bytes=int(payload["size_bytes"]),
                registered_at=float(payload["registered_at"]),
            )
        return records

    def _save(self, records: dict[str, ImageRecord]) -> None:
        payload = {
            name: {**asdict(record), "path": str(record.path)}
            for name, record in sorted(records.items())
        }
        temporary = self.data_dir.registry_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        temporary.chmod(0o600)
        temporary.replace(self.data_dir.registry_path)
        self.data_dir.registry_path.chmod(0o600)

    @staticmethod
    def _format_from_suffix(path: Path) -> str:
        suffix = path.suffix.lower()
        return {".qcow2": "qcow2", ".iso": "iso", ".img": "img", ".raw": "raw"}.get(suffix, "")

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _validate_with_qemu_img(path: Path, *, expected: str) -> str:
        qemu_img = shutil.which("qemu-img")
        if not qemu_img:
            raise BackendUnavailableError("qemu-img is required to validate registered images.")
        try:
            completed = subprocess.run(
                [qemu_img, "info", "--output=json", str(path)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=True,
                timeout=30,
            )
            info = json.loads(completed.stdout.decode("utf-8"))
        except (
            OSError,
            subprocess.CalledProcessError,
            subprocess.TimeoutExpired,
            json.JSONDecodeError,
        ) as exc:
            raise StorageError(f"qemu-img could not validate image {path}: {exc}") from exc
        actual = str(info.get("format", ""))
        if expected == "img":
            return actual
        if actual != expected:
            raise StorageError(
                f"Image format mismatch: expected {expected!r}, qemu-img reports {actual!r}."
            )
        return actual
