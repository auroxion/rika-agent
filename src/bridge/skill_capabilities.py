"""Declarative optional runtime dependencies for built-in Aira skills.

The registry is intentionally allowlisted: skill instructions may request a
capability by ID, but never supply arbitrary package names or shell commands.
Checks and installs execute inside the chat's guest VM, not on the host.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Capability:
    capability_id: str
    title: str
    skills: tuple[str, ...]
    python_modules: tuple[str, ...] = ()
    pip_packages: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    apt_packages: tuple[str, ...] = ()
    description: str = ""


_CAPABILITIES = (
    Capability("pdf", "PDF read/write", ("document-pdf", "scientific-research", "systematic-literature-review"), ("pypdf", "fitz", "reportlab"), ("pypdf", "pymupdf", "reportlab"), ("pdftotext",), ("poppler-utils",), "Extract, inspect, create, and render PDFs."),
    Capability("word", "Word documents", ("document-word", "technical-writing"), ("docx",), ("python-docx",), description="Read and produce DOCX files."),
    Capability("powerpoint", "PowerPoint presentations", ("presentation-design",), ("pptx",), ("python-pptx",), description="Create and inspect PPTX presentations."),
    Capability("excel", "Excel workbooks", ("spreadsheet-analysis", "data-analysis"), ("openpyxl", "pandas"), ("openpyxl", "pandas"), description="Read, analyze, and write XLSX workbooks."),
    Capability("svg", "SVG and vector graphics", ("svg-design", "diagram-design"), ("cairosvg", "svgwrite"), ("cairosvg", "svgwrite"), description="Create, validate, and render SVG artwork."),
    Capability("data-science", "Scientific/data analysis", ("data-analysis", "scientific-reasoning", "experiment-design-statistics"), ("numpy", "pandas", "scipy", "matplotlib"), ("numpy", "pandas", "scipy", "matplotlib"), description="Numerical analysis, statistics, and plotting."),
    Capability("web-research", "Web research extraction", ("research-web", "research-brief", "systematic-literature-review"), ("bs4", "trafilatura"), ("beautifulsoup4", "trafilatura"), description="Extract clean article text and metadata from accessible pages."),
    Capability("office-render", "Office/PDF rendering", ("document-pdf", "document-word", "presentation-design"), commands=("libreoffice",), apt_packages=("libreoffice",), description="Render Office files to PDF for visual quality checks."),
)

CAPABILITIES = {item.capability_id: item for item in _CAPABILITIES}


def capability_payload() -> list[dict[str, object]]:
    return [{"id": item.capability_id, "title": item.title, "skills": list(item.skills),
             "description": item.description, "python_modules": list(item.python_modules),
             "commands": list(item.commands), "installable": bool(item.pip_packages or item.apt_packages)}
            for item in _CAPABILITIES]


def resolve_capability(capability_id: str) -> Capability:
    try:
        return CAPABILITIES[capability_id]
    except KeyError as exc:
        raise ValueError(f"Unknown capability ID: {capability_id}") from exc
