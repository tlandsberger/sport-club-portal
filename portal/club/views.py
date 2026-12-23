"""Vereinseinstellungen (Allgemein, Erscheinungsbild, Abteilungen, Piktogramme) und ausgeliefertes Branding.

Rechte nur über ``portal.people.rights``: Abteilungen sind für alle sichtbar, ohne Recht → 403, unbekannt → 404.
Das Branding (CSS, Logos, Icons, Piktogramme) ist öffentlich, weil es auch Anmeldung und App-Rahmen brauchen.
"""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.files.storage import default_storage
from django.db import transaction
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from portal.accounts.permissions import reauthenticated_required, rights_required
from portal.core import areas, audit, ordering
from portal.core.models import Area
from portal.people import rights

from . import branding, services
from .forms import (
    ClubAppearanceForm,
    ClubBillingForm,
    ClubGeneralForm,
    DepartmentBrandingForm,
    DepartmentForm,
    MailSettingsForm,
    PictogramForm,
    SecretKeyImportForm,
)
from .models import Branding, Club, Department, MailSettings, Pictogram

IMMUTABLE = "public, max-age=31536000, immutable"


def _cache[R: HttpResponseBase](request: HttpRequest, response: R) -> R:
    """Mit aktuellem Versions-Parameter ein Jahr cachen (die URL ändert sich mit jeder Änderung), sonst immer
    nachfragen – auch bei alten Versionen, damit kein veralteter Stand dauerhaft im Cache landet."""
    current = str(Club.load().branding_version)
    response["Cache-Control"] = IMMUTABLE if request.GET.get("v") == current else "no-cache"
    return response


def _file_response(request: HttpRequest, storage: Any, name: str) -> FileResponse:
    if not name or not storage.exists(name):
        raise Http404
    return _cache(request, FileResponse(storage.open(name, "rb"), content_type="image/png"))


def _tabs(request: HttpRequest, tab: str) -> dict[str, Any]:
    """Kontext für die Reiter unter „Verein“ (``club/_tabs.html``)."""
    return {"tab": tab, "is_club_admin": rights.is_club_admin(request.user)}


def _color_modes(form: Any) -> list[tuple[str, str, str, list[Any]]]:
    """Farbfelder je Modus für ``club/_colors.html``: Modus, Bezeichnung, Theme, Felder."""
    return [
        (mode, branding.MODE_LABELS[mode], branding.THEMES[mode], form.color_fields(mode)) for mode in branding.MODES
    ]


# Ausgeliefertes Branding


def club_css(request: HttpRequest) -> HttpResponse:
    return _cache(request, HttpResponse(branding.css_for(None), content_type="text/css; charset=utf-8"))


def department_css(request: HttpRequest, pk: int) -> HttpResponse:
    department = get_object_or_404(Department, pk=pk)
    return _cache(request, HttpResponse(branding.css_for(department), content_type="text/css; charset=utf-8"))


def logo(request: HttpRequest, scope: str, variant: str) -> FileResponse:
    if variant not in branding.LOGO_FIELDS:
        raise Http404
    owner: Branding
    if scope == "verein":
        owner = Club.load()
    elif scope.isascii() and scope.isdigit():
        owner = get_object_or_404(Department, pk=int(scope))
    else:
        raise Http404
    file = getattr(owner, branding.LOGO_FIELDS[variant]) or owner.logo_light
    if not file:
        raise Http404
    return _file_response(request, file.storage, file.name)


def icon(request: HttpRequest, name: str) -> FileResponse:
    path = branding.icon_path(name)
    if path is None:
        raise Http404
    return _file_response(request, default_storage, path)


def pictogram_image(request: HttpRequest, pk: int) -> FileResponse:
    pictogram = get_object_or_404(Pictogram, pk=pk)
    if not pictogram.image:
        raise Http404
    return _file_response(request, pictogram.image.storage, pictogram.image.name)


# Verein


GENERAL_FIELDS = ClubGeneralForm.Meta.fields
BILLING_FIELDS = ClubBillingForm.Meta.fields


@rights_required(rights.is_club_manager)
def settings_general(request: HttpRequest) -> HttpResponse:
    """Allgemein: Vereinsadministrator ändert, Vereinsleiter sieht nur. Abschnitt „Abrechnung“ (Frist, Freibetrag):
    Vereinsadministrator und Vereinsleiter (Spec 5.5); erkennbar am Feld ``abschnitt=abrechnung``."""
    club = Club.load()
    can_edit = rights.is_club_admin(request.user)
    can_edit_billing = can_edit or rights.is_club_head(request.user)
    billing_post = request.method == "POST" and request.POST.get("abschnitt") == "abrechnung"
    general_post = request.method == "POST" and not billing_post
    if (general_post and not can_edit) or (billing_post and not can_edit_billing):
        raise PermissionDenied
    form = ClubGeneralForm(request.POST if general_post else None, instance=club, read_only=not can_edit)
    billing_form = ClubBillingForm(
        request.POST if billing_post else None, instance=club, read_only=not can_edit_billing
    )
    if general_post:
        before = audit.snapshot(club, GENERAL_FIELDS)
        if form.is_valid():
            with transaction.atomic():
                form.save()
                changes = audit.diff(
                    before, audit.snapshot(club, GENERAL_FIELDS), audit.labels_for(Club, GENERAL_FIELDS)
                )
                if changes:
                    audit.log(
                        Area.CLUB, "club_settings", "Vereinseinstellungen geändert", actor=request.user, changes=changes
                    )
                branding.bump_version()
            messages.success(request, "Einstellungen gespeichert.")
            return redirect("club_settings")
    if billing_post:
        before = audit.snapshot(club, BILLING_FIELDS)
        if billing_form.is_valid():
            with transaction.atomic():
                billing_form.save()
                changes = audit.diff(
                    before, audit.snapshot(club, BILLING_FIELDS), audit.labels_for(Club, BILLING_FIELDS)
                )
                if changes:
                    audit.log(
                        Area.CLUB,
                        "club_billing_settings",
                        "Frist und Freibetrag der Abrechnung geändert",
                        actor=request.user,
                        changes=changes,
                    )
            messages.success(request, "Frist und Freibetrag gespeichert.")
            return redirect("club_settings")
    return render(
        request,
        "club/settings_general.html",
        {
            "form": form,
            "billing_form": billing_form,
            "can_edit": can_edit,
            "can_edit_billing": can_edit_billing,
            "gaps": services.approval_gaps(),
            "club_warnings": services.club_warnings(),
            **_tabs(request, "general"),
        },
    )


def _save_branding(owner: Branding, form: Any) -> None:
    """Logos, Piktogramm und Farben aus einem gültigen ``BrandingForm`` übernehmen."""
    data = form.cleaned_data
    for field in branding.LOGO_FIELDS.values():
        if data.get(field):
            branding.set_image(owner, field, data[field])
        elif data.get(f"remove_{field}") and getattr(owner, field):
            branding.set_image(owner, field, None)
    owner.pictogram = data.get("pictogram")
    owner.save(update_fields=["pictogram"])
    branding.set_colors(owner, form.colors())


@rights_required(rights.is_club_admin)
def settings_appearance(request: HttpRequest) -> HttpResponse:
    club = Club.load()
    initial = {**ClubAppearanceForm.initial_for(club), "allow_department_branding": club.allow_department_branding}
    form = ClubAppearanceForm(request.POST or None, request.FILES or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            _save_branding(club, form)
            if form.cleaned_data.get("app_icon"):
                branding.set_app_icon(club, form.cleaned_data["app_icon"])
            elif form.cleaned_data.get("remove_app_icon") and club.app_icon:
                branding.set_app_icon(club, None)
            club.allow_department_branding = form.cleaned_data["allow_department_branding"]
            club.save(update_fields=["allow_department_branding"])
            audit.log(Area.CLUB, "club_branding", "Erscheinungsbild des Vereins geändert", actor=request.user)
        messages.success(request, "Erscheinungsbild gespeichert.")
        return redirect("club_appearance")
    club.refresh_from_db()
    return render(
        request,
        "club/settings_appearance.html",
        {
            "form": form,
            "club": club,
            "warnings": branding.contrast_warnings(club.colors),
            "icon_url": branding.icon_url("icon-192.png", club.branding_version) if club.app_icon else "",
            "color_modes": _color_modes(form),
            **_tabs(request, "appearance"),
        },
    )


# E-Mail-Versand


@rights_required(rights.is_club_admin)
def settings_mail(request: HttpRequest) -> HttpResponse:
    cfg = MailSettings.load()
    form = MailSettingsForm(request.POST or None, initial=MailSettingsForm.initial_for(cfg), cfg=cfg)
    if request.method == "POST" and form.is_valid():
        data = dict(form.cleaned_data)
        with transaction.atomic():
            services.save_mail_settings(cfg, data, data.pop("password"), request.user)
        messages.success(request, "Mail-Versand gespeichert.")
        return redirect("club_mail")
    return render(request, "club/settings_mail.html", {"form": form, **_tabs(request, "mail")})


@require_POST
@rights_required(rights.is_club_admin)
def mail_test(request: HttpRequest) -> HttpResponse:
    address = str(getattr(request.user, "email", ""))
    error = services.send_test_mail(address)
    if error:
        messages.error(request, f"Die Testmail an {address} ging nicht raus: {error}")
    else:
        messages.success(request, f"Testmail an {address} gesendet.")
    return redirect("club_mail")


# Schlüssel (Geheimschlüssel exportieren und importieren)

KEY_SAVE_ERROR = "Der Schlüssel konnte nicht gespeichert werden. Prüfe, ob das Datenverzeichnis beschreibbar ist."
KEY_IMPORTED = "Starte das Portal neu, damit der Schlüssel gilt. Alle werden dabei abgemeldet."
KEY_UNCHANGED = "Dieser Schlüssel gilt bereits."
KEY_RESTARTING = "Der Schlüssel ist gespeichert. Das Portal startet neu, melde dich gleich wieder an."


@rights_required(rights.is_club_admin)
@reauthenticated_required("club_keys")
def settings_keys(request: HttpRequest) -> HttpResponse:
    """Woher der Geheimschlüssel kommt (nie der Schlüssel selbst); Import nur, wenn er aus der Datei kommt."""
    manageable = services.secret_key_manageable()
    post = request.method == "POST"
    if post and not manageable:
        raise PermissionDenied
    form = SecretKeyImportForm(request.POST if post else None, request.FILES if post else None)
    if post and form.is_valid():
        try:
            services.import_secret_key(form.cleaned_data["value"], request.user)
        except OSError:
            form.add_error(None, KEY_SAVE_ERROR)
        else:
            if not services.secret_key_pending():
                messages.success(request, KEY_UNCHANGED)
            elif services.restart_after_import(request.user):
                messages.success(request, KEY_RESTARTING)
            else:
                messages.success(request, KEY_IMPORTED)
            return redirect("club_keys")
    return render(
        request,
        "club/settings_keys.html",
        {
            "form": form,
            "manageable": manageable,
            "source": services.secret_key_source(),
            "source_label": services.SECRET_KEY_SOURCES.get(services.secret_key_source(), ""),
            "pending": services.secret_key_pending(),
            "exportable": services.secret_key_exportable(),
            **_tabs(request, "keys"),
        },
    )


@require_POST
@rights_required(rights.is_club_admin)
@reauthenticated_required("club_keys")
def keys_export(request: HttpRequest) -> HttpResponse:
    """Download per POST, damit kein Link und kein Vorabruf den Schlüssel herausgibt."""
    if not services.secret_key_exportable():
        raise PermissionDenied
    response = HttpResponse(services.export_secret_key(request.user) + "\n", content_type="text/plain; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="secret-key-{timezone.localdate():%Y-%m-%d}.txt"'
    response["Cache-Control"] = "no-store"
    return response


# Abteilungen


def _can_see_department_list(user: Any) -> bool:
    return rights.can_manage_departments(user) or rights.administered_departments(user).exists()


@rights_required(_can_see_department_list)
def department_list(request: HttpRequest) -> HttpResponse:
    can_manage = rights.can_manage_departments(request.user)
    configurable = set(rights.administered_departments(request.user).values_list("pk", flat=True))
    departments = Department.objects.all() if can_manage else Department.objects.filter(pk__in=configurable)
    return render(
        request,
        "club/department_list.html",
        {
            "departments": departments,
            "can_manage": can_manage,
            "configurable": configurable,
            "gaps": services.approval_gaps() if can_manage else [],
            **_tabs(request, "departments"),
        },
    )


@require_POST
@rights_required(rights.can_manage_departments)
def department_sort(request: HttpRequest) -> HttpResponse:
    return ordering.handle(request, Department, "position", "club_departments")


DEPARTMENT_FIELDS = ("name", "short_name", "is_active")


@rights_required(rights.can_manage_departments)
def department_form(request: HttpRequest, pk: int | None = None) -> HttpResponse:
    department = get_object_or_404(Department, pk=pk) if pk is not None else None
    form = DepartmentForm(request.POST or None, instance=department)
    if request.method == "POST":
        before = audit.snapshot(form.instance, DEPARTMENT_FIELDS) if department else {}
        if form.is_valid():
            with transaction.atomic():
                saved = form.save(commit=False)
                if department is None:
                    saved.position = ordering.next_position(Department, "position")
                saved.save()
                changes = audit.diff(
                    before, audit.snapshot(saved, DEPARTMENT_FIELDS), audit.labels_for(Department, DEPARTMENT_FIELDS)
                )
                action = "department_create" if department is None else "department_update"
                text = "angelegt" if department is None else "geändert"
                audit.log(Area.CLUB, action, f"Abteilung {saved} {text}", actor=request.user, changes=changes)
            messages.success(request, f"Abteilung „{saved}“ gespeichert.")
            return redirect("club_departments")
    return render(request, "club/department_form.html", {"form": form, "department": department})


@login_required
def department_branding(request: HttpRequest, pk: int) -> HttpResponse:
    department = get_object_or_404(Department, pk=pk)
    if not rights.can_edit_branding(request.user, department):
        raise PermissionDenied
    club = services.current_club(request)
    placeholders = {
        mode: {**branding.DEFAULT_COLORS[mode], **branding.clean_colors(club.colors).get(mode, {})}
        for mode in branding.MODES
    }
    initial = {**DepartmentBrandingForm.initial_for(department), "display_name": department.display_name}
    form = DepartmentBrandingForm(
        request.POST or None, request.FILES or None, initial=initial, placeholders=placeholders
    )
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            department.display_name = form.cleaned_data["display_name"].strip()
            department.save(update_fields=["display_name"])
            _save_branding(department, form)
            audit.log(
                Area.CLUB, "department_branding", f"Erscheinungsbild von {department} geändert", actor=request.user
            )
        messages.success(request, "Erscheinungsbild gespeichert.")
        return redirect(areas.keep_origin(request, reverse("club_department_branding", args=[department.pk])))
    department.refresh_from_db()
    return render(
        request,
        "club/department_branding.html",
        {
            "form": form,
            "department": department,
            "enabled": club.allow_department_branding,
            "warnings": branding.contrast_warnings(branding.merged_colors(department, club=club)),
            "own_brand": branding.effective(department, club=club),
            "gap_list": [department] if department in services.approval_gaps() else [],
            "color_modes": _color_modes(form),
            "can_configure": rights.can_configure_department(request.user, department),
        },
    )


# Piktogramme


@rights_required(rights.is_club_admin)
def pictograms(request: HttpRequest) -> HttpResponse:
    form = PictogramForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        pictogram = branding.save_pictogram(form.cleaned_data["name"], form.cleaned_data["image"])
        audit.log(Area.CLUB, "pictogram_create", f"Piktogramm {pictogram} angelegt", actor=request.user)
        messages.success(request, f"Piktogramm „{pictogram}“ angelegt.")
        return redirect("club_pictograms")
    club = services.current_club(request)
    rows = [
        (pictogram, branding.pictogram_url(pictogram, club.branding_version), _usage_warning(pictogram, club))
        for pictogram in Pictogram.objects.prefetch_related("departments")
    ]
    wanted = request.GET.get("loeschen", "")
    confirm = int(wanted) if wanted.isascii() and wanted.isdigit() else None
    return render(
        request,
        "club/pictograms.html",
        {"form": form, "rows": rows, "confirm": confirm, **_tabs(request, "pictograms")},
    )


def _usage_warning(pictogram: Pictogram, club: Club) -> str:
    users = branding.pictogram_usage(pictogram, club=club)
    if not users:
        return ""
    return f"Wird verwendet von: {', '.join(users)}. Dort fällt das Piktogramm nach dem Löschen weg."


@require_POST
@rights_required(rights.is_club_admin)
def pictogram_sort(request: HttpRequest) -> HttpResponse:
    return ordering.handle(request, Pictogram, "position", "club_pictograms")


@require_POST
@rights_required(rights.is_club_admin)
def pictogram_delete(request: HttpRequest, pk: int) -> HttpResponse:
    pictogram = get_object_or_404(Pictogram, pk=pk)
    if "confirmed" not in request.POST:  # ohne JavaScript: erst die Rückfrage zeigen
        return redirect(f"{reverse('club_pictograms')}?loeschen={pictogram.pk}#sort-{pictogram.pk}")
    name = str(pictogram)
    branding.delete_pictogram(pictogram)
    audit.log(Area.CLUB, "pictogram_delete", f"Piktogramm {name} gelöscht", actor=request.user)
    messages.success(request, f"Piktogramm „{name}“ gelöscht.")
    return redirect("club_pictograms")
