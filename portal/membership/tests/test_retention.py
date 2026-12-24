"""Aufräumen der Mitgliedsanträge (Datenschutz, Aufgabe 6): unbestätigte nach 7 Tagen löschen, abgelehnte 3 Monate nach
der Entscheidung, angenommene auf die Entscheidung reduzieren, IP-Hash nach einem Tag leeren; Seiten nach dem
Reduzieren."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from portal.core import scheduler
from portal.core.models import AuditEntry
from portal.membership import retention, services
from portal.membership.models import MembershipRequest, RequestItem, RequestStatus

from .test_apply import IBAN, _data
from .test_decide import _all, _decide, _minor, _public

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _immediate_on_commit(monkeypatch):
    monkeypatch.setattr(transaction, "on_commit", lambda func, using=None, robust=False: func())


def _draft(open_club, ip="1.2.3.4", **over):
    """Unbestätigter Antrag; je Kennung eine eigene Kontaktadresse (je Adresse höchstens drei unbestätigte
    Anträge in 24 Stunden)."""
    email = f"{over.get('form_key') or 'erika'}@example.org"
    applicant = _data(open_club)["applicant"] | {"email": email}
    return services.submit_public(_data(open_club, applicant=applicant, **over), ip=ip)


def _age(found, **delta):
    MembershipRequest.objects.filter(pk=found.pk).update(created_at=timezone.now() - timedelta(**delta))


def _decided_ago(found, **delta):
    MembershipRequest.objects.filter(pk=found.pk).update(decided_at=timezone.now() - timedelta(**delta))


def test_unconfirmed_requests_deleted_after_seven_days(open_club):
    old = _draft(open_club, form_key="a")
    young = _draft(open_club, form_key="b")
    confirmed = _public(open_club, form_key="c")
    _age(old, days=7, minutes=1)
    _age(young, days=6, hours=23)
    _age(confirmed, days=30)

    result = retention.cleanup()

    assert result.unconfirmed == 1
    assert not MembershipRequest.objects.filter(pk=old.pk).exists()
    assert not RequestItem.objects.filter(request_id=old.pk).exists()
    assert set(MembershipRequest.objects.values_list("pk", flat=True)) == {young.pk, confirmed.pk}
    entry = AuditEntry.objects.get(action="request_cleanup_unconfirmed")
    assert entry.summary == "1 unbestätigter Mitgliedsantrag gelöscht (nicht innerhalb von 7 Tagen bestätigt)"
    assert "Erika" not in entry.summary and entry.person_id is None


def test_rejected_requests_deleted_three_months_after_decision(open_club, users):
    head = users["club_head"]
    old = _public(open_club, form_key="a")
    _decide(old, head, items=_all(old, accept=False, reason="Keine Plätze frei"))
    young = _public(open_club, form_key="b", applicant={**_data(open_club)["applicant"], "first_name": "Jana"})
    _decide(young, head, items=_all(young, accept=False, reason="Keine Plätze frei"))
    open_one = _public(open_club, form_key="c", applicant={**_data(open_club)["applicant"], "first_name": "Ole"})
    _age(open_one, days=200)
    _decided_ago(old, days=93)
    _decided_ago(young, days=80)

    result = retention.cleanup()

    assert result.rejected == 1
    assert not MembershipRequest.objects.filter(pk=old.pk).exists()
    assert MembershipRequest.objects.filter(pk=young.pk).exists()
    assert MembershipRequest.objects.filter(pk=open_one.pk).exists()  # offene bleiben, bis entschieden ist
    assert AuditEntry.objects.filter(action="request_cleanup_rejected").count() == 1


def test_accepted_requests_reduced_to_decision(open_club, users):
    head = users["club_head"]
    found = _minor(open_club)
    _decide(found, head)
    found.refresh_from_db()
    assert found.status == RequestStatus.ACCEPTED and found.iban_encrypted and found.person is not None
    person = found.person

    result = retention.cleanup()

    assert result.reduced == 1
    found.refresh_from_db()
    assert found.applicant == {} and found.guardian is None and found.email == ""
    assert found.consents == [] and found.account_holder_encrypted == "" and found.iban_encrypted == ""
    assert found.bic == "" and found.mandate_text == "" and found.ip_hash == "" and found.confirm_token == ""
    assert found.form_key == "" and found.reduced_at is not None
    # Entscheidung bleibt
    assert found.status == RequestStatus.ACCEPTED and found.decided_by == head and found.person == person
    assert [item.decision for item in found.items.all()] == ["accepted"]
    assert found.display_name == person.display_name
    assert AuditEntry.objects.filter(action="request_reduce", person_id=person.pk).count() == 1
    # Ein zweiter Lauf ändert nichts mehr
    assert retention.cleanup().reduced == 0
    assert AuditEntry.objects.filter(action="request_reduce").count() == 1


def test_partly_accepted_request_reduced(open_club, users, turnen):
    found = _public(open_club, departments={turnen.pk: open_club["turnen"].pk})
    items = _all(found)
    turnen_item = found.items.get(department=turnen)
    items[turnen_item.pk] = (False, None, turnen_item.tariff, "Gruppe voll")
    _decide(found, users["club_head"], items=items)
    found.refresh_from_db()
    assert found.status == RequestStatus.PARTLY

    assert retention.cleanup().reduced == 1
    found.refresh_from_db()
    assert found.applicant == {} and found.reduced_at is not None
    assert found.reject_reason == "Gruppe voll"  # Teil der Entscheidung


def test_ip_hash_cleared_after_one_day(open_club):
    old = _draft(open_club, form_key="a")
    young = _draft(open_club, form_key="b")
    _age(old, days=1, minutes=1)
    _age(young, hours=23)

    assert retention.cleanup().ip_hashes == 1

    assert MembershipRequest.objects.get(pk=old.pk).ip_hash == ""
    assert MembershipRequest.objects.get(pk=young.pk).ip_hash == services.ip_hash("1.2.3.4")


def test_daily_job_registered():
    assert retention.daily_job in scheduler._daily


def test_request_page_after_reduction(open_club, users, client_for):
    found = _minor(open_club)
    _decide(found, users["club_head"])
    retention.cleanup()

    for name in ("club_head", "club_admin"):
        page = client_for(name).get(reverse("membership_request", args=[found.pk]))
        assert page.status_code == 200, name
        text = page.text
        assert "Kontakt: ." not in text and "gerda@example.org" not in text
        assert "Die Antragsdaten wurden nach der Entscheidung gelöscht" in text
        assert found.items.get().tariff.name in text
    listing = client_for("club_head").get(reverse("membership_requests") + "?stand=entschieden")
    assert listing.status_code == 200 and "Ben" in listing.text


def test_my_membership_after_reduction(open_club, users, client_for, turnen):
    member = users["athletics_member"].person
    member.birth_date = _data(open_club)["applicant"]["birth_date"]
    member.save()
    found = services.submit_own(
        member, _data(open_club, departments={turnen.pk: open_club["turnen"].pk}), by=users["athletics_member"]
    )
    _decide(found, users["club_head"])
    assert retention.cleanup().reduced == 1

    page = client_for("athletics_member").get(reverse("my_membership"))
    assert page.status_code == 200 and member.display_name in page.text and "Turnen" in page.text
    assert IBAN not in page.text


# Fix-Runde 1


def test_rejected_boundary_day(open_club, users):
    """Abgelehnt am 15.03.: am 14.06. noch da, am 15.06. gelöscht."""
    from datetime import datetime

    head = users["club_head"]
    found = _public(open_club)
    _decide(found, head, items=_all(found, accept=False, reason="Keine Plätze frei"))
    decided = timezone.make_aware(datetime(2026, 3, 15, 23, 30))
    MembershipRequest.objects.filter(pk=found.pk).update(decided_at=decided)

    assert retention.cleanup(timezone.make_aware(datetime(2026, 6, 14, 23, 59))).rejected == 0
    assert MembershipRequest.objects.filter(pk=found.pk).exists()
    assert retention.cleanup(timezone.make_aware(datetime(2026, 6, 15, 0, 1))).rejected == 1
    assert not MembershipRequest.objects.filter(pk=found.pk).exists()


def test_confirm_after_cleanup_race(open_club, monkeypatch):
    """Löscht der Aufräumjob den Antrag zwischen Prüfen und Bestätigen, liefert ``confirm`` ``None`` (kein 500)."""
    found = _draft(open_club)
    original = services.token_state

    def racing(token):
        result = original(token)
        MembershipRequest.objects.filter(pk=found.pk).delete()
        return result

    monkeypatch.setattr(services, "token_state", racing)

    assert services.confirm(found.confirm_token) is None


def test_confirm_race_with_other_confirmation_returns_request(open_club, monkeypatch):
    found = _draft(open_club)
    original = services.token_state

    def racing(token):
        result = original(token)
        MembershipRequest.objects.filter(pk=found.pk).update(
            status=RequestStatus.SUBMITTED, confirmed_at=timezone.now()
        )
        return result

    monkeypatch.setattr(services, "token_state", racing)

    confirmed = services.confirm(found.confirm_token)
    assert confirmed is not None and confirmed.pk == found.pk and confirmed.status == RequestStatus.SUBMITTED
    assert not AuditEntry.objects.filter(action="request_confirm").exists()


def test_reduced_request_valid_and_admin_read_only(open_club, users, client):
    from django.urls import reverse as url_for

    found = _public(open_club)
    _decide(found, users["club_head"])
    retention.cleanup()
    found.refresh_from_db()
    found.full_clean()  # leere Antragsdaten sind gültig

    admin = users["club_admin"]
    admin.is_staff = admin.is_superuser = True
    admin.save()
    client.force_login(admin)
    change = url_for("admin:membership_membershiprequest_change", args=[found.pk])
    page = client.get(change)
    assert page.status_code == 200 and 'name="_save"' not in page.text
    assert "Auf die Entscheidung reduziert" in page.text
    assert client.post(change, {"email": "neu@example.org"}).status_code == 403
