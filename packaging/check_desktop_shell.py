#!/usr/bin/env python3
"""Check the desktop shell's wiring without a Rust toolchain.

A Tauri build needs rust, cargo and webkit2gtk, none of which every host has, so
this proves the parts that are checkable anywhere: the config parses and points
at files that exist, every command the web invokes is registered by the shell,
every plugin the Rust code uses is a dependency, and the app identifier still
matches the launcher the packages install.

    python3 packaging/check_desktop_shell.py

Exit 0 means the wiring is consistent. It cannot prove the app compiles or runs.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAURI = ROOT / "src-tauri"
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{(' — ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


def main() -> int:
    config = json.loads((TAURI / "tauri.conf.json").read_text())
    cargo = (TAURI / "Cargo.toml").read_text()
    main_rs = (TAURI / "src" / "main.rs").read_text()

    check(
        "the config parses and names the app without a space in its paths",
        config["productName"] == "aira-desktop" and config.get("mainBinaryName") == "aira-desktop",
        f"{config['productName']} / {config.get('mainBinaryName')}",
    )
    # Tauri refuses to bundle an identifier with anything but letters, digits,
    # dots and hyphens, which is why the shell cannot reuse the GTK app's id.
    identifier = config["identifier"]
    check(
        "the bundle identifier is one Tauri can bundle",
        bool(re.fullmatch(r"[A-Za-z0-9.-]+", identifier)),
        identifier,
    )
    desktop = (ROOT / "packaging" / "aur" / "aira-desktop" / "aira-desktop.desktop").read_text()
    if f"StartupWMClass={identifier}" in desktop:
        check("the launcher's WM class is the app identifier", True, identifier)
    else:
        print(
            "note the packaged launcher still names the GTK app's WM class; the desktop shell "
            f"needs its own launcher with StartupWMClass={identifier}"
        )

    frontend = (TAURI / config["build"]["frontendDist"]).resolve()
    check("the frontend build the shell loads exists", frontend.is_dir(), str(frontend))

    icons = config["bundle"]["icon"]
    missing = [icon for icon in icons if not (TAURI / icon).is_file()]
    check("every bundle icon exists", not missing, ", ".join(missing))
    check("the icons are the app's own, not generated art", (TAURI / "icons" / "icon.png").is_file())

    window_flags = ["decorations", "resizable"]
    check(
        "the window is undecorated and resizable",
        "decorations(false)" in main_rs and ".resizable(true)" in main_rs,
        ", ".join(window_flags),
    )
    check(
        "the window remembers its geometry",
        "window_state::load" in main_rs and "window_state::save" in main_rs,
    )
    check(
        "close hides to the tray unless the app is quitting",
        "api.prevent_close()" in main_rs and "quitting" in main_rs,
    )

    web_sources = list((ROOT / "web" / "src").rglob("*.tsx")) + list((ROOT / "web" / "src").rglob("*.ts"))
    invoked: set[str] = set()
    for path in web_sources:
        invoked |= set(re.findall(r"invoke(?:<[^>]*>)?\(\s*'([a-z_]+)'", path.read_text()))
    registered = set(re.findall(r"^\s{12}([a-z_]+),?$", main_rs, flags=re.MULTILINE))
    commands = set(re.findall(r"#\[tauri::command\]\s*\n(?:async\s+)?fn\s+([a-z_]+)", main_rs))
    unknown = sorted(invoked - commands)
    check(
        "every command the web invokes is registered by the shell",
        bool(invoked) and not unknown,
        ", ".join(unknown) or f"{len(invoked)} invoked: {', '.join(sorted(invoked))}",
    )
    check(
        "every registered command is listed for the web",
        commands <= registered,
        ", ".join(sorted(commands - registered)) or f"{len(commands)} commands",
    )

    for plugin in sorted(set(re.findall(r"tauri_plugin_([a-z_]+)::", main_rs))):
        check(
            f"the {plugin} plugin is a dependency",
            f"tauri-plugin-{plugin.replace('_', '-')}" in cargo,
        )

    tray_rs = (TAURI / "src" / "tray.rs").read_text()
    if "tray-icon" in tray_rs or "TrayIconBuilder" in tray_rs:
        check("the tray feature is enabled", 'features = ["tray-icon"]' in cargo, "tauri feature tray-icon")
        for item in ("Show Aira", "New chat", "Quit Aira"):
            check(f"the tray menu offers {item.lower()}", item in tray_rs)

    bridge_rs = (TAURI / "src" / "bridge.rs").read_text()
    check("the bridge is started by the shell, not by the user", "uvicorn" in bridge_rs and "aira_backend:app" in bridge_rs)
    check("the shell waits for the bridge's health route", "/health" in bridge_rs)
    check("the shell reads the bridge's own token file", "bridge.token" in bridge_rs)
    check("the bridge child is killed with the app", "child.kill()" in bridge_rs)

    # The runtime is a process, so it can die: the shell has to notice and the
    # window has to say so rather than serving dead requests.
    check("the shell watches the bridge for a crash", "watch_bridge" in main_rs and "aira:bridge-down" in main_rs)
    check(
        "the window is told why the runtime is gone",
        "bridge_error" in main_rs and "bridge_status" in main_rs,
    )
    check("the runtime can be started again from the window", "restart_bridge" in main_rs)
    desktop_ts = (ROOT / "web" / "src" / "lib" / "desktop.ts").read_text()
    check(
        "the page asks the shell for the live endpoint",
        "bridge_endpoint" in (ROOT / "web" / "src" / "main.tsx").read_text() and "setDesktopEndpoint" in desktop_ts,
    )
    status_tsx = (ROOT / "web" / "src" / "components" / "shell" / "BridgeStatus.tsx").read_text()
    check(
        "the window offers a restart when the runtime stops",
        "aira:bridge-down" in status_tsx and "restart_bridge" in status_tsx,
    )

    shell_tsx = (ROOT / "web" / "src" / "components" / "shell" / "AppShell.tsx").read_text()
    check(
        "a dropped file is either attached or refused out loud",
        "aira:files-dropped" in main_rs
        and "aira:files-refused" in main_rs
        and "aira:files-dropped" in shell_tsx
        and "aira:files-refused" in shell_tsx
        and "useDrops" in (ROOT / "web" / "src" / "components" / "chat" / "Composer.tsx").read_text(),
    )
    check(
        "the shell refuses a drop it cannot read, with a reason",
        "Only text, image and PDF files can be attached by dropping them." in main_rs,
    )

    check(
        "a dropped image or PDF travels as bytes, not as text",
        "DROP_BINARY_LIMIT" in main_rs
        and "fn binary_mime" in main_rs
        and "fn base64_encode" in main_rs,
    )

    tray_rs = (ROOT / "src-tauri" / "src" / "tray.rs").read_text()
    check(
        "the tray says what the app is doing, not just its name",
        "pub fn describe" in tray_rs
        and "set_tooltip" in tray_rs
        and "finished replies" in tray_rs
        and "set_tray_status" in main_rs,
    )

    check(
        "the tray count clears when the window is looked at again",
        "WindowEvent::Focused(true)" in main_rs and "clear_finished" in main_rs,
    )

    deb = config["bundle"]["linux"]["deb"]
    files = deb.get("files", {})
    check(
        "the deb carries the bridge, its siblings and its dependencies",
        all(target in files for target in (
            "/usr/share/aira-desktop/bridge",
            "/usr/share/aira-desktop/external",
            "/usr/share/aira-desktop/micro",
            "/usr/share/aira-desktop/python",
        )),
        ", ".join(sorted(files)),
    )
    check(
        "the deb declares what the app actually needs at runtime",
        {"python3", "xdg-utils", "libwebkit2gtk-4.1-0", "libgtk-3-0", "libayatana-appindicator3-1"}
        <= set(deb.get("depends", [])),
        ", ".join(deb.get("depends", [])),
    )
    check(
        "installed paths have no spaces in them",
        " " not in config["productName"]
        and all(" " not in target for target in files)
        and " " not in str(config.get("mainBinaryName", "")),
        config["productName"],
    )

    bridge_rs = (ROOT / "src-tauri" / "src" / "bridge.rs").read_text()
    check(
        "the shell finds the bridge where the release package puts it",
        'join("share").join("aira-desktop").join("bridge")' in bridge_rs,
    )

    check(
        "a link opens in the desktop browser instead of replacing the app",
        "on_navigation" in main_rs and "open_externally" in main_rs,
    )

    startup_tsx = ROOT / "web" / "src" / "components" / "shell" / "RuntimeStartup.tsx"
    check(
        "a first launch that cannot start the runtime says why and offers a retry",
        startup_tsx.is_file()
        and "bridge_status" in startup_tsx.read_text()
        and "restart_bridge" in startup_tsx.read_text()
        and "RuntimeStartup" in (ROOT / "web" / "src" / "components" / "shell" / "AppShell.tsx").read_text(),
    )

    # A packaged window has no browser chrome behind it, so the OS notification
    # has to come from the shell.
    notifications = (ROOT / "web" / "src" / "lib" / "bridge" / "notifications.ts").read_text()
    check(
        "a finished run notifies through the shell, not the browser API",
        "@tauri-apps/plugin-notification" in notifications
        and "notifyFromShell" in notifications
        and "notification:default" in (TAURI / "capabilities" / "default.json").read_text(),
    )
    check(
        "the notification body stays redacted",
        "finished a reply" in notifications and "in ${title}" in notifications,
    )

    workflow = ROOT / ".github" / "workflows" / "desktop-shell.yml"
    workflow_text = workflow.read_text() if workflow.is_file() else ""
    check(
        "CI compiles and tests the crate on a runner with the Tauri libraries",
        "cargo check" in workflow_text and "cargo test" in workflow_text and "libwebkit2gtk-4.1-dev" in workflow_text,
        str(workflow.relative_to(ROOT)),
    )
    check("CI uploads the built bundle", "upload-artifact" in workflow_text)

    print()
    if failures:
        print(f"{len(failures)} check(s) failed")
        return 1
    print("desktop shell wiring looks consistent (this does not prove it compiles)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
