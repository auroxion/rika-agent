#!/usr/bin/env python3
"""The sandbox installer, checked without a container or a package archive.

What matters here is not that apt works: it is that the tool never assumes apt,
that a quote is parsed out of the manager's own words, that an install runs as
root inside the sandbox and nowhere else, and that a package name cannot smuggle
an option or a path into a root command.

    python3 src/bridge/tests/check_sandbox_install.py
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "external"))

from desktopbox import packages  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{(' — ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


def result(stdout: str = "", stderr: str = "", exit_code: int = 0) -> SimpleNamespace:
    return SimpleNamespace(stdout=stdout, stderr=stderr, exit_code=exit_code)


class FakeSandbox:
    """A container that answers like a package manager and remembers the calls."""

    def __init__(self, answers: dict[str, SimpleNamespace], which: str | None = "apt-get") -> None:
        self.answers = answers
        self.which = which
        self.calls: list[tuple[tuple[str, ...], str | None]] = []

    def __call__(self, argv, *, user=None, timeout_seconds=0.0):
        self.calls.append((tuple(argv), user))
        joined = " ".join(argv)
        for needle, answer in self.answers.items():
            if needle in joined:
                return answer
        if tuple(argv[:2]) == ("sh", "-c"):
            return result(stdout=f"{self.which}\n") if self.which else result(exit_code=1)
        return result(exit_code=0)


# --- detection -------------------------------------------------------------
for binary, kind in (("apt-get", "apt"), ("dnf", "dnf"), ("apk", "apk"),
                     ("pacman", "pacman"), ("zypper", "zypper")):
    sandbox = FakeSandbox({}, which=binary)
    found = packages.detect(sandbox)
    check(f"the image is asked, not assumed: {binary} -> {kind}",
          found is not None and found.kind == kind, str(found))
    check(f"detection runs as root inside the sandbox: {binary}",
          all(user == "root" for _argv, user in sandbox.calls))

none = FakeSandbox({}, which=None)
check("an image with no package manager says so", packages.detect(none) is None)

# --- quotes ----------------------------------------------------------------
apt = packages.MANAGERS[0]
sandbox = FakeSandbox({"install --simulate": result(
    stdout="The following NEW packages will be installed:\n  libpoppler126 libfontconfig1\n"
           "0 upgraded, 2 newly installed, 0 to remove.\n"
           "Need to get 12.3 kB of archives.\n")})
estimate = packages.quote(apt, sandbox, ["poppler-utils"])
check("an apt quote carries the download size", estimate.download_bytes == 12300, str(estimate.download_bytes))
check("an apt quote lists what comes with it",
      estimate.plan == ("libpoppler126", "libfontconfig1"), str(estimate.plan))
check("the prompt says where it installs", "inside the container only" in estimate.prompt(),
      estimate.prompt())
check("the prompt reads like the other permission cards",
      estimate.prompt().startswith("The agent wants to install") and estimate.prompt().endswith("?"),
      estimate.prompt())
check("a quote does not install", not any(" install -y " in " ".join(argv) for argv, _ in sandbox.calls),
      str(sandbox.calls))

dnf = next(manager for manager in packages.MANAGERS if manager.kind == "dnf")
dnf_quote = packages.quote(dnf, FakeSandbox({"install --assumeno": result(
    stdout="Total download size: 1.2 M\nOperation aborted.")}, which="dnf"), ["nano"])
check("a dnf quote carries the download size", dnf_quote.download_bytes == 1258291,
      str(dnf_quote.download_bytes))

apk = next(manager for manager in packages.MANAGERS if manager.kind == "apk")
apk_quote = packages.quote(apk, FakeSandbox({"add --simulate": result(stdout="(1/2) nano\n")},
                                            which="apk"), ["nano"])
check("an unknown size is unknown, not invented", apk_quote.download_bytes is None,
      str(apk_quote.download_bytes))
check("the prompt says the size is unknown", "unknown" in apk_quote.prompt(), apk_quote.prompt())

# Debian images ship without package lists, so the first simulate cannot answer.
refresh = FakeSandbox({"apt-get update": result(), "install --simulate": result(
    stderr="E: Unable to locate package poppler-utils")})
packages.quote(apt, refresh, ["poppler-utils"])
check("a missing package list is refreshed before the quote is given up on",
      any("apt-get update" in " ".join(argv) for argv, _ in refresh.calls), str(refresh.calls))

# --- install ---------------------------------------------------------------
sandbox = FakeSandbox({})
completed = packages.install(apt, sandbox, ["poppler-utils"])
argv, user = sandbox.calls[-1]
check("the install uses the detected manager", argv[:2] == ("apt-get", "install"), str(argv))
check("the install runs as root inside the sandbox", user == "root", str(user))
check("the install is non-interactive", "-y" in argv, str(argv))
check("the install names the packages", argv[-1] == "poppler-utils", str(argv))

# --- package names ---------------------------------------------------------
for bad in (["-o", "APT::Update::Pre-Invoke::=/bin/sh"], ["../../etc/shadow"], ["a;b"],
            ["pkg && rm -rf /"], ["$(id)"], [""], []):
    try:
        packages.validate_packages(bad)
        check(f"{bad!r} is refused as a package name", False, "it was accepted")
    except packages.PackageError:
        check(f"{bad!r} is refused as a package name", True)
check("duplicates collapse", packages.validate_packages(["nano", "nano"]) == ["nano"])
check("a plain name is accepted", packages.validate_packages(["poppler-utils"]) == ["poppler-utils"])
try:
    packages.validate_packages([f"pkg{index}" for index in range(packages.MAX_PACKAGES + 1)])
    check("too many packages is refused", False, "it was accepted")
except packages.PackageError:
    check("too many packages is refused", True)

# --- the bridge side -------------------------------------------------------
# The rule that matters most is not in this module: nothing installs without the
# person's answer. A handler that dropped the approval would still pass every
# check above, so the bridge is read here and the approval has to be there.
bridge = (Path(__file__).resolve().parents[1] / "aira_backend.py").read_text()
handler_start = bridge.find("def _install_in_sandbox(")
handler = (bridge[handler_start: bridge.find("def handler_sandbox_install(", handler_start)]
           if handler_start >= 0 else "")
check("the install handler exists", bool(handler))
check("the install handler asks the person first", "_wait_for_user_block(" in handler)
check("the install handler demands approval, not an answer", "require_approval=True" in handler)
check("a refusal is marked as a refusal", "ToolErrorCode.DENIED" in handler)
check("the refusal tells the agent not to work around it",
      "not do without it" in handler or "Do not ask again" in handler)
check("the sandbox_install tool is registered", '"sandbox_install": handler_sandbox_install,' in bridge)
# The comment that explains the old `sudo apt-get` line is allowed to name it;
# a command that would run it is not.
check("no install path needs sudo", "sudo apt-get update &&" not in bridge
      and '"sudo", ' not in bridge)

print()
if failures:
    print(f"{len(failures)} check(s) failed: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
