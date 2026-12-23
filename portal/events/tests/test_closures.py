"""Ferien und Feiertage je Veranstalter: Import, Abgleich mit den Terminen, Rechte, Protokoll (Spec 6.8)."""

from datetime import date, time, timedelta
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from portal.core.models import Area, AuditEntry
from portal.events import closures, hooks, schedules, services
from portal.events.forms import ScheduleForm
from portal.events.models import Closure, ClosurePeriod, Occurrence, Schedule

from .factories import event_of, function_of, member, participation, role, today

pytestmark = pytest.mark.django_db

FIXTURES = Path(__file__).parent / "fixtures"


def rows_of(name="ferien.ics"):
    return closures.parse((FIXTURES / name).read_bytes())


def weekly(event, **fields) -> Schedule:
    """Wöchentlicher Zeitplan ab morgen."""
    start = today() + timedelta(days=1)
    schedule = Schedule(
        event=event, weekday=start.weekday(), start_time=time(18), end_time=time(19), valid_from=start, **fields
    )
    services.save_schedule(schedule, {}, by=None)
    return schedule


def days(number: int) -> date:
    return today() + timedelta(days=number)


def at(schedule: Schedule, number: int) -> Occurrence:
    return schedule.occurrences.get(scheduled_on=days(number))


@pytest.fixture
def events_seen():
    seen = []
    hooks.connect("closures_changed", lambda **kwargs: seen.append(kwargs))
    for name in ("cancelled", "uncancelled"):
        hooks.connect(name, lambda _name=name, **kwargs: seen.append({"single": _name}))
    return seen


def test_parse_ferien_and_feiertage(turnen):
    rows = {row.name: row for row in rows_of()}
    assert set(rows) == {
        "Herbstferien 2026 Musterland",
        "Weihnachtsferien 2026/2027 Musterland",
        "Neujahr",
        "Stadtfest",
    }
    assert closures.closure_name("Herbstferien 2026 Musterland") == "Herbstferien"
    assert closures.closure_name("Weihnachtsferien 2026/2027 Musterland") == "Weihnachtsferien"
    assert closures.closure_name("Bewegliche Ferientage 2027") == "Bewegliche Ferientage"
    assert closures.closure_name("SOMMERFERIEN Musterland 2027") == "SOMMERFERIEN"
    assert closures.closure_name("Neujahr") == "Feiertage"
    preview = closures.preview(turnen, rows_of())
    assert {item.closure_name for item in preview.new} == {"Herbstferien", "Weihnachtsferien", "Feiertage"}
    with pytest.raises(closures.ClosureFileError):
        closures.parse(b"Das ist kein Kalender")


def test_all_day_end_exclusive():
    rows = {row.name: row for row in rows_of()}
    autumn = rows["Herbstferien 2026 Musterland"]
    assert (autumn.first, autumn.last) == (date(2026, 10, 19), date(2026, 10, 30))
    assert (rows["Neujahr"].first, rows["Neujahr"].last) == (date(2027, 1, 1), date(2027, 1, 1))
    assert rows["Stadtfest"].last == date(2027, 5, 3)  # ohne Ende: ein Tag
    timed = {row.name: row for row in rows_of("zeiten.ics")}
    assert set(timed) == {"Feier am Abend", "Brückentag"}  # ohne Namen wird übersprungen
    assert (timed["Feier am Abend"].first, timed["Feier am Abend"].last) == (date(2027, 3, 1), date(2027, 3, 1))
    assert (timed["Brückentag"].first, timed["Brückentag"].last) == (date(2027, 5, 7), date(2027, 5, 7))


def test_duplicate_by_uid_then_range(turnen, users):
    head = users["turnen_head"]
    assert closures.import_rows(turnen, rows_of(), head) == 4
    again = closures.preview(turnen, rows_of())
    assert (len(again.new), len(again.changed), len(again.existing)) == (0, 0, 4)
    assert closures.import_rows(turnen, rows_of(), head) == 0
    preview = closures.preview(turnen, rows_of("ferien_geaendert.ics"))
    assert sorted(item.row.name for item in preview.changed) == [
        "Herbstferien 2026 Musterland",  # gleiche UID, neues Ende
        "Stadtfest im Park",  # ohne UID, gleicher Zeitraum
    ]
    assert [item.row.name for item in preview.existing] == ["Neujahr"]
    assert [item.row.name for item in preview.new] == ["Winterferien 2027 Musterland"]
    assert closures.import_rows(turnen, rows_of("ferien_geaendert.ics"), head) == 3
    assert ClosurePeriod.objects.count() == 5
    assert ClosurePeriod.objects.get(uid="herbst-2026@example.org").last == date(2026, 10, 31)
    # Ein anderer Veranstalter hat eigene Einträge.
    assert len(closures.preview(None, rows_of()).new) == 4


def test_sync_cancels_and_restores(turnen, users, events_seen, django_capture_on_commit_callbacks):
    head = users["turnen_head"]
    schedule = weekly(event_of(turnen))
    person = member(turnen)
    participation(at(schedule, 8), person)
    period = closures.add_period(turnen, "Herbstferien", "Herbstferien Musterland", days(8), days(15), head)
    with django_capture_on_commit_callbacks(execute=True):
        closures.set_schedule_closures(schedule, [period.closure], head)
    cancelled = schedule.occurrences.filter(cancelled_at__isnull=False).order_by("starts_at")
    assert [item.scheduled_on for item in cancelled] == [days(8), days(15)]
    assert {item.closure_period for item in cancelled} == {period}
    assert cancelled[0].cancel_reason == "Herbstferien Musterland"
    [bundle] = events_seen  # ein gebündelter Haken, keine Einzelnachrichten
    assert bundle["by"] == head and bundle["restored"] == []
    assert [(item.scheduled_on, entry, name) for item, entry, name in bundle["cancelled"]] == [
        (days(8), "Herbstferien", "Herbstferien Musterland"),
        (days(15), "Herbstferien", "Herbstferien Musterland"),
    ]
    events_seen.clear()
    with django_capture_on_commit_callbacks(execute=True):
        closures.delete_periods([period], head)
    assert not schedule.occurrences.filter(cancelled_at__isnull=False).exists()
    assert not ClosurePeriod.objects.exists()
    [bundle] = events_seen
    assert bundle["cancelled"] == []
    assert [(entry, name) for _item, entry, name in bundle["restored"]] == [
        ("Herbstferien", "Herbstferien Musterland")
    ] * 2


def test_sync_follows_reimport_selection_and_new_occurrences(turnen, users):
    head = users["turnen_head"]
    event = event_of(turnen)
    first = closures.add_period(turnen, "Feiertage", "Freier Tag", days(1), days(1), head)
    schedule = Schedule(event=event, weekday=days(1).weekday(), start_time=time(18), end_time=time(19))
    schedule.valid_from = days(1)
    services.save_schedule(schedule, {}, by=head, closures=[first.closure])
    assert at(schedule, 1).closure_period == first  # neu erzeugte Termine entstehen abgesagt
    assert at(schedule, 8).cancelled_at is None
    # Ein zweiter Zeitraum übernimmt, wenn der erste wegfällt.
    second = closures.add_period(turnen, "Feiertage", "Anderer Tag", days(1), days(2), head)
    closures.delete_periods([first], head)
    assert at(schedule, 1).closure_period == second and at(schedule, 1).cancel_reason == "Anderer Tag"
    closures.set_schedule_closures(schedule, [], head)
    assert at(schedule, 1).cancelled_at is None and at(schedule, 1).closure_period is None
    closures.set_schedule_closures(schedule, [second.closure], head)
    closures.delete_closure(second.closure, head)
    assert at(schedule, 1).cancelled_at is None and not Closure.objects.exists()


def test_restored_names_entry_when_entry_is_deleted(turnen, users, events_seen, django_capture_on_commit_callbacks):
    head = users["turnen_head"]
    schedule = weekly(event_of(turnen))
    period = closures.add_period(turnen, "Feiertage", "Freier Tag", days(8), days(8), head)
    closures.set_schedule_closures(schedule, [period.closure], head)
    events_seen.clear()
    with django_capture_on_commit_callbacks(execute=True):
        closures.delete_closure(period.closure, head)
    [bundle] = events_seen
    assert [(entry, name) for _item, entry, name in bundle["restored"]] == [("Feiertage", "Freier Tag")]


@pytest.mark.parametrize("whole_entry", [False, True])
def test_removal_restores_occurrences_of_deactivated_departments(
    turnen, users, events_seen, django_capture_on_commit_callbacks, whole_entry
):
    head = users["club_head"]
    schedule = weekly(event_of(turnen))
    period = closures.add_period(None, "Feiertage", "Freier Tag", days(8), days(8), head)
    closures.set_schedule_closures(schedule, [period.closure], head)
    turnen.is_active = False
    turnen.save()
    events_seen.clear()
    with django_capture_on_commit_callbacks(execute=True):
        closures.sync(by=head)  # ohne Entfernen bleiben deaktivierte Abteilungen, wie sie sind
    assert at(schedule, 8).closure_period == period
    with django_capture_on_commit_callbacks(execute=True):
        if whole_entry:
            closures.delete_closure(period.closure, head)
        else:
            closures.delete_periods([period], head)
    assert at(schedule, 8).cancelled_at is None and at(schedule, 8).closure_period is None
    assert events_seen == []  # keine Nachrichten zu einer deaktivierten Abteilung


def test_import_preview_warns_about_recurrence(turnen, users, client_for):
    base = f"/veranstalter/{turnen.pk}/ferien-und-feiertage/import/"
    client = client_for("turnen_head")
    hint = "Wiederholungen werden nicht übernommen"
    for name, expected in (("ferien.ics", False), ("wiederholung.ics", True)):
        upload = SimpleUploadedFile(name, (FIXTURES / name).read_bytes(), content_type="text/calendar")
        assert client.post(base, {"step": "upload", "file": upload}).status_code == 302
        text = client.get(base).text
        assert (hint in text) is expected
    assert "Gründungstag" in text


def test_past_and_single_occurrences_stay(turnen, users):
    head = users["turnen_head"]
    schedule = weekly(event_of(turnen))
    past_start = schedules.local_datetime(days(-6), time(18))
    past = Occurrence.objects.create(
        event=schedule.event, schedule=schedule, starts_at=past_start, ends_at=past_start + timedelta(hours=1)
    )
    single_start = schedules.local_datetime(days(8), time(10))
    single = Occurrence.objects.create(
        event=schedule.event, starts_at=single_start, ends_at=single_start + timedelta(hours=1)
    )
    period = closures.add_period(turnen, "Herbstferien", "Herbst", days(-10), days(8), head)
    closures.set_schedule_closures(schedule, [period.closure], head)
    past.refresh_from_db()
    single.refresh_from_db()
    assert past.cancelled_at is None and single.cancelled_at is None
    assert at(schedule, 8).cancelled_at is not None


def test_manual_cancel_untouched(turnen, users):
    head = users["turnen_head"]
    schedule = weekly(event_of(turnen))
    services.cancel(at(schedule, 8), head, reason="Halle gesperrt")
    period = closures.add_period(turnen, "Herbstferien", "Herbst", days(8), days(15), head)
    closures.set_schedule_closures(schedule, [period.closure], head)
    manual = at(schedule, 8)
    assert (manual.cancel_reason, manual.closure_period) == ("Halle gesperrt", None)
    # Von Hand abgesagt zählt als berührt, durch Ferien abgesagt nicht.
    assert schedules.is_touched(manual)
    assert not schedules.is_touched(at(schedule, 15))
    closures.delete_periods([period], head)
    assert at(schedule, 8).cancelled_at is not None and at(schedule, 15).cancelled_at is None


def test_manual_cancel_range_takes_over_closure_cancellation(turnen, users):
    head = users["turnen_head"]
    schedule = weekly(event_of(turnen))
    period = closures.add_period(turnen, "Herbstferien", "Herbst", days(8), days(8), head)
    closures.set_schedule_closures(schedule, [period.closure], head)
    assert services.cancel_range(schedule.event, days(8), days(8), head, reason="Umbau") == 1
    closures.delete_periods([period], head)
    assert at(schedule, 8).cancelled_at is not None and at(schedule, 8).cancel_reason == "Umbau"


def test_regenerate_keeps_exempt_and_recancels_others(turnen, users):
    head = users["turnen_head"]
    schedule = weekly(event_of(turnen))
    period = closures.add_period(turnen, "Herbstferien", "Herbst", days(8), days(15), head)
    closures.set_schedule_closures(schedule, [period.closure], head)
    closures.exempt(at(schedule, 8), head)
    exempt_pk, other_pk = at(schedule, 8).pk, at(schedule, 15).pk
    before = services.schedule_snapshot(schedule)
    schedule.start_time = time(17)
    services.save_schedule(schedule, before, by=head)
    assert at(schedule, 8).pk == exempt_pk and at(schedule, 8).cancelled_at is None
    assert at(schedule, 15).pk != other_pk and at(schedule, 15).closure_period == period


def test_exempt_not_recancelled(turnen, users, events_seen, client_for, django_capture_on_commit_callbacks):
    head = users["turnen_head"]
    schedule = weekly(event_of(turnen))
    with django_capture_on_commit_callbacks(execute=True):
        period = closures.add_period(turnen, "Herbstferien", "Herbst", days(8), days(8), head)
    with django_capture_on_commit_callbacks(execute=True):
        closures.set_schedule_closures(schedule, [period.closure], head)
    events_seen.clear()
    occurrence = at(schedule, 8)
    with django_capture_on_commit_callbacks(execute=True):
        response = client_for("turnen_head").post(reverse("occurrence_uncancel", args=[occurrence.pk]))
    assert response.status_code == 302
    occurrence = at(schedule, 8)
    assert occurrence.cancelled_at is None and occurrence.closure_exempt and occurrence.closure_period is None
    assert events_seen == [{"single": "uncancelled"}]
    with django_capture_on_commit_callbacks(execute=True):
        closures.sync(by=head)
    assert at(schedule, 8).cancelled_at is None and schedules.is_touched(at(schedule, 8))
    # Von Hand abgesagt, während ein Zeitraum gilt: „Findet statt“ nimmt den Termin ebenfalls aus.
    with django_capture_on_commit_callbacks(execute=True):
        services.cancel(at(schedule, 15), head)
    with django_capture_on_commit_callbacks(execute=True):
        closures.add_period(turnen, "Herbstferien", "Herbst 2", days(15), days(15), head)
    with django_capture_on_commit_callbacks(execute=True):
        closures.exempt(at(schedule, 15), head)
    with django_capture_on_commit_callbacks(execute=True):
        closures.sync(by=head)
    assert at(schedule, 15).cancelled_at is None and at(schedule, 15).closure_exempt


def test_fixed_trainer_reaches_closure_cancelled_occurrences(turnen, users, client_for):
    from portal.events import trainers
    from portal.people.models import RoleKind

    head = users["turnen_head"]
    schedule = weekly(event_of(turnen))
    period = closures.add_period(turnen, "Herbstferien", "Herbst", days(8), days(8), head)
    closures.set_schedule_closures(schedule, [period.closure], head)
    person = member(turnen, first="Theo")
    role(person, RoleKind.TRAINER, turnen)
    from .factories import user_of

    user_of(person)
    trainers.save_schedule_trainer(schedule, person, function_of(turnen), head)
    closures.delete_periods([period], head)
    assert at(schedule, 8).participations.filter(person=person).exists()


def test_schedule_offers_club_and_own_department_closures_only(turnen, athletics, users, client_for):
    head = users["turnen_head"]
    own = closures.add_period(turnen, "Herbstferien", "Herbst", days(8), days(9), head).closure
    club = closures.add_period(None, "Feiertage", "Tag", days(20), days(20), users["club_head"]).closure
    foreign = closures.add_period(athletics, "Pause", "Pause", days(8), days(9), users["club_head"]).closure
    event = event_of(turnen)
    schedule = Schedule(event=event, valid_from=today())
    assert set(ScheduleForm(instance=schedule).fields["closures"].queryset) == {own, club}
    club_schedule = Schedule(event=event_of(None), valid_from=today())
    assert set(ScheduleForm(instance=club_schedule).fields["closures"].queryset) == {club}
    saved = weekly(event)
    with pytest.raises(ValidationError):
        closures.set_schedule_closures(saved, [foreign], head)
    client = client_for("turnen_head")
    url = reverse("schedule_edit", args=[event.pk, saved.pk])
    assert "Fällt aus in" in client.get(url).text
    data = {
        "weekday": saved.weekday,
        "repeat": "weeks",
        "interval": 1,
        "start_time": "18:00",
        "end_time": "19:00",
        "valid_from": saved.valid_from.isoformat(),
    }
    assert client.post(url, {**data, "closures": [foreign.pk]}).status_code == 200
    assert client.post(url, {**data, "closures": [own.pk]}).status_code == 302
    assert list(saved.closures.all()) == [own]
    assert at(saved, 8).closure_period is not None
    new_url = reverse("schedule_create", args=[event.pk])
    assert client.post(new_url, {**data, "start_time": "10:00", "closures": [own.pk]}).status_code == 302
    added = event.schedules.exclude(pk=saved.pk).get()
    assert at(added, 8).closure_period is not None


def test_rights_per_organizer(turnen, athletics, users, client_for):
    base = f"/veranstalter/{turnen.pk}/ferien-und-feiertage/"
    club = "/veranstalter/verein/ferien-und-feiertage/"
    for name in ("turnen_head", "turnen_admin", "club_head", "club_admin"):
        # Vereinsleitung ohne Amt in Turnen: über den Verein mit Filter
        assert client_for(name).get(base, follow=True).status_code == 200
        assert client_for(name).get(base + "import/", follow=True).status_code == 200
    for name in ("athletics_member", "parent", "trainer"):
        assert client_for(name).get(base).status_code == 404
        assert client_for(name).post(base + "import/", {"step": "apply"}).status_code == 404
    assert client_for("turnen_head").get(club).status_code == 403
    assert client_for("athletics_member").get(club).status_code == 404
    assert client_for("club_head").get(club).status_code == 200
    assert client_for("turnen_head").get(f"/veranstalter/{athletics.pk}/ferien-und-feiertage/").status_code == 404
    # Zeiträume und Einträge anderer Veranstalter gibt es hier nicht.
    period = closures.add_period(athletics, "Pause", "Pause", days(8), days(9), users["club_head"])
    client = client_for("turnen_head")
    assert client.post(f"{base}zeitraum/{period.pk}/loeschen/", {"confirmed": "1"}).status_code == 404
    assert client.post(f"{base}{period.closure_id}/loeschen/", {"confirmed": "1"}).status_code == 404
    assert ClosurePeriod.objects.filter(pk=period.pk).exists()


def test_pages_add_import_delete(turnen, users, client_for):
    base = f"/veranstalter/{turnen.pk}/ferien-und-feiertage/"
    client = client_for("turnen_head")
    assert base in client.get("/veranstaltungen/", follow=True).text
    data = {"closure_name": "Herbstferien", "name": "Herbst", "first": "2027-10-04", "last": "2027-10-01"}
    assert "liegt vor" in client.post(base, data).text
    assert client.post(base, {**data, "last": "2027-10-15"}).status_code == 302
    period = ClosurePeriod.objects.get()
    assert period.closure.department == turnen
    upload = SimpleUploadedFile("ferien.ics", (FIXTURES / "ferien.ics").read_bytes(), content_type="text/calendar")
    assert client.post(base + "import/", {"step": "upload", "file": upload}).status_code == 302
    preview = client.get(base + "import/")
    assert "Weihnachtsferien 2026/2027 Musterland" in preview.text and ClosurePeriod.objects.count() == 1
    # Die Vorschau eines Veranstalters lässt sich nicht bei einem anderen übernehmen.
    club_admin = client_for("club_admin")
    assert club_admin.post("/veranstalter/verein/ferien-und-feiertage/import/", {"step": "apply"}).status_code == 302
    assert ClosurePeriod.objects.count() == 1
    assert client.post(base + "import/", {"step": "apply"}).status_code == 302
    assert ClosurePeriod.objects.count() == 5
    assert Closure.objects.filter(department=turnen, name="Herbstferien").count() == 1
    broken = SimpleUploadedFile("x.ics", b"kaputt", content_type="text/calendar")
    assert "Kalender" in client.post(base + "import/", {"step": "upload", "file": broken}).text
    url = f"{base}zeitraum/{period.pk}/loeschen/"
    response = client.post(url)  # ohne JavaScript: erst die Rückfrage
    assert response.status_code == 302 and ClosurePeriod.objects.count() == 5
    assert f'id="loeschen-z{period.pk}" class="modal" aria-labelledby="loeschen-titel-z{period.pk}" open' in (
        client.get(response["Location"]).text
    )
    assert client.post(url, {"confirmed": "1"}).status_code == 302 and ClosurePeriod.objects.count() == 4
    closure = Closure.objects.get(name="Feiertage")
    assert client.post(f"{base}{closure.pk}/loeschen/", {"confirmed": "1"}).status_code == 302
    assert not Closure.objects.filter(pk=closure.pk).exists()


def test_audit_import_and_sync(turnen, users):
    head = users["turnen_head"]
    schedule = weekly(event_of(turnen))
    closures.import_rows(turnen, rows_of(), head)
    period = closures.add_period(turnen, "Eigene Pause", "Pause", days(8), days(8), head)
    closures.set_schedule_closures(schedule, [period.closure], head)
    closures.delete_periods([period], head)
    closures.delete_closure(period.closure, head)
    actions = list(AuditEntry.objects.filter(area=Area.EVENTS).values_list("action", flat=True))
    for action in (
        "closure_import",
        "closure_create",
        "closure_period_create",
        "schedule_closures",
        "occurrence_cancel",
        "closure_period_delete",
        "occurrence_uncancel",
        "closure_delete",
    ):
        assert action in actions, action


def test_closures_in_technical_administration(turnen, users, client_for):
    head = users["turnen_head"]
    schedule = weekly(event_of(turnen))
    period = closures.add_period(turnen, "Herbstferien", "Herbst", days(8), days(8), head)
    closures.set_schedule_closures(schedule, [period.closure], head)
    client = client_for("club_admin")
    assert client.get("/technik/events/closure/").status_code == 200
    client.post(f"/technik/events/closureperiod/{period.pk}/delete/", {"post": "yes"})
    assert not ClosurePeriod.objects.exists() and at(schedule, 8).cancelled_at is None
