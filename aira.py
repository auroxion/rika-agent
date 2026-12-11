#!/usr/bin/env python3
"""Aira Desktop launcher — supports source, AppImage, portable and installed layouts."""
from __future__ import annotations

import argparse
import atexit
import fcntl
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

DATA_ROOT = Path(os.environ.get("AIRA_DATA_DIR", Path.home() / ".local/share/io.github.aira-desktop"))
PORT = int(os.environ.get("AIRA_PORT", "8765"))
WEB_PORT = int(os.environ.get("AIRA_WEB_PORT", "5173"))
BACKEND_LOG = DATA_ROOT / "logs" / "bridge.log"
_VERSION_FILE = Path(__file__).resolve().parent / "VERSION"

_HERE = Path(__file__).resolve()

def _first_existing(paths: list[Path]) -> Path | None:
    for p in paths:
        if p and p.is_file():
            return p
    return None

def _first_existing_dir(paths: list[Path]) -> Path | None:
    for p in paths:
        if p and p.is_dir():
            return p
    return None

def _resolve_bridge() -> Path | None:
    candidates: list[Path] = []
    if env := os.environ.get("AIRA_SHARE_DIR"):
        candidates += [Path(env) / "bridge" / "aira_backend.py", Path(env) / "backend" / "aira_backend.py"]
    if appdir := os.environ.get("APPDIR"):
        candidates += [
            Path(appdir) / "usr" / "share" / "aira-desktop" / "bridge" / "aira_backend.py",
            Path(appdir) / "usr" / "share" / "aira-desktop" / "backend" / "aira_backend.py",
        ]
    # source layout: aira.py at <root>/aira/aira.py -> <root>/aira/src/bridge
    candidates += [
        _HERE.parent / "src" / "bridge" / "aira_backend.py",
        _HERE.parent.parent / "aira" / "src" / "bridge" / "aira_backend.py",
        _HERE.parent / "bridge" / "aira_backend.py",
        Path.cwd() / "aira" / "src" / "bridge" / "aira_backend.py",
        Path.cwd() / "src" / "bridge" / "aira_backend.py",
    ]
    # installed / portable extracted
    candidates += [
        Path("/usr/share/aira-desktop/bridge/aira_backend.py"),
        Path("/usr/share/aira-desktop/backend/aira_backend.py"),
        (
            Path(sys.argv[0]).resolve().parent / "bridge" / "aira_backend.py"
            if sys.argv[0]
            else Path("/usr/share/aira-desktop/bridge/aira_backend.py")
        ),
        _HERE.parent.parent / "usr" / "share" / "aira-desktop" / "bridge" / "aira_backend.py",
        _HERE.parent.parent / "usr" / "share" / "aira-desktop" / "backend" / "aira_backend.py",
    ]
    return _first_existing(candidates)

def _resolve_gtk() -> Path | None:
    candidates: list[Path] = []
    if env := os.environ.get("AIRA_SHARE_DIR"):
        candidates += [Path(env) / "gtk" / "run_aira_gtk.py"]
    if appdir := os.environ.get("APPDIR"):
        candidates += [Path(appdir) / "usr" / "share" / "aira-desktop" / "gtk" / "run_aira_gtk.py"]
    candidates += [
        _HERE.parent / "src" / "gtk" / "run_aira_gtk.py",
        _HERE.parent.parent / "aira" / "src" / "gtk" / "run_aira_gtk.py",
        _HERE.parent / "gtk" / "run_aira_gtk.py",
        Path.cwd() / "aira" / "src" / "gtk" / "run_aira_gtk.py",
        Path.cwd() / "src" / "gtk" / "run_aira_gtk.py",
        _HERE.parent.parent / "usr" / "share" / "aira-desktop" / "gtk" / "run_aira_gtk.py",
    ]
    candidates += [
        Path("/usr/share/aira-desktop/gtk/run_aira_gtk.py"),
        (
            Path(sys.argv[0]).resolve().parent / "gtk" / "run_aira_gtk.py"
            if sys.argv[0]
            else Path("/usr/share/aira-desktop/gtk/run_aira_gtk.py")
        ),
    ]
    return _first_existing(candidates)

def _resolve_micro_dirs(bridge_path: Path | None, gtk_path: Path | None) -> list[Path]:
    dirs: list[Path] = []
    # source: aira/src/micro
    micro_roots = [
        _HERE.parent / "src" / "micro",
        _HERE.parent.parent / "aira" / "src" / "micro",
        Path.cwd() / "aira" / "src" / "micro",
    ]
    for base in micro_roots:
        if base.is_dir():
            dirs.append(base)
            break
    # installed/portable
    packaged_micro = None
    if os.environ.get("APPDIR"):
        packaged_micro = Path(os.environ["APPDIR"]) / "usr" / "share" / "aira-desktop" / "micro"
    for p in [Path("/usr/share/aira-desktop/micro"), packaged_micro]:
        if p and p.is_dir():
            dirs.append(p)
    # also try relative to bridge/gtk share
    for cand in [bridge_path, gtk_path]:
        if cand:
            share = cand.parent.parent if cand.parent.name in {"bridge","backend","gtk"} else cand.parent
            micro = share / "micro"
            if micro.is_dir() and micro not in dirs:
                dirs.append(micro)
    return dirs

def _resolve_sandbox() -> list[Path]:
    """Directories that make ``import desktopbox`` work.

    The sandbox package lives in the tree at src/external/desktopbox, so the
    directory to put on sys.path is its parent.
    """
    candidates: list[Path] = []
    for p in [
        _HERE.parent / "src" / "external",
        _HERE.parent.parent / "aira" / "src" / "external",
        Path.cwd() / "aira" / "src" / "external",
        Path.cwd() / "src" / "external",
    ]:
        if p.is_dir() and (p / "desktopbox").is_dir():
            candidates.append(p)
            break
    shares = [Path("/usr/share/aira-desktop")]
    if os.environ.get("APPDIR"):
        shares.insert(0, Path(os.environ["APPDIR"]) / "usr" / "share" / "aira-desktop")
    shares.append(_HERE.parent.parent / "usr" / "share" / "aira-desktop")
    # The AppImage and the Arch package place the package differently: backend/
    # for the AppImage bundle, external/ for /usr/share installs.
    for share in shares:
        for p in (share / "backend", share / "external"):
            if p.is_dir() and (p / "desktopbox").is_dir() and p not in candidates:
                candidates.append(p)
    return candidates

_BRIDGE_FILE = _resolve_bridge()
_GTK_FILE = _resolve_gtk()

if _BRIDGE_FILE:
    BRIDGE_DIR = _BRIDGE_FILE.parent
else:
    BRIDGE_DIR = Path(os.environ.get("AIRA_SHARE_DIR", "/usr/share/aira-desktop")) / "bridge"
if _GTK_FILE:
    GTK_DIR = _GTK_FILE.parent
else:
    GTK_DIR = Path(os.environ.get("AIRA_SHARE_DIR", "/usr/share/aira-desktop")) / "gtk"

_MICRO_DIRS = _resolve_micro_dirs(_BRIDGE_FILE, _GTK_FILE)
_SANDBOX_DIRS = _resolve_sandbox()

def build_python_path() -> str:
    entries: list[str] = []
    if BRIDGE_DIR.is_dir():
        entries.append(str(BRIDGE_DIR))
    if GTK_DIR.is_dir():
        entries.append(str(GTK_DIR))
        # also parent of gtk (aira_gtk package parent)
        if (GTK_DIR / "aira_gtk").is_dir():
            # GTK_DIR itself contains aira_gtk and run_aira_gtk imports aira_gtk,
            # so GTK_DIR belongs on the path as-is.
            pass
    for d in _SANDBOX_DIRS:
        if str(d) not in entries:
            entries.append(str(d))
    for micro_base in _MICRO_DIRS:
        if micro_base.is_dir():
            entries.append(str(micro_base))
            for p in sorted(micro_base.iterdir()):
                if (p / "src").is_dir():
                    s = str(p / "src")
                    if s not in entries:
                        entries.append(s)
    existing = os.environ.get("PYTHONPATH", "")
    return ":".join([*entries, existing]) if existing else ":".join(entries)


def _sandbox_report() -> dict[str, object]:
    """Readiness of the container sandbox: a socket that answers, an image, a start."""
    override = os.environ.get("AIRA_SANDBOX_SOCKET")
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    candidates: list[str] = []
    if override:
        candidates.append(override)
    candidates.append("/run/kiri/docker.sock")
    if runtime_dir:
        candidates.append(str(Path(runtime_dir) / "podman" / "podman.sock"))
    candidates.extend(["/run/podman/podman.sock", "/var/run/docker.sock"])

    image = os.environ.get("AIRA_SANDBOX_IMAGE", "aira/desktop:latest")
    report: dict[str, object] = {
        "image": image, "socket": None, "runtime": None,
        "image_present": False, "start_ok": None, "detail": "",
    }

    for entry in _SANDBOX_DIRS:
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))
    try:
        from desktopbox.engine import DockerEngine  # noqa: PLC0415 - optional at runtime
    except Exception as error:  # pragma: no cover - reported, not raised
        report["detail"] = f"desktopbox could not be imported: {error}"
        return report

    engine = None
    notes: list[str] = []
    for candidate in candidates:
        if not Path(candidate).exists():
            continue
        client = DockerEngine(candidate, timeout=10.0)
        try:
            version = client.version()
        except Exception as error:
            notes.append(f"{candidate}: {error}")
            continue
        report["socket"] = candidate
        report["runtime"] = f"kiri {version['KiriVersion']}" if version.get("KiriVersion") else str(version.get("Version"))
        engine = client
        break
    if engine is None:
        report["detail"] = "; ".join(notes) or "no container engine socket answered"
        return report

    try:
        report["image_present"] = engine.image_present(image)
    except Exception as error:
        report["detail"] = str(error)
        return report
    if not report["image_present"]:
        report["detail"] = f"image {image} is not present on {report['runtime']}"
        return report

    # A real start, bounded: one short-lived container from the sandbox image.
    probe = "aira-doctor-probe"
    try:
        engine.call("DELETE", f"/containers/{probe}?force=true")
    except Exception:
        pass
    try:
        engine.call("POST", f"/containers/create?name={probe}", body={
            "Image": image,
            "Entrypoint": ["/bin/sh", "-c", "exit 0"],
            "HostConfig": {"NetworkMode": "none", "AutoRemove": True},
        })
        engine.start(probe)
        report["start_ok"] = True
        report["detail"] = "container started from the sandbox image"
    except Exception as error:
        report["start_ok"] = False
        report["detail"] = str(error)
    finally:
        try:
            engine.call("DELETE", f"/containers/{probe}?force=true")
        except Exception:
            pass
    return report


def health_ready() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1.5) as response:
            return response.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False



def _ensure_private_data_root() -> None:
    """Create the application data root as an owner-only directory."""
    if DATA_ROOT.is_symlink():
        raise SystemExit("aira: refusing a symbolic-link application data directory")
    DATA_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        metadata = DATA_ROOT.stat(follow_symlinks=False)
    except OSError as error:
        raise SystemExit("aira: could not inspect the application data directory") from error
    if not stat.S_ISDIR(metadata.st_mode) or (hasattr(os, "getuid") and metadata.st_uid != os.getuid()):
        raise SystemExit("aira: application data directory must be owned by the current user")
    os.chmod(DATA_ROOT, 0o700, follow_symlinks=False)


def _stop_process(process: subprocess.Popen | None, *, timeout: float = 3.0) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            pass


def start_backend(env: dict[str, str]) -> subprocess.Popen:
    _ensure_private_data_root()
    BACKEND_LOG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(BACKEND_LOG.parent, 0o700, follow_symlinks=False)
    with BACKEND_LOG.open("ab") as log_handle:
        # Popen duplicates the file descriptor in the child; the parent closes
        # its copy immediately on both success and failure paths.
        process = subprocess.Popen(
            [sys.executable, "-m", "aira_backend"],
            env=env,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    for _ in range(120):
        if health_ready():
            return process
        if process.poll() is not None:
            tail = BACKEND_LOG.read_text(errors="replace")[-2000:]
            sys.stderr.write(tail)
            raise SystemExit("aira: the local bridge stopped during startup")
        time.sleep(0.25)
    _stop_process(process)
    tail = BACKEND_LOG.read_text(errors="replace")[-2000:]
    sys.stderr.write(tail)
    raise SystemExit("aira: the local bridge did not become healthy")


def _gtk_runtime_available() -> tuple[bool, str]:
    """Check the optional GTK runtime without importing it into the launcher."""
    if not _GTK_FILE or not _GTK_FILE.is_file():
        return False, "GTK frontend files are not installed"
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "import gi; gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1'); from gi.repository import Gtk, Adw",
        ],
        capture_output=True,
        text=True,
        timeout=8,
        check=False,
    )
    if probe.returncode:
        detail = (probe.stderr or probe.stdout).strip().splitlines()
        return False, detail[-1] if detail else "GTK Python bindings are unavailable"
    return True, "GTK 4 and libadwaita are available"


def _wait_for_backend(env: dict[str, str], *, debug: bool = False) -> int:
    """Run the bridge without requiring any graphical toolkit."""
    if health_ready():
        raise SystemExit("aira: backend is already responding; refusing to start a duplicate instance")
    backend = start_backend(env)
    print(f"aira: backend ready at http://127.0.0.1:{PORT}", file=sys.stderr)

    def shutdown(signum=None, frame=None):
        _stop_process(backend)
        raise SystemExit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    try:
        return backend.wait()
    finally:
        _stop_process(backend)


def _wait_for_existing_backend() -> int:
    """Keep the launcher attached to an already-running backend in headless mode."""
    print(f"aira: backend already running at http://127.0.0.1:{PORT}; press Ctrl-C to detach", file=sys.stderr)

    def detach(signum=None, frame=None):
        raise SystemExit(0)

    signal.signal(signal.SIGINT, detach)
    signal.signal(signal.SIGTERM, detach)
    while health_ready():
        time.sleep(0.5)
    return 0


def _build_runtime_env(debug: bool = False) -> dict[str, str]:
    env = dict(os.environ)
    env["AIRA_PORT"] = str(PORT)
    env["AIRA_DATA_DIR"] = str(DATA_ROOT)
    env["PYTHONPATH"] = build_python_path()
    if debug:
        env["AIRA_DEBUG"] = "1"
    return env


def _require_bridge() -> None:
    if _BRIDGE_FILE and _BRIDGE_FILE.is_file():
        return
    raise SystemExit(
        "aira: backend files not found. Install the Aira backend or run this launcher from the source tree."
    )


def _launch_gtk(env: dict[str, str], forward: list[str]) -> int:
    available, reason = _gtk_runtime_available()
    if not available:
        raise SystemExit(f"aira: GTK frontend is optional but unavailable ({reason}). Use `aira backend` to run the service.")
    assert _GTK_FILE is not None
    process = subprocess.Popen([sys.executable, str(_GTK_FILE), *forward], env=env, start_new_session=True)
    try:
        return process.wait()
    finally:
        _stop_process(process)



def _launch_web(env: dict[str, str], *, open_browser: bool = True) -> int:
    """Run the React/Vite development UI alongside the local bridge."""
    root = _HERE.parent
    web_root = root / "web"
    npm = shutil.which("npm")
    if not npm:
        raise SystemExit("aira: npm was not found; install Node.js/npm before running `aira --web`.")
    if not (web_root / "node_modules").is_dir():
        raise SystemExit("aira: Web UI dependencies are missing; run `uv run aira.py init` (or `uv run aira.py init --skip-gtk-runtime --skip-wheels --skip-appimagetool`) first.")
    if health_ready():
        backend = None
    else:
        _require_bridge()
        backend = start_backend(env)

    web_log = DATA_ROOT / "logs" / "web.log"
    web_log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(web_log.parent, 0o700, follow_symlinks=False)
    with web_log.open("ab") as log_handle:
        frontend = subprocess.Popen(
            [npm, "run", "dev", "--", "--host", "127.0.0.1", "--port", str(WEB_PORT), "--strictPort"],
            cwd=web_root, env=env, stdout=log_handle, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, start_new_session=True,
        )

    url = f"http://127.0.0.1:{WEB_PORT}/"
    try:
        for _ in range(80):
            if frontend.poll() is not None:
                tail = web_log.read_text(errors="replace")[-3000:]
                sys.stderr.write(tail)
                raise SystemExit("aira: the Web UI development server stopped during startup")
            try:
                with urllib.request.urlopen(url, timeout=0.5) as response:
                    if response.status < 500:
                        break
            except (urllib.error.URLError, TimeoutError, OSError):
                pass
            time.sleep(0.25)
        else:
            raise SystemExit(f"aira: Web UI did not become ready at {url}; see {web_log}")

        print(f"aira: Web UI ready at {url}", file=sys.stderr)
        print(f"aira: local bridge at http://127.0.0.1:{PORT}", file=sys.stderr)
        if open_browser:
            webbrowser.open(url)

        def shutdown(signum=None, frame=None):
            _stop_process(frontend)
            _stop_process(backend)
            raise SystemExit(0)

        signal.signal(signal.SIGINT, shutdown)
        signal.signal(signal.SIGTERM, shutdown)
        return frontend.wait()
    finally:
        _stop_process(frontend)
        _stop_process(backend)


def _run_build_step(
    label: str, command: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None
) -> None:
    print(f"\n==> {label}", flush=True)
    try:
        subprocess.run(command, cwd=cwd or _HERE.parent, env=env, check=True)
    except FileNotFoundError as error:
        raise SystemExit(f"aira init: required executable not found: {command[0]}") from error
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"aira init: {label} failed with exit status {error.returncode}") from error


def _initialize_repository(args: argparse.Namespace) -> int:
    """Prepare a reproducible source checkout using uv and the locked web toolchain."""
    root = _HERE.parent
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit(
            "aira init: uv is required. Install uv from https://docs.astral.sh/uv/getting-started/installation/ "
            "and rerun `uv run aira.py init`."
        )

    python = Path(args.python).expanduser() if args.python else root / ".venv" / "bin" / "python"
    if not args.skip_dev:
        if not python.exists():
            _run_build_step(
                "Create the project virtual environment with uv",
                [uv, "venv", "--python", sys.executable, str(root / ".venv")],
            )
        _run_build_step(
            "Install backend and development dependencies with uv",
            [uv, "pip", "install", "--python", str(python), "-r", str(root / "requirements-dev.txt")],
        )
    else:
        python = Path(args.python).expanduser() if args.python else Path(sys.executable)

    if not args.skip_web:
        web_root = root / "web"
        if not shutil.which("node") or not shutil.which("npm"):
            raise SystemExit("aira init: Node.js 20+ and npm are required to initialize the Web UI.")
        if not (web_root / "package-lock.json").is_file():
            raise SystemExit("aira init: web/package-lock.json is missing; refusing a non-reproducible frontend install.")
        _run_build_step("Install locked React/Vite frontend dependencies", [shutil.which("npm") or "npm", "ci"], cwd=web_root)
    else:
        print("\n==> Skipping Web UI dependencies")

    if not args.skip_wheels:
        wheel_env = os.environ.copy()
        wheel_env["PYTHON"] = str(python)
        wheel_env["UV"] = uv
        print("\n==> Build the offline runtime wheelhouse with uv", flush=True)
        try:
            subprocess.run(["bash", str(root / "packaging" / "prepare-wheelhouse.sh")], cwd=root, env=wheel_env, check=True)
        except subprocess.CalledProcessError as error:
            raise SystemExit(f"aira init: wheelhouse preparation failed with exit status {error.returncode}") from error

    if not args.skip_gtk_runtime:
        # Meson is a Python package, not necessarily a system executable. Keep
        # the GTK build toolchain inside Aira's uv-managed environment and put
        # its bin directory first so the runtime script cannot pick up an old
        # host Meson installation.
        build_python = root / ".venv" / "bin" / "python"
        if not build_python.is_file():
            _run_build_step(
                "Create the GTK build-tools environment with uv",
                [uv, "venv", "--python", sys.executable, str(root / ".venv")],
            )
        _run_build_step(
            "Install Meson into the uv environment",
            [uv, "pip", "install", "--python", str(build_python), "meson>=1.5,<2"],
        )
        gtk_env = os.environ.copy()
        gtk_env["PATH"] = str(root / ".venv" / "bin") + os.pathsep + gtk_env.get("PATH", "")
        gtk_env["PYTHON"] = str(build_python)
        gtk_env["UV"] = uv
        _run_build_step(
            "Build the pinned GTK runtime",
            ["bash", str(root / "packaging" / "build-gtk-runtime.sh")],
            cwd=root,
            env=gtk_env,
        )

    if not args.skip_appimagetool:
        tool = root / "build" / "deps" / "appimagetool-x86_64.AppImage"
        if not tool.is_file():
            tool.parent.mkdir(parents=True, exist_ok=True)
            _run_build_step("Download AppImage packaging dependency", [
                "curl", "--fail", "--location", "--retry", "3",
                "https://github.com/AppImage/AppImageKit/releases/download/continuous/appimagetool-x86_64.AppImage",
                "-o", str(tool),
            ], cwd=root)
            tool.chmod(0o755)
        else:
            print(f"\n==> AppImage dependency already prepared: {tool}")

    print("\nAira development environment is prepared.")
    print("Run tests with: uv run --no-sync python -m pytest")
    print("Run the Web UI with: uv run --no-sync python aira.py --web")
    print("Build the AppImage with: uv run --no-sync python aira.py build-appimage --version " + (args.version or "$(cat VERSION)"))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="aira",
        description="Aira — local-first agentic workbench",
        epilog="Commands: run (default), web, backend, gtk, init, build-appimage, status, logs, doctor, version, paths. GTK is optional; web runs the React/Vite development UI.",
    )
    # Read the version the package and VERSION file already agree on. A
    # hardcoded string here drifts: it said 0.1 while the package was 0.2.0.
    parser.add_argument(
        "--version",
        action="version",
        version="Aira Desktop " + (_VERSION_FILE.read_text(encoding="utf-8").strip() if _VERSION_FILE.is_file() else "unknown"),
    )
    parser.add_argument("--init", action="store_true", help="prepare the repository for development, testing, and AppImage builds")
    parser.add_argument("--web", action="store_true", help="start the backend and React Web UI (alias for the web command)")
    sub = parser.add_subparsers(dest="command")

    run_parser = sub.add_parser("run", help="start the backend and open GTK when available")
    run_parser.add_argument("--debug", action="store_true", help="enable redacted diagnostics")
    run_parser.add_argument("--demo", action="store_true", help="run the GTK frontend in in-memory demo mode")
    run_parser.add_argument("--reset", action="store_true", help="clear local app data before starting (app must be closed)")

    backend_parser = sub.add_parser("backend", help="run the local API backend without a graphical frontend")
    backend_parser.add_argument("--debug", action="store_true", help="enable redacted diagnostics")

    gtk_parser = sub.add_parser("gtk", help="open the optional GTK frontend")
    gtk_parser.add_argument("--debug", action="store_true", help="enable redacted diagnostics")
    gtk_parser.add_argument("--demo", action="store_true", help="use in-memory demo state")

    web_parser = sub.add_parser("web", help="start the local bridge and React/Vite Web UI")
    web_parser.add_argument("--debug", action="store_true", help="enable redacted diagnostics")
    web_parser.add_argument("--no-open", action="store_true", help="do not open a browser automatically")

    init_parser = sub.add_parser("init", help="prepare development tools, GTK runtime, wheels, and AppImage builder")
    init_parser.add_argument("--python", help="Python interpreter for dependency preparation (default: .venv/bin/python)")
    init_parser.add_argument("--version", help="version to display in the suggested AppImage build command")
    init_parser.add_argument("--skip-dev", action="store_true", help="do not create .venv or install requirements-dev.txt")
    init_parser.add_argument("--skip-web", action="store_true", help="do not install locked web/ dependencies with npm ci")
    init_parser.add_argument("--skip-wheels", action="store_true", help="do not build the offline runtime wheelhouse")
    init_parser.add_argument("--skip-gtk-runtime", action="store_true", help="do not build the pinned GTK runtime")
    init_parser.add_argument("--skip-appimagetool", action="store_true", help="do not download appimagetool")

    build_parser = sub.add_parser("build-appimage", help="prepare missing dependencies and build the GTK AppImage")
    build_parser.add_argument("--version", required=True, help="semantic release version, e.g. 0.2.1")

    sub.add_parser("status", help="show whether the local backend is responding")
    logs_parser = sub.add_parser("logs", help="show recent backend log output")
    logs_parser.add_argument("-n", "--lines", type=int, default=60, help="number of lines to show (default: 60)")
    logs_parser.add_argument("-f", "--follow", action="store_true", help="continue printing new log lines")
    doctor_parser = sub.add_parser("doctor", help="check the installation and optional runtime dependencies")
    doctor_parser.add_argument("--json", action="store_true", help="emit machine-readable diagnostics")
    sub.add_parser("version", help="show the installed Aira version and Python runtime")
    sub.add_parser("paths", help="show resolved application paths")

    # Preserve the original no-subcommand invocation as `run`, including legacy flags.
    argv = sys.argv[1:]
    known_commands = {"run", "web", "backend", "gtk", "init", "build-appimage", "status", "logs", "doctor", "version", "paths"}
    if "--init" in argv:
        argv = ["init", *[item for item in argv if item != "--init"]]
    elif "--web" in argv:
        argv = ["web", *[item for item in argv if item != "--web"]]
    if not argv or argv[0] not in known_commands and argv[0] not in {"-h", "--help", "--version"}:
        argv = ["run", *argv]
    args = parser.parse_args(argv)
    command = args.command or "run"
    if command == "init":
        return _initialize_repository(args)
    if command == "build-appimage":
        version = args.version.strip()
        import re
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z.-]+)?", version):
            parser.error("--version must be semantic versioning, e.g. 0.2.1")
        env = os.environ.copy()
        env["AIRA_VERSION"] = version
        subprocess.run(["bash", str(_HERE.parent / "packaging" / "build-appimage.sh")], cwd=_HERE.parent, env=env, check=True)
        return 0

    if command == "status":
        if health_ready():
            print(f"Aira backend: running (http://127.0.0.1:{PORT}/health)")
            return 0
        print(f"Aira backend: not responding on 127.0.0.1:{PORT}")
        return 1

    if command == "logs":
        if args.lines < 1:
            parser.error("--lines must be greater than zero")
        if not BACKEND_LOG.is_file():
            print(f"No backend log exists yet: {BACKEND_LOG}")
            return 0
        try:
            with BACKEND_LOG.open("r", encoding="utf-8", errors="replace") as handle:
                lines = handle.read().splitlines()
                print("\n".join(lines[-args.lines:]), flush=True)
                if args.follow:
                    handle.seek(0, os.SEEK_END)
                    while True:
                        line = handle.readline()
                        if line:
                            print(line, end="", flush=True)
                        else:
                            time.sleep(0.25)
        except KeyboardInterrupt:
            return 0
        return 0

    if command == "version":
        version = _VERSION_FILE.read_text(encoding="utf-8").strip() if _VERSION_FILE.is_file() else "unknown"
        print(f"Aira {version} | Python {sys.version.split()[0]} | {sys.executable}")
        return 0

    if command == "paths":
        paths = {
            "launcher": str(_HERE),
            "version_file": str(_VERSION_FILE),
            "backend": str(_BRIDGE_FILE) if _BRIDGE_FILE else None,
            "gtk_frontend": str(_GTK_FILE) if _GTK_FILE else None,
            "data_directory": str(DATA_ROOT),
            "backend_log": str(BACKEND_LOG),
            "sandbox_python_paths": [str(path) for path in _SANDBOX_DIRS],
            "micro_python_paths": [str(path) for path in _MICRO_DIRS],
        }
        print(json.dumps(paths, indent=2))
        return 0

    if command == "doctor":
        gtk_ok, gtk_reason = _gtk_runtime_available()
        checks = {
            "python": {"version": sys.version.split()[0], "executable": sys.executable},
            "backend_files": {"ok": bool(_BRIDGE_FILE and _BRIDGE_FILE.is_file()), "path": str(_BRIDGE_FILE) if _BRIDGE_FILE else None},
            "gtk_optional": {"ok": gtk_ok, "reason": gtk_reason},
            "data_directory": {"path": str(DATA_ROOT), "exists": DATA_ROOT.is_dir()},
            "backend": {"ok": health_ready(), "url": f"http://127.0.0.1:{PORT}"},
            "sandbox": _sandbox_report(),
        }
        if args.json:
            print(json.dumps(checks, indent=2))
        else:
            print(f"Python: {checks['python']['version']} ({sys.executable})")
            print(f"Backend files: {'found' if checks['backend_files']['ok'] else 'missing'}")
            print(f"GTK frontend: {'available' if gtk_ok else 'optional / unavailable'} ({gtk_reason})")
            print(f"Data directory: {DATA_ROOT}")
            print(f"Backend: {'responding' if checks['backend']['ok'] else 'not running'}")
            sandbox = checks["sandbox"]
            if sandbox["runtime"]:
                print(f"Sandbox runtime: {sandbox['runtime']} at {sandbox['socket']}")
                print(f"Sandbox image: {sandbox['image']} "
                      f"({'present' if sandbox['image_present'] else 'missing'})")
                print(f"Sandbox start: {'ok' if sandbox['start_ok'] else 'failed'}"
                      + (f" ({sandbox['detail']})" if sandbox["detail"] else ""))
            else:
                print(f"Sandbox runtime: none ({sandbox['detail']})")
        return 0 if checks["backend_files"]["ok"] else 1

    debug = bool(getattr(args, "debug", False))
    demo = bool(getattr(args, "demo", False))
    reset = bool(getattr(args, "reset", False))
    if reset and demo:
        raise SystemExit("aira: --reset has no meaning in --demo mode; demo state lives in memory only")
    if reset:
        if health_ready():
            raise SystemExit("aira: --reset requires Aira to be closed")
        shutil.rmtree(DATA_ROOT, ignore_errors=True)
        print(f"aira: cleared local application data at {DATA_ROOT}", file=sys.stderr)

    # Serialize launcher-owned backend starts. O_NOFOLLOW and strict metadata
    # checks prevent a pre-created symlink or permissive lock file being trusted.
    if command in {"run", "backend", "gtk"} and not health_ready():
        _ensure_private_data_root()
        lock_path = DATA_ROOT / "launcher.lock"
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        lock_info = os.fstat(lock_fd)
        if (
            not stat.S_ISREG(lock_info.st_mode)
            or lock_info.st_uid != os.getuid()
            or stat.S_IMODE(lock_info.st_mode) != 0o600
        ):
            os.close(lock_fd)
            raise SystemExit("aira: launcher lock file has unsafe ownership or permissions")
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            os.close(lock_fd)
            raise SystemExit("aira: another launcher instance is starting the backend") from error
        atexit.register(os.close, lock_fd)

    env = _build_runtime_env(debug)
    if demo:
        env["AIRA_DEMO"] = "1"
    if command == "backend":
        _require_bridge()
        return _wait_for_backend(env, debug=debug)
    if command == "web":
        _require_bridge()
        _ensure_private_data_root()
        return _launch_web(env, open_browser=not args.no_open)
    if command == "gtk":
        if demo:
            env["AIRA_DEMO"] = "1"
            return _launch_gtk(env, ["--demo", *( ["--debug"] if debug else [])])
        _require_bridge()
        _ensure_private_data_root()
        backend = None
        if not health_ready():
            backend = start_backend(env)
        try:
            return _launch_gtk(env, ["--debug"] if debug else [])
        finally:
            _stop_process(backend)

    # `run`: retain the traditional desktop behavior, but a missing GTK stack
    # degrades to a usable backend-only process rather than aborting startup.
    if demo:
        return _launch_gtk(env, ["--demo", *( ["--debug"] if debug else [])])
    _require_bridge()
    _ensure_private_data_root()
    gtk_ok, gtk_reason = _gtk_runtime_available()
    if health_ready():
        if not gtk_ok:
            return _wait_for_existing_backend()
        return _launch_gtk(env, ["--debug"] if debug else [])
    if not gtk_ok:
        print(f"aira: GTK unavailable ({gtk_reason}); starting backend-only mode", file=sys.stderr)
        return _wait_for_backend(env, debug=debug)
    backend = start_backend(env)
    try:
        return _launch_gtk(env, ["--debug"] if debug else [])
    finally:
        _stop_process(backend)


if __name__ == "__main__":
    raise SystemExit(main())
