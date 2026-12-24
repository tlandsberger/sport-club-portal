"""Seiten „Verein“ → „Mitgliedschaft“ mit den Reitern „Anträge“, „Austritte“, „Tarife“, „Kündigungsregeln“, „SEPA“
und „Einstellungen“, dazu Link und QR-Code zum Antragsformular und dessen öffentliche Adresse. Sehen dürfen
Vereinsleiter und -administratoren, ändern nur Vereinsleiter (``rights``); Änderungen über ``config`` und
``tariffs``."""

from __future__ import annotations

from io import BytesIO
from typing import Any

import segno
from django.conf import settings as django_settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from portal.club.models import Department

from . import config, person_views, rights, tariffs
from .models import MembershipSettings, NoticeRule, Tariff
from .settings_forms import NoticeRuleForm, SepaForm, SettingsForm, TariffForm, read_only

QR_TYPES = {"svg": "image/svg+xml", "png": "image/png"}


def _can_edit(request: HttpRequest) -> bool:
    """Seite sehen (Vereinsleiter, -administrator), sonst 404; ``True``, wenn der Benutzer ändern darf."""
    if not rights.can_view_requests(request.user):
        raise Http404
    return rights.is_head(request.user)


def _require_head(request: HttpRequest) -> None:
    """Ändern: nur Vereinsleiter; Vereinsadministratoren 403, alle anderen 404."""
    if not _can_edit(request):
        raise PermissionDenied


def _guard(request: HttpRequest) -> bool:
    """GET für alle, die sehen dürfen; andere Methoden nur für Vereinsleiter."""
    can_edit = _can_edit(request)
    if request.method not in ("GET", "HEAD") and not can_edit:
        raise PermissionDenied
    return can_edit


def _tab(request: HttpRequest, template: str, tab: str, can_edit: bool, **extra: Any) -> HttpResponse:
    return render(request, template, {"tab": tab, "can_edit": can_edit, **extra})


def apply_link() -> str:
    """Absoluter Link zum Antragsformular (``PORTAL_BASE_URL``), Inhalt des QR-Codes."""
    return f"{django_settings.BASE_URL}{reverse('membership_apply')}"


@login_required
def tariffs_page(request: HttpRequest) -> HttpResponse:
    """Reiter „Tarife“: Vereinstarife, dann je Abteilung (aktive; deaktivierte nur mit Tarifen)."""
    can_edit = _guard(request)
    items = list(Tariff.objects.select_related("department"))
    groups: list[tuple[Department | None, list[Tariff]]] = [(None, [t for t in items if t.department_id is None])]
    for department in Department.objects.order_by("position", "name"):
        own = [t for t in items if t.department_id == department.pk]
        if department.is_active or own:
            groups.append((department, own))
    review = tariffs.review()
    age_mode_label = MembershipSettings.load().get_age_mode_display()
    return _tab(
        request,
        "membership/tariffs.html",
        "tariffs",
        can_edit,
        groups=groups,
        review=review,
        age_mode_label=age_mode_label,
    )


def _tariff_form_page(request: HttpRequest, item: Tariff) -> HttpResponse:
    _require_head(request)
    is_new = item.pk is None
    name = item.name
    form = TariffForm(request.POST if request.method == "POST" else None, instance=item)
    if request.method == "POST" and form.is_valid():
        try:
            tariffs.save_tariff(form.instance, by=request.user)
        except ValidationError as problem:
            form.add_error(None, problem)
        else:
            messages.success(request, f"Tarif „{form.instance.name}“ {'angelegt' if is_new else 'gespeichert'}.")
            return redirect("membership_tariffs")
    return render(
        request, "membership/tariff_form.html", {"form": form, "tariff": None if is_new else item, "name": name}
    )


@login_required
def tariff_new(request: HttpRequest) -> HttpResponse:
    return _tariff_form_page(request, Tariff())


@login_required
def tariff_edit(request: HttpRequest, pk: int) -> HttpResponse:
    _can_edit(request)
    return _tariff_form_page(request, get_object_or_404(Tariff, pk=pk))


@login_required
def notice_rules_page(request: HttpRequest) -> HttpResponse:
    """Reiter „Kündigungsregeln“: die des Vereins (Formular) und je Abteilung abweichende."""
    can_edit = _guard(request)
    rule = tariffs.club_notice_rule()
    form = NoticeRuleForm(request.POST if request.method == "POST" else None, instance=rule)
    if request.method == "POST" and form.is_valid():
        try:
            tariffs.save_notice_rule(form.instance, by=request.user)
        except ValidationError as problem:
            form.add_error(None, problem)
        else:
            messages.success(request, "Kündigungsregeln des Vereins gespeichert.")
            return redirect("membership_notice_rules")
    if not can_edit:
        read_only(form)
    rules = {item.department_id: item for item in NoticeRule.objects.filter(department__isnull=False)}
    departments = [
        (department, rules.get(department.pk))
        for department in Department.objects.order_by("position", "name")
        if department.is_active or department.pk in rules
    ]
    return _tab(
        request,
        "membership/notice_rules.html",
        "notice_rules",
        can_edit,
        form=form,
        saved=rule.pk is not None,
        departments=departments,
    )


@login_required
def notice_rule_department(request: HttpRequest, department_pk: int) -> HttpResponse:
    """Abweichende Kündigungsregeln einer Abteilung anlegen bzw. ändern."""
    can_edit = _guard(request)
    department = get_object_or_404(Department, pk=department_pk)
    stored = tariffs.department_notice_rule(department)
    rule = stored or NoticeRule(department=department)
    form = NoticeRuleForm(request.POST if request.method == "POST" else None, instance=rule)
    if request.method == "POST" and form.is_valid():
        try:
            tariffs.save_notice_rule(form.instance, by=request.user)
        except ValidationError as problem:
            form.add_error(None, problem)
        else:
            messages.success(request, f"Kündigungsregeln der Abteilung {department.name} gespeichert.")
            return redirect("membership_notice_rules")
    if not can_edit:
        read_only(form)
    context = {"form": form, "department": department, "stored": stored, "can_edit": can_edit}
    return render(request, "membership/notice_rule_form.html", context)


@login_required
@require_POST
def notice_rule_delete(request: HttpRequest, department_pk: int) -> HttpResponse:
    _require_head(request)
    department = get_object_or_404(Department, pk=department_pk)
    stored = tariffs.department_notice_rule(department)
    if stored is not None:
        tariffs.delete_notice_rule(stored, by=request.user)
        messages.success(request, f"Für die Abteilung {department.name} gelten jetzt die Kündigungsregeln des Vereins.")
    return redirect("membership_notice_rules")


@login_required
def sepa_page(request: HttpRequest) -> HttpResponse:
    """Reiter „SEPA“: neue Bankverbindungen, Export (nur Vereinsleiter), Gläubiger-ID und Mandatstext."""
    can_edit = _guard(request)
    stored = MembershipSettings.load()
    form = SepaForm.for_settings(request.POST if request.method == "POST" else None, stored)
    if request.method == "POST" and form.is_valid():
        try:
            config.save_sepa(**form.cleaned_data, by=request.user)
        except ValidationError as problem:
            form.add_error(None, problem)
        else:
            messages.success(request, "SEPA-Einstellungen gespeichert.")
            return redirect("membership_sepa")
    if not can_edit:
        read_only(form)
    return _tab(request, "membership/sepa.html", "sepa", can_edit, form=form, **person_views.sepa_context(can_edit))


@login_required
def settings_page(request: HttpRequest) -> HttpResponse:
    """Reiter „Einstellungen“: „Mitgliedsanträge annehmen“, „Alter für Tarife“, Link und QR-Code zum
    Antragsformular."""
    can_edit = _guard(request)
    stored = MembershipSettings.load()
    form = SettingsForm.for_settings(request.POST if request.method == "POST" else None, stored)
    if request.method == "POST" and form.is_valid():
        try:
            config.save_settings(**form.cleaned_data, by=request.user)
        except ValidationError as problem:
            form.add_error(None, problem)
        else:
            messages.success(request, "Einstellungen gespeichert.")
            return redirect("membership_settings")
    if not can_edit:
        read_only(form)
    missing = [] if stored.accepting else config.missing_prerequisites()
    quick = {
        "link": apply_link(),
        "svg": reverse("membership_apply_qr", args=["svg"]),
        "png": reverse("membership_apply_qr", args=["png"]),
    }
    return _tab(
        request,
        "membership/settings.html",
        "settings",
        can_edit,
        form=form,
        accepting=stored.accepting,
        missing=missing,
        quick=quick,
    )


@login_required
def apply_qr(request: HttpRequest, kind: str) -> HttpResponse:
    """QR-Code zum Antragsformular, schwarz auf weiß (wie beim Schnellzugang)."""
    _can_edit(request)
    if kind not in QR_TYPES:
        raise Http404
    buffer = BytesIO()
    segno.make(apply_link(), error="m").save(buffer, kind=kind, scale=8, border=4, dark="black", light="white")
    response = HttpResponse(buffer.getvalue(), content_type=QR_TYPES[kind])
    if request.GET.get("download"):
        response["Content-Disposition"] = f'attachment; filename="mitglied-werden.{kind}"'
    return response
