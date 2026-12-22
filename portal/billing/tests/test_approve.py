"""Freigeben, Zurückgeben und Korrektur nach Freigabe (Spec 5.2, 5.3, 5.7)."""

from datetime import date, datetime, time
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from portal.billing import rights, services
from portal.billing.models import Claim, ClaimStatus
from portal.billing.rates import BillingError
from portal.core.models import AuditEntry
from portal.events.tests.factories import client_of, event_of, member, represent, user_of
from portal.people.models import RoleAssignment, RoleKind

from .conftest import add, billable, head_of, held, last_month, make_trainer, worked

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup(turnen, users):
    """Theo (Übungsleiter Turnen) hat den Vormonat eingereicht: 90 Minuten zu 15 €."""
    theo = users["trainer"].person
    function = billable(turnen)
    add(theo, function, date(2020, 1, 1), "15.00", by=users["club_head"])
    month = last_month()
    worked(held(event_of(turnen, title="Turnstunde"), month.replace(day=3)), theo, function, 90)
    claim = services.submit(theo, turnen, month, users["trainer"])
    return {"theo": theo, "function": function, "month": month, "claim": claim}


def claim_url(claim, action=""):
    if action:
        return reverse(f"billing_claim_{action}", args=[claim.pk])
    return reverse("billing_claim", args=[claim.pk])


def own_claim(person, department, users, by):
    """Eingereichte Abrechnung von ``person`` (Übungsleiter mit Satz und einem Einsatz im Vormonat)."""
    make_trainer(person, department)
    function = billable(department, name="Helfer")
    add(person, function, date(2020, 1, 1), "12.00", by=users["club_head"])
    month = last_month()
    worked(held(event_of(department), month.replace(day=4)), person, function, 60)
    return services.submit(person, department, month, by)


def test_who_may_approve(setup, turnen, athletics, users, client_for):
    claim = setup["claim"]
    other_head = head_of(athletics, first="Lena")
    assert client_for("turnen_head").get(claim_url(claim)).status_code == 200
    assert client_for("club_head").get(claim_url(claim)).status_code == 200
    assert client_for("trainer").get(claim_url(claim)).status_code == 200
    for name in ("club_admin", "turnen_admin", "parent", "athletics_member"):
        assert client_for(name).get(claim_url(claim)).status_code == 404, name
        assert client_for(name).post(claim_url(claim, "approve")).status_code == 404, name
    other = client_of(other_head)
    assert other.get(claim_url(claim)).status_code == 404
    assert other.post(claim_url(claim, "approve")).status_code == 404
    # Die Person sieht ihre Abrechnung, gibt sie aber nicht frei.
    assert client_for("trainer").post(claim_url(claim, "approve")).status_code == 403
    assert not rights.can_decide(users["trainer"], claim)
    assert not rights.can_decide(users["club_admin"], claim)
    assert rights.can_decide(users["club_head"], claim)
    with pytest.raises(PermissionDenied):
        services.approve(claim, users["club_admin"])
    claim.refresh_from_db()
    assert claim.status == ClaimStatus.SUBMITTED

    page = client_for("turnen_head").get(claim_url(claim)).text
    assert "Freigeben" in page and "Zurückgeben" in page
    assert "Freigeben" not in client_for("trainer").get(claim_url(claim)).text

    response = client_for("turnen_head").post(claim_url(claim, "approve"))
    assert response.status_code == 302 and response.url == claim_url(claim)
    claim.refresh_from_db()
    assert claim.status == ClaimStatus.APPROVED and claim.decided_by == users["turnen_head"]
    assert claim.decided_by_name == users["turnen_head"].display_name and not claim.self_approved
    assert claim.decided_at is not None
    # Zweites Freigeben: Hinweis statt Fehler
    with pytest.raises(BillingError):
        services.approve(claim, users["club_head"])
    response = client_for("club_head").post(claim_url(claim, "approve"), follow=True)
    assert response.status_code == 200 and "nicht mehr eingereicht" in response.text

    # Vereinsveranstaltung: nur Vereinsleiter
    theo = setup["theo"]
    RoleAssignment.objects.create(person=theo, kind=RoleKind.TRAINER, department=None)
    club_function = billable(None, name="Betreuer")
    add(theo, club_function, date(2020, 1, 1), by=users["club_head"])
    worked(held(event_of(None), setup["month"].replace(day=6)), theo, club_function, 60)
    club_claim = services.submit(theo, None, setup["month"], users["trainer"])
    assert client_for("turnen_head").get(claim_url(club_claim)).status_code == 404
    assert client_for("turnen_head").post(claim_url(club_claim, "approve")).status_code == 404
    assert client_for("club_head").post(claim_url(club_claim, "approve")).status_code == 302
    club_claim.refresh_from_db()
    assert club_claim.status == ClaimStatus.APPROVED


def test_self_approval_flag(turnen, users, client_for):
    tom = users["turnen_head"].person
    claim = own_claim(tom, turnen, users, users["turnen_head"])
    client = client_for("turnen_head")
    assert client.get(claim_url(claim)).status_code == 200
    assert client.post(claim_url(claim, "approve")).status_code == 403
    with pytest.raises(PermissionDenied):
        services.approve(claim, users["turnen_head"])

    RoleAssignment.objects.filter(person=tom, kind=RoleKind.DEPARTMENT_HEAD).update(allows_self_approval=True)
    assert client.post(claim_url(claim, "approve")).status_code == 302
    claim.refresh_from_db()
    assert claim.status == ClaimStatus.APPROVED and claim.self_approved
    entry = AuditEntry.objects.get(action="claim_approve")
    assert "(eigene Freigabe)" in entry.summary and entry.person_id == tom.pk
    assert "eigene Freigabe" in client.get(claim_url(claim)).text


def test_approve_claim_of_represented_person(turnen, users, child, client_for):
    """Abteilungsleiter vertritt einen minderjährigen Übungsleiter: Freigabe nur mit der Einstellung."""
    tom = users["turnen_head"].person
    represent(tom, child)
    claim = own_claim(child, turnen, users, users["parent"])
    head = client_for("turnen_head")
    assert head.get(claim_url(claim)).status_code == 200
    assert head.post(claim_url(claim, "approve")).status_code == 403
    assert head.post(claim_url(claim, "return"), {"feedback": "x", "confirmed": "1"}).status_code == 403
    claim.refresh_from_db()
    assert claim.status == ClaimStatus.SUBMITTED
    # Ein Vereinsleiter, der vertritt, gibt nie frei.
    represent(users["club_head"].person, child)
    assert not rights.can_decide(users["club_head"], claim)
    assert client_for("club_head").post(claim_url(claim, "approve")).status_code == 403

    RoleAssignment.objects.filter(person=tom, kind=RoleKind.DEPARTMENT_HEAD).update(allows_self_approval=True)
    assert head.post(claim_url(claim, "approve")).status_code == 302
    claim.refresh_from_db()
    assert claim.status == ClaimStatus.APPROVED and claim.self_approved


def test_send_back_requires_feedback(setup, users, client_for):
    claim = setup["claim"]
    with pytest.raises(BillingError, match="Rückmeldung"):
        services.send_back(claim, users["turnen_head"], "   ")
    head = client_for("turnen_head")
    response = head.post(claim_url(claim, "return"), {"feedback": "", "confirmed": "1"})
    assert response.status_code == 200 and "Rückmeldung" in response.text
    claim.refresh_from_db()
    assert claim.status == ClaimStatus.SUBMITTED
    assert client_for("trainer").post(claim_url(claim, "return"), {"feedback": "x"}).status_code == 403

    response = head.post(claim_url(claim, "return"), {"feedback": "Bitte die Minuten am 3. prüfen.", "confirmed": "1"})
    assert response.status_code == 302
    claim.refresh_from_db()
    assert claim.status == ClaimStatus.RETURNED and claim.feedback == "Bitte die Minuten am 3. prüfen."
    assert claim.decided_by == users["turnen_head"] and claim.corrected_from is None
    page = client_for("trainer").get(reverse("my_claims")).text
    assert "Bitte die Minuten am 3. prüfen." in page and "zurückgegeben" in page
    # Zurückgegeben: nichts mehr zu entscheiden
    assert not rights.can_decide(users["turnen_head"], claim)
    with pytest.raises(BillingError):
        services.send_back(claim, users["turnen_head"], "Noch einmal")


def test_resubmit_after_return(setup, turnen, users):
    claim, theo, month = setup["claim"], setup["theo"], setup["month"]
    row = claim.lines.get().participation
    services.send_back(claim, users["turnen_head"], "Bitte prüfen")
    assert services.lock_reason(row) is None  # zurückgegeben = wieder offen
    assert claim.lines.get().participation is None  # Verweis gelöst (Ruling R17)
    assert services.months_for(theo)[0].can_submit
    again = services.submit(theo, turnen, month, users["trainer"])
    assert again.pk == claim.pk and again.status == ClaimStatus.SUBMITTED
    assert rights.can_decide(users["turnen_head"], again)
    services.approve(again, users["turnen_head"])
    again.refresh_from_db()
    assert again.status == ClaimStatus.APPROVED and again.corrected_from is None
    assert again.total_amount == Decimal("22.50")


def test_reopen_approved_marks_correction(setup, turnen, users, client_for):
    claim, theo, month = setup["claim"], setup["theo"], setup["month"]
    services.approve(claim, users["turnen_head"])
    approved_at = timezone.make_aware(datetime.combine(date(2026, 12, 5), time(23, 30)))
    Claim.objects.filter(pk=claim.pk).update(decided_at=approved_at)
    claim.refresh_from_db()
    assert rights.can_decide(users["club_head"], claim)
    row = claim.lines.get().participation
    services.send_back(claim, users["club_head"], "Termin am 3. war abgesagt.")
    claim.refresh_from_db()
    assert claim.status == ClaimStatus.RETURNED and claim.corrected_from == date(2026, 12, 5)
    assert services.lock_reason(row) is None and claim.lines.get().participation is None

    services.submit(theo, turnen, month, users["trainer"])
    claim.refresh_from_db()
    services.approve(claim, users["turnen_head"])
    claim.refresh_from_db()
    assert claim.status == ClaimStatus.APPROVED and claim.corrected_from == date(2026, 12, 5)
    page = client_for("trainer").get(claim_url(claim)).text
    assert "Korrigierte Abrechnung – ersetzt die Freigabe vom 05.12.2026" in page

    # Zweite Korrektur: ersetzt die zuletzt ersetzte Freigabe
    second = timezone.make_aware(datetime.combine(date(2026, 12, 20), time(9)))
    Claim.objects.filter(pk=claim.pk).update(decided_at=second)
    claim.refresh_from_db()
    services.send_back(claim, users["turnen_head"], "Noch einmal")
    claim.refresh_from_db()
    assert claim.corrected_from == date(2026, 12, 20)


def test_reopen_needs_confirmation_without_js(setup, users, client_for):
    claim = setup["claim"]
    services.approve(claim, users["turnen_head"])
    head = client_for("turnen_head")
    response = head.get(claim_url(claim, "return"))
    assert response.status_code == 200
    page = response.text
    assert "Freigegebene Abrechnung zurückgeben?" in page and 'id="zurueckgeben" class="modal"' in page
    assert "open" in page.split('id="zurueckgeben"')[1].split(">")[0]
    claim.refresh_from_db()
    assert claim.status == ClaimStatus.APPROVED

    # Ohne Bestätigung: wieder die Rückfrage mit der Rückmeldung, nichts geändert
    response = head.post(claim_url(claim, "return"), {"feedback": "Falscher Satz"})
    assert response.status_code == 200 and "Falscher Satz" in response.text
    assert "Freigegebene Abrechnung zurückgeben?" in response.text
    claim.refresh_from_db()
    assert claim.status == ClaimStatus.APPROVED and claim.corrected_from is None

    response = head.post(claim_url(claim, "return"), {"feedback": "Falscher Satz", "confirmed": "1"})
    assert response.status_code == 302
    claim.refresh_from_db()
    assert claim.status == ClaimStatus.RETURNED and claim.corrected_from is not None
    # Die Rückfrage gibt es nur für Sichtbares mit Recht
    assert client_for("trainer").get(claim_url(claim, "return")).status_code == 403
    assert client_for("club_admin").get(claim_url(claim, "return")).status_code == 404


def test_nobody_can_approve_hint_and_club_warning(setup, turnen, users, client_for):
    hint = "Für diese Abrechnung gibt es niemanden, der freigeben darf."
    assert {user.pk for user in rights.deciders(setup["claim"])} == {
        users["turnen_head"].pk,
        users["club_head"].pk,
    }
    tom = users["turnen_head"].person
    claim = own_claim(tom, turnen, users, users["turnen_head"])
    # Ohne Vereinsleiter kann niemand Toms eigene Abrechnung freigeben.
    RoleAssignment.objects.filter(kind=RoleKind.CLUB_HEAD).delete()
    assert rights.deciders(claim) == []
    assert services.undecidable_count() == 1
    assert hint in client_for("turnen_head").get(claim_url(claim)).text
    assert hint not in client_for("turnen_head").get(claim_url(setup["claim"])).text
    page = client_for("club_admin").get(reverse("club_settings")).text
    assert "Für 1 eingereichte Abrechnung gibt es niemanden, der freigeben darf." in page
    assert "alert alert-soft alert-error" in page

    # Inaktiver Benutzer zählt nicht
    users["turnen_head"].is_active = False
    users["turnen_head"].save()
    assert services.undecidable_count() == 2
    users["turnen_head"].is_active = True
    users["turnen_head"].save()
    RoleAssignment.objects.filter(person=tom, kind=RoleKind.DEPARTMENT_HEAD).update(allows_self_approval=True)
    assert services.undecidable_count() == 0
    assert "niemanden, der freigeben darf" not in client_for("club_admin").get(reverse("club_settings")).text


def test_decisions_audited(setup, users):
    claim, theo = setup["claim"], setup["theo"]
    services.send_back(claim, users["turnen_head"], "Bitte prüfen")
    entry = AuditEntry.objects.get(action="claim_return")
    assert entry.person_id == theo.pk and entry.actor == users["turnen_head"]
    assert "zurückgegeben" in entry.summary and "(mit Rückmeldung)" in entry.summary
    assert "Bitte prüfen" not in entry.summary  # Rückmeldetext nicht im Protokoll (Ruling R8)
    services.submit(theo, claim.department, claim.month, users["trainer"])
    claim.refresh_from_db()
    services.approve(claim, users["club_head"])
    entry = AuditEntry.objects.get(action="claim_approve")
    assert entry.person_id == theo.pk and entry.actor == users["club_head"] and "freigegeben" in entry.summary
    assert "eigene Freigabe" not in entry.summary
    claim.refresh_from_db()
    services.send_back(claim, users["club_head"], "Korrektur")
    entry = AuditEntry.objects.get(action="claim_reopen")
    approved_on = timezone.localdate(claim.decided_at)
    assert entry.person_id == theo.pk and f"ersetzt die Freigabe vom {approved_on:%d.%m.%Y}" in entry.summary
    assert "(mit Rückmeldung)" in entry.summary and "Korrektur" not in entry.summary.replace("zur Korrektur", "")


def test_export_contains_decision(setup, users):
    claim = setup["claim"]
    services.approve(claim, users["turnen_head"])
    services.send_back(claim, users["turnen_head"], "Korrektur")
    entry = services.export_person(setup["theo"])[0]
    assert entry["Status"] == "zurückgegeben" and entry["Rückmeldung"] == "Korrektur"
    assert entry["Entschieden von"] == users["turnen_head"].display_name
    assert entry["Ersetzt die Freigabe vom"] == timezone.localdate().isoformat()
    assert entry["Eigene Freigabe"] is False


def test_claim_page_query_count(turnen, users, client_for):
    """Seite der Abrechnung: gleich viele Abfragen bei 2 und 20 Zeilen."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    function = billable(turnen, name="Zähltrainer")
    event = event_of(turnen)
    month = last_month()
    claims = []
    for index, lines in enumerate((2, 20)):
        person = member(turnen, first=f"Zara{index}")
        make_trainer(person, turnen)
        add(person, function, date(2020, 1, 1), by=users["club_head"])
        for day in range(1, lines + 1):
            worked(held(event, month.replace(day=day), time(8 + index)), person, function, 60)
        claims.append(services.submit(person, turnen, month, user_of(person)))
    client = client_for("turnen_head")
    client.get(claim_url(claims[0]))  # Sitzung und Caches vorab
    counts = []
    for claim in claims:
        with CaptureQueriesContext(connection) as queries:
            assert client.get(claim_url(claim)).status_code == 200
        counts.append(len(queries))
    assert counts[0] == counts[1], counts
    assert counts[1] <= 40  # gut 20 für Rahmen und Menü, dazu Rechte und Freigebende
