"""Veranstaltungen und Termine: Anlegen, Ändern, Absagen, Rechte, Protokoll, Deaktivieren von Abteilungen."""

from datetime import date, time, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from portal.club import services as club_services
from portal.core.models import Area, AuditEntry
from portal.events import hooks, services
from portal.events.models import Event, EventType, Occurrence, Schedule

pytestmark = pytest.mark.django_db


def today():
    return timezone.localdate()


def once(days=7, **kwargs):
    return {"date": today() + timedelta(days=days), "start_time": time(18), "end_time": time(19), **kwargs}


def weekly(**kwargs):
    return {
        "weekdays": [0, 2],
        "start_time": time(18),
        "end_time": time(19),
        "valid_from": today(),
        "valid_until": today() + timedelta(weeks=4),
        "repeat": "weeks",
        "interval": 1,
        "week_of_month": None,
        **kwargs,
    }


def create(department=None, mode="once", *, title="Training", by=None, **data):
    return services.create_event(
        {"department": department, "title": title, **data},
        dates_mode=mode,
        once=once() if mode == "once" else None,
        weekly=weekly() if mode == "weekly" else None,
        by=by,
    )


def form_data(**kwargs):
    day = today() + timedelta(days=7)
    return {
        "title": "Training",
        "target_mode": "required",
        "dates_mode": "once",
        "date": day.isoformat(),
        "start_time": "18:00",
        "end_time": "19:00",
        "repeat": "weeks",
        "interval": "1",
        **kwargs,
    }


def actions():
    return list(AuditEntry.objects.filter(area=Area.EVENTS).order_by("pk").values_list("action", flat=True))


def record(*names):
    calls = []
    for name in names:
        hooks.connect(name, lambda name=name, **kwargs: calls.append((name, kwargs)))
    return calls


# Hooks


def test_hooks_order_and_errors(django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        hooks.emit("nobody")
    calls = []
    hooks.connect("x", lambda value: calls.append(("a", value)))
    hooks.connect("x", lambda value: calls.append(("b", value)))
    with django_capture_on_commit_callbacks(execute=True):
        hooks.emit("x", value=1)
    assert calls == [("a", 1), ("b", 1)]

    def fail(value):
        raise RuntimeError("kaputt")

    hooks.connect("x", fail)
    with pytest.raises(RuntimeError), django_capture_on_commit_callbacks(execute=True):
        hooks.emit("x", value=2)


def test_hooks_fire_only_after_commit(django_capture_on_commit_callbacks):
    calls = []
    hooks.connect("x", lambda: calls.append(1))
    with django_capture_on_commit_callbacks(execute=True):
        hooks.emit("x")
        assert calls == []
    assert calls == [1]
    with django_capture_on_commit_callbacks(execute=True), pytest.raises(RuntimeError), transaction.atomic():
        hooks.emit("x")
        raise RuntimeError("Abbruch")
    assert calls == [1]


# Anlegen


def test_create_event_once_weekly_later(turnen):
    single = create(turnen, "once")
    assert single.schedules.count() == 0 and single.occurrences.count() == 1
    series = create(turnen, "weekly")
    assert sorted(series.schedules.values_list("weekday", flat=True)) == [0, 2]
    assert series.occurrences.count() >= 8
    later = create(turnen, "later")
    assert later.schedules.count() == 0 and later.occurrences.count() == 0


@pytest.mark.parametrize("mode", ["once", "weekly", "later"])
def test_create_event_wrong_type_saves_nothing(turnen, athletics, mode):
    foreign = EventType.objects.create(department=athletics, name="Kurs")
    with pytest.raises(ValidationError):
        create(turnen, mode, event_type=foreign)
    assert not Event.objects.exists() and not Schedule.objects.exists() and not Occurrence.objects.exists()


def test_create_event_invalid_times_saves_nothing(turnen):
    with pytest.raises(ValidationError):
        services.create_event(
            {"department": turnen, "title": "X"},
            dates_mode="weekly",
            once=None,
            weekly=weekly(end_time=time(17)),
            by=None,
        )
    assert not Event.objects.exists()


def test_horizon_in_services(turnen):
    far = timezone.now() + timedelta(days=800)
    fields = {"starts_at": far, "ends_at": far + timedelta(hours=1)}
    with pytest.raises(ValidationError):
        services.add_occurrence(create(turnen, "later"), fields, None)
    with pytest.raises(ValidationError):
        services.update_occurrence(create(turnen).occurrences.get(), fields, None)


def test_admin_adds_inactive_department(client_for):
    url = reverse("admin:club_department_add")
    assert client_for("club_admin").post(url, {"name": "Neu", "position": 9}).status_code == 302


# Ändern, Absagen


def test_update_occurrence_marks_modified_and_emits(turnen, django_capture_on_commit_callbacks):
    occurrence = create(turnen).occurrences.get()
    calls = record("changed")
    with django_capture_on_commit_callbacks(execute=True):
        services.update_occurrence(occurrence, {"note": "Matten mitbringen"}, None)
    assert occurrence.is_modified and not calls
    with django_capture_on_commit_callbacks(execute=True):
        services.update_occurrence(occurrence, {"location": "Stadion"}, None)
    assert [(name, kwargs["fields"]) for name, kwargs in calls] == [("changed", ["location"])]
    assert calls[0][1]["occurrence"] == occurrence


def test_update_occurrence_without_change_does_nothing(turnen):
    occurrence = create(turnen).occurrences.get()
    services.update_occurrence(occurrence, {"note": ""}, None)
    occurrence.refresh_from_db()
    assert not occurrence.is_modified
    assert "occurrence_update" not in actions()


def test_cancel_notify_and_uncancel(turnen, django_capture_on_commit_callbacks):
    occurrence = create(turnen).occurrences.get()
    calls = record("cancelled", "uncancelled")
    with django_capture_on_commit_callbacks(execute=True):
        services.cancel(occurrence, None, reason="Halle gesperrt")
    occurrence.refresh_from_db()
    assert occurrence.cancelled_at and occurrence.cancel_reason == "Halle gesperrt"
    with django_capture_on_commit_callbacks(execute=True):
        services.cancel(occurrence, None)  # zweimal absagen ändert nichts
    with django_capture_on_commit_callbacks(execute=True):
        services.uncancel(occurrence, None)
    with django_capture_on_commit_callbacks(execute=True):
        services.uncancel(occurrence, None)
    occurrence.refresh_from_db()
    assert occurrence.cancelled_at is None and occurrence.cancel_reason == ""
    assert [name for name, _ in calls] == ["cancelled", "uncancelled"]
    calls.clear()
    with django_capture_on_commit_callbacks(execute=True):
        services.cancel(occurrence, None, notify=False)
    assert not calls


def test_cancel_range_and_uncancel(turnen, django_capture_on_commit_callbacks):
    event = create(turnen, "weekly")
    past = Occurrence.objects.create(
        event=event, starts_at=timezone.now() - timedelta(days=2), ends_at=timezone.now() - timedelta(days=2, hours=-1)
    )
    calls = record("cancelled")
    first, last = today() - timedelta(days=5), today() + timedelta(days=14)
    upcoming = event.occurrences.filter(ends_at__gt=timezone.now())
    inside = [o for o in upcoming if timezone.localtime(o.starts_at).date() <= last]
    with django_capture_on_commit_callbacks(execute=True):
        count = services.cancel_range(event, first, last, None)
    assert count == len(inside) > 0
    assert len(calls) == len(inside)
    with django_capture_on_commit_callbacks(execute=True):
        again = services.cancel_range(event, first, last, None)
    assert again == 0 and len(calls) == len(inside)
    past.refresh_from_db()
    assert past.cancelled_at is None
    assert event.occurrences.filter(cancelled_at__isnull=True).count() > 0
    cancelled = event.occurrences.filter(cancelled_at__isnull=False).first()
    with django_capture_on_commit_callbacks(execute=True):
        services.uncancel(cancelled, None)
    assert cancelled.cancelled_at is None


def test_delete_schedule_keeps_touched(turnen):
    event = create(turnen, "weekly")
    schedule = event.schedules.first()
    keep = schedule.occurrences.order_by("starts_at").last()
    services.cancel(keep, None)
    kept = services.delete_schedule(schedule, None)
    assert [o.pk for o in kept] == [keep.pk]
    keep.refresh_from_db()
    assert keep.schedule is None
    assert event.occurrences.filter(starts_at__gt=timezone.now(), schedule__isnull=True).count() == 1


def test_audit_on_create_change_delete(users, turnen):
    by = users["turnen_head"]
    event = create(turnen, "weekly", by=by)
    schedule = event.schedules.first()
    occurrence = event.occurrences.order_by("starts_at").last()
    services.update_occurrence(occurrence, {"note": "neu"}, by)
    services.cancel(occurrence, by, reason="Grund")
    services.uncancel(occurrence, by)
    extra = services.add_occurrence(
        event,
        {"starts_at": timezone.now() + timedelta(days=3), "ends_at": timezone.now() + timedelta(days=3, hours=1)},
        by,
    )
    assert extra.schedule is None
    services.delete_schedule(schedule, by)
    services.delete_event(event, by)
    log = actions()
    for action in (
        "event_create",
        "schedule_create",
        "occurrence_update",
        "occurrence_cancel",
        "occurrence_uncancel",
        "occurrence_create",
        "schedule_delete",
        "event_delete",
    ):
        assert action in log
    assert AuditEntry.objects.filter(action="schedule_create").order_by("pk").first().changes["Wochentag"] == [
        None,
        "Montag",
    ]
    assert AuditEntry.objects.filter(action="occurrence_update").get().changes["Hinweis"] == ["", "neu"]
    assert not Event.objects.exists() and not Occurrence.objects.exists()


def test_type_usage(turnen):
    used = EventType.objects.create(department=turnen, name="Kurs")
    unused = EventType.objects.create(department=turnen, name="Training")
    create(turnen, event_type=used)
    assert services.type_usage(used) == 1 and services.type_usage(unused) == 0
    assert services.type_usage_map(EventType.objects.all()) == {used.pk: 1, unused.pk: 0}
    with pytest.raises(services.InUseError):
        services.delete_entry(used, actor=None)


def test_type_list_usage_has_no_query_per_row(client_for, turnen, django_assert_num_queries):
    client = client_for("turnen_admin")
    url = reverse("event_types", args=[turnen.pk])
    EventType.objects.create(department=turnen, name="Eins")

    def count():
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as queries:
            assert client.get(url).status_code == 200
        return len(queries)

    count()  # erste Anfrage mit zusätzlichen Abfragen (Sitzung, Caches)
    before = count()
    EventType.objects.create(department=turnen, name="Zwei")
    EventType.objects.create(department=turnen, name="Drei")
    assert count() == before


# Haken nur für laufende und kommende Termine


def test_no_uncancelled_or_changed_for_finished(turnen, django_capture_on_commit_callbacks):
    event = create(turnen, "later")
    past = services.add_occurrence(
        event, {"starts_at": timezone.now() - timedelta(days=2), "ends_at": timezone.now() - timedelta(days=1)}, None
    )
    calls = record("uncancelled", "changed")
    with django_capture_on_commit_callbacks(execute=True):
        services.update_occurrence(past, {"location": "Stadion"}, None)
    with django_capture_on_commit_callbacks(execute=True):
        services.cancel(past, None)
    with django_capture_on_commit_callbacks(execute=True):
        services.uncancel(past, None)
    assert not calls


def test_no_changed_for_cancelled(turnen, django_capture_on_commit_callbacks):
    occurrence = create(turnen).occurrences.get()
    with django_capture_on_commit_callbacks(execute=True):
        services.cancel(occurrence, None)
    calls = record("changed")
    with django_capture_on_commit_callbacks(execute=True):
        services.update_occurrence(occurrence, {"location": "Stadion"}, None)
    assert not calls


# Anmeldezeitraum beim Verschieben


def windowed(department):
    occurrence = create(department).occurrences.get()
    start = occurrence.starts_at
    services.update_occurrence(
        occurrence,
        {"registration_opens_at": start - timedelta(days=3), "registration_closes_at": start - timedelta(days=1)},
        None,
    )
    return occurrence


def edit_data(occurrence, days=0, **changes):
    start, end = timezone.localtime(occurrence.starts_at), timezone.localtime(occurrence.ends_at)
    window = {
        name: f"{timezone.localtime(getattr(occurrence, name)):%Y-%m-%dT%H:%M}"
        for name in ("registration_opens_at", "registration_closes_at")
    }
    day = start.date() + timedelta(days=days)
    return {"date": day.isoformat(), "start_time": f"{start:%H:%M}", "end_time": f"{end:%H:%M}", **window, **changes}


def day_time(moment, days):
    return f"{timezone.localtime(moment) + timedelta(days=days):%Y-%m-%dT%H:%M}"


def test_moving_start_shifts_registration_window(client_for, turnen):
    occurrence = windowed(turnen)
    old_start, opens, closes = (
        occurrence.starts_at,
        occurrence.registration_opens_at,
        occurrence.registration_closes_at,
    )
    url = reverse("occurrence_edit", args=[occurrence.pk])
    assert client_for("turnen_head").post(url, edit_data(occurrence, days=2)).status_code == 302
    occurrence.refresh_from_db()
    delta = occurrence.starts_at - old_start
    assert delta.days in (1, 2)  # 2 Tage, bei Zeitumstellung eine Stunde mehr oder weniger
    assert occurrence.registration_opens_at - opens == delta
    assert occurrence.registration_closes_at - closes == delta


def test_moving_start_keeps_explicitly_changed_window(client_for, turnen):
    occurrence = windowed(turnen)
    closes = occurrence.registration_closes_at
    opens = day_time(occurrence.registration_opens_at, -1)
    url = reverse("occurrence_edit", args=[occurrence.pk])
    data = edit_data(occurrence, days=7, registration_opens_at=opens)
    client = client_for("turnen_head")
    assert client.post(url, data).status_code == 302
    occurrence.refresh_from_db()
    assert f"{timezone.localtime(occurrence.registration_opens_at):%Y-%m-%dT%H:%M}" == opens
    assert (occurrence.registration_closes_at - closes).days in (6, 7)


def test_shifted_window_is_validated_in_form(client_for, turnen):
    """Früher verschoben, nur „öffnet“ geändert: „schließt“ rückt davor – Formularfehler statt Absturz."""
    occurrence = windowed(turnen)
    opens = day_time(occurrence.registration_opens_at, 1)
    url = reverse("occurrence_edit", args=[occurrence.pk])
    data = edit_data(occurrence, days=-5, registration_opens_at=opens)
    response = client_for("turnen_head").post(url, data)
    assert response.status_code == 200 and response.context["form"].errors["registration_closes_at"]


# Höchstwerte und technische Verwaltung


@pytest.mark.parametrize("name", ["opens_hours_before", "closes_hours_before"])
def test_hours_before_have_a_maximum(client_for, turnen, name):
    client = client_for("turnen_head")
    response = client.post(reverse("event_create", args=[turnen.pk]), form_data(**{name: "999999999"}))
    assert response.status_code == 200 and response.context["form"].errors[name]
    assert not Event.objects.exists()
    event = create(turnen, "later")
    data = {
        "weekday": "0",
        "repeat": "weeks",
        "interval": "1",
        "start_time": "09:00",
        "end_time": "10:00",
        "valid_from": today().isoformat(),
        name: "8785",
    }
    response = client.post(reverse("schedule_create", args=[event.pk]), data)
    assert response.status_code == 200 and response.context["form"].errors[name]
    assert not Schedule.objects.exists()


def test_admin_occurrence_protected(client_for, turnen):
    occurrence = create(turnen).occurrences.get()
    client = client_for("club_admin")
    assert client.get(reverse("admin:events_occurrence_add")).status_code == 403
    response = client.get(reverse("admin:events_occurrence_change", args=[occurrence.pk]))
    fields = response.context["adminform"].form.fields
    protected = ("starts_at", "ends_at", "cancelled_at", "cancel_reason", "is_modified", "schedule", "event")
    assert not set(protected) & set(fields) and "note" in fields
    readonly = response.context["adminform"].readonly_fields
    assert {*protected, "scheduled_on"} <= set(readonly)


# Ansichten und Rechte


def test_manage_rights_by_organizer(client_for, turnen, athletics):
    """Der Veranstalter steht in der Adresse (Bereich); im Verein wählt das Formular die Abteilung."""
    head = client_for("turnen_head")
    url = reverse("event_create", args=[turnen.pk])
    assert head.post(url, form_data()).status_code == 302
    assert Event.objects.get().department == turnen
    assert head.post(reverse("event_create", args=[athletics.pk]), form_data()).status_code == 404
    assert head.post(reverse("event_create", args=["verein"]), form_data()).status_code == 403
    assert head.post(reverse("event_create_start"), form_data()).status_code == 307  # alte Adresse leitet weiter
    assert head.get(reverse("event_create", args=[athletics.pk])).status_code == 404
    assert head.get(f"{reverse('event_create_start')}?veranstalter={athletics.pk}", follow=True).status_code == 404
    assert Event.objects.count() == 1
    club = client_for("club_head")
    for scope in ("verein", str(athletics.pk)):
        assert club.post(reverse("event_create", args=["verein"]), form_data(organizer=scope)).status_code == 302
    assert Event.objects.count() == 3
    assert client_for("trainer").get(url).status_code == 403
    assert client_for("trainer").get(reverse("event_create_start")).status_code == 403


def test_foreign_events_are_hidden(client_for, athletics):
    club_event = create(None, title="Fest")
    foreign = create(athletics, "weekly", title="Lauf")
    head = client_for("turnen_head")
    for event, status in ((club_event, 403), (foreign, 404)):
        occurrence = event.occurrences.order_by("starts_at").last()
        for name, args in (
            ("event_detail", [event.pk]),
            ("event_edit", [event.pk]),
            ("event_delete", [event.pk]),
            ("event_cancel_range", [event.pk]),
            ("schedule_create", [event.pk]),
            ("occurrence_create", [event.pk]),
            ("occurrence_edit", [occurrence.pk]),
            ("occurrence_cancel", [occurrence.pk]),
        ):
            assert head.get(reverse(name, args=args)).status_code == status, name
        assert head.post(reverse("event_delete", args=[event.pk]), {"confirmed": "1"}).status_code == status
        assert head.post(reverse("occurrence_uncancel", args=[occurrence.pk])).status_code == status
    schedule = foreign.schedules.first()
    for name in ("schedule_edit", "schedule_delete"):
        assert head.post(reverse(name, args=[foreign.pk, schedule.pk])).status_code == 404
    assert Event.objects.count() == 2


def test_schedule_of_other_event_is_404(client_for, turnen):
    one, two = create(turnen, "weekly"), create(turnen, "weekly")
    url = reverse("schedule_edit", args=[one.pk, two.schedules.first().pk])
    assert client_for("turnen_head").get(url).status_code == 404


def test_single_department_hides_organizer_choice(client_for, turnen, single_department):
    url = reverse("event_create", args=[turnen.pk])
    head = client_for("turnen_head")
    assert "organizer" not in head.get(url).context["form"].fields
    assert head.post(url, form_data()).status_code == 302
    assert Event.objects.get().department == turnen
    choices = (
        client_for("club_admin")
        .get(reverse("event_create", args=["verein"]))
        .context["form"]
        .fields["organizer"]
        .choices
    )
    assert [value for value, _ in choices] == ["verein", str(turnen.pk)]


def test_type_field_hidden_without_types(client_for, turnen, athletics):
    url = reverse("event_create", args=[turnen.pk])
    head = client_for("turnen_head")
    EventType.objects.create(department=athletics, name="Fremd")
    EventType.objects.create(department=turnen, name="Alt", is_active=False)
    assert "event_type" not in head.get(url).context["form"].fields
    kind = EventType.objects.create(department=turnen, name="Kurs")
    assert list(head.get(url).context["form"].fields["event_type"].queryset) == [kind]


def test_create_form_type_must_match_organizer(client_for, turnen, athletics):
    kind = EventType.objects.create(department=athletics, name="Kurs")
    url = reverse("event_create", args=["verein"])
    response = client_for("club_head").post(url, form_data(organizer="verein", event_type=kind.pk))
    assert response.status_code == 200 and response.context["form"].errors["event_type"]
    assert not Event.objects.exists()
    page = response.content.decode()
    assert f'data-organizer="{athletics.pk}"' in page and "Kurs (Leichtathletik)" in page


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"date": ""}, "date"),
        ({"end_time": "17:00"}, "end_time"),
        ({"date": (date.today() + timedelta(days=800)).isoformat()}, "date"),
        ({"dates_mode": "weekly", "valid_from": date.today().isoformat()}, "weekdays"),
        (
            {"dates_mode": "weekly", "valid_from": date.today().isoformat(), "weekdays": "0", "repeat": "month"},
            "week_of_month",
        ),
    ],
)
def test_create_form_errors(client_for, turnen, changes, field):
    response = client_for("turnen_head").post(reverse("event_create", args=[turnen.pk]), form_data(**changes))
    assert response.status_code == 200 and field in response.context["form"].errors
    assert not Event.objects.exists()


def test_create_form_weekly(client_for, turnen):
    data = form_data(dates_mode="weekly", weekdays=["1", "3"], valid_from=today().isoformat())
    assert client_for("turnen_head").post(reverse("event_create", args=[turnen.pk]), data).status_code == 302
    assert Schedule.objects.count() == 2 and Occurrence.objects.count() > 90


def test_pages_work(client_for, turnen):
    event = create(turnen, "weekly")
    schedule = event.schedules.first()
    occurrence = event.occurrences.order_by("starts_at").last()
    client = client_for("turnen_head")
    for name, args in (
        ("event_list", [turnen.pk]),
        ("event_create", [turnen.pk]),
        ("event_detail", [event.pk]),
        ("event_edit", [event.pk]),
        ("event_cancel_range", [event.pk]),
        ("schedule_create", [event.pk]),
        ("schedule_edit", [event.pk, schedule.pk]),
        ("occurrence_create", [event.pk]),
        ("occurrence_edit", [occurrence.pk]),
        ("occurrence_cancel", [occurrence.pk]),
    ):
        assert client.get(reverse(name, args=args)).status_code == 200, name
    detail = reverse("event_detail", args=[event.pk])
    day = today() + timedelta(days=10)
    values = {"date": day.isoformat(), "start_time": "10:00", "end_time": "11:00"}

    assert (
        client.post(reverse("event_edit", args=[event.pk]), {"title": "Neu", "target_mode": "required"}).url == detail
    )
    assert client.post(reverse("occurrence_create", args=[event.pk]), values).url == detail
    added = event.occurrences.get(schedule__isnull=True)
    assert client.post(reverse("occurrence_edit", args=[added.pk]), {**values, "note": "Hi"}).url == detail
    assert client.post(reverse("occurrence_cancel", args=[added.pk]), {"reason": "krank"}).url == detail
    assert client.post(reverse("occurrence_uncancel", args=[added.pk])).url == detail
    cancel_range = {"first": day.isoformat(), "last": day.isoformat()}
    assert client.post(reverse("event_cancel_range", args=[event.pk]), cancel_range).url == detail
    data = {
        "weekday": "5",
        "repeat": "weeks",
        "interval": "1",
        "start_time": "09:00",
        "end_time": "10:00",
        "valid_from": today().isoformat(),
    }
    assert client.post(reverse("schedule_create", args=[event.pk]), data).url == detail
    assert client.post(reverse("schedule_edit", args=[event.pk, schedule.pk]), data).url == detail
    schedule.refresh_from_db()
    assert schedule.weekday == 5 and schedule.start_time == time(9)
    # Ohne Bestätigung nur die Rückfrage.
    delete = reverse("schedule_delete", args=[event.pk, schedule.pk])
    assert "loeschen" in client.post(delete).url
    assert client.post(delete, {"confirmed": "1"}).url == detail
    assert "loeschen" in client.post(reverse("event_delete", args=[event.pk])).url
    assert client.post(reverse("event_delete", args=[event.pk]), {"confirmed": "1"}).url == reverse(
        "event_list", args=[turnen.pk]
    )
    assert not Event.objects.exists()


def test_edit_occurrence_keeps_values(client_for, turnen):
    """Das Formular zeigt die Ortszeit; unverändert gespeichert ändert sich nichts."""
    event = create(turnen)
    occurrence = event.occurrences.get()
    client = client_for("turnen_head")
    url = reverse("occurrence_edit", args=[occurrence.pk])
    form = client.get(url).context["form"]
    data = {name: form[name].value() or "" for name in form.fields}
    assert str(data["start_time"]).startswith("18:00")
    client.post(url, {name: str(value)[:5] if name.endswith("_time") else value for name, value in data.items()})
    occurrence.refresh_from_db()
    assert not occurrence.is_modified


def test_event_list_filter(client_for, turnen, athletics):
    create(turnen, title="Turnstunde")
    create(athletics, title="Waldlauf")
    create(None, title="Sommerfest")
    client = client_for("club_head")
    club = reverse("event_list", args=["verein"])
    page = client.get(club).content.decode()
    assert all(title in page for title in ("Turnstunde", "Waldlauf", "Sommerfest"))
    for query in (f"veranstalter={turnen.pk}", f"abteilung={turnen.pk}"):
        page = client.get(f"{club}?{query}").content.decode()
        assert "Turnstunde" in page and "Waldlauf" not in page and "Sommerfest" not in page
    page = client.get(f"{club}?veranstalter=verein").content.decode()
    assert "Sommerfest" in page and "Turnstunde" not in page
    assert client_for("turnen_head").get(reverse("event_list", args=[athletics.pk])).status_code == 404


# Abteilung deaktivieren


def test_department_deactivation_blocked_by_upcoming(client_for, turnen):
    club_services.register_deactivation_check(services.upcoming_blockers)
    event = create(turnen, title="Turnstunde")
    Occurrence.objects.create(
        event=event, starts_at=timezone.now() - timedelta(days=2), ends_at=timezone.now() - timedelta(days=1)
    )
    client = client_for("club_head")
    url = reverse("club_department_edit", args=[turnen.pk])
    response = client.post(url, {"name": "Turnen"})
    assert response.status_code == 200
    error = " ".join(response.context["form"].errors["is_active"])
    assert "1 kommender Termin" in error and "Turnstunde" in error
    turnen.refresh_from_db()
    assert turnen.is_active

    services.cancel(event.occurrences.order_by("starts_at").last(), None)
    assert client.post(url, {"name": "Turnen"}).status_code == 302
    turnen.refresh_from_db()
    assert not turnen.is_active


def test_department_deactivation_blocked_in_admin(client_for, turnen):
    create(turnen)
    client = client_for("club_admin")
    url = reverse("admin:club_department_change", args=[turnen.pk])
    response = client.post(url, {"name": "Turnen", "position": 1})
    assert response.status_code == 200 and "kommender Termin" in response.content.decode()


def test_admin_delete_event_uses_service(client_for, turnen):
    event = create(turnen)
    url = reverse("admin:events_event_delete", args=[event.pk])
    assert client_for("club_admin").post(url, {"post": "yes"}).status_code == 302
    assert "event_delete" in actions()
