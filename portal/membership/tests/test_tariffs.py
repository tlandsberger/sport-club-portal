"""Tarife, Alter für Tarife und Kündigungsregeln (``membership.tariffs``)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from portal.core.models import AuditEntry
from portal.membership import tariffs
from portal.membership.models import AgeMode, Interval, MembershipSettings, NoticePeriod, NoticeRule, Tariff
from portal.people.models import Person

pytestmark = pytest.mark.django_db


def _set_age_mode(mode: str) -> None:
    config = MembershipSettings.load()
    config.age_mode = mode
    config.save()


def test_age_for_tariffs_year_vs_birthdate():
    person = Person.objects.create(first_name="Jana", last_name="Muster", birth_date=date(2009, 12, 31))
    assert MembershipSettings.load().age_mode == AgeMode.YEAR
    assert tariffs.age_for_tariffs(person, date(2027, 6, 1)) == 18
    _set_age_mode(AgeMode.BIRTHDATE)
    assert tariffs.age_for_tariffs(person, date(2027, 6, 1)) == 17
    assert tariffs.age_for_tariffs(person, date(2027, 12, 31)) == 18


def test_age_for_tariffs_without_birth_date():
    person = Person.objects.create(first_name="Ohne", last_name="Datum")
    assert tariffs.age_for_tariffs(person, date(2027, 6, 1)) is None


def _tariff(department=None, name="Erwachsene", **extra) -> Tariff:
    values = {"amount": Decimal("60.00"), "interval": Interval.YEARLY, **extra}
    return Tariff.objects.create(department=department, name=name, **values)


def test_fitting_tariffs_by_age(turnen):
    _set_age_mode(AgeMode.BIRTHDATE)
    youth = _tariff(name="Jugend", max_age=17, position=1)
    adult = _tariff(name="Erwachsene", min_age=18, position=2)
    family = _tariff(name="Alle", position=3)
    _tariff(name="Alt", is_active=False)
    department = _tariff(turnen, name="Turnen")
    child = Person.objects.create(first_name="Kim", last_name="Muster", birth_date=date(2015, 5, 1))
    grown = Person.objects.create(first_name="Ole", last_name="Muster", birth_date=date(1990, 5, 1))
    unknown = Person.objects.create(first_name="Uli", last_name="Muster")
    on = date(2027, 6, 1)
    assert tariffs.fitting(None, child, on) == [youth, family]
    assert tariffs.fitting(None, grown, on) == [adult, family]
    assert tariffs.fitting(None, unknown, on) == [family]
    assert tariffs.fitting(turnen, grown, on) == [department]
    # Grenzen einschließlich: „bis einschließlich 17“ bzw. „ab 18“
    edge = Person.objects.create(first_name="Eda", last_name="Muster", birth_date=date(2009, 6, 1))
    assert tariffs.fitting(None, edge, on) == [adult, family]
    assert tariffs.fitting(None, edge, date(2027, 5, 31)) == [youth, family]


def test_save_tariff_validates_and_logs(users, turnen):
    head = users["club_head"]
    item = Tariff(department=turnen, name="Kinder", amount=Decimal("30"), interval=Interval.QUARTERLY, max_age=13)
    tariffs.save_tariff(item, by=head)
    assert AuditEntry.objects.filter(area="membership", action="tariff_create").get().person_id is None
    item.amount = Decimal("35.50")
    tariffs.save_tariff(item, by=head)
    entry = AuditEntry.objects.filter(area="membership", action="tariff_change").get()
    assert entry.changes["Betrag"] == ["30.00", "35.50"]
    with pytest.raises(ValidationError):
        tariffs.save_tariff(Tariff(name="Falsch", amount=Decimal("1"), min_age=18, max_age=10), by=head)
    with pytest.raises(ValidationError):
        tariffs.save_tariff(Tariff(name="Negativ", amount=Decimal("-1")), by=head)


def test_notice_rules_saved_and_logged(users, turnen):
    head = users["club_head"]
    club = tariffs.club_notice_rule()
    assert club.pk is None and club.department is None
    club.months, club.period, club.text = 3, NoticePeriod.QUARTER, "Schriftlich zum Quartalsende."
    tariffs.save_notice_rule(club, by=head)
    assert tariffs.club_notice_rule().pk == club.pk
    own = NoticeRule(department=turnen, months=1, period=NoticePeriod.MONTH)
    tariffs.save_notice_rule(own, by=head)
    assert AuditEntry.objects.filter(area="membership", action="notice_rule_change").count() == 2
    with pytest.raises(ValidationError):
        tariffs.save_notice_rule(NoticeRule(department=None, months=25, period=NoticePeriod.YEAR), by=head)
    tariffs.delete_notice_rule(own, by=head)
    assert not NoticeRule.objects.filter(department=turnen).exists()
    assert AuditEntry.objects.filter(area="membership", action="notice_rule_delete").exists()
    with pytest.raises(ValueError):
        tariffs.delete_notice_rule(club, by=head)


def test_age_mode_parameter_skips_settings_query(django_assert_num_queries, turnen):
    person = Person.objects.create(first_name="Jana", last_name="Muster", birth_date=date(2009, 12, 31))
    _set_age_mode(AgeMode.YEAR)
    with django_assert_num_queries(0):
        assert tariffs.age_for_tariffs(person, date(2027, 6, 1), age_mode=AgeMode.BIRTHDATE) == 17
    youth = _tariff(name="Jugend", max_age=17)
    with django_assert_num_queries(1):  # nur die Tarife
        assert tariffs.fitting(None, person, date(2027, 6, 1), age_mode=AgeMode.BIRTHDATE) == [youth]
    assert tariffs.fitting(None, person, date(2027, 6, 1)) == []  # Jahrgang: 18


def test_first_club_rule_twice_is_validation_error(users):
    head = users["club_head"]
    tariffs.save_notice_rule(NoticeRule(department=None, months=3, period=NoticePeriod.QUARTER), by=head)
    with pytest.raises(ValidationError):
        tariffs.save_notice_rule(NoticeRule(department=None, months=1, period=NoticePeriod.MONTH), by=head)
    assert NoticeRule.objects.get(department=None).months == 3


def test_club_rule_integrity_error_becomes_validation_error(users, monkeypatch):
    """Gleichzeitiges erstes Speichern: Die Prüfung vorher sieht die andere Regel noch nicht, die Datenbank lehnt ab."""
    NoticeRule.objects.create(department=None, months=3, period=NoticePeriod.QUARTER)
    rule = NoticeRule(department=None, months=1, period=NoticePeriod.MONTH)
    monkeypatch.setattr(rule, "full_clean", lambda *args, **kwargs: None)
    with pytest.raises(ValidationError) as problem:
        tariffs.save_notice_rule(rule, by=users["club_head"])
    assert problem.value.messages == ["Für den Verein gibt es schon Kündigungsregeln."]
    assert NoticeRule.objects.get(department=None).months == 3
