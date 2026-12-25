"""„Zu tun“ auf der Startseite und die Übersichten von Abteilung und Verein (Spec 5.4, 5.5)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portal.accounts.models import User
from portal.billing.models import Claim, ClaimStatus
from portal.billing.tests.conftest import billable, held, last_month, rate_of, worked
from portal.club.models import Club, Department
from portal.compliance.models import Proof, ProofStatus
from portal.compliance.tests.test_declarations import template as declaration_template
from portal.compliance.tests.test_proofs import proof_template
from portal.core import areas, todo
from portal.events.tests import factories as f
from portal.people.models import Person, RoleKind
from portal.people.services import assign_role
from portal.privacy.models import DeletionSchedule

pytestmark = pytest.mark.django_db


def claim(person, department, month=None, status=ClaimStatus.SUBMITTED) -> Claim:
    return Claim.objects.create(
        person=person, department=department, month=month or last_month(), status=status, submitted_at=timezone.now()
    )


def proof(person, made) -> Proof:
    return Proof.objects.create(
        person=person,
        version=made.versions.get(),
        issued_on=f.today(),
        status=ProofStatus.SUBMITTED,
        submitted_at=timezone.now(),
    )


def scheduled(first="Olga") -> DeletionSchedule:
    """Vorgemerkte Löschung mit Empfänger, deren Nachricht noch nicht verschickt ist."""
    person = Person.objects.create(first_name=first, last_name="Alt", email=f"{first.lower()}@example.org")
    today = f.today()
    return DeletionSchedule.objects.create(person=person, unbound_since=today, due_on=today + timedelta(days=30))


def fresh(user) -> User:
    return User.objects.select_related("person").get(pk=user.pk)


def rows(found: list[todo.Todo]) -> list[tuple[str, str, str | None]]:
    return [(item.text, item.label, item.area_scope) for item in found]


def test_todo_collects_all_areas(users, turnen, athletics, child):
    """Vereinsleiterin mit Amt in Turnen, die selbst Übungsleiterin ist und ein Kind vertritt: Aufgaben aus „Ich“ (je
    Person), Turnen und dem Verein, in der Reihenfolge der Bereiche, mit Etikett."""
    head = users["club_head"]
    own = head.person
    assign_role(own, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    assign_role(own, RoleKind.TRAINER, turnen, by=None)
    f.represent(own, child)
    function = billable(turnen)
    worked(held(f.event_of(turnen), f.today() - timedelta(days=1)), own, function, minutes=None)
    declaration_template(turnen)
    claim(users["trainer"].person, turnen)
    claim(f.member(athletics, first="Lars"), athletics)
    claim(f.member(first="Vera"), None)
    scheduled()

    found = todo.collect(fresh(head))

    assert rows(found) == [
        ("Stunden für 1 Termin bestätigen", "Clara", None),
        ("Erklärung „Ehrenkodex“ fehlt", "Clara", None),
        ("Abrechnung freigeben", "Turnen", str(turnen.pk)),
        ("Abrechnung freigeben", "Verein", "verein"),
        ("Abrechnung freigeben", "Leichtathletik", "verein"),
        ("Nachricht zur Löschung nicht zugestellt", "Verein", "verein"),
    ]
    assert found[0].url == reverse("my_claims")
    assert todo.for_area(found, str(turnen.pk)) == [found[2]]
    # Die Startseite zeigt alle, die Übersicht des Vereins nur seine
    client = f.client_of(head)
    home = client.get(reverse("home"))
    assert home.context["todos"] == found
    assert "Zu tun" in home.text and "Stunden für 1 Termin bestätigen" in home.text
    club = client.get(reverse("area_overview", args=["verein"]))
    assert rows(club.context["todos"]) == [row for row in rows(found) if row[2] == "verein"]


def test_todo_links_into_right_area(users, turnen, athletics):
    """Review Focus 5: Abrechnungen einer Abteilung, die jemand nur über die Vereinsrolle sieht, führen in den Verein
    mit Filter; mit Amt dort in die Abteilung."""
    head = users["club_head"]
    claim(users["trainer"].person, turnen)
    claim(f.member(athletics, first="Lars"), athletics)
    found = {item.label: item for item in todo.collect(fresh(head))}
    claims = reverse("billing_claims", args=["verein"])
    assert found["Turnen"].url == f"{claims}?abteilung={turnen.pk}"
    assert found["Turnen"].area_scope == "verein"
    response = f.client_of(head).get(found["Turnen"].url)
    assert response.status_code == 200 and response.context["current_area"].kind == "club"

    assign_role(head.person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    found = {item.label: item for item in todo.collect(fresh(head))}
    assert found["Turnen"].url == reverse("billing_claims", args=[turnen.pk])
    assert found["Turnen"].area_scope == str(turnen.pk)
    assert found["Leichtathletik"].url == f"{claims}?abteilung={athletics.pk}"
    # Abteilungsleiter ohne Verein: seine Abteilung; Nachweise prüfen ebenso
    made = proof_template(turnen)
    proof(users["trainer"].person, made)
    tom = {item.text: item for item in todo.collect(fresh(users["turnen_head"]))}
    assert tom["Abrechnung freigeben"].url == reverse("billing_claims", args=[turnen.pk])
    assert tom["Nachweis prüfen"].url == reverse("compliance_review", args=[turnen.pk])
    assert tom["Nachweis prüfen"].label == "Turnen"


def test_todo_rights(users, turnen):
    """Administratoren geben nicht frei und prüfen nicht; Löschungen sehen nur Vereinsleiter und -administratoren."""
    claim(users["trainer"].person, turnen)
    proof(users["trainer"].person, proof_template(turnen))
    scheduled()
    for name in ("turnen_admin", "trainer", "parent", "athletics_member"):
        assert todo.collect(fresh(users[name])) == [], name
    admin = rows(todo.collect(fresh(users["club_admin"])))
    assert admin == [("Nachricht zur Löschung nicht zugestellt", "Verein", "verein")]
    # Eigene Abrechnung: nicht ohne „Darf eigene Abrechnungen freigeben“
    claim(users["turnen_head"].person, turnen, last_month() - timedelta(days=40))
    texts = [item.text for item in todo.collect(fresh(users["turnen_head"]))]
    assert "Abrechnung freigeben" in texts and "2 Abrechnungen freigeben" not in texts


def test_todo_family_rows(users, turnen, child):
    """Elternteil ohne Amt: eine Zeile je Person und Art, Etikett der Vorname; ohne Vertretung kein Etikett."""
    parent = users["parent"]
    sibling = f.member(turnen, first="Ben", birth=child.birth_date)
    f.represent(parent.person, sibling)
    for person in (child, sibling):
        f.role(person, RoleKind.TRAINER, turnen)
    declaration_template(turnen)
    declaration_template(turnen, "Pauschale")
    found = rows(todo.collect(fresh(parent)))
    assert found == [("2 Erklärungen fehlen", "Kim", None), ("2 Erklärungen fehlen", "Ben", None)]
    assert rows(todo.collect(fresh(users["trainer"]))) == [("2 Erklärungen fehlen", "", None)]


def test_todo_submit_with_deadline(users, turnen):
    """Abgeschlossener Monat mit bestätigten, nicht eingereichten Stunden: „Abrechnung … einreichen“ mit Frist."""
    from portal.billing import services
    from portal.billing.formats import month_text

    club = Club.load()
    club.billing_deadline_day, club.billing_deadline_months = 5, 3
    club.save()
    trainer = users["trainer"]
    month = last_month()
    function = billable(turnen)
    rate_of(trainer.person, function, month)
    worked(held(f.event_of(turnen), month + timedelta(days=2)), trainer.person, function)
    due = services.deadline(month)
    assert rows(todo.collect(fresh(trainer))) == [
        (f"Abrechnung {month_text(month)} einreichen (Frist {due:%d.%m.%Y})", "", None)
    ]
    claim(trainer.person, turnen, month)
    assert todo.collect(fresh(trainer)) == []


def test_todo_empty_state(users, client_for):
    """Ohne Aufgaben: „Nichts zu tun.“ – auch für Benutzer nur mit „Ich“; die Startseite zeigt sonst nichts Neues."""
    for name in ("athletics_member", "parent", "club_head"):
        page = client_for(name).get(reverse("home"))
        assert page.context["todos"] == []
        assert "Nichts zu tun." in page.text, name
    assert todo.collect(User()) == []


def _setup(users, turnen):
    """Vereinsleiterin mit Amt in Turnen, Übungsleiterin dort, mit Vereinsvorlagen."""
    head = users["club_head"]
    assign_role(head.person, RoleKind.DEPARTMENT_HEAD, turnen, by=None)
    assign_role(head.person, RoleKind.TRAINER, turnen, by=None)
    declaration_template(None, "Vereinskodex")
    club = Club.load()
    club.billing_deadline_day, club.billing_deadline_months = 5, 3
    club.save()
    return head, billable(turnen), f.event_of(turnen), proof_template(None, "Vereinskurs")


def _add(index: int, head, function, event, club_proofs, turnen) -> None:
    """Eine weitere Abteilung (jede zweite mit Amt), ein vertretenes Kind mit offenen Stunden und offenem Monat, je
    eine Abrechnung und ein Nachweis zum Freigeben bzw. Prüfen und eine Löschung."""
    own = head.person
    department = Department.objects.create(name=f"Abteilung {index}", position=10 + index)
    if index % 2:
        assign_role(own, RoleKind.DEPARTMENT_HEAD, department, by=None)
    kid = f.member(department, turnen, first=f"Kind{index}")
    f.role(kid, RoleKind.TRAINER, turnen)
    f.represent(own, kid)
    rate_of(kid, function, last_month())
    worked(held(event, f.today() - timedelta(days=index + 1)), kid, function, minutes=None)
    worked(held(event, last_month() + timedelta(days=index)), kid, function)
    trainer = f.member(department, first=f"Theo{index}")
    f.role(trainer, RoleKind.TRAINER, department)
    claim(trainer, department)
    claim(f.member(first=f"Vera{index}"), None)
    proof(trainer, proof_template(department, f"Kurs {index}"))
    proof(trainer, club_proofs)
    scheduled(f"Olga{index}")


def test_todo_query_count(users, turnen):
    """Feste Zahl Abfragen, unabhängig von der Zahl der Abteilungen, Personen und Einträge."""
    setup = _setup(users, turnen)

    def count() -> tuple[int, int]:
        user = fresh(setup[0])
        with CaptureQueriesContext(connection) as queries:
            found = todo.collect(user)
        return len(queries), len(found)

    _add(0, *setup, turnen)
    small, small_rows = count()
    for index in range(1, 5):
        _add(index, *setup, turnen)
    large, large_rows = count()
    assert large_rows > small_rows
    assert large == small, (small, large)
    assert small <= 45  # je angemeldeter Löschsperre eine Abfrage (zuletzt: SEPA-Mandate)


def test_area_overview_rights(users, turnen, athletics, client_for):
    """Übersicht nur im eigenen Bereich; Abteilung ohne Amt: Vereinsleitung → Verein mit Filter, sonst 404."""
    turnen_overview = reverse("area_overview", args=[turnen.pk])
    club_overview = reverse("area_overview", args=["verein"])
    head = client_for("turnen_head").get(turnen_overview)
    assert head.status_code == 200
    assert head.context["current_area"].department == turnen
    assert '<span class="sr-only">Turnen · </span>Übersicht' in head.text
    assert client_for("turnen_admin").get(turnen_overview).status_code == 200
    for name in ("trainer", "parent", "athletics_member", "turnen_head", "turnen_admin"):
        assert client_for(name).get(club_overview).status_code == 404, name
    for name in ("trainer", "parent", "athletics_member"):
        assert client_for(name).get(turnen_overview).status_code == 404, name
    assert client_for("turnen_head").get(reverse("area_overview", args=[athletics.pk])).status_code == 404
    assert client_for("turnen_head").get(reverse("area_overview", args=["x"])).status_code == 404
    moved = client_for("club_head").get(turnen_overview)
    assert moved.status_code == 302 and moved.url == f"{club_overview}?abteilung={turnen.pk}"
    for name in ("club_head", "club_admin"):
        assert client_for(name).get(club_overview).status_code == 200, name
    # Deaktivierte Abteilung: kein Bereich mehr
    turnen.is_active = False
    turnen.save()
    assert client_for("turnen_head").get(turnen_overview).status_code == 404


def test_area_overview_content(users, turnen, client_for):
    """Kennzahlen und Schnellzugriffe auf die Punkte des Bereichs; im Menü steht „Übersicht“ zuerst."""
    f.occurrence(f.event_of(turnen), days=0)
    scheduled()
    page = client_for("club_head").get(reverse("area_overview", args=["verein"]))
    figures = {figure.label: figure for figure in page.context["figures"]}
    assert figures["Termine diese Woche"].value == 1
    assert figures["Löschung vorgemerkt"].value == 1
    assert figures["Löschung vorgemerkt"].url == f"{reverse('people:list', args=['verein'])}?loeschung=1"
    labels = [item.label for item in page.context["items"]]
    assert labels[:3] == ["Personen", "Mitgliedschaft", "Veranstaltungen"] and "Übersicht" not in labels
    assert page.context["area_menu"][0].url == reverse("area_overview", args=["verein"])
    department = client_for("turnen_head").get(reverse("area_overview", args=[turnen.pk]))
    shop = ["Offene Bestellrunden", "Unbezahlte Bestellungen", "Unbezahlte Einzelbestellungen"]
    assert sorted(figure.label for figure in department.context["figures"]) == sorted(["Termine diese Woche", *shop])
    # Abteilungsadministrator: keine Löschungen, Kennzahl der Abteilung
    admin = client_for("turnen_admin").get(reverse("area_overview", args=[turnen.pk]))
    values = {figure.label: figure.value for figure in admin.context["figures"]}
    assert values == {
        "Termine diese Woche": 1,
        "Offene Bestellrunden": 0,
        "Unbezahlte Bestellungen": 0,
        "Unbezahlte Einzelbestellungen": 0,
    }
    assert areas.menu(areas.department_area(turnen), users["trainer"]) == []


def test_area_overview_title_names_area_once(users, turnen, client_for):
    """Fix-Welle B M1: Der Rahmen setzt den Bereich vor den Titel; die Übersicht nennt ihn nicht noch einmal."""
    page = client_for("turnen_head").get(reverse("area_overview", args=[turnen.pk]))
    assert "<title>Turnen · Übersicht – " in page.text
    club = client_for("club_head").get(reverse("area_overview", args=["verein"]))
    assert "<title>Verein · Übersicht – " in club.text


def test_todo_has_no_snapshot_helpers():
    """Fix-Welle B T6-3: ``snapshot``/``restore`` waren toter Code."""
    assert not hasattr(todo, "snapshot") and not hasattr(todo, "restore")


def test_club_overview_department_filter(users, turnen, athletics, client_for):
    """Fix-Welle B T6-4: Die Vereinsübersicht wertet den Filter „Abteilung“ aus (z. B. nach der Weiterleitung von der
    Übersicht einer Abteilung ohne Amt): Aufgaben und Kennzahlen nur dieser Abteilung, mit sichtbarem Filter."""
    claim(users["trainer"].person, turnen)
    claim(f.member(athletics, first="Lars"), athletics)
    claim(f.member(first="Vera"), None)
    scheduled()
    f.occurrence(f.event_of(turnen), days=0)
    f.occurrence(f.event_of(athletics), days=0)
    f.occurrence(f.event_of(None), days=0)
    client = client_for("club_head")
    club_overview = reverse("area_overview", args=["verein"])

    everything = client.get(club_overview)
    assert {item.label for item in everything.context["todos"]} == {"Turnen", "Leichtathletik", "Verein"}
    assert {fig.label: fig.value for fig in everything.context["figures"]}["Termine diese Woche"] == 3
    assert everything.context["department_filter"].selected == ""

    moved = client.get(reverse("area_overview", args=[turnen.pk]), follow=True)
    assert moved.redirect_chain[-1][0] == f"{club_overview}?abteilung={turnen.pk}"
    assert rows(moved.context["todos"]) == [("Abrechnung freigeben", "Turnen", "verein")]
    figures = {fig.label: fig for fig in moved.context["figures"]}
    assert figures["Termine diese Woche"].value == 1
    assert figures["Termine diese Woche"].url.endswith(f"?abteilung={turnen.pk}")
    assert "Löschung vorgemerkt" not in figures  # gehört zum Verein, nicht zu einer Abteilung
    assert moved.context["department_filter"].selected == str(turnen.pk)
    assert 'aria-label="Nach Abteilung filtern"' in moved.text

    only_club = client.get(club_overview, {"abteilung": "verein"})
    labels = [item.label for item in only_club.context["todos"]]
    assert labels == ["Verein", "Verein"]  # Abrechnung und Löschung
    figures = {fig.label: fig.value for fig in only_club.context["figures"]}
    shop = {"Offene Bestellrunden": 0, "Unbezahlte Bestellungen": 0, "Unbezahlte Einzelbestellungen": 0}
    assert figures == {"Termine diese Woche": 1, "Löschung vorgemerkt": 1, **shop}
    # In der Abteilung selbst gibt es keinen Filter
    own = client_for("turnen_head").get(reverse("area_overview", args=[turnen.pk]))
    assert own.context["department_filter"] is None
