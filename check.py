#!/usr/bin/env python3
"""Run every suite in the tree with one command.

    python3 check.py             # unit, live, static and web checks
    python3 check.py --slow      # also the container suites, which boot a sandbox
    python3 check.py --only bot  # only suites whose name contains "bot"
    python3 check.py --list      # what would run, and what would be skipped
    python3 check.py --verbose   # stream each suite's output instead of the tail

The exit status is 1 when anything fails, so CI and a pre-push hook can gate on
it. A suite that cannot run on this machine is listed as skipped with the reason
it could not run, never dropped from the run: an absent line is how a suite
quietly stops being exercised.

Suites are discovered, not listed by hand, so a new `tests/` directory under
`src/micro/*`, `src/bridge` or `src/external/*` is picked up on its own.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent

#: Unix sockets a container engine may be listening on. The bridge also honours
#: AIRA_SANDBOX_SOCKET, so that wins when it is set.
ENGINE_SOCKETS = (
    "/run/kiri/docker.sock",
    "/var/run/docker.sock",
    "/run/podman/podman.sock",
)

#: Exit status a suite uses to say it could not run here rather than failing.
SKIP_EXIT = 77

#: Modules the live harness and the bridge need. Probed once, so a run under a
#: bare interpreter says which package is missing instead of failing a suite.
BRIDGE_MODULES = ("fastapi", "uvicorn", "websockets")


@dataclass
class Suite:
    name: str
    group: str
    argv: list[str]
    cwd: Path = ROOT
    skip: str = ""
    timeout: int = 900


@dataclass
class Result:
    suite: Suite
    status: str  # pass, fail, skip
    seconds: float
    output: str = ""
    note: str = ""


# --------------------------------------------------------------------------- #
# environment


def python_path() -> str:
    """The import path the packages in this tree expect.

    Every micro package keeps its code under `<package>/src`, and the bridge
    imports them directly, so the runner builds the path itself rather than
    asking the caller to export a PYTHONPATH first.
    """
    parts = [ROOT / "src"]
    parts += sorted((ROOT / "src" / "micro").glob("*/src"))
    parts += sorted((ROOT / "src" / "external").glob("*/src"))
    existing = os.environ.get("PYTHONPATH", "")
    if existing:
        parts += [Path(item) for item in existing.split(os.pathsep) if item]
    return os.pathsep.join(str(part) for part in parts)


def child_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = python_path()
    # Keep the checkout clean: a run must not leave __pycache__ directories that
    # then show up in `git status`.
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.setdefault("PYTHONUNBUFFERED", "1")
    return env


def missing_modules(interpreter: str, names: tuple[str, ...]) -> list[str]:
    """Which of `names` the given interpreter cannot import.

    Asked of the interpreter that will run the suite, not of this process: the
    runner is often started by a different Python than the venv the bridge needs.
    """
    import json

    probe = (
        "import importlib.util, json, sys\n"
        "print(json.dumps([n for n in sys.argv[1:] if importlib.util.find_spec(n) is None]))\n"
    )
    try:
        completed = subprocess.run(
            [interpreter, "-c", probe, *names], capture_output=True, text=True, timeout=120
        )
        return list(json.loads(completed.stdout or "[]"))
    except (OSError, subprocess.SubprocessError, ValueError):
        return list(names)


def engine_socket() -> str | None:
    override = os.environ.get("AIRA_SANDBOX_SOCKET")
    if override:
        return override if Path(override).exists() else None
    for candidate in ENGINE_SOCKETS:
        if Path(candidate).exists():
            return candidate
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        podman = Path(runtime) / "podman" / "podman.sock"
        if podman.exists():
            return str(podman)
    return None


def python_for_scripts() -> str:
    """The interpreter to run the live scripts with.

    A venv is the usual answer on a development box and the harness needs the
    bridge's dependencies, so prefer one when it is active or present.
    """
    candidate = os.environ.get("AIRA_PYTHON")
    if candidate and Path(candidate).exists():
        return candidate
    venv = Path(sys.prefix)
    if (venv / "bin" / "python").exists() and venv != Path(sys.base_prefix):
        return str(venv / "bin" / "python")
    for guess in (Path("/tmp/airaenv"), ROOT / ".venv", ROOT / "venv"):
        if (guess / "bin" / "python").exists():
            return str(guess / "bin" / "python")
    return sys.executable


# --------------------------------------------------------------------------- #
# planning


def pytest_dirs() -> list[Path]:
    """Every directory that holds `test_*.py`, wherever it lives under src/."""
    found: list[Path] = []
    for parent in (ROOT / "src" / "micro", ROOT / "src" / "bridge", ROOT / "src" / "external"):
        if not parent.is_dir():
            continue
        # A tests directory can sit directly under the parent (src/bridge/tests)
        # or inside a package (src/micro/<package>/tests). Both count.
        for directory in [parent / "tests", *sorted(parent.glob("*/tests"))]:
            if directory.is_dir() and any(directory.glob("test_*.py")):
                found.append(directory)
    return found


def plan(slow: bool) -> list[Suite]:
    suites: list[Suite] = []
    interpreter = python_for_scripts()

    # unit: every pytest directory, one suite each so a failure names its file
    pytest_gap = missing_modules(sys.executable, ("pytest",))
    pytest_skip = (
        f"pytest is not installed for {sys.executable} (pip install -r requirements-dev.txt)"
        if pytest_gap
        else ""
    )
    for directory in pytest_dirs():
        relative = directory.relative_to(ROOT)
        suites.append(
            Suite(
                name=f"unit:{relative.parent.name}",
                group="unit",
                argv=[sys.executable, "-m", "pytest", str(directory), "-q"],
                skip=pytest_skip,
                timeout=600,
            )
        )

    # live: scripts that drive a real bridge, socket and turn against local
    # fakes. The sandbox's live scripts need a container engine and are planned
    # with that group further down.
    live_scripts = sorted((ROOT / "src" / "bridge" / "tests").glob("live_*.py"))
    live_scripts += sorted((ROOT / "src" / "micro").glob("*/tests/live_*.py"))
    gap = missing_modules(interpreter, BRIDGE_MODULES)
    live_skip = (
        f"{interpreter} cannot import {', '.join(gap)} (pip install -r requirements.txt)" if gap else ""
    )
    for script in live_scripts:
        if not script.is_file():
            continue
        package = script.parent.parent.name
        if script.parent.parent.name == "bridge":
            name = "live:bridge-harness" if script.name == "live_bridge.py" else f"live:bridge-{script.stem.removeprefix('live_')}"
        else:
            name = f"live:{package}"
        suites.append(
            Suite(
                name=name,
                group="live",
                argv=[interpreter, str(script)],
                skip=live_skip,
                timeout=600,
            )
        )

    # static: cheap checks that prove a tool cannot quietly stop working
    static = ROOT / "src" / "bridge" / "tests" / "check_gui_channel.py"
    if static.is_file():
        suites.append(
            Suite(
                name="static:gui-channel",
                group="static",
                argv=[sys.executable, str(static)],
                timeout=300,
            )
        )
    host_clipboard = ROOT / "src" / "bridge" / "tests" / "check_host_clipboard.py"
    if host_clipboard.is_file():
        suites.append(
            Suite(
                name="static:host-clipboard",
                group="static",
                argv=[sys.executable, str(host_clipboard)],
                timeout=120,
            )
        )
    installer = ROOT / "src" / "bridge" / "tests" / "check_sandbox_install.py"
    if installer.is_file():
        suites.append(
            Suite(
                name="static:sandbox-install",
                group="static",
                argv=[sys.executable, str(installer)],
                timeout=120,
            )
        )
    page_input = ROOT / "src" / "external" / "desktopbox" / "tests" / "check_page_input.py"
    if page_input.is_file():
        suites.append(
            Suite(
                name="static:page-input",
                group="static",
                argv=[sys.executable, str(page_input)],
                timeout=120,
            )
        )
    shell = ROOT / "packaging" / "check_desktop_shell.py"
    if shell.is_file():
        dist = ROOT / "web" / "dist"
        suites.append(
            Suite(
                name="static:desktop-shell",
                group="static",
                argv=[sys.executable, str(shell)],
                skip="" if dist.is_dir() else "needs a built frontend: cd web && npm ci && npm run build",
                timeout=300,
            )
        )

    # web: the React client's own checks, when its dependencies are installed
    web = ROOT / "web"
    npm = shutil.which("npm")
    web_skip = ""
    if not (web / "package.json").is_file():
        web_skip = "no web/package.json"
    elif not (web / "node_modules").is_dir():
        web_skip = "web/node_modules is absent: cd web && npm ci"
    elif not npm:
        web_skip = "npm is not on PATH"
    if not web_skip:
        scripts = _npm_scripts(web / "package.json")
        # A typecheck against a half-installed tree reports the missing packages
        # as if the code were broken, so say the tree is stale instead.
        absent = _missing_packages(web)
        types_skip = (
            f"web/node_modules is missing {', '.join(absent)}: cd web && npm ci" if absent else ""
        )
        for script, label, skip in (
            ("typecheck", "types", types_skip),
            ("check:words", "words", ""),
            ("check:bridge", "bridge-writes", ""),
            ("check:type", "type-tokens", ""),
        ):
            if script in scripts:
                suites.append(
                    Suite(
                        name=f"web:{label}",
                        group="web",
                        argv=[npm, "run", "--silent", script],
                        cwd=web,
                        skip=skip,
                        timeout=900,
                    )
                )

    # sandbox: the container suites. They boot a sandbox, so they are opt-in and
    # they are skipped with a reason rather than omitted when no engine is here.
    socket = engine_socket()
    for script in sorted((ROOT / "src" / "external" / "desktopbox" / "tests").glob("live_*.py")):
        if socket and slow:
            skip = ""
        elif socket:
            skip = "boots a sandbox: pass --slow"
        else:
            skip = "no container engine socket (set AIRA_SANDBOX_SOCKET, or start kiri, podman or docker)"
        suites.append(
            Suite(
                name=f"sandbox:{script.stem.removeprefix('live_')}",
                group="sandbox",
                argv=[interpreter, str(script)],
                skip=skip,
                timeout=1800,
            )
        )

    # rust: the desktop shell crate, when a toolchain is present
    if (ROOT / "src-tauri" / "Cargo.toml").is_file():
        cargo = shutil.which("cargo")
        suites.append(
            Suite(
                name="rust:desktop-shell",
                group="rust",
                argv=[cargo or "cargo", "test", "--quiet"],
                cwd=ROOT / "src-tauri",
                skip="" if cargo else "no cargo toolchain on PATH",
                timeout=1800,
            )
        )

    return suites


def _missing_packages(web: Path) -> list[str]:
    """Declared dependencies that `web/node_modules` does not contain."""
    import json

    try:
        manifest = json.loads((web / "package.json").read_text())
    except (OSError, ValueError):
        return []
    declared = {**manifest.get("dependencies", {}), **manifest.get("devDependencies", {})}
    modules = web / "node_modules"
    return sorted(name for name in declared if not (modules / name).exists())


def _npm_scripts(package_json: Path) -> dict[str, str]:
    import json

    try:
        return dict(json.loads(package_json.read_text()).get("scripts") or {})
    except (OSError, ValueError):
        return {}


# --------------------------------------------------------------------------- #
# running


def run_suite(suite: Suite, env: dict[str, str], verbose: bool) -> Result:
    if suite.skip:
        return Result(suite, "skip", 0.0, note=suite.skip)
    started = time.monotonic()
    try:
        completed = subprocess.run(
            suite.argv,
            cwd=suite.cwd,
            env=env,
            text=True,
            capture_output=not verbose,
            timeout=suite.timeout,
        )
    except FileNotFoundError as error:
        return Result(suite, "fail", time.monotonic() - started, note=f"cannot run: {error}")
    except subprocess.TimeoutExpired:
        return Result(
            suite,
            "fail",
            time.monotonic() - started,
            note=f"timed out after {suite.timeout}s",
        )
    seconds = time.monotonic() - started
    if completed.returncode == SKIP_EXIT:
        reason = next(
            (
                line.removeprefix("SKIP:").strip()
                for line in (completed.stdout or "").splitlines()
                if line.startswith("SKIP:")
            ),
            "the suite reported that it could not run here",
        )
        return Result(suite, "skip", seconds, note=reason)
    if completed.returncode == 0:
        return Result(suite, "pass", seconds)
    body = "" if verbose else ((completed.stdout or "") + (completed.stderr or ""))
    return Result(suite, "fail", seconds, output=body, note=f"exit {completed.returncode}")


def tail(text: str, lines: int = 40) -> str:
    stripped = [line for line in text.rstrip().splitlines() if line.strip()]
    return "\n".join(stripped[-lines:])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check.py",
        description="Run every suite in the tree and report what ran, what was skipped and why.",
    )
    parser.add_argument("--slow", action="store_true", help="also run the container suites (boots a sandbox)")
    parser.add_argument("--only", action="append", default=[], metavar="TEXT", help="only suites whose name contains TEXT")
    parser.add_argument("--list", action="store_true", help="print the plan without running anything")
    parser.add_argument("--verbose", action="store_true", help="stream suite output instead of printing the tail on failure")
    options = parser.parse_args(argv)

    suites = plan(options.slow)
    if options.only:
        suites = [suite for suite in suites if any(needle in suite.name for needle in options.only)]
    if not suites:
        print("no suites matched", file=sys.stderr)
        return 1

    print(f"python  {python_for_scripts()}")
    print(f"path    {python_path()}")
    print()

    if options.list:
        for suite in suites:
            state = f"skip: {suite.skip}" if suite.skip else "run"
            print(f"  {suite.name:<28} {state}")
        return 0

    env = child_env()
    results: list[Result] = []
    width = max(len(suite.name) for suite in suites)
    for index, suite in enumerate(suites, start=1):
        result = run_suite(suite, env, options.verbose)
        results.append(result)
        label = f"[{index}/{len(suites)}] {suite.name:<{width}}"
        if result.status == "skip":
            print(f"{label}  skip  {result.note}")
        else:
            print(f"{label}  {result.status}  {result.seconds:5.1f}s  {result.note}")

    failures = [result for result in results if result.status == "fail"]
    if failures:
        print()
        print("failures")
        for result in failures:
            print()
            print(f"--- {result.suite.name} ({result.note})")
            print(f"    {' '.join(result.suite.argv)}")
            if result.output:
                print()
                print(_indent(tail(result.output)))

    passed = sum(1 for result in results if result.status == "pass")
    skipped = [result for result in results if result.status == "skip"]
    total_seconds = sum(result.seconds for result in results)
    print()
    if skipped:
        print(f"skipped {len(skipped)}")
        for result in skipped:
            print(f"  {result.suite.name:<{width}}  {result.note}")
        print()
    print(f"{passed} passed, {len(failures)} failed, {len(skipped)} skipped in {total_seconds:.1f}s")
    return 1 if failures else 0


def _indent(text: str) -> str:
    return "\n".join(f"    {line}" for line in text.splitlines())


if __name__ == "__main__":
    sys.exit(main())
