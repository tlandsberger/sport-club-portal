"""Abrechnungen in „Zu tun“ (``billing.todo``, Spec 5.5)."""

from __future__ import annotations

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
