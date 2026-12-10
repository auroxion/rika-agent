"""Host capability detection without assuming KVM, X11, or libvirt availability."""

from __future__ import annotations

import importlib.util
import os
import shutil
from pathlib import Path

from .models import HostCapabilities, HostDependency, HostDependencyReport


def detect_host_capabilities(qemu_binary: str = "qemu-system-x86_64") -> HostCapabilities:
    """Inspect local prerequisites for the library's optional feature set.

    The function does not execute QEMU or connect to libvirt. It is safe to
    call during startup and returns observations that callers can log or use
    for explicit backend selection.
    """
    notes: list[str] = []
    qemu_path = shutil.which(qemu_binary)
    kvm_path = Path("/dev/kvm")
    kvm_present = kvm_path.exists()
    kvm_accessible = kvm_present and os.access(kvm_path, os.R_OK | os.W_OK)
    virsh_path = shutil.which("virsh")
    display = os.environ.get("DISPLAY")
    x11_available = bool(display) and not bool(os.environ.get("WAYLAND_DISPLAY"))
    pyautogui_available = importlib.util.find_spec("pyautogui") is not None

    if not qemu_path:
        notes.append(f"QEMU executable {qemu_binary!r} was not found on PATH.")
    if not kvm_present:
        notes.append("/dev/kvm is unavailable; QEMU acceleration cannot be used.")
    elif not kvm_accessible:
        notes.append("/dev/kvm exists but is not readable and writable by this user.")
    if not virsh_path:
        notes.append("virsh is unavailable; the optional libvirt adapter cannot be selected.")
    if not display:
        notes.append("DISPLAY is unset; host X11 automation is unavailable.")
    elif not x11_available:
        notes.append("Wayland is detected; the opt-in PyAutoGUI X11 adapter is disabled.")
    if not pyautogui_available:
        notes.append("pyautogui is not installed; X11 host-display automation is unavailable.")

    return HostCapabilities(
        qemu_binary=qemu_path,
        qemu_available=qemu_path is not None,
        kvm_device_present=kvm_present,
        kvm_accessible=kvm_accessible,
        virsh_binary=virsh_path,
        libvirt_available=virsh_path is not None,
        x11_display=display,
        x11_available=x11_available,
        pyautogui_available=pyautogui_available,
        notes=tuple(notes),
    )


def check_host_dependencies(qemu_binary: str = "qemu-system-x86_64") -> HostDependencyReport:
    """Return a detailed preflight report without modifying the host.

    QEMU and qemu-img are required for normal Machinebox lifecycle and overlay
    operations. KVM, SSH, and browser inspection tools remain optional because
    callers can select portable emulation, private guest-utils RPC, or direct
    QEMU GUI inspection instead.
    """
    qemu_path = shutil.which(qemu_binary)
    qemu_img = shutil.which("qemu-img")
    websockify = shutil.which("websockify")
    novnc_proxy = shutil.which("novnc_proxy")
    novnc_assets = _find_novnc_assets()
    kvm = Path("/dev/kvm")
    dependencies = (
        HostDependency(
            name="qemu-system",
            available=qemu_path is not None,
            required=True,
            path=qemu_path,
            detail="QEMU system emulator used to boot managed virtual machines.",
        ),
        HostDependency(
            name="qemu-img",
            available=qemu_img is not None,
            required=True,
            path=qemu_img,
            detail="QEMU image utility used for QCOW2 validation and overlays.",
        ),
        HostDependency(
            name="kvm",
            available=kvm.exists() and os.access(kvm, os.R_OK | os.W_OK),
            required=False,
            path=str(kvm) if kvm.exists() else None,
            detail="Optional hardware acceleration device; portable QEMU emulation remains available.",
        ),
        HostDependency(
            name="ssh",
            available=shutil.which("ssh") is not None,
            required=False,
            path=shutil.which("ssh"),
            detail="Optional compatibility transport for guests configured to use SSH.",
        ),
        HostDependency(
            name="novnc_proxy",
            available=novnc_proxy is not None,
            required=False,
            path=novnc_proxy,
            detail="Optional all-in-one local noVNC and websockify browser-inspection proxy.",
        ),
        HostDependency(
            name="websockify",
            available=websockify is not None,
            required=False,
            path=websockify,
            detail="Optional WebSocket-to-VNC bridge when noVNC assets are installed separately.",
        ),
        HostDependency(
            name="novnc_assets",
            available=novnc_assets is not None,
            required=False,
            path=str(novnc_assets) if novnc_assets else None,
            detail="Optional static noVNC browser client assets for websockify inspection mode.",
        ),
    )
    return HostDependencyReport(dependencies=dependencies)


def _find_novnc_assets() -> Path | None:
    """Locate common distribution noVNC asset roots without downloading anything."""
    candidates = (
        Path("/usr/share/novnc"),
        Path("/usr/share/noVNC"),
        Path("/usr/local/share/novnc"),
    )
    return next((path for path in candidates if (path / "vnc.html").is_file()), None)
