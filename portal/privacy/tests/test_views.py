"""Oberfläche (Spec 5.2 Anzeige, 5.3 Auf Wunsch): Vormerkungen in Personenliste und Personenseite, „Person löschen“
mit Bestätigungsseite, Rechte und Löschsperre."""

from __future__ import annotations

import ast
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import pytest
from django.contrib.messages import get_messages
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.billing.models import Claim, ClaimStatus
from portal.core.models import AuditEntry
from portal.events.models import EventFunction, Schedule, ScheduleTrainer
from portal.events.tests.factories import event_of, member, represent, role
from portal.people.models import Person, RoleKind
from portal.privacy import holds, rights
from portal.privacy.models import DeletionSchedule

pytestmark = pytest.mark.django_db

CONFIRM = "Ich habe verstanden, dass das nicht rückgängig zu machen ist."


@pytest.fixture(autouse=True)
def _registered_holds():
    saved = holds.snapshot()
    holds.register_hold(holds.billing_holds)
    yield
    holds.restore(saved)


def delete_url(person: Person) -> str:
    return reverse("privacy:person_delete", args=[person.pk])


def schedule(person: Person, days: int = 30, since_days: int = 60) -> DeletionSchedule:
    today = timezone.localdate()
    return DeletionSchedule.objects.create(
        person=person, unbound_since=today - timedelta(days=since_days), due_on=today + timedelta(days=days)
    )


def submitted_claim(person: Person) -> Claim:
    return Claim.objects.create(
        person=person,
        month=date(2026, 2, 1),
        status=ClaimStatus.SUBMITTED,
        submitted_at=datetime(2026, 3, 2, 10, tzinfo=UTC),
    )


def test_delete_page_rights(client_for, users, child, athletics_member):
    head = users["club_head"]
    # Nur Vereinsleiter und Vereinsadministratoren, nicht die eigene Person
    assert rights.can_delete(head, child)
    assert rights.can_delete(users["club_admin"], child)
    assert not rights.can_delete(head, head.person)
    for name in ("turnen_head", "turnen_admin", "trainer", "parent"):
        assert not rights.can_delete(users[name], child), name

    assert client_for("club_head").get(delete_url(child)).status_code == 200
    assert client_for("club_admin").get(delete_url(child)).status_code == 200
    # Sichtbar ohne Recht → 403, außerhalb der Sicht → 404
    assert client_for("turnen_head").get(delete_url(child)).status_code == 403
    assert client_for("parent").get(delete_url(child)).status_code == 403
    assert client_for("club_head").get(delete_url(head.person)).status_code == 403
    assert client_for("turnen_head").get(delete_url(athletics_member)).status_code == 404
    assert client_for("athletics_member").get(delete_url(child)).status_code == 404
    response = client_for("turnen_head").post(delete_url(child), {"understood": "1"})
    assert response.status_code == 403 and Person.objects.filter(pk=child.pk).exists()

    # Menü „Weitere Aktionen“ der Personenseite spiegelt das Recht
    detail = reverse("people:detail", args=[child.pk])
    menu = client_for("club_head").get(detail).text
    assert (
        f'<li><a href="{delete_url(child)}" class="text-error"><i class="bi bi-trash" aria-hidden="true"></i> '
        "Person löschen</a></li>" in menu
    )
    assert delete_url(child) not in client_for("turnen_head").get(detail).text
    assert "Person löschen" not in client_for("parent").get(detail).text

    # Der letzte Vereinsadministrator: Seite nennt den Grund, kein Knopf, POST 403
    admin = users["club_admin"].person
    response = client_for("club_head").get(delete_url(admin))
    assert response.status_code == 200
    assert "Der letzte Vereinsadministrator kann nicht gelöscht werden." in response.text
    assert 'name="understood"' not in response.text
    assert client_for("club_head").post(delete_url(admin), {"understood": "1"}).status_code == 403
    assert Person.objects.filter(pk=admin.pk).exists()


def test_delete_page_shows_warnings(client_for, users, turnen, django_capture_on_commit_callbacks):
    person = member(turnen, first="Paula")
    role(person, RoleKind.TRAINER, turnen)
    kid = member(turnen, first="Kai")
    represent(person, kid)
    schedule_ = Schedule.objects.create(
        event=event_of(turnen, title="Kinderturnen"),
        weekday=0,
        start_time=time(18),
        end_time=time(19),
        valid_from=date(2025, 1, 1),
    )
    function = EventFunction.objects.create(department=turnen, name="Trainer")
    ScheduleTrainer.objects.create(schedule=schedule_, person=person, function=function)
    Claim.objects.create(
        person=person,
        month=date(2026, 1, 1),
        status=ClaimStatus.RETURNED,
        submitted_at=datetime(2026, 2, 2, 10, tzinfo=UTC),
    )
    client = client_for("club_head")

    response = client.get(delete_url(person))
    text = response.text
    assert response.status_code == 200
    assert "alert alert-soft alert-error" in text
    assert "Paula Muster" in text
    assert "Übungsleiter (Turnen)" in text
    assert "Kinderturnen" in text
    assert "Kai Muster" in text
    assert "Abrechnungen" in text
    assert CONFIRM in text and 'name="understood"' in text
    assert "sofort gelöscht" in text

    # Ohne Bestätigung bleibt alles
    response = client.post(delete_url(person))
    assert response.status_code == 200 and Person.objects.filter(pk=person.pk).exists()
    assert "Bitte bestätige" in response.text

    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(delete_url(person), {"understood": "1"})
    assert response.status_code == 302 and response.url == reverse("people:list", args=["verein"])
    assert not Person.objects.filter(pk=person.pk).exists()
    assert Person.objects.filter(pk=kid.pk).exists()
    assert [str(m) for m in get_messages(response.wsgi_request)] == ["Paula Muster wurde gelöscht."]
    entry = AuditEntry.objects.get(action="person_deleted", person_id=person.pk)
    assert entry.summary == "Person gelöscht (auf Wunsch)" and entry.actor == users["club_head"]


def test_delete_blocked_by_hold(client_for, users, turnen):
    person = member(turnen, first="Paula")
    submitted_claim(person)
    schedule(person)
    client = client_for("club_admin")

    response = client.get(delete_url(person))
    assert response.status_code == 200
    assert "Löschung wartet auf Freigabe einer Abrechnung." in response.text
    assert 'name="understood"' not in response.text
    assert "sofort gelöscht" not in response.text
    assert client.post(delete_url(person), {"understood": "1"}).status_code == 403
    assert Person.objects.filter(pk=person.pk).exists()

    # Liste und Personenseite zeigen die Sperre statt des Datums
    listing = client.get(reverse("people:list", args=["verein"])).text
    assert "Löschung wartet auf Freigabe einer Abrechnung" in listing
    detail = client.get(reverse("people:detail", args=[person.pk])).text
    assert "Löschung wartet auf Freigabe einer Abrechnung" in detail


def test_list_badge_and_filter(client_for, users, turnen, athletics, child):
    first = member(athletics, first="Frieda")
    entry = schedule(first)
    client = client_for("club_admin")
    due = f"Löschung am {entry.due_on:%d.%m.%Y}"

    response = client.get(reverse("people:list", args=["verein"]))
    assert due in response.text and 'class="badge badge-ghost' in response.text
    assert 'name="loeschung"' in response.text and "Löschung vorgemerkt" in response.text

    filtered = client.get(reverse("people:list", args=["verein"]), {"loeschung": "1"}).text
    assert "Frieda" in filtered and child.last_name not in filtered
    # Nur der Wert „1“ schaltet den Filter ein
    other_value = client.get(reverse("people:list", args=["verein"]), {"loeschung": "ja"}).text
    assert child.last_name in other_value and 'name="loeschung" value="1" checked' not in other_value

    # Filter nur für Benutzer, die vorgemerkte Personen sehen
    assert 'name="loeschung"' not in client_for("turnen_head").get(reverse("people:list_start"), follow=True).text
    assert 'name="loeschung"' not in client_for("parent").get(reverse("people:list_start")).text

    # Personenseite mit Datum und Grund
    detail = client.get(reverse("people:detail", args=[first.pk])).text
    assert due in detail
    assert f"Kein Grund für die Speicherung mehr seit {entry.unbound_since:%d.%m.%Y}" in detail
    plain = client.get(reverse("people:detail", args=[child.pk])).text
    assert "Löschung am" not in plain

    # Feste Zahl Abfragen, egal wie viele Personen vorgemerkt sind
    with CaptureQueriesContext(connection) as few:
        client.get(reverse("people:list", args=["verein"]))
    for name in ("Gesa", "Hanna", "Ida"):
        other = member(athletics, first=name)
        schedule(other)
        submitted_claim(other)
    with CaptureQueriesContext(connection) as many:
        response = client.get(reverse("people:list", args=["verein"]))
    assert response.text.count("Löschung wartet auf Freigabe einer Abrechnung") == 3
    assert len(many) == len(few)


def _imports_privacy(node: ast.AST) -> bool:
    if isinstance(node, ast.Import):
        return any(alias.name == "portal.privacy" or alias.name.startswith("portal.privacy.") for alias in node.names)
    if not isinstance(node, ast.ImportFrom):
        return False
    module = node.module or ""
    if node.level == 0:
        return (
            module == "portal.privacy"
            or module.startswith("portal.privacy.")
            or (module == "portal" and any(alias.name == "privacy" for alias in node.names))
        )
    # Relativ aus einer anderen App: ``from ..privacy import x`` oder ``from .. import privacy``
    return node.level > 1 and (
        module.split(".")[0] == "privacy" or (not module and any(alias.name == "privacy" for alias in node.names))
    )


def test_people_does_not_import_privacy():
    """``people`` (wie alle bestehenden Apps) kennt ``privacy`` nicht; die Anzeige hängt über Registrierungen an."""
    root = Path(__file__).resolve().parents[2]
    checked = []
    offenders = []
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root)
        if relative.parts[0] == "privacy" or "tests" in relative.parts:
            continue
        checked.append(relative.as_posix())
        if any(_imports_privacy(node) for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))):
            offenders.append(relative.as_posix())
    assert "people/services.py" in checked and "people/views.py" in checked
    assert offenders == []


def test_hold_text_only_for_club_managers(client_for, users, turnen):
    """Die Sperre (Abrechnung) sehen nur Vereinsleiter und Vereinsadministratoren; andere sehen bei einer Sperre nur
    „Löschung vorgemerkt“ ohne Datum (das Löschdatum gilt dann nicht)."""
    person = member(turnen, first="Paula")
    submitted_claim(person)
    entry = schedule(person)
    due = f"Löschung am {entry.due_on:%d.%m.%Y}"
    detail = reverse("people:detail", args=[person.pk])
    for name in ("turnen_admin", "turnen_head"):
        client = client_for(name)
        listing = client.get(reverse("people:list", args=[turnen.pk])).text
        page = client.get(detail).text
        assert due not in listing and due not in page, name
        assert ">Löschung vorgemerkt<" in listing.replace("\n", "").replace("  ", ""), name
        assert "Löschung vorgemerkt" in page, name
        assert "Löschung wartet" not in listing and "Löschung wartet" not in page, name
    manager = client_for("club_head")
    assert "Löschung wartet auf Freigabe einer Abrechnung" in manager.get(reverse("people:list", args=["verein"])).text
    assert "Löschung wartet auf Freigabe einer Abrechnung" in manager.get(detail).text


def test_delete_already_deleted_person(client_for, users, turnen, monkeypatch):
    """Zwei Leiter löschen gleichzeitig: Der zweite landet ohne Fehler in der Personenliste."""
    from portal.privacy import deletion

    person = member(turnen, first="Paula")
    original = deletion.delete_person

    def raced(subject, by, reason, **kwargs):
        Person.objects.filter(pk=subject.pk).delete()  # Die andere Anfrage war schneller.
        return original(subject, by, reason, **kwargs)

    monkeypatch.setattr(deletion, "delete_person", raced)
    response = client_for("club_head").post(delete_url(person), {"understood": "1"})

    assert response.status_code == 302 and response.url == reverse("people:list", args=["verein"])
    assert [str(m) for m in get_messages(response.wsgi_request)] == ["Paula Muster ist bereits gelöscht."]
    assert not AuditEntry.objects.filter(action="person_deleted").exists()


NOT_DELIVERED = "Löschung wartet auf Zustellung der Nachricht"
CHECK_MAIL = "Die Nachricht zur Löschung konnte noch nicht zugestellt werden; prüfe den E-Mail-Versand."


def test_undelivered_notice_shown(client_for, users, turnen):
    """Eine offene Nachricht hält die Löschung auf. Vereinsleiter und Vereinsadministratoren sehen den
    Grund, alle anderen nur „Löschung vorgemerkt“ ohne (dann falsches) Datum."""
    person = member(turnen, first="Paula")
    person.email = "paula@example.org"
    person.save()
    entry = schedule(person)
    due = f"Löschung am {entry.due_on:%d.%m.%Y}"
    detail = reverse("people:detail", args=[person.pk])

    for name in ("club_head", "club_admin"):
        client = client_for(name)
        listing = client.get(reverse("people:list", args=["verein"])).text
        page = client.get(detail).text
        assert NOT_DELIVERED in listing and due not in listing, name
        assert NOT_DELIVERED in page and CHECK_MAIL in page and due not in page, name
        assert f"Kein Grund für die Speicherung mehr seit {entry.unbound_since:%d.%m.%Y}" in page, name
    for name in ("turnen_admin", "turnen_head"):
        client = client_for(name)
        listing = client.get(reverse("people:list", args=[turnen.pk])).text
        page = client.get(detail).text
        assert ">Löschung vorgemerkt<" in listing.replace("\n", "").replace("  ", ""), name
        assert "Löschung vorgemerkt" in page, name
        assert due not in listing and due not in page, name
        assert NOT_DELIVERED not in listing + page and CHECK_MAIL not in page, name

    # Nachricht verschickt: wieder mit Datum
    DeletionSchedule.objects.filter(pk=entry.pk).update(notice_sent_at=timezone.now())
    listing = client_for("club_head").get(reverse("people:list", args=["verein"])).text
    assert due in listing and NOT_DELIVERED not in listing
    assert due in client_for("turnen_head").get(detail).text


def test_undelivered_notice_without_recipient_keeps_date(client_for, users, turnen):
    """Ohne Empfänger gibt es keine Nachricht: Das Löschdatum gilt."""
    person = member(turnen, first="Paula")
    entry = schedule(person)

    listing = client_for("club_head").get(reverse("people:list", args=["verein"])).text

    assert f"Löschung am {entry.due_on:%d.%m.%Y}" in listing and NOT_DELIVERED not in listing


def test_undelivered_notice_query_count(client_for, users, athletics):
    client = client_for("club_admin")
    first = member(athletics, first="Frieda")
    first.email = "frieda@example.org"
    first.save()
    schedule(first)
    client.get(reverse("people:list", args=["verein"]))  # Sitzung und Caches anwärmen
    with CaptureQueriesContext(connection) as few:
        client.get(reverse("people:list", args=["verein"]))
    for name in ("Gesa", "Hanna", "Ida"):
        other = member(athletics, first=name)
        other.email = f"{name.lower()}@example.org"
        other.save()
        schedule(other)
    with CaptureQueriesContext(connection) as many:
        response = client.get(reverse("people:list", args=["verein"]))

    assert response.text.count(NOT_DELIVERED) == 4
    assert len(many) == len(few)
