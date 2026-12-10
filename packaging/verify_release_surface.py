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
    packages: set[str] = set()
    roots = tuple(appdir.glob("usr/lib/python*/site-packages"))
    if not roots:
        raise AssertionError("AppDir has no packaged Python site-packages directory")
    for root in roots:
        for candidate in root.iterdir():
            if candidate.is_dir() and re.fullmatch(r"aira_[a-z0-9_]+", candidate.name):
                packages.add(candidate.name)
    return frozenset(packages)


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
    installed_detail = ""
    if args.appdir is not None:
        installed = appdir_packages(args.appdir)
        if installed != EXPECTED_RUNTIME_WHEELS:
            raise AssertionError(
                "AppDir installed packages differ from the reviewed release surface: "
                f"missing={sorted(EXPECTED_RUNTIME_WHEELS - installed)}, "
                f"unexpected={sorted(installed - EXPECTED_RUNTIME_WHEELS)}"
            )
        installed_detail = "; AppDir package surface verified"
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
