"""Vorgemerkte Löschungen in „Zu tun“ und der Übersicht des Vereins (``privacy.todo``, Spec 5.5)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from portal.accounts.models import User
from portal.billing.models import Claim, ClaimStatus
from portal.core import todo
from portal.events.tests import factories as f
from portal.people.models import Person, RoleKind
from portal.privacy import display
from portal.privacy.models import DeletionSchedule

pytestmark = pytest.mark.django_db


def schedule(person, *, sent=False) -> DeletionSchedule:
    today = f.today()
    return DeletionSchedule.objects.create(
        person=person,
        unbound_since=today,
        due_on=today + timedelta(days=30),
        notice_sent_at=timezone.now() if sent else None,
    )


def test_attention_counts_undelivered_before_hold():
    plain = Person.objects.create(first_name="Paul", last_name="Alt")
    schedule(plain)  # ohne Empfänger: wartet auf nichts
    undelivered = Person.objects.create(first_name="Uwe", last_name="Alt", email="uwe@example.org")
    schedule(undelivered)
    blocked = Person.objects.create(first_name="Bea", last_name="Alt", email="bea@example.org")
    schedule(blocked, sent=True)
    Claim.objects.create(person=blocked, month=f.today().replace(day=1), submitted_at=timezone.now())
    both = Person.objects.create(first_name="Bob", last_name="Alt", email="bob@example.org")
    schedule(both)
    Claim.objects.create(
        person=both, month=f.today().replace(day=1), status=ClaimStatus.SUBMITTED, submitted_at=timezone.now()
    )
    assert display.attention() == (4, 2, 1)

    # Vereinsadministratorin (gibt keine Abrechnungen frei)
    head = f.user_of(f.member(first="Ada"))
    f.role(head.person, RoleKind.CLUB_ADMIN)
    found = [(item.text, item.label, item.area_scope) for item in todo.collect(User.objects.get(pk=head.pk))]
    assert found == [
        ("2 Nachrichten zur Löschung nicht zugestellt", "Verein", "verein"),
        ("Löschung durch Sperre aufgehalten", "Verein", "verein"),
    ]
