"""Excel-Export für Termine und Veranstaltungen (Spec 6.12, 7)."""

from datetime import date, timedelta
from io import BytesIO

import pytest
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from portal.core.models import AuditEntry
from portal.events import export
from portal.events.models import EventQuestion, GuestProfile, ParticipationStatus
from portal.people.models import DepartmentProfile, FieldDefinition, FieldOption, FieldType, Person

from .factories import (
    client_of,
    event_of,
    function_of,
    member,
    occurrence,
    participation,
    represent,
    today,
    user_of,
)

pytestmark = pytest.mark.django_db

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def occurrence_url(occ):
    return reverse("occurrence_export", args=[occ.pk])


def event_url(event):
    return reverse("event_export", args=[event.pk])


def rows_of(content, sheet=None):
    book = load_workbook(BytesIO(content))
    ws = book[sheet] if sheet else book.active
    return [["" if value is None else value for value in row] for row in ws.iter_rows(values_only=True)]


def records(content, sheet=None):
    header, *rows = rows_of(content, sheet)
    return [dict(zip(header, row, strict=True)) for row in rows]


def guest(first="Gina", **profile):
    person = Person.objects.create(first_name=first, last_name="Gast")
    GuestProfile.objects.create(person=person, **profile)
    return person


def test_occurrence_export_rights_and_columns(turnen, users, client_for):
    level = FieldDefinition.objects.create(department=turnen, label="Stufe", type=FieldType.CHOICE)
    option = FieldOption.objects.create(field=level, label="Fortgeschritten")
    FieldDefinition.objects.create(department=turnen, label="Riege", type=FieldType.NUMBER)
    event = event_of(turnen, title="Üben & Turnen")
    occ = occurrence(event)
    question = EventQuestion.objects.create(event=event, label="Kuchen", type=FieldType.TEXT)

    child = member(turnen, first="Kim", birth=date(2015, 5, 1))
    child.phone = "+49 111"
    child.save()
    mother = member(first="Maria")
    mother.phone = "0333 444"
    mother.save()
    represent(mother, child)
    DepartmentProfile.objects.create(person=child, department=turnen, values={level.key: option.pk})
    participation(occ, child, answers={f"q{question.pk}": "Apfel"}, note="kommt später")
    visitor = guest(home_club="SV Beispielhausen", emergency_contact="Opa 0999", guardians="Eva Gast")
    participation(occ, visitor, status=ParticipationStatus.WAITLIST)
    coach = member(turnen, first="Theo")
    participation(occ, coach, function=function_of(turnen))
    participation(occ, member(turnen, first="Weg"), status=ParticipationStatus.CANCELLED)
    participation(occ, guest(first="Offen"), status=ParticipationStatus.PENDING)

    response = client_for("turnen_head").get(occurrence_url(occ))
    assert response.status_code == 200
    assert response["Content-Type"] == XLSX
    day = timezone.localtime(occ.starts_at).date().isoformat()
    assert response["Content-Disposition"] == f'attachment; filename="teilnehmer-{day}-uben-turnen.xlsx"'
    assert response["Cache-Control"] == "private, no-store"

    header = rows_of(response.content)[0]
    assert header == [
        "Name",
        "Jahrgang",
        "Heimatverein",
        "Status",
        "Funktion",
        "Merkmale",
        "Angaben",
        "Stufe",
        "Riege",
        "Hinweis",
        "Notfallkontakt",
    ]
    found = records(response.content)
    assert [row["Name"] for row in found] == ["Theo Muster", "Kim Muster", "Gina Gast"]
    assert found[0]["Funktion"] == "Trainer"
    kim = found[1]
    assert kim["Jahrgang"] == 2015 and kim["Status"] == "angemeldet"
    assert kim["Angaben"] == "Kuchen: Apfel" and kim["Stufe"] == "Fortgeschritten" and kim["Riege"] == ""
    assert kim["Hinweis"] == "kommt später"
    assert kim["Notfallkontakt"] == "Telefon: +49 111\nMaria Muster: 0333 444"
    gina = found[2]
    assert gina["Heimatverein"] == "SV Beispielhausen" and gina["Status"] == "Warteliste"
    assert gina["Merkmale"] == "Gast"
    assert gina["Notfallkontakt"] == "Opa 0999\nErziehungsberechtigte: Eva Gast"

    page = client_for("turnen_head").get(reverse("occurrence_detail", args=[occ.pk])).text
    assert occurrence_url(occ) in page

    plain = client_of(user_of(member(turnen, first="Mira")))
    assert plain.get(occurrence_url(occ)).status_code == 403
    assert occurrence_url(occ) not in plain.get(reverse("occurrence_detail", args=[occ.pk])).text
    assert client_for("athletics_member").get(occurrence_url(occ)).status_code == 404
    assert client_for("turnen_head").post(occurrence_url(occ)).status_code == 405


def test_occurrence_export_trainer_window(turnen, users, client_for):
    event = event_of(turnen)
    function = function_of(turnen)
    recent, older = occurrence(event, days=-14), occurrence(event, days=-15)
    upcoming = occurrence(event)
    for occ in (recent, older, upcoming):
        participation(occ, users["trainer"].person, function=function)
    client = client_for("trainer")
    assert client.get(occurrence_url(upcoming)).status_code == 200
    assert client.get(occurrence_url(recent)).status_code == 200
    assert client.get(occurrence_url(older)).status_code == 403


def test_event_export_rights_and_form(turnen, users, client_for):
    event = event_of(turnen)
    occurrence(event)
    for name in ("turnen_head", "turnen_admin", "club_head", "club_admin"):
        assert client_for(name).get(event_url(event)).status_code == 200, name
    assert client_for("trainer").get(event_url(event)).status_code == 404
    assert client_for("athletics_member").get(event_url(event)).status_code == 404
    client = client_for("turnen_head")
    assert event_url(event) in client.get(reverse("event_detail", args=[event.pk])).text
    wrong = client.post(event_url(event), {"first": "2027-02-02", "last": "2027-02-01"})
    assert wrong.status_code == 200 and "Das Ende liegt vor dem Beginn." in wrong.text
    response = client.post(event_url(event), {"first": "", "last": ""})
    assert response["Content-Type"] == XLSX
    assert response["Content-Disposition"] == 'attachment; filename="veranstaltung-training.xlsx"'
    assert response["Cache-Control"] == "private, no-store"


def test_event_export_sheets_and_marks(turnen):
    event = event_of(turnen)
    first, second = occurrence(event, days=7), occurrence(event, days=14)
    cancelled = occurrence(event, days=21)
    cancelled.cancelled_at = timezone.now()
    cancelled.save()
    outside = occurrence(event, days=40)
    question = EventQuestion.objects.create(event=event, label="Kuchen", type=FieldType.TEXT)
    level = FieldDefinition.objects.create(department=turnen, label="Stufe", type=FieldType.NUMBER)
    anna = member(turnen, first="Anna", birth=date(2010, 1, 1))
    anna.phone = "0111 222"
    anna.save()
    DepartmentProfile.objects.create(person=anna, department=turnen, values={level.key: 3})
    ben = member(turnen, first="Ben")
    participation(first, anna, answers={f"q{question.pk}": "Apfel"}, note="intern")
    participation(second, anna, status=ParticipationStatus.WAITLIST)
    participation(first, ben, function=function_of(turnen))
    participation(second, ben, status=ParticipationStatus.CANCELLED)
    participation(cancelled, ben)
    participation(outside, ben)

    content = export.event_xlsx(event, today(), today() + timedelta(days=30))
    book = load_workbook(BytesIO(content))
    assert book.sheetnames == ["Teilnahmen", "Anwesenheit"]
    when = [f"{timezone.localtime(item.starts_at):%d.%m.%Y %H:%M}" for item in (first, second, outside)]
    assert rows_of(content, "Teilnahmen") == [
        ["Termin", "Name", "Jahrgang", "Status", "Funktion", "Angaben", "Stufe"],
        [when[0], "Ben Muster", "", "angemeldet", "Trainer", "", ""],
        [when[0], "Anna Muster", 2010, "angemeldet", "", "Kuchen: Apfel", "3"],
        [when[1], "Anna Muster", 2010, "Warteliste", "", "", "3"],
    ]
    assert rows_of(content, "Anwesenheit") == [
        ["Name", "Jahrgang", when[0], when[1]],
        ["Anna Muster", 2010, "x", "W"],
        ["Ben Muster", "", "x", ""],
        ["Anzahl Teilnehmer", "", 1, 0],
    ]
    everything = rows_of(export.event_xlsx(event, None, None), "Anwesenheit")
    assert everything[0] == ["Name", "Jahrgang", *when]
    # Ben ist beim ersten Termin Übungsleiter (zählt nicht), beim letzten Teilnehmer (zählt).
    assert everything[-1] == ["Anzahl Teilnehmer", "", 1, 0, 1]


def test_event_export_query_count(turnen, django_assert_max_num_queries):
    level = FieldDefinition.objects.create(department=turnen, label="Stufe", type=FieldType.NUMBER)
    event = event_of(turnen)
    question = EventQuestion.objects.create(event=event, label="Kuchen", type=FieldType.TEXT)
    people = [member(turnen, first=f"P{number}") for number in range(4)]
    for person in people:
        DepartmentProfile.objects.create(person=person, department=turnen, values={level.key: 2})
    for days in range(1, 9):
        occ = occurrence(event, days=days)
        for person in people:
            participation(occ, person, answers={f"q{question.pk}": "ja", f"f{level.pk}": 1})
        participation(occ, guest(first=f"G{days}"))
    with django_assert_max_num_queries(14):
        content = export.event_xlsx(event, None, None)
    assert len(rows_of(content, "Teilnahmen")) == 1 + 8 * 5
    assert sum(row["Stufe"] == "2" for row in records(content, "Teilnahmen")) == 8 * 4


def test_export_audit(turnen, users, client_for):
    event = event_of(turnen)
    occ = occurrence(event)
    participation(occ, member(turnen, first="Kim"))
    client = client_for("turnen_head")
    AuditEntry.objects.all().delete()
    client.get(occurrence_url(occ))
    client.get(event_url(event))  # das Formular allein ist kein Export
    client.post(event_url(event), {"first": "2027-01-01", "last": ""})
    entries = list(AuditEntry.objects.filter(action="export").order_by("pk"))
    assert len(entries) == 2
    when = f"{timezone.localtime(occ.starts_at):%d.%m.%Y %H:%M}"
    assert entries[0].summary == f"Teilnehmerliste exportiert: Training am {when}"
    assert entries[1].summary == "Veranstaltung exportiert: Training (ab 01.01.2027)"
    assert all(entry.actor == users["turnen_head"] and entry.area == "events" for entry in entries)
    assert not any("Kim" in entry.summary for entry in entries)


@pytest.mark.parametrize("text", ["=1+1", "+1", "-1", "@SUM(A1)", "\tx", "\rx", "#N/A"])
def test_export_formula_injection_escaped(turnen, text):
    event = event_of(turnen)
    occ = occurrence(event)
    person = member(turnen)
    person.first_name = text
    person.save()
    # Die Angaben-Zelle beginnt mit der Bezeichnung der Frage; Namen verlieren führende Leerzeichen.
    question = EventQuestion.objects.create(event=event, label=text, type=FieldType.TEXT)
    participation(occ, person, note=f"{text}\x07", answers={f"q{question.pk}": "ja"})
    name = f"{text} Muster".strip()
    answers = f"{text}: ja"
    single = records(export.occurrence_xlsx(occ))[0]
    lines = records(export.event_xlsx(event, None, None), "Teilnahmen")[0]
    attendance = records(export.event_xlsx(event, None, None), "Anwesenheit")[0]
    for found, expected in (
        (single["Name"], name),
        (single["Hinweis"], text),
        (single["Angaben"], answers),
        (lines["Name"], name),
        (lines["Angaben"], answers),
        (attendance["Name"], name),
    ):
        assert found.replace("\r", "\n") == expected.replace("\r", "\n")
    for content in (export.occurrence_xlsx(occ), export.event_xlsx(event, None, None)):
        book = load_workbook(BytesIO(content))
        cells = [cell for ws in book.worksheets for row in ws.iter_rows() for cell in row]
        assert not [cell.coordinate for cell in cells if cell.data_type not in ("s", "n")]
