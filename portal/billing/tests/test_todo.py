"""Abrechnungen in „Zu tun“ (``billing.todo``, Spec 5.5)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from portal.billing import rights
from portal.billing.models import Claim, ClaimStatus
from portal.billing.tests.conftest import head_of, last_month
from portal.events.tests import factories as f

pytestmark = pytest.mark.django_db


def claim(person, department, status=ClaimStatus.SUBMITTED) -> Claim:
    return Claim.objects.create(
        person=person, department=department, month=last_month(), status=status, submitted_at=timezone.now()
    )


def test_decidable_counts_follow_decide_check(turnen, athletics):
    head = head_of(turnen)
    claim(f.member(turnen, first="Ute"), turnen)
    claim(f.member(turnen, first="Udo"), turnen, ClaimStatus.APPROVED)
    claim(f.member(athletics, first="Ali"), athletics)
    claim(head.person, turnen)
    assert rights.decidable_counts(head) == {turnen.pk: 1}
    allowed = head_of(turnen, self_approval=True, first="Sina")
    claim(allowed.person, turnen)
    assert rights.decidable_counts(allowed) == {turnen.pk: 3}
    club_head = f.user_of(f.member(first="Clara"))
    f.role(club_head.person, "club_head")
    assert rights.decidable_counts(club_head) == {turnen.pk: 3, athletics.pk: 1}
    assert rights.decidable_counts(f.user_of(f.member(turnen, first="Tim"))) == {}


def _texts(user) -> list[str]:
    from portal.accounts.models import User
    from portal.core import todo

    return [item.text for item in todo.collect(User.objects.select_related("person").get(pk=user.pk))]


def test_submit_task_only_when_submittable(turnen):
    """Fix-Welle B T6-5: „Abrechnung einreichen“ nur, wenn das Einreichen heute geht (wie der Knopf): nicht mit
    unbestätigtem Einsatz im Monat (das ist „Stunden bestätigen“) und nicht ohne Satz."""
    from portal.billing.tests.conftest import billable, held, make_trainer, rate_of, worked

    person = f.member(turnen, first="Paula")
    make_trainer(person, turnen)
    user = f.user_of(person)
    function = billable(turnen)
    month = last_month()
    event = f.event_of(turnen)
    worked(held(event, month + timedelta(days=2)), person, function)
    assert not any("einreichen" in text for text in _texts(user))  # kein Satz
    rate_of(person, function, month)
    unconfirmed = worked(held(event, month + timedelta(days=9)), person, function, minutes=None)
    texts = _texts(user)
    assert "Stunden für 1 Termin bestätigen" in texts
    assert not any("einreichen" in text for text in texts)
    unconfirmed.delete()
    assert any(text.startswith("Abrechnung ") and text.endswith("einreichen") for text in _texts(user))


def test_submit_task_past_deadline(turnen):
    """Fix-Welle B T6-2: Liegt die früheste Frist in der Vergangenheit, heißt es „Frist abgelaufen“."""
    from portal.billing.formats import month_text
    from portal.billing.tests.conftest import billable, held, make_trainer, rate_of, worked
    from portal.club.models import Club

    club = Club.load()
    club.billing_deadline_day, club.billing_deadline_months = 1, 1
    club.save()
    person = f.member(turnen, first="Paula")
    make_trainer(person, turnen)
    user = f.user_of(person)
    function = billable(turnen)
    old = (last_month() - timedelta(days=1)).replace(day=1)  # Frist am 1. des Vormonats: abgelaufen
    rate_of(person, function, old)
    event = f.event_of(turnen)
    worked(held(event, old + timedelta(days=2)), person, function)
    assert f"Abrechnung {month_text(old)} einreichen (Frist abgelaufen)" in _texts(user)
    worked(held(event, last_month() + timedelta(days=2)), person, function)
    assert "2 Abrechnungen einreichen (Frist abgelaufen)" in _texts(user)
