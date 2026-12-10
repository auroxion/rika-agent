"""Managed QCOW2 overlays for resettable and ephemeral sandbox disks."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .errors import BackendUnavailableError
from .storage import StorageError


def create_qcow2_overlay(origin: Path, target: Path) -> Path:
    """Create a new QCOW2 layer over an immutable QCOW2 origin.

    The function never modifies ``origin`` and refuses to replace a pre-existing
    target. It intentionally uses ``qemu-img`` rather than copying backing-file
    metadata manually.
    """
    origin = Path(origin).expanduser().resolve()
    target = Path(target).expanduser().resolve()
    if not origin.is_file():
        raise StorageError(f"Origin disk does not exist or is not a regular file: {origin}")
    if origin.suffix.lower() != ".qcow2":
        raise StorageError("Managed Ghost and persistent overlays require a .qcow2 origin disk.")
    if target.exists():
        raise StorageError(f"Refusing to overwrite existing QCOW2 overlay: {target}")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    target.parent.chmod(0o700)
    qemu_img = shutil.which("qemu-img")
    if not qemu_img:
        raise BackendUnavailableError("qemu-img is required to create a managed QCOW2 overlay.")
    try:
        subprocess.run(
            [
                qemu_img,
                "create",
                "-f",
                "qcow2",
                "-b",
                str(origin),
                "-F",
                "qcow2",
                str(target),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            timeout=30,
        )
        target.chmod(0o600)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        try:
            target.unlink()
        except FileNotFoundError:
            pass
        raise StorageError(f"Could not create QCOW2 overlay: {exc}") from exc
    return target


def discard_overlay(target: Path) -> None:
    """Delete only a regular overlay file owned by the managed runtime directory."""
    target = Path(target)
    try:
        if target.is_symlink() or not target.is_file():
            raise StorageError(f"Refusing to discard a non-regular overlay path: {target}")
        target.unlink()
    except FileNotFoundError:
        return
