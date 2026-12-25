"""Django erkennt ``{# … #}`` nur innerhalb einer Zeile; ein mehrzeiliger Kommentar stünde als Text auf der Seite."""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings

ROOT = Path(settings.BASE_DIR) / "portal"
UNCLOSED = re.compile(r"\{#(?!.*#\})")


def test_no_multiline_comment_syntax():
    found = [
        f"{path.relative_to(ROOT)}:{number}"
        for path in sorted([*ROOT.rglob("*.html"), *ROOT.rglob("*.txt")])
        if "templates" in path.parts
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if UNCLOSED.search(line)
    ]
    assert found == [], "Mehrzeilige Kommentare mit {% comment %} schreiben: " + ", ".join(found)
