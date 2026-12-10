#!/usr/bin/env python3
"""Guard the bridge write paths that a demo panel would quietly get wrong.

Usage: python3 scripts/check_bridge_writes.py [path ...]   (default: src/)
Exit code 1 when any finding is reported.

Three rules, each one a bug that already happened or nearly did:

1. A body builder's result must be used. The provider adapters once bound nothing
   because a builder call sat on its own line; the same shape in a panel means a
   request goes out with the wrong body or none at all.
2. A PUT to a provider profile must send the whole profile. That route replaces
   the profile, so a body carrying only the models list silently drops the name,
   the credential reference and the configuration.
3. The models panel must offer the route that makes it worth having: list what
   the provider reports, and write a picked model into the profile. If it stops
   calling either route it is a demo table again.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

PROFILE_KEYS = (
    "provider_id",
    "display_name",
    "kind",
    "credential_reference",
    "models",
    "priority",
    "enabled",
    "configuration",
)

MODELS_PANEL = "components/settings/BridgeModelsSection.tsx"


def files(paths: list[str]) -> list[Path]:
    found: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            found.extend(sorted(path.rglob("*.ts")))
            found.extend(sorted(path.rglob("*.tsx")))
        elif path.suffix in {".ts", ".tsx"}:
            found.append(path)
    return found


def balanced(text: str, start: int) -> int:
    """Index just past the bracket group that opens at start."""
    pairs = {"(": ")", "[": "]", "{": "}"}
    opener = text[start]
    closer = pairs[opener]
    depth = 0
    in_string: str | None = None
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if char == "\\":
                continue
            if char == in_string:
                in_string = None
            continue
        if char in "'\"`":
            in_string = char
            continue
        if char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if depth == 0:
                return index + 1
    return len(text)


def body_expression(call: str) -> str:
    """The text of a call's `body:` value, including any call around it."""
    marker = re.search(r"body:\s*", call)
    if not marker:
        return ""
    rest = call[marker.end() :]
    call_match = re.match(r"[\w$.]+\s*\(", rest)
    if call_match:
        return rest[: balanced(rest, call_match.end() - 1)].strip()
    return rest.split(",")[0].split("}")[0].strip()


def literal_of(expression: str) -> str:
    """The object literal a body expression stringifies, if there is one."""
    start = expression.find("{")
    if start < 0:
        return ""
    return expression[start : balanced(expression, start)]


def object_keys(literal: str) -> set[str]:
    """Shorthand and named keys of an object literal, ignoring nested objects."""
    keys: set[str] = set()
    depth = 0
    segment = ""
    in_string: str | None = None
    for char in literal:
        if in_string:
            segment += char
            if char == in_string:
                in_string = None
            continue
        if char in "'\"`":
            in_string = char
            segment += char
            continue
        if char in "{[(":
            depth += 1
            if depth > 1:
                segment += char
            continue
        if char in "}])":
            depth -= 1
            if depth == 0:
                keys.update(_segment_keys(segment))
                segment = ""
                continue
            segment += char
            continue
        if char == "," and depth == 1:
            keys.update(_segment_keys(segment))
            segment = ""
            continue
        if depth >= 1:
            segment += char
    keys.update(_segment_keys(segment))
    return {key for key in keys if key}


def _segment_keys(segment: str) -> set[str]:
    name = segment.split(":")[0].strip()
    if re.fullmatch(r"[A-Za-z_$][\w$]*", name):
        return {name}
    spread = re.match(r"\.\.\.\s*([A-Za-z_$][\w$]*)", segment.strip())
    return set()


def body_builders(text: str) -> dict[str, str]:
    """Local helpers whose name ends in Body, mapped to the literal they return."""
    builders: dict[str, str] = {}
    for match in re.finditer(r"function\s+([\w$]*Body)\s*\([^)]*\)\s*[:{]", text):
        name = match.group(1)
        body = text[match.end() :]
        returned = re.search(r"return\s+JSON\.stringify\s*\(", body)
        if not returned:
            continue
        start = body.index("{", returned.end() - 1)
        builders[name] = body[start : balanced(body, start)]
    return builders


def check_body_builders(path: Path, text: str) -> list[str]:
    findings: list[str] = []
    builders = body_builders(text)
    for name in builders:
        for call in re.finditer(rf"(?<![\w$.]){re.escape(name)}\s*\(", text):
            line_start = text.rfind("\n", 0, call.start()) + 1
            prefix = text[line_start : call.start()].strip()
            if not prefix:
                line = text.count("\n", 0, call.start()) + 1
                findings.append(
                    f"{path}:{line}: the result of {name}() is thrown away, so the "
                    "request body built there never reaches the call"
                )
    return findings


def check_profile_writes(path: Path, text: str) -> list[str]:
    findings: list[str] = []
    builders = body_builders(text)
    for match in re.finditer(r"bridgeFetch[^(]*\(\s*[^,]+,\s*(`[^`]*`|'[^']*'|\"[^\"]*\")", text):
        route = match.group(1)
        if "/api/providers/" not in route:
            continue
        opener = re.match(r"bridgeFetch[^(]*\(", text[match.start() :])
        if not opener:
            continue
        close = balanced(text, match.start() + opener.end() - 1)
        call = text[match.start() : close]
        if not re.search(r"method:\s*'(PUT|PATCH)'", call):
            continue
        line = text.count("\n", 0, match.start()) + 1
        expression = body_expression(call)
        if not expression:
            findings.append(f"{path}:{line}: PUT to a provider profile with no body")
            continue
        helper = re.fullmatch(r"([\w$]*Body)\s*\(.*\)", expression, re.S)
        if helper:
            literal = builders.get(helper.group(1))
            if literal is None:
                findings.append(
                    f"{path}:{line}: cannot resolve {helper.group(1)}(), so the profile "
                    "body cannot be checked"
                )
                continue
        elif "JSON.stringify" in expression:
            literal = literal_of(expression)
        else:
            findings.append(
                f"{path}:{line}: the profile body is {expression}, which the check cannot "
                "read; send the whole profile through a body builder"
            )
            continue
        present = object_keys(literal)
        missing = [key for key in PROFILE_KEYS if key not in present]
        if missing:
            findings.append(
                f"{path}:{line}: the profile PUT leaves out {', '.join(missing)}; that route "
                "replaces the profile, so the fields it omits are lost"
            )
    return findings


def check_models_panel(root: Path) -> list[str]:
    panel = root / MODELS_PANEL
    if not panel.exists():
        return [f"{panel}: the models panel is gone"]
    text = panel.read_text(encoding="utf-8")
    findings: list[str] = []
    if "/remote-models" not in text:
        findings.append(f"{panel}: never asks the provider what models it reports")
    if "/model-operations" not in text:
        findings.append(f"{panel}: never calls model-operations, so models cannot be removed or reordered")
    if not re.search(r"method:\s*'(PUT|PATCH)'", text):
        findings.append(f"{panel}: never writes the profile, so a picked model cannot be added")
    if "Add to profile" not in text:
        findings.append(f"{panel}: picking a discovered model is not the primary action any more")
    return findings


def main(argv: list[str]) -> int:
    targets = argv[1:] or ["src"]
    root = Path("src").resolve().parent / "src"
    findings: list[str] = []
    for path in files(targets):
        text = path.read_text(encoding="utf-8")
        if "bridgeFetch" not in text:
            continue
        findings.extend(check_body_builders(path, text))
        findings.extend(check_profile_writes(path, text))
    findings.extend(check_models_panel(root))
    for finding in findings:
        print(finding)
    if findings:
        print(f"\n{len(findings)} finding(s)")
        return 1
    print("bridge write paths look sound")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
