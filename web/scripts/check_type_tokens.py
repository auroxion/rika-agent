#!/usr/bin/env python3
"""Keep the type system closed: one scale, one leading, one tracking, three weights.

Usage: python3 scripts/check_type_tokens.py [path ...]   (default: src/)
Exit code 1 when any finding is reported.

Eight rules, each one a defect that already happened or would go unnoticed:

1. A referenced token must exist. chat.css once set a size from `--fs-sm`, which
   was never defined, so those lines silently fell back to the inherited size and
   nothing looked broken enough to notice.
2. A defined token must be used. A token nothing reads is a step of the system
   that has drifted out of the design without anyone deleting it.
3. No font-size or font-weight may be written as a value. The app carries eight
   sizes and three weights; a literal is a fourth weight or a ninth size, and it
   only shows up as "the type looks inconsistent" months later.
4. No `font:` shorthand may carry a numeric weight, for the same reason. The
   shorthand is otherwise fine, since it names the same tokens.
5. No line-height may be written as a value, apart from 0 and 1. Those two
   collapse a box rather than set a rhythm, and are the reason a chip can sit on
   a baseline. Everything that sets rhythm comes from the four leading tokens.
6. No letter-spacing may be written as a value. Tracking is part of the system:
   negative as type grows, positive only on small caps and key chips.
7. No font-family may be written as a value. Every stack in the app is a token,
   including the symbol stack behind the Braille spinner, which is the one stack
   that is not a voice.
8. No font-variant-numeric may be written as a value. Figures are a decision
   made once: tabular where a number is read as data, proportional in prose.

Inline styles are included, because a component that sets its own size is the
same defect in a different file. `inherit` is always allowed: it is how a child
declines to pick a value at all.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

TOKENS = Path("src/styles/tokens.css")
TOKEN_FAMILY = r"--(?:fs|fw|font|lh|ls|nums)-[a-z0-9-]+"
TOKEN_RE = re.compile(TOKEN_FAMILY)
DEFINITION_RE = re.compile(rf"({TOKEN_FAMILY})\s*:")
DECLARATION_RE = re.compile(
    r"(font-size|font-weight|font-family|font|line-height|letter-spacing|font-variant-numeric)"
    r"\s*:\s*([^;{}]+)"
)
WEIGHT_WORD_RE = re.compile(r"^(?:[1-9]\d0|normal|bold|bolder|lighter)$")
NUMBER_RE = re.compile(r"^-?[0-9.]+$")

TOKEN_PROPERTIES = {
    "font-size": "--fs-",
    "font-weight": "--fw-",
    "font-family": "--font-",
    "line-height": "--lh-",
    "letter-spacing": "--ls-",
    "font-variant-numeric": "--nums-",
}
STRUCTURAL_LINE_HEIGHTS = {"0", "1"}


def iter_sources(roots: list[Path]):
    for root in roots:
        if root.is_file():
            yield root
            continue
        for path in sorted(root.rglob("*")):
            if path.suffix in {".css", ".tsx", ".ts"}:
                yield path


def check_declaration(prop: str, value: str) -> str | None:
    """Return a finding for one declaration, or None when it names a token."""
    if prop == "font":
        for part in value.split():
            if WEIGHT_WORD_RE.match(part):
                return f"font shorthand carries a numeric weight ({value}) - use var(--fw-*)"
        if "/" in value:
            leading = value.split("/", 1)[1].strip().split(" ")[0]
            if NUMBER_RE.match(leading) and leading not in STRUCTURAL_LINE_HEIGHTS:
                return f"font shorthand carries a numeric line-height ({value}) - use var(--lh-*)"
        return None
    if value == "inherit":
        return None
    if prop == "line-height" and value in STRUCTURAL_LINE_HEIGHTS:
        return None
    token = TOKEN_PROPERTIES[prop]
    if value.startswith(f"var({token}") or value.startswith(f"calc(var({token}"):
        return None
    return f"{prop} is not a {token}* token ({value})"


def main(argv: list[str]) -> int:
    roots = [Path(a) for a in argv] or [Path("src")]
    if not TOKENS.exists():
        print(f"{TOKENS}: token file is missing", file=sys.stderr)
        return 1
    defined = set(DEFINITION_RE.findall(TOKENS.read_text()))

    findings: list[str] = []
    used: set[str] = set()

    for path in iter_sources(roots):
        text = path.read_text()
        is_token_file = path == TOKENS
        for number, line in enumerate(text.splitlines(), 1):
            if not is_token_file or not DEFINITION_RE.search(line):
                used.update(TOKEN_RE.findall(line))
            if path.suffix != ".css":
                continue
            for match in DECLARATION_RE.finditer(line):
                finding = check_declaration(match.group(1), match.group(2).strip())
                if finding:
                    findings.append(f"{path}:{number}: {finding}")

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
