"""Minimal safe Markdown-to-Pango rendering for Aira assistant responses."""
from __future__ import annotations

import html
import re


_CODE = re.compile(r"`([^`]+)`")
_BOLD = re.compile(r"\*\*([^*]+)\*\*")
_ITALIC = re.compile(r"(?<!\*)\*([^*]+)\*(?!\*)")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")


def _inline(escaped: str) -> str:
    """Apply the small approved inline subset after all user text has been escaped."""
    escaped = _LINK.sub(r'<a href="\2">\1</a>', escaped)
    escaped = _CODE.sub(r'<tt>\1</tt>', escaped)
    escaped = _BOLD.sub(r'<b>\1</b>', escaped)
    return _ITALIC.sub(r'<i>\1</i>', escaped)


def _is_table_row(line: str) -> bool:
    return line.strip().startswith("|") or (" | " in line and line.count("|") >= 2)


def _is_table_separator(line: str) -> bool:
    stripped = line.strip().replace("|", "").replace(" ", "").replace(":", "")
    return bool(stripped) and all(ch == "-" for ch in stripped)


def to_pango(markdown: str) -> str:
    """Render conservative Markdown without allowing injected Pango markup."""
    lines: list[str] = []
    in_code = False
    code_lang = ""
    for raw_line in html.escape(markdown, quote=False).splitlines() or [""]:
        if raw_line.startswith("```"):
            if not in_code:
                code_lang = raw_line[3:].strip()[:32]
                if code_lang:
                    lines.append(f'<small><i>{html.escape(code_lang, quote=False)}</i></small>')
                in_code = True
            else:
                in_code = False
                code_lang = ""
            continue
        if in_code:
            lines.append(f"<tt>{raw_line}</tt>")
        elif _is_table_separator(raw_line):
            continue
        elif _is_table_row(raw_line):
            cells = [c.strip() for c in raw_line.strip().strip("|").split("|")]
            rendered = " │ ".join(_inline(c) for c in cells)
            lines.append(f"<tt>{rendered}</tt>")
        elif raw_line.startswith("### "):
            lines.append(f'<b><span size="large">{_inline(raw_line[4:])}</span></b>')
        elif raw_line.startswith("## "):
            lines.append(f'<b><span size="x-large">{_inline(raw_line[3:])}</span></b>')
        elif raw_line.startswith("# "):
            lines.append(f'<b><span size="xx-large">{_inline(raw_line[2:])}</span></b>')
        elif raw_line.startswith(("- ", "* ")):
            lines.append(f"• {_inline(raw_line[2:])}")
        else:
            lines.append(_inline(raw_line))
    return "\n".join(lines)
