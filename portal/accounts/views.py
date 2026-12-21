from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from allauth.mfa.models import Authenticator
from allauth.mfa.webauthn.internal import flows as webauthn_flows
from allauth.mfa.webauthn.views import AddWebAuthnView, EditWebAuthnView
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from portal.club.models import Club
from portal.club.services import MAIL_NOT_SENT_WARNING, mail_needs_setup
from portal.people import rights
from portal.people.models import Person

from . import services, setup
from .forms import EmailChangeForm, InitialSetupForm, SetupCodeForm
from .models import EmailChange, Invitation, User


@never_cache
def initial_setup(request: HttpRequest) -> HttpResponse:
    """„Portal einrichten“ beim ersten Start: erst der Code aus dem Log, dann Verein und eigene Person. Sobald es einen
    Benutzer gibt, ist die Seite weg (404)."""
    if not setup.needs_setup():
        if request.session.pop(setup.CODE_OK_SESSION_KEY, None) is not None:
            # Ein anderer Browser war schneller (Code eingegeben, aber nicht als Erster abgeschlossen).
            messages.info(request, "Das Portal ist bereits eingerichtet. Bitte melde dich an.")
            return redirect("account_login")
        raise Http404
    setup.ensure_code()
    if not setup.code_accepted(request):
        return _initial_setup_code(request)
    club = Club.load()
    form = InitialSetupForm(request.POST or None, initial={"club_name": club.name, "club_short_name": club.short_name})
    if request.method == "POST" and form.is_valid():
        try:
            setup.complete(request, **form.cleaned_data)
        except setup.SetupError as error:
            messages.error(request, str(error))
            return redirect("initial_setup")
        return redirect("setup_login")
    response = render(request, "accounts/initial_setup.html", {"form": form})
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def _initial_setup_code(request: HttpRequest) -> HttpResponse:
    form = SetupCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if setup.accept_code(request, form.cleaned_data["code"]):
            return redirect("initial_setup")
        if setup.is_locked():
            form.add_error("code", f"Zu viele Fehlversuche. Versuch es in {setup.LOCK_MINUTES} Minuten noch einmal.")
        else:
            form.add_error("code", "Der Code stimmt nicht. Nimm den neuesten Code aus dem Log.")
    response = render(request, "accounts/initial_setup_code.html", {"form": form})
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@never_cache
def accept_invitation(request: HttpRequest, token: str) -> HttpResponse:
    """Einladungslink. Angenommen wird per Klick (POST); auch dann gibt es nur eine Einrichtungs-Sitzung
    (``services.accept``), damit Mail-Scanner, die Links öffnen und Buttons klicken, keinen Zugang bekommen."""
    invitation = Invitation.objects.filter(token=token).select_related("person").first()
    state = services.invitation_state(invitation)
    if state != "open":
        response = _no_body_for_head(request, _invalid(request, state, status=410))
    elif request.method == "POST" and invitation is not None:
        try:
            user = services.accept(invitation, request)
        except services.InvitationError as error:
            response = _invalid(request, "unknown", status=410, error=str(error))
        else:
            response = _invalid(request, "done") if user is None else redirect("setup_login")
    else:
        response = _no_body_for_head(
            request, render(request, "accounts/invitation_accept.html", {"invitation": invitation})
        )
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def _invalid(request: HttpRequest, state: str, *, status: int = 200, error: str = "") -> HttpResponse:
    context = {"state": state, "days": settings.INVITATION_DAYS, "error": error}
    return render(request, "accounts/invitation_invalid.html", context, status=status)


def _no_body_for_head(request: HttpRequest, response: HttpResponse) -> HttpResponse:
    if request.method == "HEAD":
        return HttpResponse(status=response.status_code)
    return response


@require_POST
@login_required
def setup_login_by_code(request: HttpRequest) -> HttpResponse:
    """„Lieber per Code anmelden“: Einrichtungs-Sitzung beenden, voller Zugang erst mit dem Mail-Code."""
    if request.session.get(setup.DONE_SESSION_KEY):
        # Nach „Portal einrichten“ ist der Mail-Versand noch nicht eingerichtet; ohne Passkey oder Passwort käme der
        # erste Vereinsadministrator nicht mehr herein.
        messages.error(request, "Richte bitte zuerst einen Passkey oder ein Passwort ein.")
        return redirect("setup_login")
    email = request.user.email  # type: ignore[union-attr]
    logout(request)
    messages.info(request, f"Lass dir jetzt einen Anmeldecode an {email} schicken.")
    return redirect("account_request_login_code")


@login_required
def setup_login(request: HttpRequest) -> HttpResponse:
    """Nach der Einladung: Anmeldewege einrichten (Passkey, Passwort oder nur Mail-Code)."""
    context = _login_methods(request.user)  # type: ignore[arg-type]
    context["setup_pending"] = bool(request.session.get(services.SETUP_SESSION_KEY))
    # Nach „Portal einrichten“: kein Ausweg per Code, danach weiter zum Mail-Versand
    context["initial_setup"] = bool(request.session.get(setup.DONE_SESSION_KEY))
    if context["initial_setup"] and not context["setup_pending"]:
        # „Weiter“ zum Mail-Versand wird jetzt angezeigt; danach gilt „Zugang einrichten“ wieder normal.
        request.session.pop(setup.DONE_SESSION_KEY, None)
    return render(request, "accounts/setup_login.html", context)


@login_required
def security(request: HttpRequest) -> HttpResponse:
    """„Meine Anmeldung“: Passkeys, Passwort, angemeldete Geräte und E-Mail-Adresse."""
    user: User = request.user  # type: ignore[assignment]
    context = _login_methods(user)
    context.update(email_context(user))
    return render(request, "accounts/security.html", context)


def email_context(user: User) -> dict[str, object]:
    """Für den Baustein „E-Mail-Adresse ändern“ (``accounts/_email_change.html``)."""
    return {
        "email_user": user,
        "email_form": EmailChangeForm(),
        "email_pending": services.pending_email_change(user),
    }


def change_email(request: HttpRequest, user: User) -> None:
    """E-Mail-Adresse eines Benutzers ändern (Link senden) oder die offene Änderung verwerfen. Die Rechteprüfung
    macht die aufrufende Ansicht."""
    actor: User = request.user  # type: ignore[assignment]
    if request.POST.get("action") == "cancel":
        services.cancel_email_change(user, actor)
        messages.success(request, "Die Änderung der E-Mail-Adresse ist verworfen.")
        return
    form = EmailChangeForm(request.POST)
    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, str(error))
        return
    try:
        change = services.request_email_change(
            user, form.cleaned_data["email"], actor, sync_person=form.cleaned_data.get("sync_person", False)
        )
    except services.EmailChangeError as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request, f"Wir haben einen Link an {change.email} geschickt. Erst danach gilt die neue Adresse."
        )


@require_POST
@login_required
def email_change(request: HttpRequest) -> HttpResponse:
    change_email(request, request.user)  # type: ignore[arg-type]
    return redirect(reverse("security") + "#e-mail")


@never_cache
def confirm_email_change(request: HttpRequest, token: str) -> HttpResponse:
    """Link aus der Mail an die neue Adresse; bestätigt wird per Klick (POST), damit ein bloßes Öffnen nichts ändert."""
    change = EmailChange.objects.filter(token=token).select_related("user__person").first()
    if change is None or not change.is_valid:
        return render(request, "accounts/email_change_confirm.html", {"change": None}, status=410)
    if request.method == "POST":
        try:
            user = services.confirm_email_change(change, request)
        except services.EmailChangeError as error:
            return render(request, "accounts/email_change_confirm.html", {"error": str(error)}, status=410)
        messages.success(request, f"Deine E-Mail-Adresse ist jetzt {user.email}.")
        if request.user.is_authenticated and request.user.pk == user.pk:
            return redirect("security")
        return redirect("account_login")
    return render(request, "accounts/email_change_confirm.html", {"change": change})


def _login_methods(user: User) -> dict[str, object]:
    passkeys = Authenticator.objects.filter(user=user, type=Authenticator.Type.WEBAUTHN)
    return {"passkeys": passkeys, "has_password": user.has_usable_password()}


# Zugänge anderer verwalten. Die Seiten der Personenverwaltung schicken ``weiter`` mit, wohin es danach geht.


def _back_url(request: HttpRequest) -> str:
    target = request.POST.get("weiter") or request.GET.get("weiter") or ""
    if not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        target = reverse("home")
    return target


def _back(request: HttpRequest, anchor: str = "") -> HttpResponse:
    return redirect(_back_url(request) + anchor)


def _check_may_change(request: HttpRequest, person: Person) -> None:
    """Zugang und Einladungen einer Person ändern (``rights.can_manage_access``): Person außerhalb der Sicht → 404,
    sichtbar ohne Recht → 403. Zugänge von Vereinsadministratoren ändert nur ein Vereinsadministrator, auch wenn ihr
    Benutzer deaktiviert oder noch nicht eingerichtet ist."""
    if not rights.can_view_person(request.user, person):
        raise Http404
    if not rights.can_manage_access(request.user, person):
        raise PermissionDenied


def _show_link(request: HttpRequest, invitation: Invitation) -> HttpResponse:
    response = render(
        request,
        "accounts/invitation_link.html",
        {"invitation": invitation, "url": services.invitation_url(invitation), "back": _back_url(request)},
    )
    response["Cache-Control"] = "no-store"
    return response


def _sent_message(request: HttpRequest, text: str) -> None:
    """Erfolgsmeldung nach dem Versand; ohne eingerichteten Mail-Versand eine Warnung (die Mail ging nicht raus)."""
    if mail_needs_setup():
        messages.warning(request, MAIL_NOT_SENT_WARNING)
    else:
        messages.success(request, text)


@require_POST
@login_required
def resend_invitation(request: HttpRequest, pk: int) -> HttpResponse:
    invitation = get_object_or_404(Invitation, pk=pk, accepted_at__isnull=True)
    _check_may_change(request, invitation.person)
    services.resend(invitation, by=request.user)  # type: ignore[arg-type]
    _sent_message(request, f"Einladung an {invitation.email} erneut verschickt.")
    return _back(request)


@require_POST
@login_required
def invitation_link(request: HttpRequest, pk: int) -> HttpResponse:
    """Neuen Einladungslink erzeugen und anzeigen (zum Kopieren), ohne Mail."""
    invitation = get_object_or_404(Invitation, pk=pk, accepted_at__isnull=True)
    _check_may_change(request, invitation.person)
    services.new_link(invitation, by=request.user)  # type: ignore[arg-type]
    return _show_link(request, invitation)


@require_POST
@login_required
def delete_invitation(request: HttpRequest, pk: int) -> HttpResponse:
    invitation = get_object_or_404(Invitation, pk=pk, accepted_at__isnull=True)
    _check_may_change(request, invitation.person)
    services.withdraw(invitation, by=request.user)  # type: ignore[arg-type]
    messages.success(request, f"Einladung an {invitation.email} zurückgezogen.")
    return _back(request)


@require_POST
@login_required
def reinvite_user(request: HttpRequest, pk: int) -> HttpResponse:
    """Neue Einladung für einen Benutzer, der seinen Zugang noch nicht eingerichtet hat (per Mail oder nur Link)."""
    target = get_object_or_404(User, pk=pk)
    _check_may_change(request, target.person)
    link_only = request.POST.get("action") == "link"
    try:
        invitation = services.reinvite(target, by=request.user, send=not link_only)  # type: ignore[arg-type]
    except services.InvitationError as error:
        messages.info(request, str(error))
        return _back(request)
    if link_only:
        return _show_link(request, invitation)
    _sent_message(request, f"Einladung an {target.email} erneut verschickt.")
    return _back(request)


@require_POST
@login_required
def user_email_change(request: HttpRequest, pk: int) -> HttpResponse:
    """E-Mail-Adresse eines Benutzers ändern, z. B. wenn die alte nicht mehr erreichbar ist; gilt nach Bestätigung."""
    target = get_object_or_404(User, pk=pk)
    _check_may_change(request, target.person)
    change_email(request, target)
    return _back(request, "#e-mail")


@require_POST
@login_required
def toggle_active(request: HttpRequest, pk: int) -> HttpResponse:
    target = get_object_or_404(User, pk=pk)
    _check_may_change(request, target.person)
    if target == request.user:
        messages.error(request, "Du kannst dich nicht selbst deaktivieren.")
        return _back(request)
    try:
        services.set_active(target, not target.is_active, request.user)  # type: ignore[arg-type]
    except services.AccessError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"{target.display_name} {'aktiviert' if target.is_active else 'deaktiviert'}.")
    return _back(request)


class PasskeyAddView(AddWebAuthnView):
    """Passkey anlegen, danach direkt zum Namen: vorbefüllt nach Passwortmanager bzw. Gerät, optional überschreiben."""

    def form_valid(self, form: Any) -> HttpResponse:
        authenticator, _ = webauthn_flows.add_authenticator(
            self.request, name=form.cleaned_data["name"], credential=form.cleaned_data["credential"]
        )
        query = urlencode({"neu": "1", "next": _passkey_next(self.request)})
        return redirect(reverse("mfa_edit_webauthn", args=[authenticator.pk]) + "?" + query)


class PasskeyEditView(EditWebAuthnView):
    """Passkey benennen (direkt nach dem Anlegen) bzw. umbenennen."""

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        return {
            **super().get_context_data(**kwargs),
            "is_new": "neu" in self.request.GET,
            "next_url": _passkey_next(self.request),
        }

    def get_success_url(self) -> str:
        return _passkey_next(self.request) if "next" in self.request.POST else reverse("mfa_list_webauthn")


def _passkey_next(request: HttpRequest) -> str:
    """Wohin es nach dem Benennen geht: zurück zur aufrufenden Seite (z. B. Einrichtung), sonst „Meine Anmeldung“."""
    target = request.POST.get("next") or request.GET.get("next") or ""
    if url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return target
    return reverse("security")
