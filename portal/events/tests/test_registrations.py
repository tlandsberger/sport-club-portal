"""Anmeldungen anderer Apps bei ``events``: Prüfungen für Funktionen und Teile der Auskunft (Etappe 3)."""

from datetime import timedelta

import pytest

from portal.events import services, trainers

from .factories import event_of, function_of, occurrence, today, trainer

pytestmark = pytest.mark.django_db


def test_function_check_gets_day_and_counts_once(turnen):
    theo = trainer(turnen).person
    event = event_of(turnen)
    function = function_of(turnen)
    calls = []

    def check(person, function_, event_, day):
        calls.append(day)
        return "Nein" if day == today() else None

    trainers.register_function_check(check)
    trainers.register_function_check(check)
    assert trainers.function_unavailable(theo, function, event) == "Nein"
    assert trainers.function_unavailable(theo, function, event, today() + timedelta(days=1)) is None
    assert calls == [today(), today() + timedelta(days=1)]
    later = occurrence(event, days=3)
    assert trainers.occurrence_day(later) == today() + timedelta(days=3)
    assert trainers.set_function(later, theo, function, theo.user).function == function

    trainers.clear_function_checks()
    assert trainers.function_unavailable(theo, function, event) is None


def test_builtin_reasons_come_first(turnen):
    theo = trainer(turnen).person
    function = function_of(turnen)
    function.is_active = False
    function.save()
    trainers.register_function_check(lambda *args: "Angemeldet")
    assert "deaktiviert" in trainers.function_unavailable(theo, function, event_of(turnen))


def test_register_export_adds_named_part(turnen, monkeypatch):
    monkeypatch.setattr(services, "_exports", {})
    person = trainer(turnen).person
    services.register_export("Weiteres", lambda item: [item.pk])
    assert services.export_person(person)["Weiteres"] == [person.pk]


def test_registered_function_usage_blocks_delete(turnen, monkeypatch):
    from portal.events.models import EventFunction

    monkeypatch.setattr(services, "_function_usages", [])
    function = function_of(turnen)
    other = function_of(turnen, name="Betreuer")
    usage = lambda ids: {function.pk: 2} if function.pk in ids else {}  # noqa: E731
    services.register_function_usage(usage)
    services.register_function_usage(usage)
    assert services.function_usage(function) == 2 and services.function_usage(other) == 0
    entries = EventFunction.objects.filter(department=turnen)
    assert services.usage_map(EventFunction, entries) == {function.pk: 2, other.pk: 0}
    with pytest.raises(services.InUseError):
        services.delete_entry(function, actor=None)
    services.delete_entry(other, actor=None)
    assert list(EventFunction.objects.filter(department=turnen)) == [function]
