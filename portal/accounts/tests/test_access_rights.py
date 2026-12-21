"""Zugänge anderer verwalten über das Rechte-Modul: außerhalb der Sicht 404, sichtbar ohne Recht 403."""

from datetime import date

import pytest
from django.urls import reverse

from portal.accounts import services
from portal.accounts.models import EmailChange, Invitation, User
from portal.core.models import AuditEntry
from portal.people.models import DepartmentMembership, RoleKind
from portal.people.services import assign_role

pytestmark = pytest.mark.django_db

INVITATION_VIEWS = ["invitation_link", "resend_invitation", "delete_invitation"]


@pytest.mark.parametrize("name", INVITATION_VIEWS)
def test_department_head_manages_invitation_in_own_department(client_for, child, name):
    invitation = services.invite(child, "kim@example.org", None, send=False)
    assert client_for("turnen_head").post(reverse(name, args=[invitation.pk])).status_code in (200, 302)


@pytest.mark.parametrize("name", INVITATION_VIEWS)
def test_department_head_gets_404_for_foreign_department(client_for, athletics_member, name):
    Invitation.objects.filter(person=athletics_member).delete()
    athletics_member.user.delete()
    invitation = services.invite(athletics_member, "lea@example.org", None, send=False)
    token = invitation.token
    assert client_for("turnen_head").post(reverse(name, args=[invitation.pk])).status_code == 404
    invitation.refresh_from_db()
    assert invitation.token == token


def test_department_head_gets_403_for_club_head_in_own_department(client_for, users, turnen):
    head = users["club_head"]
    DepartmentMembership.objects.create(person=head.person, department=turnen, joined_on=date(2020, 1, 1))
    client = client_for("turnen_head")
    assert client.post(reverse("toggle_active", args=[head.pk])).status_code == 403
    response = client.post(reverse("user_email_change", args=[head.pk]), {"email": "x@example.org"})
    assert response.status_code == 403
    head.refresh_from_db()
    assert head.is_active


def test_department_head_toggles_user_of_own_department(client_for, users):
    trainer = users["trainer"]
    assert client_for("turnen_head").post(reverse("toggle_active", args=[trainer.pk])).status_code == 302
    trainer.refresh_from_db()
    assert not trainer.is_active


def test_department_head_gets_404_for_foreign_user(client_for, users):
    target = users["athletics_member"]
    assert client_for("turnen_head").post(reverse("toggle_active", args=[target.pk])).status_code == 404
    target.refresh_from_db()
    assert target.is_active


def test_representative_gets_403_for_visible_child(client_for, child):
    # Der Vertreter sieht das vertretene Kind, darf dessen Zugang aber nicht verwalten.
    invitation = services.invite(child, "kim@example.org", None, send=False)
    assert client_for("parent").post(reverse("invitation_link", args=[invitation.pk])).status_code == 403


# Rechte werden beim Annehmen bzw. Bestätigen erneut geprüft, nicht nur beim Anlegen.


def _invite_by_head(users, child):
    return services.invite(child, "kim@example.org", users["turnen_head"], send=False)


def test_accept_refused_when_inviter_lost_scope(users, child, athletics, rf):
    invitation = _invite_by_head(users, child)
    assign_role(child, RoleKind.DEPARTMENT_HEAD, athletics, by=None)
    with pytest.raises(services.InvitationError, match="nicht mehr gültig"):
        services.accept(invitation, rf.post("/"))
    assert not User.objects.filter(person=child).exists()
    invitation.refresh_from_db()
    assert not invitation.is_valid
    assert AuditEntry.objects.filter(action="invite_revoked", person_id=child.pk).exists()


def test_accept_refused_when_person_became_club_admin(users, child, rf):
    invitation = _invite_by_head(users, child)
    assign_role(child, RoleKind.CLUB_ADMIN, None, by=None)
    with pytest.raises(services.InvitationError, match="nicht mehr gültig"):
        services.accept(invitation, rf.post("/"))
    assert not User.objects.filter(person=child).exists()


def test_accept_refused_when_inviter_deactivated(users, child, rf):
    invitation = _invite_by_head(users, child)
    services.set_active(users["turnen_head"], False, None)
    with pytest.raises(services.InvitationError):
        services.accept(invitation, rf.post("/"))


def test_accept_allowed_when_inviter_still_in_scope(users, child, client):
    invitation = _invite_by_head(users, child)
    response = client.post(reverse("accept_invitation", args=[invitation.token]))
    assert response.status_code == 302
    assert User.objects.filter(person=child).exists()


def test_accept_without_inviter_unaffected(users, child, athletics, client):
    invitation = services.invite(child, "kim@example.org", None, send=False)
    assign_role(child, RoleKind.DEPARTMENT_HEAD, athletics, by=None)
    assert client.post(reverse("accept_invitation", args=[invitation.token])).status_code == 302
    assert User.objects.filter(person=child).exists()


def test_accept_page_shows_invalid_when_inviter_lost_scope(users, child, athletics, client):
    invitation = _invite_by_head(users, child)
    assign_role(child, RoleKind.DEPARTMENT_HEAD, athletics, by=None)
    response = client.post(reverse("accept_invitation", args=[invitation.token]))
    assert response.status_code == 410
    assert "nicht mehr gültig" in response.content.decode()
    assert not User.objects.filter(person=child).exists()


def test_confirm_email_change_refused_when_requester_lost_scope(users, athletics):
    trainer = users["trainer"]
    change = services.request_email_change(trainer, "neu@example.org", users["turnen_head"])
    assign_role(trainer.person, RoleKind.DEPARTMENT_HEAD, athletics, by=None)
    with pytest.raises(services.EmailChangeError, match="nicht mehr gültig"):
        services.confirm_email_change(change)
    trainer.refresh_from_db()
    assert trainer.email == "trainer@example.org"
    assert not EmailChange.objects.filter(user=trainer).exists()
    assert AuditEntry.objects.filter(action="email_change_revoked", user_id=trainer.pk).exists()


def test_confirm_email_change_allowed_when_requester_in_scope(users):
    trainer = users["trainer"]
    change = services.request_email_change(trainer, "neu@example.org", users["turnen_head"])
    assert services.confirm_email_change(change).email == "neu@example.org"


def test_confirm_own_email_change_unaffected(users, athletics):
    trainer = users["trainer"]
    change = services.request_email_change(trainer, "neu@example.org", trainer)
    assign_role(trainer.person, RoleKind.DEPARTMENT_HEAD, athletics, by=None)
    assert services.confirm_email_change(change).email == "neu@example.org"


@pytest.mark.parametrize("creator", ["club_head", None])
@pytest.mark.parametrize("renew", ["new_link", "resend"])
def test_renewed_link_checks_who_renewed_it(users, child, rf, creator, renew):
    """Ein erneuerter Link prüft beim Annehmen das Recht dessen, der ihn erneuert hat."""
    invitation = services.invite(child, "kim@example.org", users[creator] if creator else None, send=False)
    getattr(services, renew)(invitation, by=users["turnen_admin"])
    invitation.refresh_from_db()
    assert invitation.invited_by == users["turnen_admin"]
    assign_role(child, RoleKind.CLUB_HEAD, None, by=None)
    with pytest.raises(services.InvitationError, match="nicht mehr gültig"):
        services.accept(invitation, rf.post("/"))
    assert not User.objects.filter(person=child).exists()


def test_renewed_link_page_shows_invalid(client_for, users, child, client):
    invitation = services.invite(child, "kim@example.org", users["club_head"], send=False)
    assert client_for("turnen_admin").post(reverse("invitation_link", args=[invitation.pk])).status_code == 200
    invitation.refresh_from_db()
    assign_role(child, RoleKind.CLUB_HEAD, None, by=None)
    assert client.post(reverse("accept_invitation", args=[invitation.token])).status_code == 410
    assert not User.objects.filter(person=child).exists()
