"""Demo-Daten der Veranstaltungen (``manage.py seed_demo``, TSV Musterstadt), angemeldet in ``apps.py``.

Alle Tage liegen relativ zu heute, die Uhrzeiten sind fest: E2E-Tests und Screenshots finden immer kommende und
vergangene Termine.

Für Gäste gibt es „Schnupperturnen“ (Turnen, „Gäste willkommen“, mit Anmeldelink und öffentlichem Anhang), dazu einen
über den Anmeldelink angemeldeten und bestätigten Gast und den Datenschutzhinweis für Gäste am Verein.

Für externe Ausrichter gibt es die „Kreismeisterschaft“ (Leichtathletik, Ausrichter „SV Nachbarstadt“) mit zwei
Anmeldungen. Sie liegt drei Wochen voraus und damit hinter den drei „Nächsten Terminen“ der Demo-Personen.
"""

from __future__ import annotations

from datetime import date, time, timedelta
from typing import Any

from django.core.files.base import ContentFile
from django.utils import timezone

from portal.club.models import Club, Department
from portal.people.models import FieldDefinition, FieldType, Person

from . import attachments, closures, guests, registration, schedules, services, trainers
from .forms import EventFunctionForm, EventTypeForm
from .models import (
    Event,
    EventFunction,
    EventQuestion,
    EventType,
    Occurrence,
    Schedule,
    TargetGroup,
    TargetMode,
)

# Name, abrechnungsrelevant
FUNCTIONS = (("Trainer", True), ("Co-Trainer", True), ("Betreuer", False))
TYPES = ("Training", "Kurs")
CLUB_TYPES = ("Fest",)
CLOSURE = "Trainingspause"

EXTERNAL_EVENT = "Kreismeisterschaft"
EXTERNAL_HOST = "SV Nachbarstadt"
EXTERNAL_URL = "https://example.org/kreismeisterschaft"
GUEST_EVENT = "Schnupperturnen"
GUEST_EMAIL = "jonas.jung@gast.example"  # siehe e2e/helpers.ts
GUEST_ATTACHMENT = "Infos zum Schnupperturnen"
PRIVACY_TEXT = (
    "Wir speichern deine Angaben, um die Teilnahme zu planen und dich oder deinen Notfallkontakt zu erreichen. "
    "Nur die Leitung und die Übungsleiter deiner Termine sehen sie. 90 Tage nach deinem letzten Termin löschen wir sie."
)


# Phasen der Demodaten (``people.demo.register``): erst Arten und Funktionen, dann – Phase 1 – was andere Apps dazu
# brauchen (Stundensätze der Abrechnung), danach die Veranstaltungen mit eingeteilten Übungsleitern.
CATALOG_PHASE = 0
EVENTS_PHASE = 2


def _organizers(departments: dict[str, Department]) -> tuple[tuple[Department | None, tuple[str, ...]], ...]:
    return ((departments["Leichtathletik"], TYPES), (departments["Turnen"], TYPES), (None, CLUB_TYPES))


def create_catalog(departments: dict[str, Department], persons: dict[str, Person]) -> None:
    """Arten und Funktionen je Veranstalter."""
    for department, names in _organizers(departments):
        for name in names:
            _type(department, name)
        for name, billable in FUNCTIONS:
            _function(department, name, billable)


def create(departments: dict[str, Department], persons: dict[str, Person]) -> None:
    athletics, turnen = departments["Leichtathletik"], departments["Turnen"]
    types: dict[Department | None, dict[str, EventType]] = {}
    functions: dict[Department | None, dict[str, EventFunction]] = {}
    for department, _names in _organizers(departments):
        types[department] = {item.name: item for item in EventType.objects.filter(department=department)}
        functions[department] = {item.name: item for item in EventFunction.objects.filter(department=department)}

    today = timezone.localdate()
    pause = today + timedelta(days=56)
    closures.add_period(None, CLOSURE, "Pause zur Hallenreinigung", pause, pause + timedelta(days=13), None)
    closure = closures.Closure.objects.get(department=None, name=CLOSURE)

    head = persons["Lena"].user
    training = _weekly(
        athletics,
        "Lauftraining",
        types[athletics]["Training"],
        "Stadion Musterstadt",
        TargetMode.RECOMMENDED,
        weekday=(today + timedelta(days=2)).weekday(),
        start=time(18, 0),
        end=time(19, 30),
        trainer=(persons["Ulf"], functions[athletics]["Trainer"]),
        by=head,
        closure=closure,
    )
    _discipline_group(training, athletics, by=head)

    gymnastics = _weekly(
        turnen,
        "Kinderturnen",
        types[turnen]["Training"],
        "Turnhalle Musterstadt",
        TargetMode.REQUIRED,
        weekday=(today + timedelta(days=3)).weekday(),
        start=time(16, 0),
        end=time(17, 0),
        trainer=(persons["Paula"], functions[turnen]["Trainer"]),
        by=persons["Tom"].user,
        closure=None,
    )
    services.save_target_group(
        TargetGroup(event=gymnastics, name="Kinder und Jugendliche", max_age=17), by=persons["Tom"].user
    )

    _past_hours(training, persons, functions[athletics]["Trainer"], today)
    _register(_next(training), persons["Lena"])
    if "Emil" in persons:  # zweites Kind von Petra: angemeldet vom Elternteil, zum übernächsten Termin
        upcoming = training.occurrences.filter(cancelled_at__isnull=True, starts_at__gt=timezone.now())
        second = upcoming.order_by("starts_at").select_related("event__department")[1]
        registration.register(second, persons["Emil"], persons["Petra"].user, answers={})
    _club_event(types[None]["Fest"], persons, today)
    _external_event(athletics, persons, today)
    _guest_event(turnen, types[turnen]["Kurs"], functions[turnen]["Trainer"], persons, today)


def _type(department: Department | None, name: str) -> EventType:
    form = EventTypeForm({"name": name, "is_active": True}, instance=EventType(department=department))
    form.is_valid()  # feste Demo-Werte; ungültige lehnt ``form.save`` ab
    return services.save_entry(form, {}, actor=None)  # type: ignore[return-value]


def _function(department: Department | None, name: str, billable: bool) -> EventFunction:
    data = {"name": name, "is_billable": billable, "is_active": True}
    form = EventFunctionForm(data, instance=EventFunction(department=department))
    form.is_valid()  # feste Demo-Werte; ungültige lehnt ``form.save`` ab
    return services.save_entry(form, {}, actor=None)  # type: ignore[return-value]


def _weekly(
    department: Department,
    title: str,
    event_type: EventType,
    location: str,
    target_mode: str,
    *,
    weekday: int,
    start: time,
    end: time,
    trainer: tuple[Person, EventFunction],
    by: Any,
    closure: closures.Closure | None,
) -> Event:
    """Wöchentliche Veranstaltung mit fest eingeteiltem Übungsleiter."""
    data = {
        "department": department,
        "title": title,
        "event_type": event_type,
        "location": location,
        "target_mode": target_mode,
    }
    event = services.create_event(data, dates_mode="later", once=None, weekly=None, by=by)
    schedule = Schedule(event=event, weekday=weekday, start_time=start, end_time=end, valid_from=timezone.localdate())
    services.save_schedule(schedule, {}, by=by, closures=[closure] if closure else None)
    trainers.save_schedule_trainer(schedule, *trainer, by=by)
    return event


def _discipline_group(event: Event, department: Department, *, by: Any) -> None:
    """Zielgruppe mit Abteilungsfeld: die Disziplinen Sprint und Mittelstrecke."""
    definition = FieldDefinition.objects.get(department=department, key="disziplin", type=FieldType.CHOICE)
    options = [option.pk for option in definition.options.all() if option.label in ("Sprint", "Mittelstrecke")]
    group = TargetGroup(
        event=event, name="Sprint und Mittelstrecke", field_criteria={str(definition.pk): {"options": options}}
    )
    services.save_target_group(group, by=by)


def _past_hours(event: Event, persons: dict[str, Person], function: EventFunction, today: date) -> None:
    """Zwei vergangene Termine mit Übungsleiter: einer mit bestätigten Stunden, einer noch offen.

    Beide liegen im laufenden Monat, damit die Demo-Abrechnungen der Vormonate (``billing.demo``) an jedem Tag gleich
    aussehen: Am Monatsanfang rücken sie auf den Ersten, am Ersten selbst auf 00:00 Uhr (schon begonnen).
    """
    ulf, head = persons["Ulf"], persons["Lena"].user
    for days, confirm in ((10, True), (3, False)):
        day = max(today - timedelta(days=days), today.replace(day=1))
        start, end = (time(18, 0), time(19, 30)) if day < today else (time(0, 0), time(1, 30))
        occurrence = services.add_occurrence(
            event,
            {"starts_at": schedules.local_datetime(day, start), "ends_at": schedules.local_datetime(day, end)},
            head,
        )
        participation = trainers.set_function(occurrence, ulf, function, head)
        if confirm:
            trainers.confirm(participation, trainers.default_minutes(occurrence), ulf.user)


def _next(event: Event) -> Occurrence:
    upcoming = event.occurrences.filter(cancelled_at__isnull=True, starts_at__gt=timezone.now())
    return upcoming.order_by("starts_at").select_related("event__department")[0]


def _register(occurrence: Occurrence, person: Person, **answers: Any) -> None:
    registration.register(occurrence, person, person.user, answers=answers)


def _club_event(event_type: EventType, persons: dict[str, Person], today: date) -> None:
    """Einmalige Vereinsveranstaltung mit Höchstzahl, eigener Frage, Anmeldungen und Warteliste."""
    head = persons["Vera"].user
    event = services.create_event(
        {
            "department": None,
            "title": "Vereinsfest",
            "event_type": event_type,
            "location": "Vereinsheim",
            "description": "Alle Abteilungen feiern zusammen.",
            "capacity": 2,
        },
        dates_mode="once",
        once={"date": today + timedelta(days=14), "start_time": time(15, 0), "end_time": time(18, 0)},
        weekly=None,
        by=head,
    )
    question = EventQuestion(
        event=event,
        label="Was bringst du mit?",
        type=FieldType.CHOICE,
        options=["Kuchen", "Salat", "Nichts"],
        required=True,
    )
    services.save_question(question, {}, by=head)
    occurrence = _next(event)
    # Zwei Plätze: die dritte Anmeldung steht auf der Warteliste.
    for name in ("Vera", "Tom", "Lena"):
        _register(occurrence, persons[name], **{f"q{question.pk}": "Kuchen"})


def _external_event(department: Department, persons: dict[str, Person], today: date) -> None:
    """Einmaliger Termin eines externen Ausrichters mit Anmeldeschluss eine Woche vorher und zwei Anmeldungen."""
    event = services.create_event(
        {
            "department": department,
            "title": EXTERNAL_EVENT,
            "location": "Sportpark Nachbarstadt",
            "host": EXTERNAL_HOST,
            "host_url": EXTERNAL_URL,
        },
        dates_mode="once",
        once={
            "date": today + timedelta(days=21),
            "start_time": time(10, 0),
            "end_time": time(16, 0),
            "closes_hours_before": 7 * 24,
        },
        weekly=None,
        by=persons["Lena"].user,
    )
    occurrence = _next(event)
    for name in ("Anja", "Ben"):
        _register(occurrence, persons[name])


def _guest_event(
    department: Department,
    event_type: EventType,
    function: EventFunction,
    persons: dict[str, Person],
    today: date,
) -> None:
    """Einmaliger Termin für Gäste mit Anmeldelink, öffentlichem Anhang und einem bestätigten Gast."""
    head = persons["Tom"].user
    club = Club.load()
    if not club.guest_privacy_text.strip():
        club.guest_privacy_text = PRIVACY_TEXT
        club.save(update_fields=["guest_privacy_text"])
    event = services.create_event(
        {
            "department": department,
            "title": GUEST_EVENT,
            "event_type": event_type,
            "location": "Turnhalle Musterstadt",
            "description": "Zum Ausprobieren, auch ohne Mitgliedschaft.",
            "guests_welcome": True,
        },
        dates_mode="once",
        once={"date": today + timedelta(days=10), "start_time": time(10, 0), "end_time": time(11, 30)},
        weekly=None,
        by=head,
    )
    occurrence = _next(event)
    trainers.set_function(occurrence, persons["Paula"], function, head)
    guests.signup_link(event)
    lines = [GUEST_ATTACHMENT, "Bitte bring Sportkleidung und etwas zu trinken mit."]
    upload = ContentFile(pdf(lines), name="infos-schnupperturnen.pdf")
    attachments.add(event, upload, GUEST_ATTACHMENT, True, head)
    person = guests.signup(
        event,
        {
            "first_name": "Jonas",
            "last_name": "Jung",
            "birth_date": date(2014, 9, 15),
            "gender": "m",
            "email": GUEST_EMAIL,
            "home_club": "SV Nachbarstadt",
            "emergency_contact": "Julia Jung, 0170 7654321",
            "guardians": "Julia Jung",
            "consent": True,
            "occurrences": [occurrence.pk],
        },
        ip=None,
    )
    guests.confirm(person.guest_profile)


def pdf(lines: list[str]) -> bytes:
    """Kleine, gültige PDF-Datei (eine Seite, Helvetica) – so liegt keine Binärdatei im Repository."""
    text = " ".join(f"({line}) Tj 0 -24 Td" for line in lines)
    stream = f"BT /F1 14 Tf 56 780 Td {text} ET".encode("cp1252")
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    )
    content = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(content))
        content += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(content)
    content += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    content += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    content += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(content)
