#!/usr/bin/env python3
"""Lint user-facing copy and styles for filler wording and banned CSS patterns.

Usage: python3 scripts/check_words.py [path ...]   (default: src/)
Exit code 1 when any finding is reported.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

BANNED_WORDS = """
delve tapestry testament seamless seamlessly leverage leveraging robust holistic synergy
pivotal realm landscape cutting-edge groundbreaking revolutionize revolutionary game-changer
unleash unlock elevate empower streamline supercharge harness embark navigate journey
paradigm ecosystem bespoke curated meticulous meticulously intricate vibrant myriad plethora
foster showcase underscore commendable noteworthy transformative state-of-the-art next-level
world-class best-in-class turnkey frictionless effortless effortlessly beacon cornerstone
multifaceted nuanced crucial vital
""".split()

BANNED_PHRASES = [
    "in today's", "it's important to note", "it is important to note", "in the realm of",
    "a testament to", "take it to the next level", "at the end of the day", "look no further",
    "whether you're", "dive into", "dive deep", "game changer", "unlock the power",
    "in the world of", "when it comes to", "ever-evolving", "fast-paced world", "rest assured",
    "without further ado", "stay ahead of the curve", "plays a crucial role", "a wide range of",
    "tailored to your needs", "designed to help you", "built for the modern", "your all-in-one",
    "one-stop shop", "say goodbye to", "welcome to", "get started today", "peace of mind",
    "the future of", "like never before",
]

BANNED_OPENERS = [
    "certainly", "absolutely", "great question", "sure thing", "of course", "i'd be happy to",
    "i'm happy to", "as an ai", "let's dive", "let me help", "thank you for", "here's the thing",
    "imagine a world", "picture this", "in conclusion", "to summarize",
]

CSS_PATTERNS = [
    r"from-purple", r"bg-clip-text", r"backdrop-blur", r"blur-3xl", r"shadow-2xl",
    r"hover:scale-105", r"backdrop-filter", r"box-shadow\s*:\s*(?=\S)(?!none|(?:inset\s+)?0\s+0\s+0\s+\d+px|inherit)",
]

STRING_RE = re.compile(r"""(?:'([^'\n]{12,})'|"([^"\n]{12,})"|`([^`\n]{12,})`|>([^<>{}\n]{12,})<)""")
SKIP_PARTS = {"corpus.ts"}  # reference documentation excerpts quote third-party text

#: Words a file holds because they are the name of an API it has to use, not copy
#: it wrote. Keyed by file name and word, one pair at a time, so the same word in
#: another file, or in a sentence someone wrote, is still reported.
WORD_ALLOWANCES = {
    ("App.tsx", "navigate"),  # React Router's <Navigate>, in a route
    ("BridgeRuntimeSection.tsx", "unlock"),  # the OS keyring is locked, then unlocked
}


def iter_files(roots: list[Path]):
    for root in roots:
        if root.is_file():
            yield root
            continue
        for path in sorted(root.rglob("*")):
            if path.suffix in {".ts", ".tsx", ".css"} and path.name not in SKIP_PARTS:
                yield path


def main(argv: list[str]) -> int:
    roots = [Path(a) for a in argv] or [Path("src")]
    findings: list[str] = []
    word_re = re.compile(r"\b(" + "|".join(re.escape(w) for w in BANNED_WORDS) + r")\b", re.I)
    for path in iter_files(roots):
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".css":
            for lineno, line in enumerate(text.splitlines(), 1):
                for pattern in CSS_PATTERNS:
                    if re.search(pattern, line):
                        findings.append(f"{path}:{lineno}: banned style pattern /{pattern}/")
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith(("//", "*", "/*", "import ")):
                continue
            for pattern in CSS_PATTERNS[:6]:
                if re.search(pattern, line):
                    findings.append(f"{path}:{lineno}: banned style pattern /{pattern}/")
            for match in STRING_RE.finditer(line):
                copy = next(g for g in match.groups() if g)
                low = copy.lower()
                if " " not in copy:
                    continue
                hit = word_re.search(copy)
                if hit and (path.name, hit.group(1).lower()) not in WORD_ALLOWANCES:
                    findings.append(f"{path}:{lineno}: banned word '{hit.group(1)}' in: {copy[:70]}")
                for phrase in BANNED_PHRASES:
                    if phrase in low:
                        findings.append(f"{path}:{lineno}: banned phrase '{phrase}' in: {copy[:70]}")
                for opener in BANNED_OPENERS:
                    if low.startswith(opener):
                        findings.append(f"{path}:{lineno}: banned opener '{opener}' in: {copy[:70]}")
                if "—" in copy:
                    findings.append(f"{path}:{lineno}: em dash in copy: {copy[:70]}")
                if re.search(r"\bit'?s not [^.,;]{2,40}, it'?s\b", low):
                    findings.append(f"{path}:{lineno}: 'not X, it's Y' construction: {copy[:70]}")
        if re.search(r"//\s*TODO", text):
            findings.append(f"{path}: contains a TODO comment")
    for finding in findings:
        print(finding)
    print(f"{len(findings)} finding(s)")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
