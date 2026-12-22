"""Erinnerung bei neu gefasster Einwilligung (Spec 5.6)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from portal.compliance import catalog, consents, notices
from portal.compliance.models import Audience, ConsentRecord
from portal.events.tests import factories as f

from .test_consents import adult, consent, grown, minor
from .test_notices import age_sent, age_version, at, keys, rerun

pytestmark = pytest.mark.django_db

PREFIX = "compliance-consent-"


def changed(made, text="Neuer Zweck"):
    return catalog.add_version(made, text, True, None)


def test_no_reminder_without_change(turnen):
    """Einwilligungen „fehlen“ nie: weder offen noch nach einer Version ohne geänderten Inhalt."""
    made = consent()
    person, user = grown(turnen)
    grown(turnen, "Offen")
    consents.answer(person, made, True, user, read_version=1)
    notices.daily(at())
    catalog.add_version(made, "Komma", False, None)
    rerun(at(11))
    assert keys() == []


def test_consent_reminder_once_per_version(turnen, django_capture_on_commit_callbacks, mailoutbox):
    made = consent()
    yes, yes_user = grown(turnen, "Jana")
    no, no_user = grown(turnen, "Nils")
    back, back_user = grown(turnen, "Wido")
    child = f.member(turnen, first="Kim", birth=minor())
    parent = f.user_of(f.member(turnen, first="Paula", birth=adult()))
    other = f.user_of(f.member(turnen, first="Piet", birth=adult()))
    f.represent(parent.person, child)
    f.represent(other.person, child)
    consents.answer(yes, made, True, yes_user, read_version=1)
    consents.answer(no, made, False, no_user, read_version=1)
    consents.answer(back, made, True, back_user, read_version=1)
    consents.answer(back, made, False, back_user, read_version=1)
    consents.answer(child, made, True, parent, read_version=1)
    version = changed(made)

    with django_capture_on_commit_callbacks(execute=True):
        notices.daily(at())
    expected = sorted(
        f"{PREFIX}{version.pk}-{person.pk}:{user.pk}"
        for person, user in ((yes, yes_user), (no, no_user), (back, back_user), (child, parent), (child, other))
    )
    assert keys() == expected
    assert len(mailoutbox) == 5
    assert all("Die Einwilligung „Fotos“ wurde geändert. Bitte entscheide neu." in m.body for m in mailoutbox)
    age_sent(30)
    rerun(at(12))
    assert keys() == expected

    # Wieder eine neue Fassung: eine weitere Nachricht für alle, die je geantwortet haben.
    second = changed(made, "Noch ein Zweck")
    rerun(at(14))
    assert f"{PREFIX}{second.pk}-{yes.pk}:{yes_user.pk}" in keys()
    assert f"{PREFIX}{second.pk}-{no.pk}:{no_user.pk}" in keys()


def test_reminder_query_count(turnen):
    made = consent()
    first = catalog.current_version(made)

    def answered(name):
        person, _ = grown(turnen, name)
        ConsentRecord.objects.create(person=person, version=first, granted=True, recorded_at=timezone.now())

    answered("P0")
    version = changed(made)
    notices.daily(at())

    def measure():
        with CaptureQueriesContext(connection) as captured:
            rerun(at(11))
        return len(captured)

    few = measure()
    for n in range(1, 6):
        answered(f"P{n}")
    rerun(at(10))
    assert len(keys(f"{PREFIX}{version.pk}-")) == 6  # echte Empfänger
    assert measure() == few <= 20


def test_no_reminder_after_new_decision(turnen):
    made = consent()
    person, user = grown(turnen)
    consents.answer(person, made, True, user, read_version=1)
    changed(made)
    consents.answer(person, made, False, user, read_version=2)
    notices.daily(at())
    assert keys() == []


def test_no_reminder_for_old_versions(turnen):
    made = consent()
    person, user = grown(turnen)
    consents.answer(person, made, True, user, read_version=1)
    version = changed(made)
    age_version(version, 61)
    notices.daily(at())
    assert keys() == []
    age_version(version, 59)
    rerun(at(11))
    assert keys() == [f"{PREFIX}{version.pk}-{person.pk}:{user.pk}"]
    # Nach dem Aufräumen der Schlüssel ist die Fassung zu alt für eine zweite Nachricht.
    age_sent(91)
    rerun(at(day=timezone.localdate() + timedelta(days=2)))
    assert keys() == []


def test_no_reminder_when_no_longer_asked(turnen, athletics):
    made = consent(turnen, [Audience.DEPARTMENT_MEMBERS])
    person, user = grown(turnen)
    consents.answer(person, made, True, user, read_version=1)
    changed(made)
    made.is_active = False
    made.save()
    notices.daily(at())
    assert keys() == []


def test_never_answered_gets_nothing_after_change(turnen):
    made = consent()
    grown(turnen, "Offen")
    changed(made)
    notices.daily(at())
    assert keys() == []
