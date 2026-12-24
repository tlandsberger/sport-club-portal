"""Einwilligungen aus einem angenommenen Mitgliedsantrag eintragen (``consents.record_application``)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from portal.compliance import catalog, consents
from portal.compliance.models import Channel, ConsentRecord
from portal.core.models import AuditEntry
from portal.events.tests import factories as f

from .test_consents import consent, grown, stand

pytestmark = pytest.mark.django_db


def test_record_application_as_given_in_request(users):
    made = consent()
    version = catalog.current_version(made)
    person, applicant = grown(first="Jana")
    head = users["club_head"]
    day = timezone.localdate() - timedelta(days=2)

    record = consents.record_application(person, made, version, True, head, day, given_by=applicant)

    stored = ConsentRecord.objects.get()
    assert stored.pk == record.pk
    assert (stored.version, stored.granted, stored.channel) == (version, True, Channel.APPLICATION)
    assert stored.get_channel_display() == "im Mitgliedsantrag"
    assert stored.recorded_by == applicant and stored.recorded_by_name == person.display_name
    assert timezone.localtime(stored.recorded_at).date() == day
    assert stand(person, made) == "granted"
    entry = AuditEntry.objects.filter(action="consent_grant").get()
    assert entry.person_id == person.pk and entry.actor_id == head.pk
    assert "im Mitgliedsantrag" in entry.summary and "Geheimer" not in entry.summary

    # Doppelt eingetragen (z. B. zweiter Klick): kein zweiter Eintrag.
    again = consents.record_application(person, made, version, True, head, day, given_by=applicant)
    assert again.pk == record.pk and again.unchanged and ConsentRecord.objects.count() == 1


def test_record_application_for_minor_names_guardian(users):
    made = consent()
    version = catalog.current_version(made)
    child = f.member(first="Kai", birth=timezone.localdate() - timedelta(days=365 * 10))
    record = consents.record_application(
        child, made, version, False, users["club_head"], timezone.localdate(), guardian_name="Gerda Muster"
    )
    assert record.guardian_name == "Gerda Muster"
    assert record.recorded_by is None and record.recorded_by_name == "Gerda Muster (erziehungsberechtigt)"
    assert not record.granted and not record.withdrawal


def test_record_application_only_club_head(users):
    made = consent()
    version = catalog.current_version(made)
    person, _ = grown(first="Jana")
    for who in (users["club_admin"], users["turnen_head"], users["parent"]):
        with pytest.raises(PermissionDenied):
            consents.record_application(person, made, version, True, who, timezone.localdate())
    other = consent(name="Andere")
    with pytest.raises(ValueError):
        consents.record_application(person, other, version, True, users["club_head"], timezone.localdate())
    assert not ConsentRecord.objects.exists()
