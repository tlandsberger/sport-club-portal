"""Einwilligungen auf der Gast-Seite (Spec 5.4 Gäste, 5.7): volljährig per Klick, minderjährig oder ohne Geburtsdatum
nur mit Name der erziehungsberechtigten Person; Seite nach Vereinseintritt geschlossen; Löschjob nimmt sie mit."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from portal.compliance import catalog, consents
from portal.compliance.models import Audience, Channel, ConsentRecord, Kind
from portal.core.models import AuditEntry
from portal.events import guests
from portal.events.models import GuestProfile
from portal.events.tests import factories as f
from portal.people.models import ClubMembership, Person, RoleAssignment, RoleKind

pytestmark = pytest.mark.django_db

GUARDIAN = "Name der erziehungsberechtigten Person"


def consent(department=None, audiences=(Audience.GUESTS,), name="Fotos", text="Text über Fotos", active=True):
    data = {"kind": Kind.CONSENT, "name": name, "audience": list(audiences), "is_active": active}
    made = catalog.create_template(department, data, None)
    catalog.add_version(made, text, True, None)
    return made


def born(years):
    return date(timezone.localdate().year - years, 1, 1)


def guest(department, *, birth=None, first="Gina", role_days=0):
    person = Person.objects.create(first_name=first, last_name="Gast", birth_date=birth, email="gina@example.org")
    profile = GuestProfile.objects.create(person=person)
    f.role(person, RoleKind.GUEST, department)
    if role_days:
        created = timezone.make_aware(datetime.combine(f.today() - timedelta(days=role_days), time(12)))
        RoleAssignment.objects.filter(person=person).update(created_at=created)
    return profile


def page(profile):
    return reverse("guest_page", args=[profile.token])


def post(profile, template, granted, version=1, follow=True, **extra):
    data = {"abschnitt": "einwilligungen", "template": template.pk, "granted": granted, "version": version, **extra}
    return Client().post(page(profile), data, follow=follow)


def records(profile):
    return ConsentRecord.objects.filter(person_id=profile.person_id)


def test_guest_page_lists_guest_consents(turnen, athletics):
    shown = consent(turnen, name="Fotos Turnen", text="Wir zeigen Fotos vom Turnen.")
    club = consent(None, name="Fotos Verein")
    consent(athletics, name="Fotos Leichtathletik")
    consent(turnen, audiences=(Audience.DEPARTMENT_MEMBERS,), name="Nur Mitglieder")
    consent(turnen, name="Ruhend", active=False)
    profile = guest(turnen, birth=born(30))

    response = Client().get(page(profile))

    html = response.content.decode()
    assert response.status_code == 200
    assert 'id="h-einwilligungen"' in html
    assert shown.name in html and club.name in html
    assert "<details" in html and "Wir zeigen Fotos vom Turnen." in html
    assert "Fotos Leichtathletik" not in html
    assert "Nur Mitglieder" not in html
    assert "Ruhend" not in html
    assert "Einwilligen" in html and "Ablehnen" in html
    assert GUARDIAN not in html  # volljährig: kein Name nötig


def test_guest_without_guest_consents_sees_no_section(turnen):
    consent(turnen, audiences=(Audience.TRAINERS,))
    profile = guest(turnen, birth=born(30))
    assert 'id="h-einwilligungen"' not in Client().get(page(profile)).content.decode()


def test_guest_adult_by_click(turnen):
    photos = consent(turnen)
    profile = guest(turnen, birth=born(30))

    response = post(profile, photos, "1")

    assert response.status_code == 200
    assert "Einwilligung „Fotos“ erteilt." in response.content.decode()
    record = records(profile).get()
    assert record.granted is True
    assert record.channel == Channel.GUEST_PAGE
    assert record.recorded_by is None
    assert record.recorded_by_name == str(profile.person)
    assert record.guardian_name == ""
    html = response.content.decode()
    assert "eingewilligt" in html and "Widerrufen" in html

    # Doppelklick: kein Fehler, kein zweiter Eintrag.
    assert post(profile, photos, "1").status_code == 200
    assert records(profile).count() == 1

    response = post(profile, photos, "0")
    assert "Einwilligung „Fotos“ widerrufen." in response.content.decode()
    assert [row.granted for row in records(profile).order_by("pk")] == [True, False]
    assert "widerrufen" in response.content.decode()


def test_guest_answer_needs_current_version(turnen):
    photos = consent(turnen)
    profile = guest(turnen, birth=born(30))
    catalog.add_version(photos, "Neuer Text", True, None)
    response = post(profile, photos, "1", version=1)
    assert "neue Version" in response.content.decode()
    assert not records(profile).exists()


def test_guest_minor_requires_guardian_name(turnen):
    photos = consent(turnen)
    for birth in (born(10), None):
        profile = guest(turnen, birth=birth)
        assert GUARDIAN in Client().get(page(profile)).content.decode()
        missing = "Gib den Namen der erziehungsberechtigten Person an."
        too_long = "darf höchstens 200 Zeichen haben."
        for name, problem in (("", missing), ("   ", missing), ("x" * 201, too_long)):
            response = post(profile, photos, "1", guardian_name=name)
            assert response.status_code == 200
            assert problem in response.content.decode()
            assert not records(profile).exists()
        response = post(profile, photos, "0", guardian_name="")
        assert not records(profile).exists()

        post(profile, photos, "1", guardian_name="  Gerda Gast  ")
        record = records(profile).get()
        assert record.granted is True
        assert record.guardian_name == "Gerda Gast"
        assert record.recorded_by_name == "Gerda Gast (erziehungsberechtigt)"
        assert record.channel == Channel.GUEST_PAGE and record.recorded_by is None

        # Widerruf ebenfalls nur mit Namen.
        post(profile, photos, "0")
        assert records(profile).count() == 1
        post(profile, photos, "0", guardian_name="Gerd Gast")
        assert [row.granted for row in records(profile).order_by("pk")] == [True, False]
        records(profile).delete()


def test_guest_minor_service_rejects_missing_name(turnen):
    photos = consent(turnen)
    profile = guest(turnen, birth=born(10))
    with pytest.raises(consents.ConsentError):
        consents.answer_as_guest(profile, photos, True, "  ", read_version=1)
    assert not records(profile).exists()


def test_guest_can_revoke_consent_no_longer_asked(turnen):
    photos = consent(turnen)
    profile = guest(turnen, birth=born(30))
    post(profile, photos, "1")
    photos.is_active = False
    photos.save()

    html = Client().get(page(profile)).content.decode()
    assert "Fotos" in html and "Widerrufen" in html and "Einwilligen" not in html
    assert post(profile, photos, "1", follow=False).status_code == 404
    post(profile, photos, "0")
    assert [row.granted for row in records(profile).order_by("pk")] == [True, False]
    # Nach dem Widerruf wird sie nicht mehr angezeigt.
    assert "Fotos" not in Client().get(page(profile)).content.decode()


def test_guest_cannot_answer_foreign_template(turnen, athletics):
    foreign = consent(athletics)
    members_only = consent(turnen, audiences=(Audience.DEPARTMENT_MEMBERS,), name="Nur Mitglieder")
    profile = guest(turnen, birth=born(30))
    for template in (foreign, members_only):
        assert post(profile, template, "1", follow=False).status_code == 404
    assert Client().post(page(profile), {"abschnitt": "einwilligungen", "template": "x"}).status_code == 404
    assert not records(profile).exists()
    with pytest.raises(consents.ConsentError):
        consents.answer_as_guest(profile, foreign, True, "", read_version=1)


def test_guest_bad_granted_value_changes_nothing(turnen):
    photos = consent(turnen)
    profile = guest(turnen, birth=born(30))
    assert post(profile, photos, "ja", follow=False).status_code == 400
    assert not records(profile).exists()


def test_guest_page_closed_after_membership(turnen):
    photos = consent(turnen)
    profile = guest(turnen, birth=born(30))
    post(profile, photos, "1")
    ClubMembership.objects.create(person=profile.person, joined_on=f.today())

    html = Client().get(page(profile)).content.decode()
    assert 'id="h-einwilligungen"' not in html and "Fotos" not in html
    assert post(profile, photos, "0", follow=False).status_code == 404
    assert records(profile).count() == 1


def test_guest_consent_deleted_with_guest(turnen):
    photos = consent(turnen)
    profile = guest(turnen, birth=born(30), role_days=200)
    consents.answer_as_guest(profile, photos, True, "", read_version=1)
    pk = profile.person_id

    assert guests.cleanup() == 1  # Einwilligungen binden nicht

    assert not Person.objects.filter(pk=pk).exists()
    assert not ConsentRecord.objects.filter(person_id=pk).exists()


def test_guest_consent_audited(turnen):
    photos = consent(turnen)
    adult = guest(turnen, birth=born(30))
    minor = guest(turnen, birth=born(10), first="Kim")
    post(adult, photos, "1")
    post(adult, photos, "0")
    post(minor, photos, "1", guardian_name="Gerda Gast")

    rows = AuditEntry.objects.filter(action__startswith="consent_").order_by("pk")
    assert [(row.action, row.person_id, row.actor_id) for row in rows] == [
        ("consent_grant", adult.person_id, None),
        ("consent_decline", adult.person_id, None),
        ("consent_grant", minor.person_id, None),
    ]
    assert "Gast-Seite" in rows[0].summary and "widerrufen" in rows[1].summary
    assert all("Gerda" not in row.summary for row in rows)


@pytest.mark.parametrize("granted", ["1", "0"])
def test_guest_double_submit_says_already_stored(turnen, granted):
    photos = consent(turnen)
    profile = guest(turnen, birth=born(30))
    post(profile, photos, "1")
    if granted == "0":
        post(profile, photos, "0")
    before = records(profile).count()

    content = post(profile, photos, granted).content.decode()

    assert "Einwilligung „Fotos“ ist schon so gespeichert." in content
    assert "Einwilligung „Fotos“ erteilt." not in content and "Einwilligung „Fotos“ abgelehnt." not in content
    assert records(profile).count() == before


def test_guest_can_revoke_with_outdated_version(turnen):
    photos = consent(turnen)
    profile = guest(turnen, birth=born(30))
    post(profile, photos, "1")
    catalog.add_version(photos, "Tippfehler behoben", False, None)

    content = post(profile, photos, "0", version=1).content.decode()

    assert "Einwilligung „Fotos“ widerrufen." in content
    latest = records(profile).latest("pk")
    assert (latest.granted, latest.version.number) == (False, 2)


def test_guest_template_of_deactivated_department_only_for_withdrawal(turnen, athletics):
    granted = consent(turnen, name="Fotos Turnen")
    consent(turnen, name="Video Turnen")
    profile = guest(turnen, birth=born(30))
    f.role(profile.person, RoleKind.GUEST, athletics)
    post(profile, granted, "1")
    turnen.is_active = False
    turnen.save()

    html = Client().get(page(profile)).content.decode()

    assert "Fotos Turnen" in html and "Widerrufen" in html and "Einwilligen" not in html
    assert "Video Turnen" not in html
    post(profile, granted, "0")
    assert [row.granted for row in records(profile).order_by("pk")] == [True, False]
    assert "Fotos Turnen" not in Client().get(page(profile)).content.decode()


def test_guest_of_two_organizers_sees_both_templates(turnen, athletics):
    consent(turnen, name="Fotos Turnen")
    consent(athletics, name="Fotos Leichtathletik")
    profile = guest(turnen, birth=born(30))
    f.role(profile.person, RoleKind.GUEST, athletics)

    html = Client().get(page(profile)).content.decode()

    assert "Fotos Turnen" in html and "Fotos Leichtathletik" in html
