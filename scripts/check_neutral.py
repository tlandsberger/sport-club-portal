"""Prüft, dass kein Vereins-, Orts- oder Sportart-Bezug im Repo steht (CI: „Vereinsneutral“).

Durchsucht ``portal/``, ``e2e/``, ``docs/`` (auch ``docs/superpowers/``), ``scripts/`` (ohne diese Datei), ``.claude/``,
``.github/``, ``README.md`` und ``CLAUDE.md`` ohne Unterscheidung von Groß- und Kleinschreibung. Das Muster steht
zerlegt im Code, damit diese Datei sich nicht selbst auslöst.

Aufruf: ``uv run python scripts/check_neutral.py`` – ohne Funde still mit Exit-Code 0, sonst eine Zeile je Fund
(``pfad:zeile: wort``) und Exit-Code 1.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCAN = ("portal", "e2e", "docs", "scripts", ".claude", ".github", "README.md", "CLAUDE.md")
SKIP_DIRS = {"__pycache__", "node_modules", "vendor", "test-results", "playwright-report", ".mails"}
SKIP_SUFFIXES = {".mo", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".woff", ".woff2", ".pdf", ".sqlite3"}
# Die Wörter stehen zerlegt, damit diese Datei die Prüfung nicht selbst auslöst.
_WORDS = (
    "ju" + "do",
    "wed" + "el",
    "wt" + "sv",
    r"\bu" + r"ke\b",
    "ky" + "u",
    "graduier" + "ung",
    "gür" + "tel",
    "vor" + "bild",
    "vor" + "gänger",
)
PATTERN = re.compile("|".join(_WORDS), re.IGNORECASE)
SELF = Path(__file__).resolve()


def _files() -> list[Path]:
    found: list[Path] = []
    for name in SCAN:
        base = ROOT / name
        if base.is_file():
            found.append(base)
        elif base.is_dir():
            found += [
                p
                for p in sorted(base.rglob("*"))
                if p.is_file() and p.suffix not in SKIP_SUFFIXES and not SKIP_DIRS & set(p.relative_to(ROOT).parts)
            ]
    return [p for p in found if p.resolve() != SELF]


def find_violations() -> list[str]:
    """Fundstellen als ``"pfad:zeile: wort"``."""
    result: list[str] = []
    for path in _files():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        rel = path.relative_to(ROOT).as_posix()
        for number, line in enumerate(text.splitlines(), 1):
            result += [f"{rel}:{number}: {match.group(0)}" for match in PATTERN.finditer(line)]
    return result


def main() -> int:
    violations = find_violations()
    for violation in violations:
        print(violation)
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
