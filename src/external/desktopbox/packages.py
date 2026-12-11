"""Installing packages inside the sandbox, with the manager the image has.

The sandbox image is deliberately small: chromium, the X utilities, the control
agent and no more. An agent that needs a PDF tool, a font or a viewer has to add
one, and adding one needs root inside the container. Root inside the sandbox is
not root on the machine: the container is the boundary, which is why the install
happens there and nowhere else.

Two things this module deliberately does not assume:

* **which package manager.** It asks the image. Debian has apt, Fedora has dnf,
  Alpine has apk, Arch has pacman, and a caller that assumed apt would fail on
  three of them with "command not found".
* **that an install is allowed.** Whether a package may be added is the person's
  decision and the caller asks them. This module answers "what would it cost"
  and then "do it", and nothing else.

A quote can be unknown. Saying "the download size is unknown" is honest; inventing
a number would be worse than no number, because the person is being asked to
decide on it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

#: A package name, not a flag and not a path. A name that starts with `-` is an
#: option to the package manager, and one with a slash is a file it would fetch
#: from somewhere the person never agreed to.
PACKAGE_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9+._:@-]{0,127}")

#: Enough for a real dependency, small enough to read in a prompt.
MAX_PACKAGES = 20


class PackageError(RuntimeError):
    """The sandbox cannot install this, and the reason is worth reading."""


@dataclass(frozen=True)
class Manager:
    kind: str
    binary: str
    install: tuple[str, ...]
    simulate: tuple[str, ...]
    refresh: tuple[str, ...] = ()
    #: Whether `install` needs a package-list refresh before it can quote.
    needs_refresh_for_quote: bool = False


MANAGERS: tuple[Manager, ...] = (
    Manager(
        kind="apt",
        binary="apt-get",
        install=("apt-get", "install", "-y", "--no-install-recommends"),
        simulate=("apt-get", "install", "--simulate", "-y", "--no-install-recommends"),
        refresh=("apt-get", "update", "-q"),
        needs_refresh_for_quote=True,
    ),
    Manager(
        kind="dnf",
        binary="dnf",
        install=("dnf", "install", "-y"),
        simulate=("dnf", "install", "--assumeno"),
    ),
    Manager(
        kind="microdnf",
        binary="microdnf",
        install=("microdnf", "install", "-y"),
        simulate=("microdnf", "install", "--assumeno"),
    ),
    Manager(
        kind="apk",
        binary="apk",
        install=("apk", "add", "--no-cache"),
        simulate=("apk", "add", "--simulate"),
    ),
    Manager(
        kind="pacman",
        binary="pacman",
        install=("pacman", "-S", "--noconfirm", "--needed"),
        simulate=("pacman", "-S", "--print"),
    ),
    Manager(
        kind="zypper",
        binary="zypper",
        install=("zypper", "--non-interactive", "install"),
        simulate=("zypper", "--non-interactive", "install", "--dry-run"),
    ),
)

#: The order the image is asked in. Only the first one present is used.
DETECT_SCRIPT = (
    "for candidate in "
    + " ".join(manager.binary for manager in MANAGERS)
    + "; do if command -v \"$candidate\" >/dev/null 2>&1; then echo \"$candidate\"; exit 0; fi; done; "
    "exit 1"
)

_SIZE = re.compile(r"([\d]+(?:[.,]\d+)?)\s*(B|kB|KB|MB|GB|KiB|MiB|GiB|K|M|G)\b")
_SIZE_PATTERNS = (
    # apt: "Need to get 12.3 kB of archives."
    re.compile(r"Need to get\s+([\d.,]+)\s*(B|kB|MB|GB|KiB|MiB|GiB)\b"),
    # dnf: "Total download size: 1.2 M"
    re.compile(r"Total download size:\s*([\d.,]+)\s*(B|k|M|G|KiB|MiB|GiB)"),
    # zypper: "Package download size: 1.2 MiB"
    re.compile(r"download size:\s*([\d.,]+)\s*(B|kB|MB|GB|KiB|MiB|GiB)"),
)


def validate_packages(packages: object) -> list[str]:
    """The packages a caller asked for, or a reason it cannot have them."""
    if isinstance(packages, str):
        packages = [packages]
    if not isinstance(packages, (list, tuple)):
        raise PackageError("packages must be a list of package names")
    cleaned: list[str] = []
    for entry in packages:
        name = str(entry or "").strip()
        if not name:
            continue
        if not PACKAGE_PATTERN.fullmatch(name):
            raise PackageError(
                f"{name!r} is not a package name: no flags, paths or shell characters"
            )
        if name not in cleaned:
            cleaned.append(name)
    if not cleaned:
        raise PackageError("at least one package is required")
    if len(cleaned) > MAX_PACKAGES:
        raise PackageError(f"at most {MAX_PACKAGES} packages at a time")
    return cleaned


def detect(run: Callable[..., object]) -> Manager | None:
    """The package manager this image actually has, or None."""
    result = run(["sh", "-c", DETECT_SCRIPT], user="root", timeout_seconds=30.0)
    binary = (getattr(result, "stdout", "") or "").strip().splitlines()
    found = binary[0].strip() if binary else ""
    for manager in MANAGERS:
        if manager.binary == found:
            return manager
    return None


def _to_bytes(amount: str, unit: str) -> int:
    value = float(amount.replace(",", "."))
    unit = unit.strip()
    scale = {
        "B": 1,
        "K": 1024, "k": 1024, "kB": 1000, "KB": 1000, "KiB": 1024,
        "M": 1024 ** 2, "MB": 1000 ** 2, "MiB": 1024 ** 2,
        "G": 1024 ** 3, "GB": 1000 ** 3, "GiB": 1024 ** 3,
    }.get(unit, 1)
    return int(value * scale)


def human_bytes(size: int | None) -> str:
    if size is None:
        return "unknown"
    if size < 1000:
        return f"{size} B"
    if size < 1000 * 1000:
        return f"{size / 1000:.0f} kB"
    if size < 1000 ** 3:
        return f"{size / 1000 ** 2:.1f} MB"
    return f"{size / 1000 ** 3:.1f} GB"


@dataclass(frozen=True)
class Quote:
    manager: Manager
    packages: tuple[str, ...]
    download_bytes: int | None = None
    note: str = ""
    plan: tuple[str, ...] = field(default=())

    def _count(self) -> str:
        return f"{len(self.packages)} package{'' if len(self.packages) == 1 else 's'}"

    def _facts(self) -> list[str]:
        parts = [
            f"Download: about {human_bytes(self.download_bytes)}"
            if self.download_bytes is not None
            else "Download size: unknown for this package manager",
        ]
        if self.plan:
            parts.append("Also pulled in: " + ", ".join(self.plan))
        parts.append("It installs inside the container only; your machine is not touched.")
        if self.note:
            parts.append(self.note)
        return parts

    def describe(self) -> str:
        """What was done, in one line, for the result the agent reads back."""
        head = f"{self._count()} in this chat's sandbox with {self.manager.kind}: " + ", ".join(self.packages)
        return ". ".join(part.rstrip(".") for part in [head, *self._facts()]) + "."

    def prompt(self) -> str:
        """The question a person is asked, in the shape the other cards use.

        The other permission prompts read "The agent wants to <do the thing>.
        <what it costs>. <question>?" with an imperative confirm label, and a
        second style in the same app makes the same kind of decision feel
        different when it is not.
        """
        head = (f"The agent wants to install {self._count()} in this chat's sandbox with "
                f"{self.manager.kind}: " + ", ".join(self.packages))
        question = "Install them?" if len(self.packages) > 1 else "Install it?"
        return ". ".join(part.rstrip(".") for part in [head, *self._facts(), question])


def _parse_size(text: str) -> int | None:
    for pattern in _SIZE_PATTERNS:
        match = pattern.search(text)
        if match:
            return _to_bytes(match.group(1), match.group(2))
    match = _SIZE.search(text)
    if match:
        return _to_bytes(match.group(1), match.group(2))
    return None


def _plan_from(text: str) -> tuple[str, ...]:
    """The packages an apt simulation says it would also install."""
    names: list[str] = []
    capture = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.endswith("will be installed:") or stripped.endswith("NEW packages will be installed:"):
            capture = True
            continue
        if capture:
            # The summary ends at a blank line, or at apt's own count line
            # ("0 upgraded, 3 newly installed, ..."), which starts with a digit.
            if not stripped or stripped[0].isdigit():
                capture = False
                continue
            names.extend(stripped.split())
    return tuple(dict.fromkeys(names))


def quote(manager: Manager, run: Callable[..., object], packages: list[str]) -> Quote:
    """Ask the package manager what an install would download, without doing it."""
    argv = [*manager.simulate, *packages]
    result = run(argv, user="root", timeout_seconds=180.0)
    text = f"{getattr(result, 'stdout', '')}\n{getattr(result, 'stderr', '')}"
    size = _parse_size(text)
    note = ""
    if size is None and manager.needs_refresh_for_quote and manager.refresh:
        # Debian images ship without package lists, so the first simulate cannot
        # answer. Refreshing the lists is a read of the archive, not an install.
        refresh = run(list(manager.refresh), user="root", timeout_seconds=180.0)
        if getattr(refresh, "exit_code", 1) == 0:
            result = run(argv, user="root", timeout_seconds=180.0)
            text = f"{getattr(result, 'stdout', '')}\n{getattr(result, 'stderr', '')}"
            size = _parse_size(text)
        else:
            note = ("the package lists could not be refreshed, so this sandbox may have no "
                    "network and the install could fail")
    elif size is None:
        detail = (getattr(result, "stderr", "") or getattr(result, "stdout", "") or "").strip()
        if detail:
            note = "the package manager said: " + detail.splitlines()[-1][:200]
    if getattr(result, "exit_code", 0) not in (0, 1) and size is None and not note:
        note = "the package manager could not plan this install"
    return Quote(manager=manager, packages=tuple(packages), download_bytes=size, note=note,
                 plan=_plan_from(text))


def install(manager: Manager, run: Callable[..., object], packages: list[str],
            *, timeout_seconds: float = 900.0) -> object:
    """Run the install as root inside the sandbox."""
    argv = [*manager.install, *packages]
    return run(argv, user="root", timeout_seconds=timeout_seconds)
