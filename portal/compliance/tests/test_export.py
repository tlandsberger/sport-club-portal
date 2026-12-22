"""Auskunft „Erklärungen, Nachweise und Einwilligungen“ (Spec 5.7, ``events.services.register_export``)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
from django.utils import timezone

from portal.compliance import audience, declarations, proofs
from portal.compliance.models import Proof, ProofStatus
from portal.events import services as event_services
from portal.events.tests import factories as f

from .test_declarations import leader, template, trainer
from .test_police_certificate import club_head, police
from .test_proofs import proof_template, upload, user_of

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    return Path(settings.MEDIA_ROOT)


def test_export_person_lists_records(turnen):
    person = trainer(turnen)
    declarations.give(person, template(turnen), f.user_of(person))
    course = proofs.submit(
        person, proof_template(turnen), date(2026, 3, 15), upload(content=b"%PDF geheim"), user_of(person)
    )
    proofs.accept(course, leader(turnen))
    rejected = proofs.submit(
        person, proof_template(turnen, name="Trainerlizenz"), date(2026, 4, 1), None, user_of(person)
    )
    proofs.reject(rejected, leader(turnen), "Unleserlich")
    seen = timezone.localdate() - timedelta(days=2)
    note = proofs.record(person, police(), seen, None, club_head(), seen_on=seen, no_entry=True)
    # Ein Ablehnungsgrund beim Führungszeugnis darf nie in die Auskunft, auch wenn einer gespeichert wäre.
    Proof.objects.filter(pk=note.pk).update(reject_reason="Eintrag vorhanden")
    audience.record_activity()

    part = event_services.export_person(person)["Erklärungen, Nachweise und Einwilligungen"]
    assert part["Zuletzt Übungsleiter am"] == timezone.localdate().isoformat()
    given = part["Erklärungen"][0]
    assert (given["Vorlage"], given["Version"], given["Bezugsjahr"], given["Weg"]) == (
        "Ehrenkodex",
        1,
        None,
        "im Portal",
    )
    assert given["Abgegeben am"].startswith(timezone.localdate().isoformat())

    by_name = {row["Vorlage"]: row for row in part["Nachweise"]}
    first = by_name["Erste-Hilfe-Kurs"]
    assert (first["Version"], first["Stand"], first["Ausgestellt am"]) == (1, "angenommen", "2026-03-15")
    assert first["Gültig bis"] == "2028-03-15" and first["Datei"] == "kurs.pdf"
    assert first["Prüfungen"][0]["Von"] == "Lea Muster" and first["Prüfungen"][0]["Am"]
    assert "Eingesehen am" not in first
    assert by_name["Trainerlizenz"]["Ablehnungsgrund"] == "Unleserlich"
    assert by_name["Trainerlizenz"]["Abgelehnt am"].startswith(timezone.localdate().isoformat())
    assert first["Abgelehnt am"] is None

    police_row = by_name["Erweitertes Führungszeugnis"]
    assert police_row["Stand"] == "angenommen" and police_row["Eingesehen am"] == seen.isoformat()
    assert police_row["Ausgestellt am"] == seen.isoformat()
    assert {"Ablehnungsgrund", "Abgelehnt am", "Datei"}.isdisjoint(police_row)
    assert police_row["Prüfungen"][0]["Von"] == "Vera Muster" and police_row["Prüfungen"][0]["Am"]
    assert note.status == ProofStatus.ACCEPTED
    assert "geheim" not in str(part) and "Eintrag vorhanden" not in str(part)
