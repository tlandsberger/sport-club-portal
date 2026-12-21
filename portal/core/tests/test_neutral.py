"""Kein Vereins- oder Sportart-Bezug im Code, in Templates, Tests und Doku (scripts/check_neutral.py)."""

from scripts import check_neutral
from scripts.check_neutral import find_violations

# Die verbotenen Wörter stehen hier zerlegt, damit diese Datei die Prüfung nicht selbst auslöst.
SPORT = "Ju" + "do"
PLACE = "Wed" + "el"
BELT = "Gür" + "tel"
ASSISTANT = "U" + "ke"


def test_no_club_specific_terms():
    assert find_violations() == []


def test_finds_terms_in_all_scanned_places_with_word_boundaries(tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    (docs / "adr").mkdir(parents=True)
    (docs / "superpowers").mkdir()
    (tmp_path / "portal").mkdir()
    (docs / "adr" / "0001-x.md").write_text(f"{SPORT} und {PLACE}")
    (docs / "superpowers" / "plan.md").write_text(SPORT)
    (docs / "betrieb.md").write_text(f"Repo {SPORT.lower()}-portal\n{BELT}prüfung\n")
    (tmp_path / "portal" / "a.py").write_text(f"x = 1\n# {ASSISTANT} und {SPORT}\nfl{ASSISTANT.lower()}y = 2\n")
    monkeypatch.setattr(check_neutral, "ROOT", tmp_path)
    assert find_violations() == [
        f"portal/a.py:2: {ASSISTANT}",
        f"portal/a.py:2: {SPORT}",
        f"docs/adr/0001-x.md:1: {SPORT}",
        f"docs/adr/0001-x.md:1: {PLACE}",
        f"docs/betrieb.md:1: {SPORT.lower()}",
        f"docs/betrieb.md:2: {BELT}",
        f"docs/superpowers/plan.md:1: {SPORT}",
    ]
