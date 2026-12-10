#!/usr/bin/env python3
"""Fail closed when the GTK AppImage would ship dormant Aira micro-libraries."""
from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "src" / "bridge" / "aira_backend.py"
BUILDER = ROOT / "packaging" / "build-appimage.sh"
WHEELHOUSE = ROOT / "resources" / "wheels"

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


def builder_allowlist() -> frozenset[str]:
    content = BUILDER.read_text(encoding="utf-8")
    match = re.search(
        r"AIRA_RUNTIME_WHEEL_NAMES=\(\n(?P<body>.*?)\n\)",
        content,
        flags=re.DOTALL,
    )
    if match is None:
        raise AssertionError("GTK AppImage builder has no explicit Aira runtime-wheel allowlist")
    names = frozenset(re.findall(r'^\s*"([a-z0-9_]+)"\s*$', match.group("body"), flags=re.MULTILINE))
    if not names:
        raise AssertionError("GTK AppImage runtime-wheel allowlist is empty")
    if '"$WHEELS"/*.whl' in content or '$WHEELS/*.whl' in content:
        raise AssertionError("GTK AppImage builder still installs every wheel by wildcard")
    return names


def wheelhouse_packages() -> frozenset[str]:
    names: set[str] = set()
    for wheel in WHEELHOUSE.glob("*.whl"):
        names.add(wheel.name.split("-", 1)[0])
    return frozenset(names)


def appdir_packages(appdir: Path) -> frozenset[str]:
    """Which reviewed runtime packages the AppDir actually installed.

    The wheels install their top-level package under its import name
    (``activity_journal``), so that is what is looked for. An earlier version
    matched ``aira_*`` directories, which no wheel in the wheelhouse creates,
    and so failed every build that reached it.
    """
    packages: set[str] = set()
    roots = tuple(appdir.glob("usr/lib/python*/site-packages"))
    if not roots:
        raise AssertionError("AppDir has no packaged Python site-packages directory")
    for root in roots:
        for name in EXPECTED_RUNTIME_WHEELS:
            if (root / name).is_dir() or (root / f"{name}.py").is_file():
                packages.add(name)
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
    """Both builders must copy the bridge directory, not enumerate its files."""
    appimage = BUILDER.read_text(encoding="utf-8")
    if '"$ROOT/src/bridge/."' not in appimage:
        raise AssertionError(
            "build-appimage.sh must copy the whole bridge directory ($ROOT/src/bridge/.), "
            "not a list of files: a list drops every module added later"
        )
    pkgbuild = (ROOT / "packaging" / "aur" / "aira-desktop" / "PKGBUILD").read_text(encoding="utf-8")
    if '"$src_root/bridge/."' not in pkgbuild:
        raise AssertionError("the PKGBUILD must copy the whole bridge directory ($src_root/bridge/.)")


def appdir_bridge_modules(appdir: Path) -> frozenset[str]:
    backend = appdir / "usr" / "share" / "aira-desktop" / "backend"
    if not backend.is_dir():
        raise AssertionError("AppDir has no packaged bridge directory")
    return frozenset(path.stem for path in backend.glob("*.py"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--appdir", type=Path, help="also verify installed Aira package directories in this AppDir")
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
    if missing_wheels:
        raise AssertionError(f"verified runtime wheels are missing: {sorted(missing_wheels)}")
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
