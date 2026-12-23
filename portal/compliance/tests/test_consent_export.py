"""Auskunft zu Einwilligungen (Spec 5.7): Verlauf je Eintrag, ohne Vorlagentext."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from portal.compliance import consents
from portal.compliance.models import Audience, Channel, ConsentRecord
from portal.events import services as event_services

from .test_consents import TEXT, consent, grown, guest

pytestmark = pytest.mark.django_db


def export(person):
    return event_services.export_person(person)["Erklärungen, Nachweise und Einwilligungen"]


def test_export_lists_consent_history():
    made = consent(audiences=(Audience.CLUB_MEMBERS, Audience.GUESTS))
    person, user = grown()
    consents.answer(person, made, True, user, read_version=1)
    consents.answer(person, made, False, user, read_version=1)

    rows = export(person)["Einwilligungen"]
    assert [(r["Vorlage"], r["Version"], r["Eingewilligt"], r["Weg"]) for r in rows] == [
        ("Fotos", 1, "Ja", "im Portal"),
        ("Fotos", 1, "Nein", "im Portal"),
    ]
    assert rows[0]["Am"].startswith(timezone.localdate().isoformat())
    assert rows[0]["Erfasst von"] == str(person)
    assert "Erziehungsberechtigt" not in rows[0]
    assert TEXT not in str(export(person))


def test_export_names_guardian_of_guest():
    made = consent(audiences=(Audience.GUESTS,))
    child = guest()
    ConsentRecord.objects.create(
        person=child,
        version=made.versions.get(),
        granted=True,
        recorded_at=timezone.now() - timedelta(days=1),
        recorded_by_name="Petra Gast (erziehungsberechtigt)",
        channel=Channel.GUEST_PAGE,
        guardian_name="Petra Gast",
    )
    row = export(child)["Einwilligungen"][0]
    assert row["Weg"] == "auf der Gast-Seite"
    assert row["Erziehungsberechtigt"] == "Petra Gast"


def test_export_without_consents_has_no_section():
    person, _ = grown()
    assert "Einwilligungen" not in export(person)
