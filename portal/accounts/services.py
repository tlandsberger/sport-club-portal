"""Fachliche Abläufe rund um Benutzer: Personen einladen, Einladung annehmen, ersten Vereinsadministrator anlegen,
E-Mail-Adresse ändern, neue Geräte erkennen."""

from __future__ import annotations

import logging
from typing import Any

from allauth.account.internal.flows.login import record_authentication
from allauth.account.models import EmailAddress
from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.http import HttpRequest
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from portal.club.models import Club
from portal.club.services import mail_sender
from portal.core import audit
from portal.core.models import Area
from portal.people import rights
from portal.people.models import Person, RoleKind
from portal.people.rights import holds_role

from . import devices
from .models import EMAIL_CHANGE_DAYS, EmailChange, Invitation, KnownDevice, User

log = logging.getLogger(__name__)

AUTH_BACKEND = "allauth.account.auth_backends.AuthenticationBackend"


class InvitationError(ValueError):
    """Eine Einladung ist nicht möglich; die Meldung ist für Benutzer gedacht."""


class AccessError(ValueError):
    """Eine Änderung am Zugang ist nicht möglich; die Meldung ist für Benutzer gedacht."""


def _log(action: str, text: str, by: User | None, *, person: Person | None = None, user: User | None = None) -> None:
    person_id = person.pk if person is not None else (user.person_id if user is not None else None)
    audit.log(
        Area.ACCOUNTS,
        action,
        text,
        actor=by,
        person_id=person_id,
        user_id=user.pk if user is not None else None,
    )


def greeting(person: Person | None) -> str:
    """Anrede ohne Satzzeichen: „Hallo Anna“, ohne Vornamen nur „Hallo“."""
    first_name = person.first_name.strip() if person is not None else ""
    return f"Hallo {first_name}" if first_name else "Hallo"


def _send(subject: str, template: str, context: dict[str, Any], to: str) -> None:
    """Mail mit Textfassung und HTML-Fassung im Vereins-Look, Absendername des Vereins."""
    context = {"club": Club.load(), **context}
    message = EmailMultiAlternatives(
        subject=settings.EMAIL_SUBJECT_PREFIX + subject,
        body=render_to_string(f"{template}.txt", context),
        from_email=mail_sender(),
        to=[to],
    )
    message.attach_alternative(render_to_string(f"{template}.html", context), "text/html")
    message.send()


# Einladungen


def invitation_url(invitation: Invitation) -> str:
    return settings.BASE_URL + reverse("accept_invitation", args=[invitation.token])


def send_invitation(invitation: Invitation) -> None:
    context = {
        "greeting": greeting(invitation.person),
        "invitation": invitation,
        "url": invitation_url(invitation),
        "days": settings.INVITATION_DAYS,
        "base_url": settings.BASE_URL,
    }
    _send("Einladung ins Vereinsportal", "accounts/email/invitation", context, invitation.email)


def _email_taken(email: str, user: User | None) -> bool:
    """Gehört die Adresse schon einem anderen Benutzer (als ``user``)?"""
    users = User.objects.filter(email__iexact=email)
    addresses = EmailAddress.objects.filter(email__iexact=email)
    if user is not None:
        users = users.exclude(pk=user.pk)
        addresses = addresses.exclude(user=user)
    return users.exists() or addresses.exists()


def user_of(person: Person) -> User | None:
    """Benutzer der Person, frisch aus der Datenbank (``person.user`` kann veraltet sein)."""
    return User.objects.filter(person=person).first()


@transaction.atomic
def invite(person: Person, email: str, by: User | None, *, send: bool = True) -> Invitation:
    """Lädt eine Person ein (Rolle Benutzer). Eine offene Einladung derselben Person wird ersetzt.

    Abgelehnt wird, wenn die Person schon einen eingerichteten, aktiven Zugang hat oder die Adresse einem anderen
    Benutzer gehört. Einen Benutzer, der seinen Zugang noch nicht eingerichtet hat (z. B. nur ein Mail-Scanner hat
    geklickt) oder der deaktiviert ist, lädt eine neue Einladung erneut ein.

    Mit ``send=False`` wird keine Mail verschickt; der Link (``invitation_url``) wird dann z. B. per Messenger
    weitergegeben.
    """
    email = email.strip().lower()
    if not email:
        raise InvitationError("Für eine Einladung braucht es eine E-Mail-Adresse.")
    user = user_of(person)
    if user is not None and user.is_active and is_set_up(user):
        raise InvitationError(f"{person.display_name or user.email} hat bereits einen Zugang.")
    if _email_taken(email, user):
        raise InvitationError("Diese E-Mail-Adresse gehört schon zu einem anderen Benutzer.")
    other = Invitation.objects.filter(email=email, accepted_at__isnull=True, expires_at__gt=timezone.now()).exclude(
        person=person
    )
    if other.exists():
        raise InvitationError("An diese E-Mail-Adresse ist schon eine Einladung für eine andere Person offen.")
    Invitation.objects.filter(person=person, accepted_at__isnull=True).delete()
    invitation = Invitation.objects.create(person=person, email=email, invited_by=by, user=user)
    if send:
        transaction.on_commit(lambda: send_invitation(invitation))
    _log(
        "invite",
        f"Einladung an {email}{'' if send else ', nur Link'}",
        by,
        person=person,
        user=user,
    )
    log.info("Einladung für Person %s erstellt (%s)", person.pk, "per Mail" if send else "nur Link")
    return invitation


def resend(invitation: Invitation, by: User | None = None) -> None:
    """Neuer Link per Mail; der alte wird ungültig. ``by`` gilt ab jetzt als einladende Person."""
    invitation.renew(by)
    send_invitation(invitation)
    _log("invite_resend", f"Einladung an {invitation.email} erneut verschickt", by, person=invitation.person)


def new_link(invitation: Invitation, by: User | None = None) -> str:
    """Erzeugt einen neuen Link (der alte wird ungültig), ohne Mail-Versand. ``by`` gilt ab jetzt als einladende
    Person."""
    invitation.renew(by)
    _log("invite_link", f"Neuer Einladungslink für {invitation.email}", by, person=invitation.person)
    log.info("Neuer Einladungslink für Person %s erzeugt (ohne Mail)", invitation.person_id)
    return invitation_url(invitation)


def withdraw(invitation: Invitation, by: User | None = None) -> None:
    """Offene Einladung zurückziehen."""
    person, email = invitation.person, invitation.email
    invitation.delete()
    _log("invite_delete", f"Einladung an {email} zurückgezogen", by, person=person)


def reinvite(user: User, *, by: User | None = None, send: bool = True) -> Invitation:
    """Neue Einladung für einen Benutzer, der seinen Zugang noch nicht eingerichtet hat."""
    return invite(user.person, user.email, by, send=send)


def open_invitation(person: Person) -> Invitation | None:
    return Invitation.objects.filter(person=person, accepted_at__isnull=True).first()


# Sitzungsschlüssel der Einrichtungs-Sitzung nach einem Klick auf den Einladungslink
SETUP_SESSION_KEY = "portal_invitation_setup"
SETUP_MINUTES = 30


def has_login_method(user: User) -> bool:
    """Hat der Benutzer einen eigenen Anmeldeweg (Passwort oder Passkey)? Der Mail-Code zählt nicht."""
    from allauth.mfa.models import Authenticator

    return (
        user.has_usable_password() or Authenticator.objects.filter(user=user, type=Authenticator.Type.WEBAUTHN).exists()
    )


def is_set_up(user: User) -> bool:
    """Zugang eingerichtet: eigener Anmeldeweg oder schon regulär (z. B. per Code) angemeldet."""
    if has_login_method(user):
        return True
    return user.last_login is not None and not user.invitations.filter(accepted_at__isnull=True).exists()


def set_up_users(users: QuerySet[User] | None = None) -> QuerySet[User]:
    """Benutzer mit eingerichtetem Zugang, in einer Abfrage – dieselbe Regel wie ``is_set_up``."""
    from allauth.mfa.models import Authenticator

    users = User.objects.all() if users is None else users
    passkeys = Authenticator.objects.filter(user=OuterRef("pk"), type=Authenticator.Type.WEBAUTHN)
    open_invitations = Invitation.objects.filter(user=OuterRef("pk"), accepted_at__isnull=True)
    return users.filter(
        ~Q(password__startswith=UNUSABLE_PASSWORD_PREFIX)
        | Exists(passkeys)
        | (Q(last_login__isnull=False) & ~Exists(open_invitations))
    )


def _active_set_up_admins() -> QuerySet[User]:
    return set_up_users(User.objects.filter(is_active=True, person__role_assignments__kind=RoleKind.CLUB_ADMIN))


def has_other_active_admin(user: User) -> bool:
    """Gibt es außer ``user`` noch einen aktiven, eingerichteten Vereinsadministrator?"""
    return _active_set_up_admins().exclude(pk=user.pk).exists()


LAST_ADMIN_MESSAGE = (
    "„{person}“ ist der letzte aktive Vereinsadministrator. Lade zuerst einen weiteren ein, sonst kommt niemand "
    "mehr in die Vereinseinstellungen und die technische Verwaltung."
)

LAST_ADMINS_MESSAGE = (
    "Die Auswahl enthält alle aktiven Vereinsadministratoren; es wurde nichts geändert. Lade zuerst einen weiteren "
    "ein oder nimm einen aus der Auswahl."
)


def set_up_admin_person_ids() -> set[int]:
    """IDs der Personen, die Vereinsadministrator mit aktivem, eingerichtetem Zugang sind (eine Abfrage)."""
    return set(_active_set_up_admins().values_list("person_id", flat=True))


def is_last_admin(person: Person) -> bool:
    """Ist die Person der letzte aktive Vereinsadministrator mit eingerichtetem Zugang?"""
    return set_up_admin_person_ids() == {person.pk}


def removes_last_admins(person_ids: set[int]) -> bool:
    """Würde das Entfernen dieser Personen (bzw. ihrer Rolle oder ihres Zugangs) alle aktiven, eingerichteten
    Vereinsadministratoren entfernen?"""
    admins = set_up_admin_person_ids()
    return bool(admins & person_ids) and not admins - person_ids


def accept(invitation: Invitation, request: HttpRequest) -> User | None:
    """Klick auf „Einladung annehmen“.

    Der Klick allein gibt nie vollen Zugang – auch Mail-Scanner klicken Links und Buttons an. Er legt den Benutzer der
    Person an und öffnet eine kurze Einrichtungs-Sitzung, in der nur Passkey oder Passwort eingerichtet werden können
    (``SetupSessionMiddleware``). Eingelöst ist die Einladung erst, wenn ein Anmeldeweg existiert.

    Hat der Benutzer schon einen Anmeldeweg (z. B. erneute Einladung eines deaktivierten Benutzers), wird er nur
    reaktiviert und nicht angemeldet; Rückgabe ``None``.

    Das Recht der einladenden Person, den Zugang zu verwalten, wird hier erneut geprüft: Hat die Person inzwischen
    Rechte außerhalb des Bereichs der einladenden Person bekommen, wird die Einladung ungültig.
    """
    with transaction.atomic():
        invitation = Invitation.objects.select_for_update().select_related("person").get(pk=invitation.pk)
        revoked = invitation.is_valid and not _inviter_may_manage(invitation)
        if revoked:
            invitation.expires_at = timezone.now()
            invitation.save(update_fields=["expires_at"])
            _log(
                "invite_revoked",
                f"Einladung an {invitation.email} ungültig: Einladende Person darf den Zugang nicht mehr verwalten",
                invitation.invited_by,
                person=invitation.person,
            )
    if revoked:
        raise InvitationError("Diese Einladung ist nicht mehr gültig. Bitte lass dir eine neue schicken.")
    return _accept(invitation, request)


def _inviter_may_manage(invitation: Invitation) -> bool:
    inviter = invitation.invited_by
    if inviter is None or inviter.person_id == invitation.person_id:
        return True
    return rights.can_manage_access(inviter, invitation.person)


@transaction.atomic
def _accept(invitation: Invitation, request: HttpRequest) -> User | None:
    invitation = Invitation.objects.select_for_update().select_related("person").get(pk=invitation.pk)
    if not invitation.is_valid:
        raise InvitationError("Diese Einladung ist abgelaufen oder wurde schon eingelöst.")
    person = invitation.person
    user = user_of(person)
    if _email_taken(invitation.email, user):
        raise InvitationError("Diese E-Mail-Adresse gehört inzwischen zu einem anderen Benutzer.")
    admin = holds_role(person, RoleKind.CLUB_ADMIN)
    if user is None:
        user = User.objects.create_user(invitation.email, person=person, is_staff=admin, is_superuser=admin)
    else:
        old_email = user.email
        user.email = invitation.email
        user.is_active = True
        user.deactivated_at = None
        user.deletion_notice_sent_at = None
        user.is_staff = user.is_superuser = admin
        user.save(
            update_fields=[
                "email",
                "is_active",
                "deactivated_at",
                "deletion_notice_sent_at",
                "is_staff",
                "is_superuser",
            ]
        )
        EmailAddress.objects.filter(user=user).exclude(email__iexact=user.email).delete()
        if old_email.lower() != user.email.lower():
            # Wie bei der regulären Änderung: Die bisherige Adresse erfährt, dass der Zugang jetzt eine andere nutzt.
            audit.log(
                Area.ACCOUNTS,
                "email_changed",
                "E-Mail-Adresse per Einladung geändert",
                actor=invitation.invited_by,
                person_id=user.person_id,
                user_id=user.pk,
                changes={"E-Mail": [old_email, user.email]},
            )
            changed_user = user
            transaction.on_commit(lambda: _notify_old_address(changed_user, old_email, request))
    EmailAddress.objects.update_or_create(user=user, email=user.email, defaults={"verified": True, "primary": True})
    invitation.user = user
    invitation.save(update_fields=["user"])
    _log("invite_accept", f"Einladung angenommen ({user.email})", user, user=user)

    if has_login_method(user):
        complete_invitations(user)
        log.info("Einladung für Benutzer %s angenommen, er hatte bereits einen Anmeldeweg", user.pk)
        return None

    login(request, user, backend=AUTH_BACKEND)
    # Ohne „Angemeldet bleiben“: Die Einrichtungs-Sitzung endet mit dem Browser und nach SETUP_MINUTES.
    request.session.set_expiry(0)
    request.session[SETUP_SESSION_KEY] = {"invitation": invitation.pk, "started": timezone.now().timestamp()}
    # Der Link belegt den Besitz der Mail-Adresse; so kann direkt ein Passkey angelegt werden.
    record_authentication(request, user, method="code", email=user.email, reauthenticated=True)
    log.info(
        "Einladung für Benutzer %s geöffnet (Einrichtung offen), Browser: %s",
        user.pk,
        request.headers.get("User-Agent", "-")[:200],
    )
    return user


def mark_setup_completed(request: HttpRequest | None) -> None:
    """Merkt in der laufenden Einrichtungs-Sitzung, dass hier ein Anmeldeweg angelegt wurde."""
    session = getattr(request, "session", None)
    if session is not None and session.get(SETUP_SESSION_KEY):
        session[SETUP_SESSION_KEY] = {**session[SETUP_SESSION_KEY], "completed": True}


def invitation_state(invitation: Invitation | None) -> str:
    """Zustand für die Einladungsseite: open, done, expired oder unknown."""
    if invitation is None:
        return "unknown"
    if invitation.accepted_at is not None:
        return "done"
    if invitation.expires_at <= timezone.now():
        return "expired"
    return "open"


def complete_invitations(user: User) -> None:
    """Offene Einladungen eines Benutzers gelten als eingelöst (Anmeldeweg eingerichtet oder regulär angemeldet)."""
    count = Invitation.objects.filter(user=user, accepted_at__isnull=True).update(accepted_at=timezone.now())
    if count:
        log.info("Einladung für Benutzer %s eingelöst", user.pk)


def set_active(user: User, active: bool, by: User | None) -> None:
    """Benutzer aktivieren oder deaktivieren. Deaktivierte gelten sofort als abgemeldet (Django lässt sie nicht
    mehr durch). Der letzte aktive, eingerichtete Vereinsadministrator lässt sich nicht deaktivieren."""
    if user.is_active == active:
        return
    if not active and holds_role(user.person, RoleKind.CLUB_ADMIN) and not has_other_active_admin(user):
        raise AccessError(
            "Das ist der letzte aktive Vereinsadministrator. Lade zuerst einen weiteren ein, sonst kommt niemand "
            "mehr in die Vereinseinstellungen und die technische Verwaltung."
        )
    user.is_active = active
    user.deactivated_at = None if active else timezone.now()
    user.deletion_notice_sent_at = None
    user.save(update_fields=["is_active", "deactivated_at", "deletion_notice_sent_at"])
    _log("active", f"{user.display_name} {'aktiviert' if active else 'deaktiviert'}", by, user=user)


def revoke_created_by(user: User) -> None:
    """Vor dem Löschen eines Benutzers: Seine offenen Einladungen und angefragten E-Mail-Änderungen für andere
    werden ungültig. Sonst würde der Verweis auf ihn leer und die erneute Prüfung seines Rechts beim Annehmen bzw.
    Bestätigen entfiele."""
    now = timezone.now()
    invitations = Invitation.objects.filter(invited_by=user, accepted_at__isnull=True, expires_at__gt=now).exclude(
        person_id=user.person_id
    )
    for invitation in invitations.select_related("person"):
        invitation.expires_at = now
        invitation.save(update_fields=["expires_at"])
        _log(
            "invite_revoked",
            f"Einladung an {invitation.email} ungültig: Einladende Person wurde gelöscht",
            None,
            person=invitation.person,
        )
    for change in EmailChange.objects.filter(requested_by=user).exclude(user=user).select_related("user"):
        changed_user = change.user
        change.delete()
        _log(
            "email_change_revoked",
            "Angefragte E-Mail-Adresse verworfen: Anfragende Person wurde gelöscht",
            None,
            user=changed_user,
        )


def check_new_device(request: HttpRequest, user: User) -> None:
    """Bei der Anmeldung: Ist der Browser neu, bekommt der Benutzer eine Warnung per Mail.

    Die erste Anmeldung überhaupt (z. B. nach der Einladung) zählt nicht; da lernt das Portal das Gerät nur kennen.
    """
    from allauth.account.adapter import get_adapter

    user_agent = request.headers.get("User-Agent", "")
    had_devices = KnownDevice.objects.filter(user=user).exists()
    device, created = KnownDevice.objects.get_or_create(
        user=user, fingerprint=devices.fingerprint(user_agent), defaults={"description": devices.describe(user_agent)}
    )
    if not created:
        KnownDevice.objects.filter(pk=device.pk).update(last_seen=timezone.now())
        return
    if had_devices:
        log.info("Anmeldung von Benutzer %s auf neuem Gerät (%s)", user.pk, device.description)
        _log("new_device", f"Anmeldung von neuem Gerät: {device.description}", user, user=user)
        get_adapter(request).send_notification_mail("account/email/new_device", user, {"device": device.description})


# Erster Vereinsadministrator


@transaction.atomic
def ensure_initial_admin() -> Invitation | None:
    """Lädt ``PORTAL_INITIAL_ADMIN_EMAIL`` als Vereinsadministrator ein, solange es keinen gibt.

    Gibt es noch keine Person mit der Rolle, entsteht ``Person(first_name="Vereinsadministrator")`` mit der Rolle.
    Hat kein Vereinsadministrator seinen Zugang eingerichtet und ist keine Einladung mehr offen (z. B. abgelaufen,
    nachdem nur ein Mail-Scanner geklickt hat), wird erneut eingeladen.
    """
    from portal.people.services import assign_role, create_person

    email = (settings.INITIAL_ADMIN_EMAIL or "").strip().lower()
    if not email:
        return None
    if _active_set_up_admins().exists():
        return None
    admins = Person.objects.filter(role_assignments__kind=RoleKind.CLUB_ADMIN).distinct()
    if Invitation.objects.filter(person__in=admins, accepted_at__isnull=True, expires_at__gt=timezone.now()).exists():
        return None
    first_admin = admins.first()
    if first_admin is not None:
        person = admins.filter(invitations__email=email).first() or first_admin
    else:
        person = create_person(
            {"first_name": "Vereinsadministrator", "email": email}, None, how="erster Vereinsadministrator"
        )
        assign_role(person, RoleKind.CLUB_ADMIN, None, by=None)
    try:
        invitation = invite(person, email, None)
    except InvitationError as error:
        log.error("Erster Vereinsadministrator %s konnte nicht eingeladen werden: %s", email, error)
        return None
    log.warning("Erster Vereinsadministrator eingeladen: %s – Link: %s", email, invitation_url(invitation))
    return invitation


# E-Mail-Adresse ändern: wirksam erst mit dem Link an die neue Adresse, die alte bekommt einen Hinweis.


class EmailChangeError(Exception):
    pass


def email_change_url(change: EmailChange) -> str:
    return settings.BASE_URL + reverse("confirm_email_change", args=[change.token])


def pending_email_change(user: User) -> EmailChange | None:
    change = EmailChange.objects.filter(user=user).first()
    return change if change is not None and change.is_valid else None


def _check_email_free(email: str, user: User) -> None:
    if _email_taken(email, user):
        raise EmailChangeError("Diese E-Mail-Adresse gehört schon zu einem anderen Benutzer.")


@transaction.atomic
def request_email_change(user: User, email: str, by: User, *, sync_person: bool = False) -> EmailChange:
    """Neue Adresse vormerken und den Bestätigungslink an sie schicken. Eine ältere offene Änderung ersetzt sie.

    Mit ``sync_person`` übernimmt die Bestätigung die Adresse auch in die Kontaktdaten der Person."""
    email = email.strip()
    if email.lower() == user.email.lower():
        raise EmailChangeError("Das ist schon die aktuelle E-Mail-Adresse.")
    _check_email_free(email, user)
    EmailChange.objects.filter(user=user).delete()
    change = EmailChange.objects.create(user=user, email=email, sync_person=sync_person, requested_by=by)
    who = "selbst" if by.pk == user.pk else f"von {by.display_name}"
    _log("email_change_requested", f"Neue E-Mail-Adresse angefragt ({who})", by, user=user)
    transaction.on_commit(lambda: send_email_change(change))
    return change


def send_email_change(change: EmailChange) -> None:
    context = {
        "greeting": greeting(change.user.person),
        "change": change,
        "url": email_change_url(change),
        "days": EMAIL_CHANGE_DAYS,
        "by_other": change.requested_by_id not in (None, change.user_id),
        "requested_by": change.requested_by,
    }
    _send("Neue E-Mail-Adresse bestätigen", "accounts/email/email_change", context, change.email)


def cancel_email_change(user: User, by: User) -> None:
    if EmailChange.objects.filter(user=user).delete()[0]:
        _log("email_change_cancelled", "Neue E-Mail-Adresse verworfen", by, user=user)


def confirm_email_change(change: EmailChange, request: HttpRequest | None = None) -> User:
    """Link bestätigt: Die neue Adresse gilt (auch für die Anmeldung), die alte bekommt einen Sicherheitshinweis.

    Hat eine andere Person die Änderung angefragt, muss sie den Zugang jetzt noch verwalten dürfen; sonst wird die
    Änderung verworfen."""
    if not change.is_valid:
        raise EmailChangeError("Der Link ist abgelaufen. Ändere die E-Mail-Adresse bitte noch einmal.")
    requester = change.requested_by
    if (
        requester is not None
        and requester.pk != change.user_id
        and not rights.can_manage_access(requester, change.user.person)
    ):
        with transaction.atomic():
            change.delete()
            _log(
                "email_change_revoked",
                "Angefragte E-Mail-Adresse verworfen: fehlendes Recht",
                requester,
                user=change.user,
            )
        raise EmailChangeError("Dieser Link ist nicht mehr gültig. Ändere die E-Mail-Adresse bitte noch einmal.")
    return _confirm_email_change(change, request)


@transaction.atomic
def _confirm_email_change(change: EmailChange, request: HttpRequest | None) -> User:
    from portal.people.services import update_person

    user = change.user
    _check_email_free(change.email, user)
    old_email = user.email
    user.email = change.email.lower()
    user.save(update_fields=["email"])
    EmailAddress.objects.filter(user=user).delete()
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    sync_person, by = change.sync_person, change.requested_by
    change.delete()
    audit.log(
        Area.ACCOUNTS,
        "email_changed",
        "E-Mail-Adresse geändert",
        actor=user,
        person_id=user.person_id,
        user_id=user.pk,
        changes={"E-Mail": [old_email, user.email]},
    )
    log.info("E-Mail-Adresse von Benutzer %s geändert", user.pk)
    if sync_person:
        update_person(user.person, {"email": user.email}, by or user, fields=("email",))
    transaction.on_commit(lambda: _notify_old_address(user, old_email, request))
    return user


def _notify_old_address(user: User, old_email: str, request: HttpRequest | None) -> None:
    """Sicherheitshinweis an die bisherige Adresse, wie die übrigen Sicherheitsmails von allauth."""
    from allauth.account.adapter import get_adapter
    from allauth.core import context

    details = {"old_email": old_email, "new_email": user.email}
    if request is None:
        # Ohne Anfrage (z. B. Bestätigung aus einem Job): ohne IP-Adresse und Browser, sonst gleiche Mail
        context_without_request = {"timestamp": timezone.now(), "ip": "", "user_agent": "", **details}
        get_adapter().send_mail("account/email/email_changed", old_email, context_without_request)
        return
    with context.request_context(request):
        get_adapter(request).send_notification_mail("account/email/email_changed", user, details, email=old_email)
