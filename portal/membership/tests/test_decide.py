"""Mitgliedsanträge entscheiden (nur Vereinsleiter): Doppelungen, Annehmen mit Zusammenführen, Minderjährige,
Teilannahme, Ablehnen, Einwilligungen, Mandat, Tarif, Einladung, Benachrichtigungen, Seiten und „Zu tun“."""

from __future__ import annotations

import re
from datetime import date, timedelta

import pytest
from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import Invitation, User
from portal.accounts.tests.factories import make_user
from portal.compliance.models import ConsentRecord
from portal.core import todo
from portal.core.models import AuditEntry
from portal.events.models import GuestProfile
from portal.membership import mandates, services, tariffs
from portal.membership.models import (
    Decision,
    Mandate,
    MandateKind,
    MembershipRequest,
    RequestStatus,
    TariffAssignment,
)
from portal.notifications.models import SentNotification
from portal.people.models import (
    ClubMembership,
    DepartmentMembership,
    Person,
    Representation,
    RoleAssignment,
    RoleKind,
)

from .test_apply import ADULT, IBAN, _adult, _consent_template, _data

pytestmark = pytest.mark.django_db

CHILD_BORN = date(2016, 3, 1)


@pytest.fixture(autouse=True)
def _immediate_on_commit(monkeypatch):
    """Mails und Benachrichtigungen nach dem Commit sofort verschicken (die Tests laufen in einer Transaktion)."""
    monkeypatch.setattr(transaction, "on_commit", lambda func, using=None, robust=False: func())


def _public(open_club, **over):
    """Öffentlicher Antrag, per Mail bestätigt."""
    found = services.submit_public(_data(open_club, **over), ip="1.2.3.4")
    return services.confirm(found.confirm_token)


def _minor(open_club, guardian_email="gerda@example.org", **over):
    child = {**_data(open_club)["applicant"], "first_name": "Ben", "birth_date": CHILD_BORN, "email": ""}
    guardian = {"first_name": "Gerda", "last_name": "Neu", "email": guardian_email, "phone": "0401 1"}
    return _public(open_club, applicant=child, guardian=guardian, club_tariff=open_club["youth"].pk, **over)


def _all(found, accept=True, day=None, reason=""):
    day = day or timezone.localdate()
    return {item.pk: (accept, day, item.tariff, reason) for item in found.items.all()}


def _decide(found, head, items=None, **kwargs):
    kwargs.setdefault("target", None)
    kwargs.setdefault("field_choices", {})
    kwargs.setdefault("guardian_target", None)
    return services.decide(found, items=items if items is not None else _all(found), by=head, **kwargs)


def _guest(first="Erika", last="Neu", birth=ADULT):
    person = Person.objects.create(first_name=first, last_name=last, birth_date=birth)
    GuestProfile.objects.create(person=person, home_club="SV Nachbarort")
    RoleAssignment.objects.create(person=person, kind=RoleKind.GUEST, department=None)
    return person


def _item(found, department):
    return found.items.get(department=department)


# Doppelungen


def test_duplicates_by_name_and_birth_date_email_and_guests(open_club, users, turnen):
    same = Person.objects.create(first_name="erika", last_name="NEU", birth_date=ADULT)
    mailed = Person.objects.create(first_name="Eri", last_name="Anders", email="Erika@example.org")
    guest = _guest()
    Person.objects.create(first_name="Erika", last_name="Neu", birth_date=date(1991, 1, 1))  # anderes Datum
    found = _public(open_club)
    assert {person.pk for person in services.duplicates(found)} == {same.pk, mailed.pk, guest.pk}
    # Auch für die erziehungsberechtigte Person: Benutzer mit der Adresse oder gleicher Name.
    parent = users["parent"].person
    minor = _minor(open_club, guardian_email="PARENT@example.org")
    assert parent in services.guardian_duplicates(minor)
    assert services.guardian_duplicates(found) == []
    # Antrag unter „Ich“ für eine bekannte Person: keine Doppelungen.
    member = _adult(users["athletics_member"].person)
    own = services.submit_own(
        member, _data(open_club, departments={turnen.pk: open_club["turnen"].pk}), by=users["athletics_member"]
    )
    assert services.duplicates(own) == [] and services.guardian_duplicates(own) == []


# Annehmen


def test_accept_new_adult_person(open_club, users):
    head = users["club_head"]
    found = _public(open_club)
    mail.outbox.clear()
    day = timezone.localdate()

    decided = _decide(found, head)

    person = decided.person
    assert person is not None and (person.first_name, person.last_name, person.birth_date) == ("Erika", "Neu", ADULT)
    assert (person.city, person.email) == ("Musterstadt", "erika@example.org")
    assert decided.status == RequestStatus.ACCEPTED and decided.decided_by == head and decided.decided_at
    assert [item.decision for item in decided.items.all()] == [Decision.ACCEPTED]
    assert ClubMembership.objects.get(person=person).joined_on == day
    assert TariffAssignment.objects.get(person=person, department=None).tariff == open_club["adult"]
    mandate = Mandate.objects.get(person=person)
    assert re.fullmatch(rf"M-{day.year}-00001", mandate.reference)
    assert mandate.reference in mandate.text and "{Mandatsreferenz}" not in mandate.text
    assert mandate.bank() == ("Erika Neu", IBAN) and IBAN not in mandate.iban_encrypted
    assert mandate.kind == MandateKind.REQUEST and mandate.is_active
    assert mandates.masked(mandate) == "•••• 3000"
    invitation = Invitation.objects.get(person=person)
    assert invitation.email == "erika@example.org"
    subjects = [message.subject for message in mail.outbox]
    result = next(message for message in mail.outbox if "Mitgliedsantrag" in message.subject)
    assert result.to == ["erika@example.org"] and "angenommen" in result.body
    assert len(subjects) == 2  # Ergebnis und Einladung
    for message in mail.outbox:
        assert IBAN not in message.body and "3000" not in message.body
    entry = AuditEntry.objects.get(action="request_decide")
    assert entry.person_id == person.pk and entry.actor_id == head.pk
    assert not AuditEntry.objects.filter(summary__contains=IBAN).exists()


def test_merge_with_existing_person_by_field_choice(open_club, users):
    existing = Person.objects.create(
        first_name="Erika", last_name="Neu", birth_date=ADULT, street="Altweg 2", phone="0401", city=""
    )
    applicant = {**_data(open_club)["applicant"], "phone": "0402"}
    found = _public(open_club, applicant=applicant)
    rows = {row.name: row for row in services.compare(found, existing)}
    assert rows["phone"].stored == "0401" and rows["phone"].applied == "0402" and rows["phone"].choice
    assert rows["city"].stored == "" and rows["city"].applied == "Musterstadt" and not rows["city"].choice
    assert "first_name" not in rows

    count = Person.objects.count()
    _decide(found, users["club_head"], target=existing, field_choices={"phone": "take", "street": "keep"})

    existing.refresh_from_db()
    assert Person.objects.count() == count
    assert (existing.phone, existing.street, existing.city) == ("0402", "Altweg 2", "Musterstadt")
    assert existing.email == ""  # die E-Mail-Adresse nur nach ausdrücklicher Wahl (Gesamtprüfung I2)
    assert MembershipRequest.objects.get(pk=found.pk).person == existing
    assert ClubMembership.objects.filter(person=existing).exists()


def test_merge_only_with_shown_duplicates(open_club, users):
    stranger = Person.objects.create(first_name="Otto", last_name="Fremd")
    found = _public(open_club)
    with pytest.raises(ValidationError):
        _decide(found, users["club_head"], target=stranger)
    assert not ClubMembership.objects.filter(person=stranger).exists()
    assert MembershipRequest.objects.get(pk=found.pk).decided_at is None


def test_guest_becomes_member(open_club, users):
    guest = _guest()
    found = _public(open_club)
    _decide(found, users["club_head"], target=guest)
    assert not RoleAssignment.objects.filter(person=guest, kind=RoleKind.GUEST).exists()
    assert not GuestProfile.objects.filter(person=guest).exists()
    assert ClubMembership.objects.filter(person=guest).exists()


def test_reentry_after_resignation(open_club, users):
    member = _adult(users["athletics_member"].person)
    left = timezone.localdate() - timedelta(days=30)
    ClubMembership.objects.filter(person=member).update(left_on=left)
    DepartmentMembership.objects.filter(person=member).update(left_on=left)
    found = services.submit_own(member, _data(open_club), by=users["athletics_member"])
    assert [item.department for item in found.items.all()] == [None]

    _decide(found, users["club_head"])

    club = ClubMembership.objects.get(person=member)
    assert club.left_on is None and club.joined_on == timezone.localdate()
    assert not Invitation.objects.filter(person=member).exists()  # hat schon einen Zugang


# Minderjährige


def test_minor_with_existing_parent_gets_only_representation(open_club, users):
    parent = users["parent"].person
    found = _minor(open_club, guardian_email="parent@example.org")
    count = Person.objects.count()
    mail.outbox.clear()

    decided = _decide(found, users["club_head"], guardian_target=parent)

    child = decided.person
    assert Person.objects.count() == count + 1 and child.first_name == "Ben"
    assert Representation.objects.filter(representative=parent, represented=child).exists()
    assert not Invitation.objects.exists()  # die Elternperson hat schon einen Zugang, das Kind wird nicht eingeladen
    assert [message.to for message in mail.outbox] == [["parent@example.org"]]


def test_minor_with_new_guardian_invites_guardian(open_club, users):
    found = _minor(open_club)
    decided = _decide(found, users["club_head"])
    child = decided.person
    guardian = Person.objects.get(first_name="Gerda", last_name="Neu")
    assert (guardian.email, guardian.phone) == ("gerda@example.org", "0401 1")
    assert not ClubMembership.objects.filter(person=guardian).exists()
    assert Representation.objects.filter(representative=guardian, represented=child).exists()
    assert list(Invitation.objects.values_list("person_id", "email")) == [(guardian.pk, "gerda@example.org")]


def test_guardian_target_only_from_duplicates(open_club, users):
    found = _minor(open_club)
    with pytest.raises(ValidationError):
        _decide(found, users["club_head"], guardian_target=users["athletics_member"].person)


def test_new_child_under_me_is_represented_by_applicant(open_club, users):
    parent = users["parent"]
    child = {**_data(open_club)["applicant"], "first_name": "Ben", "birth_date": CHILD_BORN, "email": ""}
    found = services.submit_own(None, _data(open_club, applicant=child, club_tariff=open_club["youth"].pk), by=parent)
    mail.outbox.clear()

    decided = _decide(found, users["club_head"])

    assert Representation.objects.filter(representative=parent.person, represented=decided.person).exists()
    assert not Invitation.objects.exists()
    assert SentNotification.objects.filter(user=parent, kind="membership").exists()


# Teilannahme, Ablehnen


def test_partial_accept(open_club, users, turnen):
    found = _public(open_club, departments={turnen.pk: open_club["turnen"].pk})
    club, gym = _item(found, None), _item(found, turnen)
    day = timezone.localdate()
    items = {club.pk: (True, day, club.tariff, ""), gym.pk: (False, None, None, "Die Gruppe ist voll.")}
    mail.outbox.clear()

    decided = _decide(found, users["club_head"], items=items)

    assert decided.status == RequestStatus.PARTLY
    assert ClubMembership.objects.filter(person=decided.person).exists()
    assert not DepartmentMembership.objects.filter(person=decided.person).exists()
    gym.refresh_from_db()
    assert gym.decision == Decision.REJECTED and gym.reason == "Die Gruppe ist voll."
    result = next(message for message in mail.outbox if "Mitgliedsantrag" in message.subject)
    assert "Die Gruppe ist voll." in result.body
    assert not SentNotification.objects.filter(user=users["turnen_head"]).exists()


def test_department_heads_hear_of_new_members(open_club, users, turnen):
    found = _public(open_club, departments={turnen.pk: open_club["turnen"].pk})
    decided = _decide(found, users["club_head"])
    assert DepartmentMembership.objects.get(person=decided.person, department=turnen)
    assert TariffAssignment.objects.get(person=decided.person, department=turnen).tariff == open_club["turnen"]
    sent = SentNotification.objects.get(user=users["turnen_head"])
    assert "Turnen" in sent.title and sent.kind == "membership"
    assert not SentNotification.objects.filter(user=users["turnen_admin"]).exists()


def test_tariff_changed_on_accept(open_club, users):
    found = _public(open_club)
    item = found.items.get()
    other = open_club["youth"]
    _decide(found, users["club_head"], items={item.pk: (True, timezone.localdate(), other, "")})
    item.refresh_from_db()
    assert item.tariff == other
    assert TariffAssignment.objects.get(department=None).tariff == other
    with pytest.raises(ValidationError):
        found2 = _public(open_club)
        item2 = found2.items.get()
        _decide(found2, users["club_head"], items={item2.pk: (True, timezone.localdate(), open_club["turnen"], "")})


def test_reject_with_reason(open_club, users):
    found = _public(open_club)
    item = found.items.get()
    with pytest.raises(ValidationError):
        _decide(found, users["club_head"], items={item.pk: (False, None, None, "")})
    count = Person.objects.count()
    mail.outbox.clear()

    decided = _decide(found, users["club_head"], items={item.pk: (False, None, None, "Bitte melde dich zuerst.")})

    assert decided.status == RequestStatus.REJECTED and decided.reject_reason == "Bitte melde dich zuerst."
    assert decided.person is None and Person.objects.count() == count
    assert not Mandate.objects.exists() and not Invitation.objects.exists()
    assert [message.to for message in mail.outbox] == [["erika@example.org"]]
    assert "abgelehnt" in mail.outbox[0].body and "Bitte melde dich zuerst." in mail.outbox[0].body


def test_department_needs_club_on_decide(open_club, users, turnen):
    found = _public(open_club, departments={turnen.pk: open_club["turnen"].pk})
    club, gym = _item(found, None), _item(found, turnen)
    items = {club.pk: (False, None, None, "Nein"), gym.pk: (True, timezone.localdate(), gym.tariff, "")}
    with pytest.raises(ValidationError):
        _decide(found, users["club_head"], items=items)
    assert MembershipRequest.objects.get(pk=found.pk).decided_at is None
    assert not Person.objects.filter(first_name="Erika").exists()
    with pytest.raises(ValidationError):  # nicht über alle Mitgliedschaften entschieden
        _decide(found, users["club_head"], items={club.pk: (True, timezone.localdate(), club.tariff, "")})


def test_existing_member_department_only(open_club, users, turnen):
    member = _adult(users["athletics_member"].person)
    found = services.submit_own(
        member, _data(open_club, departments={turnen.pk: open_club["turnen"].pk}), by=users["athletics_member"]
    )
    _decide(found, users["club_head"])
    assert DepartmentMembership.objects.filter(person=member, department=turnen, left_on__isnull=True).exists()
    assert ClubMembership.objects.filter(person=member).count() == 1
    assert SentNotification.objects.filter(user=users["turnen_head"]).exists()
    assert SentNotification.objects.filter(user=users["athletics_member"], kind="membership").exists()


def test_only_club_head_decides_and_only_once(open_club, users):
    found = _public(open_club)
    for name in ("club_admin", "turnen_head", "parent"):
        with pytest.raises(PermissionDenied):
            _decide(found, users[name])
    _decide(found, users["club_head"])
    with pytest.raises(ValidationError, match="schon entschieden"):
        _decide(found, users["club_head"])
    assert ClubMembership.objects.filter(person__first_name="Erika").count() == 1


def test_consents_recorded_for_accepted_memberships(open_club, users, turnen):
    photos = _consent_template(None, "club_members", "Fotos")
    gym = _consent_template(turnen, "department_members", "Turnfotos")
    found = _public(
        open_club, departments={turnen.pk: open_club["turnen"].pk}, consents={photos.pk: True, gym.pk: False}
    )
    club, department = _item(found, None), _item(found, turnen)
    items = {club.pk: (True, timezone.localdate(), club.tariff, ""), department.pk: (False, None, None, "Voll")}

    decided = _decide(found, users["club_head"], items=items)

    record = ConsentRecord.objects.get()
    assert record.person == decided.person and record.version.template == photos and record.granted
    assert record.recorded_by is None and record.recorded_by_name == "Erika Neu"


def test_consents_of_minor_name_guardian(open_club, users):
    photos = _consent_template(None, "club_members", "Fotos")
    found = _minor(open_club, consents={photos.pk: True})
    _decide(found, users["club_head"])
    record = ConsentRecord.objects.get()
    assert record.guardian_name == "Gerda Neu" and record.person.first_name == "Ben"


def test_invitation_problem_is_reported_not_fatal(open_club, users):
    taken = _data(open_club)["applicant"] | {"email": "club-admin@example.org"}  # gehört einem anderen Benutzer
    found = _public(open_club, applicant=taken)
    decided = _decide(found, users["club_head"])
    assert decided.status == RequestStatus.ACCEPTED and not Invitation.objects.exists()
    assert decided.notes and "Einladung" in decided.notes[0]


# Mandate und Tarife


def test_mandate_reference_never_reused_and_previous_ends(open_club, users, settings):
    first = _decide(_public(open_club), users["club_head"])
    year = timezone.localdate().year
    mandate = Mandate.objects.get(person=first.person)
    assert mandate.reference == f"M-{year}-00001"
    mandate.delete()
    member = _adult(users["athletics_member"].person)
    old = Mandate.objects.create(
        person=member, holder_encrypted="x", iban_encrypted="x", reference="ALT-1", granted_on=date(2020, 1, 1),
        kind=MandateKind.PAPER,
    )  # fmt: skip
    second = mandates.create_from_request(MembershipRequest.objects.get(pk=first.pk), member, by=users["club_head"])
    assert second.reference == f"M-{year}-00002"
    old.refresh_from_db()
    assert old.ended_on == timezone.localdate() and old.ended_reason
    settings.SECRET_KEY = "ein-anderer-schluessel"
    assert mandates.masked(second) == "Bankdaten nicht lesbar (Geheimschlüssel geändert)"


def test_tariff_assign(open_club, users, turnen, person):
    head = users["club_head"]
    found = tariffs.assign(person, None, open_club["adult"], by=head, since=date(2025, 1, 1))
    assert (found.tariff, found.since) == (open_club["adult"], date(2025, 1, 1))
    tariffs.assign(person, None, open_club["adult"], by=head)  # unverändert: kein Eintrag
    changed = tariffs.assign(person, None, open_club["youth"], by=head)
    assert changed.pk == found.pk and changed.tariff == open_club["youth"]
    entries = AuditEntry.objects.filter(action="tariff_assign", person_id=person.pk)
    assert entries.count() == 2
    assert entries.order_by("pk").last().changes["Tarif"] == ["Erwachsene", "Jugend"]
    with pytest.raises(ValidationError):
        tariffs.assign(person, None, open_club["turnen"], by=head)
    with pytest.raises(ValidationError):
        tariffs.assign(person, turnen, open_club["adult"], by=head)
    tariffs.assign(person, turnen, open_club["turnen"], by=head)
    assert TariffAssignment.objects.filter(person=person).count() == 2
    with pytest.raises(IntegrityError), transaction.atomic():
        TariffAssignment.objects.create(person=person, department=None, tariff=open_club["adult"], since=date.today())


# Seiten


def test_requests_tab_open_and_decided(open_club, users, client_for):
    first = _public(open_club)
    second = _public(open_club, applicant=_data(open_club)["applicant"] | {"first_name": "Frida"})
    _decide(second, users["club_head"])
    page = client_for("club_head").get(reverse("membership_requests"))
    assert page.status_code == 200
    assert reverse("membership_request", args=[first.pk]) in page.text and "Frida" not in page.text
    decided = client_for("club_head").get(reverse("membership_requests") + "?stand=entschieden")
    assert "Frida" in decided.text and reverse("membership_request", args=[first.pk]) not in decided.text
    assert client_for("club_admin").get(reverse("membership_requests")).status_code == 200
    assert client_for("turnen_head").get(reverse("membership_requests")).status_code == 404


def test_requests_tab_query_count_fixed(open_club, users, client_for, turnen):
    _public(open_club, departments={turnen.pk: open_club["turnen"].pk})
    client = client_for("club_head")

    def count():
        with CaptureQueriesContext(connection) as queries:
            client.get(reverse("membership_requests"))
        return len(queries)

    count()  # erste Anfrage: Sitzung und Zwischenspeicher
    small = count()
    _public(open_club, applicant=_data(open_club)["applicant"] | {"first_name": "Frida"},
            departments={turnen.pk: open_club["turnen"].pk})  # fmt: skip
    assert count() == small


def test_request_page_shows_duplicates_and_comparison(open_club, users, client_for):
    existing = Person.objects.create(first_name="Erika", last_name="Neu", birth_date=ADULT, phone="0401")
    found = _public(open_club, applicant=_data(open_club)["applicant"] | {"phone": "0402"})
    url = reverse("membership_request", args=[found.pk])
    page = client_for("club_head").get(url)
    assert page.status_code == 200
    assert "Mögliche Doppelungen" in page.text and "•••• 3000" in page.text and IBAN not in page.text
    assert f"?ziel={existing.pk}" in page.text and "Annehmen" in page.text
    compared = client_for("club_head").get(f"{url}?ziel={existing.pk}")
    assert "0401" in compared.text and "0402" in compared.text and 'name="field-phone"' in compared.text
    admin = client_for("club_admin").get(url)
    assert admin.status_code == 200 and 'name="item-' not in admin.text and "•••• 3000" in admin.text
    assert client_for("turnen_head").get(url).status_code == 404
    draft = services.submit_public(_data(open_club), ip="5.6.7.8")
    assert client_for("club_head").get(reverse("membership_request", args=[draft.pk])).status_code == 404


def test_decide_through_page(open_club, users, client_for, turnen):
    existing = Person.objects.create(first_name="Erika", last_name="Neu", birth_date=ADULT, phone="0401")
    found = _public(open_club, departments={turnen.pk: open_club["turnen"].pk},
                    applicant=_data(open_club)["applicant"] | {"phone": "0402"})  # fmt: skip
    club, gym = _item(found, None), _item(found, turnen)
    url = reverse("membership_request", args=[found.pk])
    day = timezone.localdate().isoformat()
    data = {
        "target": str(existing.pk),
        "guardian_target": "",
        "field-phone": "take",
        f"item-{club.pk}-decision": "accept",
        f"item-{club.pk}-joined_on": day,
        f"item-{club.pk}-tariff": str(club.tariff_id),
        f"item-{club.pk}-reason": "",
        f"item-{gym.pk}-decision": "reject",
        f"item-{gym.pk}-joined_on": day,
        f"item-{gym.pk}-tariff": str(gym.tariff_id),
        f"item-{gym.pk}-reason": "",
    }
    assert client_for("club_admin").post(url, data).status_code == 403
    assert client_for("turnen_head").post(url, data).status_code == 404
    assert Client().post(url, data).status_code == 302  # zur Anmeldung
    missing = client_for("club_head").post(url, data)
    assert missing.status_code == 200 and "Begründung" in missing.text
    assert MembershipRequest.objects.get(pk=found.pk).decided_at is None
    data[f"item-{gym.pk}-reason"] = "Die Gruppe ist voll."
    response = client_for("club_head").post(url, data)
    assert response.status_code == 302 and response.url == reverse("membership_requests")
    existing.refresh_from_db()
    assert existing.phone == "0402"
    assert MembershipRequest.objects.get(pk=found.pk).status == RequestStatus.PARTLY
    after = client_for("club_head").get(url)
    assert after.status_code == 200 and 'name="item-' not in after.text and "teilweise angenommen" in after.text
    assert client_for("club_head").post(url, data).status_code == 200  # schon entschieden: Meldung, kein Fehler


# „Zu tun“


def test_todo_requests_to_decide(open_club, users):
    def texts(name):
        user = User.objects.get(pk=users[name].pk)
        return [item.text for item in todo.collect(user)]

    found = _public(open_club)
    assert "Mitgliedsantrag entscheiden" in texts("club_head")
    _public(open_club, applicant=_data(open_club)["applicant"] | {"first_name": "Frida"})
    services.submit_public(_data(open_club), ip="9.9.9.9")  # unbestätigt: zählt nicht
    assert "2 Mitgliedsanträge entscheiden" in texts("club_head")
    for name in ("club_admin", "turnen_head", "parent"):
        assert not any("Mitgliedsantr" in text for text in texts(name)), name
    head = User.objects.get(pk=users["club_head"].pk)
    entry = next(item for item in todo.collect(head) if "Mitgliedsanträge" in item.text)
    assert entry.url == reverse("membership_requests") and entry.area_scope == "verein"
    _decide(found, users["club_head"])
    assert "Mitgliedsantrag entscheiden" in texts("club_head")


def test_todo_query_count_fixed(open_club, users):
    _public(open_club)

    def count():
        head = User.objects.get(pk=users["club_head"].pk)
        with CaptureQueriesContext(connection) as queries:
            todo.collect(head)
        return len(queries)

    small = count()
    _public(open_club, applicant=_data(open_club)["applicant"] | {"first_name": "Frida"})
    assert count() == small


# Fix-Runde 1


def test_existing_member_public_request_merged(open_club, users, turnen, client_for):
    """Bestandsmitglied stellt öffentlich Verein und Abteilung: Der Posten „Verein“ ist schon erledigt."""
    member = _adult(users["athletics_member"].person)
    applicant = _data(open_club)["applicant"] | {"first_name": member.first_name, "last_name": member.last_name}
    found = _public(open_club, applicant=applicant, departments={turnen.pk: open_club["turnen"].pk})
    assert member in services.duplicates(found)
    page = client_for("club_head").get(reverse("membership_request", args=[found.pk]) + f"?ziel={member.pk}")
    assert "schon Vereinsmitglied" in page.text

    decided = _decide(found, users["club_head"], target=member)

    club = ClubMembership.objects.get(person=member)
    assert club.joined_on == date(2020, 1, 1) and club.left_on is None
    assert DepartmentMembership.objects.filter(person=member, department=turnen).exists()
    item = _item(decided, None)
    assert item.decision == Decision.ACCEPTED and item.reason == services.ALREADY_MEMBER_NOTE
    assert TariffAssignment.objects.get(person=member, department=None).tariff == open_club["adult"]
    assert decided.status == RequestStatus.ACCEPTED


def test_existing_member_keeps_club_tariff_and_may_reject_club(open_club, users, turnen):
    member = _adult(users["athletics_member"].person)
    tariffs.assign(member, None, open_club["youth"], by=users["club_head"])
    applicant = _data(open_club)["applicant"] | {"first_name": member.first_name, "last_name": member.last_name}
    found = _public(open_club, applicant=applicant, departments={turnen.pk: open_club["turnen"].pk})
    club, gym = _item(found, None), _item(found, turnen)
    day = timezone.localdate()
    items = {club.pk: (False, None, None, "Schon Mitglied."), gym.pk: (True, day, gym.tariff, "")}
    _decide(found, users["club_head"], items=items, target=member)
    assert DepartmentMembership.objects.filter(person=member, department=turnen).exists()
    assert TariffAssignment.objects.get(person=member, department=None).tariff == open_club["youth"]
    # Mit künftigem Austritt gilt die Person weiter als Mitglied.
    ClubMembership.objects.filter(person=member).update(left_on=day + timedelta(days=60))
    second = _public(open_club, applicant=applicant | {"first_name": member.first_name})
    _decide(second, users["club_head"], target=member)
    assert ClubMembership.objects.get(person=member).left_on == day + timedelta(days=60)


def test_minor_turned_adult_invited_at_own_address(open_club, users):
    found = _minor(open_club)
    found.applicant["birth_date"] = "2000-01-01"
    found.applicant["email"] = "ben@example.org"
    found.save()
    mail.outbox.clear()
    decided = _decide(found, users["club_head"])
    assert not Representation.objects.filter(represented=decided.person).exists()
    assert list(Invitation.objects.values_list("person_id", "email")) == [(decided.person.pk, "ben@example.org")]
    assert all(message.to != ["gerda@example.org"] for message in mail.outbox)
    assert any(message.to == ["ben@example.org"] and "Mitgliedsantrag" in message.subject for message in mail.outbox)


def test_minor_turned_adult_without_address_gets_note(open_club, users):
    found = _minor(open_club)
    found.applicant["birth_date"] = "2000-01-01"
    found.save()
    mail.outbox.clear()
    decided = _decide(found, users["club_head"])
    assert not Invitation.objects.exists() and not mail.outbox
    assert any("Einladung" in note for note in decided.notes)
    assert any("Ergebnis" in note for note in decided.notes)


def test_merge_with_adult_birth_date_kept(open_club, users):
    existing = Person.objects.create(first_name="Benjamin", last_name="Neu", birth_date=ADULT, email="ben@example.org")
    child = {**_data(open_club)["applicant"], "first_name": "Ben", "birth_date": CHILD_BORN, "email": "ben@example.org"}
    guardian = {"first_name": "Gerda", "last_name": "Neu", "email": "gerda@example.org", "phone": ""}
    found = _public(open_club, applicant=child, guardian=guardian, club_tariff=open_club["youth"].pk)
    assert existing in services.duplicates(found)
    _decide(found, users["club_head"], target=existing, field_choices={"birth_date": "keep", "first_name": "keep"})
    existing.refresh_from_db()
    assert existing.birth_date == ADULT
    assert not Representation.objects.filter(represented=existing).exists()
    assert list(Invitation.objects.values_list("person_id", "email")) == [(existing.pk, "ben@example.org")]


def test_merge_with_kept_other_email_does_not_invite(open_club, users):
    """Gespeicherte Adresse weicht vom Antrag ab: keine Einladung, Hinweis (Gesamtprüfung I2)."""
    existing = Person.objects.create(first_name="Erika", last_name="Neu", birth_date=ADULT, email="alt@example.org")
    found = _public(open_club)
    decided = _decide(found, users["club_head"], target=existing, field_choices={"email": "keep"})
    assert not Invitation.objects.exists() and any("Einladung" in note for note in decided.notes)


def test_nobody_decides_own_matter(open_club, users, client_for):
    head = users["club_head"]
    other = make_user("zweite-leitung@example.org", RoleKind.CLUB_HEAD, first_name="Zora")
    child = {**_data(open_club)["applicant"], "first_name": "Ben", "birth_date": CHILD_BORN, "email": ""}
    own_child = services.submit_own(None, _data(open_club, applicant=child, club_tariff=open_club["youth"].pk), by=head)
    head.person.birth_date = ADULT
    head.person.save()
    own = services.submit_own(head.person, _data(open_club), by=head)
    public = _public(open_club, applicant=_data(open_club)["applicant"] | {"email": head.email})
    assert head.person in services.duplicates(public)
    for found, target in ((own_child, None), (own, None), (public, head.person)):
        with pytest.raises(PermissionDenied):
            _decide(found, head, target=target)
    url = reverse("membership_request", args=[own.pk])
    page = client_for("club_head").get(url)
    assert page.status_code == 200 and 'name="item-' not in page.text and "eigene" in page.text
    assert client_for("club_head").post(url, {}).status_code == 403
    texts = [item.text for item in todo.collect(User.objects.get(pk=head.pk))]
    assert not any("Mitgliedsantr" in text for text in texts)  # alle drei sind eigene Sachen
    others = [item.text for item in todo.collect(User.objects.get(pk=other.pk))]
    assert "3 Mitgliedsanträge entscheiden" in others
    _decide(own, other)
    assert MembershipRequest.objects.get(pk=own.pk).status == RequestStatus.ACCEPTED


def test_tariff_assign_updates_since(open_club, users, person):
    head = users["club_head"]
    tariffs.assign(person, None, open_club["adult"], by=head, since=date(2025, 1, 1))
    found = tariffs.assign(person, None, open_club["adult"], by=head, since=date(2025, 3, 1))
    assert found.since == date(2025, 3, 1)
    entry = AuditEntry.objects.filter(action="tariff_assign").order_by("pk").last()
    assert entry.changes == {"Seit": ["01.01.2025", "01.03.2025"]}


# Fix-Runde 2


def _member_applicant(open_club, member):
    return _data(open_club)["applicant"] | {"first_name": member.first_name, "last_name": member.last_name}


def test_former_member_rejoins_after_leaving(open_club, users):
    """Austritt schon wirksam (gestern): Wiedereintritt über ``join_club``."""
    member = _adult(users["athletics_member"].person)
    left = timezone.localdate() - timedelta(days=1)
    ClubMembership.objects.filter(person=member).update(left_on=left)
    DepartmentMembership.objects.filter(person=member).update(left_on=left)
    found = _public(open_club, applicant=_member_applicant(open_club, member))
    item = found.items.get()
    rejoin = timezone.localdate()
    decided = _decide(found, users["club_head"], target=member, items={item.pk: (True, rejoin, item.tariff, "")})
    club = ClubMembership.objects.get(person=member)
    assert (club.joined_on, club.left_on) == (rejoin, None)
    item.refresh_from_db()
    assert item.reason == "" and item.joined_on == rejoin
    assert not any("Austritt zum" in note for note in decided.notes)


def test_resigned_member_later_entry_is_no_interruption(open_club, users, client_for):
    """Austritt noch nicht wirksam, Eintritt nach dem Austritt gewählt: trotzdem „schon Mitglied“, das Datum zählt
    nicht, die Mitgliedschaft läuft ohne Unterbrechung weiter, deutlicher Hinweis."""
    member = _adult(users["athletics_member"].person)
    left = timezone.localdate() + timedelta(days=60)
    ClubMembership.objects.filter(person=member).update(left_on=left)
    found = _public(open_club, applicant=_member_applicant(open_club, member))
    page = client_for("club_head").get(reverse("membership_request", args=[found.pk]) + f"?ziel={member.pk}")
    assert "Eintrittsdatum beim Verein wird nicht verwendet" in page.text
    item = found.items.get()
    later = left + timedelta(days=1)
    decided = _decide(found, users["club_head"], target=member, items={item.pk: (True, later, item.tariff, "")})
    club = ClubMembership.objects.get(person=member)
    assert (club.joined_on, club.left_on) == (date(2020, 1, 1), left)
    item.refresh_from_db()
    assert item.reason == services.ALREADY_MEMBER_NOTE and item.joined_on == date(2020, 1, 1)
    assert any(f"Austritt zum {left:%d.%m.%Y} erklärt" in note for note in decided.notes)


def test_resigned_member_before_leaving_keeps_resignation(open_club, users, turnen, client_for):
    """Gekündigt, Eintritt vor dem Austritt: „schon Mitglied“ mit deutlichem Hinweis; neue Abteilungen enden mit."""
    member = _adult(users["athletics_member"].person)
    left = timezone.localdate() + timedelta(days=60)
    ClubMembership.objects.filter(person=member).update(left_on=left)
    found = _public(
        open_club, applicant=_member_applicant(open_club, member), departments={turnen.pk: open_club["turnen"].pk}
    )
    page = client_for("club_head").get(reverse("membership_request", args=[found.pk]) + f"?ziel={member.pk}")
    hint = f"Austritt zum {left:%d.%m.%Y} erklärt"
    assert hint in page.text
    mail.outbox.clear()

    decided = _decide(found, users["club_head"], target=member)

    assert ClubMembership.objects.get(person=member).left_on == left
    assert DepartmentMembership.objects.get(person=member, department=turnen).left_on == left
    assert _item(decided, None).reason == services.ALREADY_MEMBER_NOTE
    assert any(hint in note and "Austritte" in note for note in decided.notes)
    result = next(message for message in mail.outbox if "Mitgliedsantrag" in message.subject)
    assert hint in result.body
    assert "Willst du Mitglied bleiben, wende dich bitte an den Verein" in result.body


def test_notification_names_declared_resignation(open_club, users):
    """Unter „Ich“: Die Benachrichtigung nennt den erklärten Austritt wie die Mail."""
    member = _adult(users["athletics_member"].person)
    ClubMembership.objects.filter(person=member).update(left_on=timezone.localdate() - timedelta(days=1))
    found = services.submit_own(member, _data(open_club), by=users["athletics_member"])
    left = timezone.localdate() + timedelta(days=30)
    ClubMembership.objects.filter(person=member).update(left_on=left)  # inzwischen korrigiert: noch Mitglied
    mail.outbox.clear()
    _decide(found, users["club_head"])
    body = next(message.body for message in mail.outbox if "Mitgliedsantrag" in message.subject)
    assert f"Austritt zum {left:%d.%m.%Y} erklärt" in body
    assert "Willst du Mitglied bleiben, wende dich bitte an den Verein" in body


def test_resignation_effective_today_counts_as_member(open_club, users):
    """Grenzfall: Austritt heute – die Person ist heute noch Mitglied, also „schon Mitglied“."""
    member = _adult(users["athletics_member"].person)
    today = timezone.localdate()
    ClubMembership.objects.filter(person=member).update(left_on=today)
    found = _public(open_club, applicant=_member_applicant(open_club, member))
    decided = _decide(found, users["club_head"], target=member)
    assert _item(decided, None).reason == services.ALREADY_MEMBER_NOTE
    assert ClubMembership.objects.get(person=member).left_on == today
    assert any(f"Austritt zum {today:%d.%m.%Y} erklärt" in note for note in decided.notes)


def test_public_request_of_head_is_own_matter(open_club, users, client_for):
    """Öffentlicher Antrag der Vereinsleitung für ein neues Kind (eigene Adresse) – auch ohne gewähltes Ziel."""
    head = users["club_head"]
    other = make_user("zweite-leitung@example.org", RoleKind.CLUB_HEAD, first_name="Zora")
    found = _minor(open_club, guardian_email=head.email.upper())
    with pytest.raises(PermissionDenied):
        _decide(found, head)
    page = client_for("club_head").get(reverse("membership_request", args=[found.pk]))
    assert 'name="item-' not in page.text and "eigene Sache" in page.text
    assert not any("Mitgliedsantr" in item.text for item in todo.collect(User.objects.get(pk=head.pk)))
    assert any("Mitgliedsantrag" in item.text for item in todo.collect(User.objects.get(pk=other.pk)))
    _decide(found, other)


def test_public_request_for_represented_child_is_own_matter(open_club, users, child):
    """Der Antrag betrifft eine Person, die der Vereinsleiter vertritt (unter den Doppelungen)."""
    head = users["club_head"]
    Representation.objects.create(representative=head.person, represented=child)
    applicant = _data(open_club)["applicant"] | {
        "first_name": child.first_name,
        "last_name": child.last_name,
        "birth_date": child.birth_date,
        "email": "",
    }
    guardian = {"first_name": "Gerda", "last_name": "Fremd", "email": "gerda@example.org", "phone": ""}
    found = _public(open_club, applicant=applicant, guardian=guardian, club_tariff=open_club["youth"].pk)
    assert child in services.duplicates(found)
    assert services.is_own_matter(head, found)
    with pytest.raises(PermissionDenied):
        _decide(found, head)
    assert not services.is_own_matter(users["club_admin"], found)


def test_guest_role_ends_before_fields_change(open_club, users):
    """M1: Erst endet die Rolle Gast (``guests.end_guest``), dann ändert ``people`` die Felder."""
    guest = _guest()
    found = _public(open_club, applicant=_data(open_club)["applicant"] | {"phone": "0402"})
    _decide(found, users["club_head"], target=guest)
    actions = list(AuditEntry.objects.filter(person_id=guest.pk).order_by("pk").values_list("action", flat=True))
    assert actions.index("guest_data_delete") < actions.index("person_update")
    assert actions.index("role_remove") < actions.index("person_update")


def test_page_shows_stored_values_after_failed_decision(open_club, users, client_for, turnen):
    """M4: Scheitert das Annehmen nach der Feldwahl, zeigt die Seite die gespeicherten Werte."""
    existing = Person.objects.create(first_name="Erika", last_name="Neu", birth_date=ADULT, phone="0401")
    found = _public(open_club, departments={turnen.pk: open_club["turnen"].pk},
                    applicant=_data(open_club)["applicant"] | {"phone": "0402"})  # fmt: skip
    club, gym = _item(found, None), _item(found, turnen)
    today = timezone.localdate()
    data = {
        "target": str(existing.pk),
        "field-phone": "take",
        f"item-{club.pk}-decision": "accept",
        f"item-{club.pk}-joined_on": today.isoformat(),
        f"item-{club.pk}-tariff": str(club.tariff_id),
        f"item-{gym.pk}-decision": "accept",
        f"item-{gym.pk}-joined_on": (today - timedelta(days=1)).isoformat(),  # vor dem Vereinseintritt
        f"item-{gym.pk}-tariff": str(gym.tariff_id),
    }
    page = client_for("club_head").post(reverse("membership_request", args=[found.pk]), data)
    assert page.status_code == 200 and "vor dem Vereinseintritt" in page.text
    assert "Behalten: 0401" in page.text
    existing.refresh_from_db()
    assert existing.phone == "0401"
