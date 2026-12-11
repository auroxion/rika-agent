#!/usr/bin/env python3
"""Fail closed when a package would ship dormant Aira micro-libraries.

The desktop shell loads its bridge, the reviewed micro packages, the sandbox and
the wheelhouse from Tauri's resource directory: ``<prefix>/lib/<binary name>`` on
Linux, which is where ``bundle.resources`` puts them and where the Arch package
installs them. This checks that surface against the bridge's own imports, and
against a real installed tree when one is given with ``--appdir``.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "src" / "bridge" / "aira_backend.py"
WHEEL_BUILDER = ROOT / "packaging" / "prepare-wheelhouse.sh"
SHELL_CONFIG = ROOT / "src-tauri" / "tauri.conf.json"
PKGBUILD = ROOT / "packaging" / "aur" / "aira-desktop" / "PKGBUILD"
WHEELHOUSE = ROOT / "resources" / "wheels"
#: Where a package may put the bridge, the contract packages and the sandbox.
#: Tauri's resource dir on Linux is <prefix>/lib/<binary name>; share/ is the
#: older layout, still accepted so a tree installed before the move reads.
RESOURCE_ROOTS = ("usr/lib/aira-desktop", "usr/share/aira-desktop")

# Every entry is imported directly by the local desktop bridge. Their declared
# Python dependencies are resolved by uv into the prepared runtime site-packages tree.
EXPECTED_RUNTIME_WHEELS = frozenset(
    {
        "activity_journal",
        "agent_loop",
        "background_worker",
        "bot_hosts",
        "chat_machine_coordinator",
        "command_router",
        "computer_session",
        "context_compact",
        "conversation_runtime",
        "desktop_store",
        "global_memory",
        "local_vault",
        "mcp_bridge",
        "mcp_runtime",
        "prompt_kit",
        "provider_orchestrator",
        "resilience_kit",
        "scheduler",
        "settings_console",
        "skill_registry",
        "tool_gateway",
        "work_trace_projection",
        "workspace_service",
    }
)


def direct_bridge_imports() -> frozenset[str]:
    """Return the locally-integrated packages the bridge imports directly.

    A package counts when it is one of the reviewed runtime wheels (the
    packaged names are e.g. ``desktop_store`` / ``provider_orchestrator``, not
    prefixed with ``aira_``) or the in-tree desktopbox sandbox package.
    """
    tree = ast.parse(BACKEND.read_text(encoding="utf-8"), filename=str(BACKEND))
    known = EXPECTED_RUNTIME_WHEELS | {"desktopbox"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            package = node.module.split(".", 1)[0]
            if package in known:
                imported.add(package)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                package = alias.name.split(".", 1)[0]
                if package in known:
                    imported.add(package)
    return frozenset(imported) - {"desktopbox"}


def package_root(appdir: Path) -> Path:
    """The directory a package installed the bridge and contract packages into."""
    for candidate in RESOURCE_ROOTS:
        root = appdir / candidate
        if (root / "bridge" / "aira_backend.py").is_file():
            return root
    raise AssertionError(
        "the installed tree has no packaged bridge: looked for "
        + ", ".join(f"{name}/bridge/aira_backend.py" for name in RESOURCE_ROOTS)
    )


def builder_allowlist() -> frozenset[str]:
    content = WHEEL_BUILDER.read_text(encoding="utf-8")
    match = re.search(
        r"AIRA_RUNTIME_WHEEL_NAMES=\(\n(?P<body>.*?)\n\)",
        content,
        flags=re.DOTALL,
    )
    if match is None:
        raise AssertionError("the wheelhouse builder has no explicit Aira runtime-wheel allowlist")
    names = frozenset(re.findall(r'^\s*"([a-z0-9_]+)"\s*$', match.group("body"), flags=re.MULTILINE))
    if not names:
        raise AssertionError("the runtime-wheel allowlist is empty")
    if "src/micro/*" in content:
        raise AssertionError("the wheelhouse builder globs the whole micro tree instead of the allowlist")
    return names


def wheelhouse_packages() -> frozenset[str]:
    names: set[str] = set()
    for wheel in WHEELHOUSE.glob("*.whl"):
        names.add(wheel.name.split("-", 1)[0])
    return frozenset(names)


def appdir_packages(appdir: Path) -> frozenset[str]:
    """Which reviewed contract packages the AppDir actually shipped.

    Packages install them as source at <package>/micro/<name>/src, which is the
    one layout _bootstrap_contract_packages expects. Anything else sitting there
    is a package nobody reviewed, and it is reported as such.
    """
    root = package_root(appdir) / "micro"
    if not root.is_dir():
        raise AssertionError("the installed tree has no packaged micro directory")
    packages: set[str] = set()
    for candidate in root.iterdir():
        if not candidate.is_dir():
            continue
        source = candidate / "src" / candidate.name
        if source.is_dir():
            packages.add(candidate.name)
    return frozenset(packages)


#: Modules the bridge imports from beside itself rather than from a wheel. They
#: are not packages, so nothing else in this check would notice one going
#: missing: build-appimage.sh shipped only aira_backend.py and web_search.py
#: until the whole directory started being copied.
BRIDGE_SIBLING_MODULES = frozenset(
    path.stem for path in (ROOT / "src" / "bridge").glob("*.py") if path.stem != "aira_backend"
)


def bridge_sibling_imports() -> frozenset[str]:
    """The sibling bridge modules aira_backend.py actually imports."""
    tree = ast.parse(BACKEND.read_text(encoding="utf-8"), filename=str(BACKEND))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".", 1)[0])
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".", 1)[0])
    return frozenset(imported & BRIDGE_SIBLING_MODULES)


def builder_ships_whole_bridge() -> None:
    """Every builder must carry the bridge directory, not a list of its files.

    A list drops every module added later, which is how the AppImage shipped a
    bridge that died on its first sibling import. The shell's bundle.resources
    maps whole directories, and the PKGBUILD copies them with a trailing dot.
    """
    config = json.loads(SHELL_CONFIG.read_text(encoding="utf-8"))
    resources = config.get("bundle", {}).get("resources") or {}
    if isinstance(resources, list):
        resources = {entry: entry for entry in resources}
    for source, destination in (("../src/bridge", "bridge"), ("../src/external", "external"),
                                ("../src/micro", "micro")):
        if resources.get(source) != destination:
            raise AssertionError(
                f"tauri.conf.json must bundle {source} as {destination} so the shell finds it "
                f"beside itself; it has {resources.get(source)!r}"
            )
    pkgbuild = PKGBUILD.read_text(encoding="utf-8")
    if '"$src_root/bridge/."' not in pkgbuild:
        raise AssertionError("the PKGBUILD must copy the whole bridge directory ($src_root/bridge/.)")
    if "src/micro/." in pkgbuild:
        raise AssertionError("the PKGBUILD copies the whole micro tree instead of the reviewed packages")
    # Builtin skills live at parents[1]/skills from the bridge module, so the
    # package has to put them beside the bridge. Without this the packaged app
    # ships no skills at all while a source checkout has all of them.
    if '"$resources/skills/"' not in pkgbuild or '"$src_root/skills/."' not in pkgbuild:
        raise AssertionError(
            "the PKGBUILD must install src/skills beside the bridge ($resources/skills/), "
            "which is where the bridge module resolves its builtin skills"
        )
    if '"$resources/micro/' not in pkgbuild and "share/micro" not in pkgbuild:
        raise AssertionError(
            "the PKGBUILD does not install the contract packages one by one under the "
            "package's micro directory"
        )


def appdir_bridge_modules(appdir: Path) -> frozenset[str]:
    bridge = package_root(appdir) / "bridge"
    if not bridge.is_dir():
        raise AssertionError("the installed tree has no packaged bridge directory")
    return frozenset(path.stem for path in bridge.glob("*.py"))


def appdir_external(appdir: Path) -> Path:
    external = package_root(appdir) / "external"
    if not (external / "desktopbox" / "__init__.py").is_file():
        raise AssertionError("the installed tree has no packaged sandbox at <package>/external")
    return external


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--appdir", type=Path, help="also verify installed Aira package directories in this AppDir")
    parser.add_argument("--no-wheelhouse", action="store_true",
                        help="skip the bundled wheelhouse check: a distro package takes its "
                             "dependencies from the distro, not from resources/wheels")
    args = parser.parse_args(argv)
    imports = direct_bridge_imports()
    allowlist = builder_allowlist()
    available = wheelhouse_packages()
    if imports != EXPECTED_RUNTIME_WHEELS:
        raise AssertionError(
            "direct bridge imports differ from the reviewed release surface: "
            f"missing={sorted(EXPECTED_RUNTIME_WHEELS - imports)}, "
            f"unexpected={sorted(imports - EXPECTED_RUNTIME_WHEELS)}"
        )
    if allowlist != EXPECTED_RUNTIME_WHEELS:
        raise AssertionError(
            "GTK AppImage allowlist differs from the reviewed release surface: "
            f"missing={sorted(EXPECTED_RUNTIME_WHEELS - allowlist)}, "
            f"unexpected={sorted(allowlist - EXPECTED_RUNTIME_WHEELS)}"
        )
    missing_wheels = EXPECTED_RUNTIME_WHEELS - available
    if missing_wheels and not args.no_wheelhouse:
        raise AssertionError(f"verified runtime wheels are missing: {sorted(missing_wheels)}")
    if missing_wheels:
        print("wheelhouse check skipped on request: this package takes its dependencies "
              f"from the distro ({len(missing_wheels)} wheels not bundled)")
    dormant = available - EXPECTED_RUNTIME_WHEELS
    builder_ships_whole_bridge()
    siblings = bridge_sibling_imports()
    installed_detail = ""
    if args.appdir is not None:
        installed = appdir_packages(args.appdir)
        if installed != EXPECTED_RUNTIME_WHEELS:
            raise AssertionError(
                "AppDir installed packages differ from the reviewed release surface: "
                f"missing={sorted(EXPECTED_RUNTIME_WHEELS - installed)}, "
                f"unexpected={sorted(installed - EXPECTED_RUNTIME_WHEELS)}"
            )
        appdir_external(args.appdir)
        shipped = appdir_bridge_modules(args.appdir)
        missing_modules = siblings - shipped
        if missing_modules:
            raise AssertionError(
                "the packaged bridge is missing modules it imports: "
                f"{sorted(missing_modules)}"
            )
        unshipped = BRIDGE_SIBLING_MODULES - shipped
        if unshipped:
            raise AssertionError(f"the packaged bridge omits modules: {sorted(unshipped)}")
        installed_detail = (
            "; AppDir package surface verified"
            f"; {len(shipped)} bridge modules packaged"
        )
    print(
        "release surface: PASS "
        f"({len(EXPECTED_RUNTIME_WHEELS)} integrated Aira wheels allowed; "
        f"{len(dormant)} dormant wheel(s) withheld{installed_detail})"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (AssertionError, OSError, SyntaxError) as error:
        print(f"release surface: FAIL: {error}", file=sys.stderr)
        raise SystemExit(1) from None
