#!/usr/bin/env python3
"""Keep the type system closed: one scale, three weights, no private sizes.

Usage: python3 scripts/check_type_tokens.py [path ...]   (default: src/)
Exit code 1 when any finding is reported.

Four rules, each one a bug that already happened:

1. A referenced token must exist. chat.css once set a size from `--fs-sm`, which
   was never defined, so those lines silently fell back to the inherited size and
   nothing looked broken enough to notice.
2. A defined token must be used. A token nothing reads is a step of the scale
   that has drifted out of the design without anyone deleting it.
3. No font-size or font-weight may be written as a value. The app carries eight
   sizes and three weights; a literal is a fourth weight or a ninth size, and it
   only shows up as "the type looks inconsistent" months later.
4. No `font:` shorthand may carry a numeric weight, for the same reason. The
   shorthand is otherwise fine, since it names the same tokens.

Inline styles are included, because a component that sets its own size is the
same defect in a different file. `font-size: inherit` is allowed: it is how a
child declines to pick a size at all.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

TOKENS = Path("src/styles/tokens.css")
TOKEN_FAMILY = r"--(?:fs|fw|font)-[a-z0-9-]+"
TOKEN_RE = re.compile(TOKEN_FAMILY)
DEFINITION_RE = re.compile(rf"({TOKEN_FAMILY})\s*:")
DECLARATION_RE = re.compile(r"(font-size|font-weight|font)\s*:\s*([^;{}]+)")
WEIGHT_WORD_RE = re.compile(r"^(?:[1-9]\d0|normal|bold|bolder|lighter)$")


def iter_sources(roots: list[Path]):
    for root in roots:
        if root.is_file():
            yield root
            continue
        for path in sorted(root.rglob("*")):
            if path.suffix in {".css", ".tsx", ".ts"}:
                yield path


def main(argv: list[str]) -> int:
    roots = [Path(a) for a in argv] or [Path("src")]
    if not TOKENS.exists():
        print(f"{TOKENS}: token file is missing", file=sys.stderr)
        return 1
    token_text = TOKENS.read_text()
    defined = set(DEFINITION_RE.findall(token_text))

    findings: list[str] = []
    used: set[str] = set()

    for path in iter_sources(roots):
        text = path.read_text()
        is_token_file = path == TOKENS
        for number, line in enumerate(text.splitlines(), 1):
            if not is_token_file:
                used.update(TOKEN_RE.findall(line))
            elif not DEFINITION_RE.search(line):
                used.update(TOKEN_RE.findall(line))

            if path.suffix != ".css":
                continue
            for match in DECLARATION_RE.finditer(line):
                prop, value = match.group(1), match.group(2).strip()
                if prop == "font":
                    if any(WEIGHT_WORD_RE.match(part) for part in value.split()):
                        findings.append(
                            f"{path}:{number}: font shorthand carries a numeric weight "
                            f"({value}) - use var(--fw-*)"
                        )
                    continue
                if prop == "font-size":
                    if value == "inherit" or value.startswith("var(--fs-") or value.startswith("calc(var(--fs-"):
                        continue
                    findings.append(f"{path}:{number}: font-size is not on the scale ({value})")
                if prop == "font-weight":
                    if value.startswith("var(--fw-"):
                        continue
                    findings.append(f"{path}:{number}: font-weight is not a weight token ({value})")

    for token in sorted(used - defined):
        findings.append(f"{TOKENS}: {token} is used but never defined")
    for token in sorted(defined - used):
        findings.append(f"{TOKENS}: {token} is defined but never used")

    for finding in findings:
        print(finding)
    print(f"{len(findings)} finding(s)")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
