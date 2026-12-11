"""Secrets the app writes, kept in the keyring the provider path already reads.

The web used to keep these in browser storage while the runtime went on reading
the keyring, so a key entered in a panel was never the key a provider call used.
Writing through `secret-tool` puts a secret where `_keyring_lookup` looks for it,
which is the only place that makes the panel true.
"""
from __future__ import annotations

import shutil
import subprocess

SERVICE = "aira-desktop"
TIMEOUT_SECONDS = 5.0


class SecretStoreError(RuntimeError):
    """The keyring is not reachable, or it refused."""


def available() -> bool:
    return shutil.which("secret-tool") is not None


def _require() -> str:
    tool = shutil.which("secret-tool")
    if tool is None:
        raise SecretStoreError(
            "this machine has no keyring tool: install libsecret-tools so a secret can be stored"
        )
    return tool


def put(name: str, value: str) -> None:
    tool = _require()
    completed = subprocess.run(
        [tool, "store", "--label", f"Aira {name}", "service", SERVICE, "key_name", name],
        input=value,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=TIMEOUT_SECONDS,
    )
    if completed.returncode != 0:
        raise SecretStoreError(completed.stderr.strip() or "the keyring refused the secret")


def get(name: str) -> str | None:
    tool = _require()
    completed = subprocess.run(
        [tool, "lookup", "service", SERVICE, "key_name", name],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=TIMEOUT_SECONDS,
    )
    if completed.returncode != 0:
        return None
    return completed.stdout.rstrip("\n") or None


def clear(name: str) -> None:
    tool = _require()
    subprocess.run(
        [tool, "clear", "service", SERVICE, "key_name", name],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=TIMEOUT_SECONDS,
    )


def clear_prefix(prefix: str) -> int:
    """Every stored secret whose name starts with `prefix`.

    `secret-tool search` lists entries by attribute, not by prefix, so the names
    come back from it and the prefix is applied here.
    """
    tool = _require()
    completed = subprocess.run(
        [tool, "search", "--all", "service", SERVICE],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=TIMEOUT_SECONDS,
    )
    removed = 0
    for line in completed.stdout.splitlines():
        field, _, value = line.partition("=")
        if field.strip() != "key_name":
            continue
        name = value.strip()
        if name.startswith(prefix):
            clear(name)
            removed += 1
    return removed
