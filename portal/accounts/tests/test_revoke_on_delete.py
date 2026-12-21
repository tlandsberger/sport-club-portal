"""Wird ein Benutzer gelöscht, werden seine offenen Einladungen und angefragten E-Mail-Änderungen ungültig – sonst
entfiele die erneute Prüfung seines Rechts beim Annehmen bzw. Bestätigen (Verweis würde leer)."""

from __future__ import annotations

from django.urls import reverse

from portal.accounts import services
from portal.accounts.models import EmailChange, Invitation
from portal.accounts.tests.factories import make_user
from portal.core.models import AuditEntry
from portal.people.models import Person, RoleKind


def setup_open_items(inviter):
    invitee = Person.objects.create(first_name="Ida", last_name="Muster")
    invitation = services.invite(invitee, "ida@example.org", inviter, send=False)
    target = make_user("ziel@example.org")
    change = EmailChange.objects.create(user=target, email="neu@example.org", requested_by=inviter)
    return invitation, change, target


def assert_revoked(invitation, change, target) -> None:
    invitation.refresh_from_db()
    assert not invitation.is_valid
    assert not EmailChange.objects.filter(pk=change.pk).exists()
    assert AuditEntry.objects.filter(action="invite_revoked", person_id=invitation.person_id).exists()
    assert AuditEntry.objects.filter(action="email_change_revoked", user_id=target.pk).exists()


def test_deleting_user_revokes_created_items(db) -> None:
    inviter = make_user("einlader@example.org", RoleKind.CLUB_HEAD)
    items = setup_open_items(inviter)
    inviter.delete()
    assert_revoked(*items)


def test_deleting_person_revokes_items_of_its_user(db) -> None:
    inviter = make_user("einlader@example.org", RoleKind.CLUB_HEAD)
    items = setup_open_items(inviter)
    inviter.person.delete()
    assert_revoked(*items)


def test_user_admin_delete_revokes(client, db) -> None:
    tech = make_user("technik@example.org", RoleKind.CLUB_ADMIN)
    client.force_login(tech)
    inviter = make_user("einlader@example.org", RoleKind.CLUB_HEAD)
    items = setup_open_items(inviter)
    client.post(reverse("admin:accounts_user_delete", args=[inviter.pk]), {"post": "yes"})
    assert_revoked(*items)


def test_own_and_accepted_items_untouched(db) -> None:
    inviter = make_user("einlader@example.org", RoleKind.CLUB_HEAD)
    other = Person.objects.create(first_name="Ben", last_name="Muster")
    accepted = Invitation.objects.create(person=other, email="ben@example.org", invited_by=inviter)
    from django.utils import timezone

    accepted.accepted_at = timezone.now()
    accepted.save()
    inviter.delete()
    accepted.refresh_from_db()
    assert accepted.accepted_at is not None
    assert not AuditEntry.objects.filter(action="invite_revoked").exists()
