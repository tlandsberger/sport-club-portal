"""Stunden bestätigen, „Meine Stunden“ und die Sperre (Spec 6.6)."""

from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from portal.events import registration, services, trainers
from portal.events.models import ParticipationStatus
from portal.events.registration import RegistrationError
from portal.events.trainers import TrainerError

from .factories import client_of, event_of, function_of, member, occurrence, participation, represent, trainer

pytestmark = pytest.mark.django_db


def billable(department, name="Trainer"):
    function = function_of(department, name=name)
    function.is_billable = True
    function.save()
    return function


def hours_url(occ):
    return reverse("occurrence_hours", args=[occ.pk])


def test_confirm_by_self_or_representative_only(turnen, users, client_for):
    past = occurrence(event_of(turnen), days=-1)
    function = billable(turnen)
    kid = trainer(turnen, first="Kai")  # Kind als Co-Trainer mit eigenem Zugang
    represent(users["parent"].person, kid.person)
    row = participation(past, kid.person, function=function)
    with pytest.raises(PermissionDenied):
        trainers.confirm(row, 60, by=users["turnen_head"])
    response = client_for("turnen_head").post(hours_url(past), {"person": kid.person.pk, "minutes": "60"})
    assert response.status_code == 403
    trainers.confirm(row, 90, by=users["parent"])
    row.refresh_from_db()
    assert row.minutes == 90 and row.confirmed_by == users["parent"] and row.confirmed_at is not None
    with pytest.raises(TrainerError):
        trainers.confirm(row, 60, by=users["parent"])  # schon bestätigt
    # selbst über die Ansicht
    other = occurrence(event_of(turnen), days=-2)
    own = participation(other, kid.person, function=function)
    response = client_of(kid).post(hours_url(other), {"person": kid.person.pk, "minutes": "45"})
    assert response.status_code == 302
    own.refresh_from_db()
    assert own.minutes == 45
    # nur abrechnungsrelevante Funktionen, nur nach Beginn, sinnvolle Minuten
    helper = participation(occurrence(event_of(turnen), days=-3), kid.person, function=function_of(turnen, "Helfer"))
    with pytest.raises(TrainerError):
        trainers.confirm(helper, 60, by=kid)
    upcoming = participation(occurrence(event_of(turnen)), kid.person, function=function)
    with pytest.raises(TrainerError):
        trainers.confirm(upcoming, 60, by=kid)
    third = participation(occurrence(event_of(turnen), days=-4), kid.person, function=function)
    with pytest.raises(TrainerError):
        trainers.confirm(third, 0, by=kid)
    cancelled = occurrence(event_of(turnen), days=-5)
    cancelled.cancelled_at = cancelled.starts_at
    cancelled.save()
    with pytest.raises(TrainerError):
        trainers.confirm(participation(cancelled, kid.person, function=function), 60, by=kid)


def test_unconfirm_and_adjust_respect_lock(turnen, users):
    past = occurrence(event_of(turnen), days=-1)
    function = billable(turnen)
    theo = users["trainer"]
    row = participation(past, theo.person, function=function)
    trainers.confirm(row, 60, by=theo)
    trainers.adjust_minutes(row, 75, by=theo)
    row.refresh_from_db()
    assert row.minutes == 75
    locked = {row.pk}
    trainers.register_lock(lambda item: "Monat eingereicht" if item.pk in locked else None)
    assert trainers.locked_reason(row) == "Monat eingereicht"
    with pytest.raises(TrainerError, match="Monat eingereicht"):
        trainers.unconfirm(row, by=theo)
    with pytest.raises(TrainerError):
        trainers.adjust_minutes(row, 30, by=theo)
    with pytest.raises(TrainerError):
        trainers.withdraw(row, by=users["turnen_head"])
    with pytest.raises(TrainerError):
        trainers.cancel_after(past, by=users["turnen_head"])
    # Zeit des Termins
    with pytest.raises(ValidationError):
        services.update_occurrence(past, {"ends_at": past.ends_at + timedelta(minutes=30)}, users["turnen_head"])
    services.update_occurrence(past, {"note": "Hinweis geht"}, users["turnen_head"])
    # Teilnehmer an gesperrten Terminen
    guest = member(turnen, first="Gina")
    attendee = participation(past, guest, status=ParticipationStatus.REGISTERED)
    locked.add(attendee.pk)
    with pytest.raises(RegistrationError):
        registration.unregister(attendee, users["turnen_head"], force=True)
    locked.clear()
    trainers.unconfirm(row, by=theo)
    row.refresh_from_db()
    assert row.minutes is None and row.confirmed_at is None and row.confirmed_by is None
    with pytest.raises(TrainerError):
        trainers.adjust_minutes(row, 30, by=theo)  # nicht bestätigt


def test_open_confirmations_and_hours(turnen, users, client_for):
    function = billable(turnen)
    theo = users["trainer"]
    kid = trainer(turnen, first="Kai")
    represent(theo.person, kid.person)
    first = participation(occurrence(event_of(turnen, title="Gestern"), days=-1), theo.person, function=function)
    second = participation(occurrence(event_of(turnen, title="Vorgestern"), days=-2), kid.person, function=function)
    participation(occurrence(event_of(turnen, title="Morgen")), theo.person, function=function)
    participation(occurrence(event_of(turnen, title="Helfen"), days=-1), theo.person, function=function_of(turnen, "H"))
    stranger = trainer(turnen, first="Ole")
    participation(occurrence(event_of(turnen, title="Fremd"), days=-1), stranger.person, function=function)
    assert trainers.open_confirmations(theo) == [second, first]
    trainers.confirm(first, 60, by=theo)
    assert trainers.open_confirmations(theo) == [second]
    month = first.occurrence.starts_at.astimezone(services.timezone.get_default_timezone()).date().replace(day=1)
    assert first in trainers.hours(theo, month)
    assert trainers.hours(stranger, month) == []
    response = client_for("trainer").get(reverse("my_hours"))
    assert response.status_code == 200
    assert "Vorgestern" in response.text and "Kai Muster" in response.text and "Fremd" not in response.text
    month_param = f"{month:%Y-%m}"
    response = client_for("trainer").get(f"{reverse('my_hours')}?monat={month_param}")
    assert "Gestern" in response.text and "1:00" in response.text
    assert client_for("trainer").get(f"{reverse('my_hours')}?monat=kaputt").status_code == 200


def test_hours_view_actions(turnen, users, client_for):
    past = occurrence(event_of(turnen), days=-1)
    function = billable(turnen)
    theo = users["trainer"]
    row = participation(past, theo.person, function=function)
    client = client_for("trainer")
    assert client.post(hours_url(past), {"person": theo.person.pk, "minutes": "60"}).status_code == 302
    response = client.post(hours_url(past), {"person": theo.person.pk, "action": "adjust", "minutes": "50"})
    assert response.status_code == 302
    row.refresh_from_db()
    assert row.minutes == 50
    client.post(hours_url(past), {"person": theo.person.pk, "action": "unconfirm"})
    row.refresh_from_db()
    assert row.confirmed_at is None
    response = client.post(hours_url(past), {"person": theo.person.pk, "minutes": "abc"})
    assert response.status_code == 302
    row.refresh_from_db()
    assert row.confirmed_at is None
    assert client_for("athletics_member").post(hours_url(past), {"person": theo.person.pk}).status_code == 404
