"""Seiten „Vorlagen“ je Veranstalter (Spec 5.1). Rechte über ``rights``, Änderungen über ``catalog``."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Max
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from portal.club.models import Department
from portal.events import organizers

from . import catalog, rights
from .forms import TemplateForm, VersionForm
from .models import Template, TemplateVersion


def _require(request: HttpRequest, department: Department | None) -> None:
    """404 außerhalb der Sicht, 403 sichtbar ohne Recht."""
    if rights.can_manage_templates(request.user, department):
        return
    if rights.sees_organizer(request.user, department):
        raise PermissionDenied
    raise Http404


def _organizer(request: HttpRequest, scope: str) -> Department | None:
    """Wie ``organizers.parse_scope``, aber auch deaktivierte Abteilungen (nur Vereinsleiter und -administratoren)."""
    department = None
    if scope != organizers.CLUB_SCOPE:
        if not (scope.isascii() and scope.isdigit()):
            raise Http404
        department = get_object_or_404(Department, pk=int(scope))
    _require(request, department)
    return department


def _template(request: HttpRequest, pk: int) -> Template:
    template = get_object_or_404(Template.objects.select_related("department"), pk=pk)
    _require(request, template.department)
    return template


def _version(template: Template, number: int) -> TemplateVersion:
    return get_object_or_404(template.versions, number=number)


@login_required
def templates_start(request: HttpRequest) -> HttpResponse:
    """Menüpunkt „Vorlagen“: zum ersten Veranstalter, dessen Vorlagen der Benutzer pflegt."""
    available = rights.template_organizers(request.user)
    if not available:
        raise Http404
    return redirect("compliance_templates", organizers.scope_of(available[0]))


@login_required
def template_list(request: HttpRequest, scope: str) -> HttpResponse:
    department = _organizer(request, scope)
    # Mit Aggregat gilt ``Meta.ordering`` nicht, deshalb ausdrücklich sortieren.
    rows = (
        Template.objects.filter(department=department)
        .annotate(version=Max("versions__number"))
        .order_by("kind", "name", "pk")
    )
    available = rights.template_organizers(request.user)
    return render(
        request,
        "compliance/template_list.html",
        {
            "department": department,
            "scope": scope,
            "rows": rows,
            "organizers": [(item, organizers.scope_of(item)) for item in available] if len(available) > 1 else [],
        },
    )


def _form_page(
    request: HttpRequest, form: TemplateForm, department: Department | None, template: Template | None
) -> HttpResponse:
    context: dict[str, Any] = {
        "form": form,
        "department": department,
        "template": template,
        "list_url": reverse("compliance_templates", args=[organizers.scope_of(department)]),
    }
    if template is not None:
        confirm = request.GET.get("loeschen", "")
        context["confirm"] = int(confirm) if confirm.isascii() and confirm.isdigit() else None
        context["url"] = reverse("compliance_template", args=[template.pk])
        versions = list(template.versions.order_by("-number"))
        answered = catalog.answered_ids(versions)
        context["versions"] = [(item, item.pk in answered) for item in versions]
    return render(request, "compliance/template_form.html", context)


@login_required
def template_new(request: HttpRequest, scope: str) -> HttpResponse:
    department = _organizer(request, scope)
    form = TemplateForm(request.POST or None, department=department)
    if request.method == "POST" and form.is_valid():
        # In 4a richten sich Erklärungen und Nachweise nur an Übungsleiter, die Zielgruppe steht fest.
        try:
            template = catalog.create_template(department, form.cleaned_data | {"audience": ["trainers"]}, request.user)
        except catalog.CatalogError as problem:
            form.add_error(None, str(problem))
        else:
            messages.success(request, f"Vorlage „{template}“ angelegt. Lege jetzt die erste Version an.")
            return redirect("compliance_template", template.pk)
    return _form_page(request, form, department, None)


@login_required
def template_edit(request: HttpRequest, pk: int) -> HttpResponse:
    template = _template(request, pk)
    form = TemplateForm(request.POST or None, department=template.department, template=template)
    if request.method == "POST" and form.is_valid():
        try:
            catalog.update_template(Template.objects.get(pk=pk), form.cleaned_data, request.user)
        except catalog.CatalogError as problem:
            form.add_error(None, str(problem))
        else:
            messages.success(request, f"Vorlage „{form.cleaned_data['name']}“ gespeichert.")
            return redirect("compliance_template", pk)
    return _form_page(request, form, template.department, template)


def _version_page(
    request: HttpRequest, form: VersionForm, template: Template, version: TemplateVersion | None
) -> HttpResponse:
    return render(
        request,
        "compliance/version_form.html",
        {
            "form": form,
            "template": template,
            "version": version,
            "back": reverse("compliance_template", args=[template.pk]),
        },
    )


@login_required
def version_new(request: HttpRequest, pk: int) -> HttpResponse:
    template = _template(request, pk)
    current = catalog.current_version(template)
    initial = {"text": current.text if current else ""}
    form = VersionForm(request.POST or None, initial=initial, ask_change=current is not None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        version = catalog.add_version(template, data["text"], data.get("content_changed", False), request.user)
        messages.success(request, f"Version {version.number} angelegt.")
        return redirect("compliance_template", pk)
    return _version_page(request, form, template, None)


@login_required
def version_edit(request: HttpRequest, pk: int, number: int) -> HttpResponse:
    template = _template(request, pk)
    version = _version(template, number)
    if catalog.has_answers(version):
        messages.error(request, "Auf diese Version wurde schon geantwortet. Lege stattdessen eine neue Version an.")
        return redirect("compliance_template", pk)
    form = VersionForm(request.POST or None, initial={"text": version.text}, ask_change=False)
    if request.method == "POST" and form.is_valid():
        try:
            catalog.edit_version(version, form.cleaned_data["text"], request.user)
        except catalog.CatalogError as problem:
            form.add_error(None, str(problem))
        else:
            messages.success(request, f"Version {number} gespeichert.")
            return redirect("compliance_template", pk)
    return _version_page(request, form, template, version)


@login_required
@require_POST
def version_delete(request: HttpRequest, pk: int, number: int) -> HttpResponse:
    """Version löschen; ohne Bestätigung (ohne JavaScript) zurück zur Seite mit offener Rückfrage."""
    template = _template(request, pk)
    version = _version(template, number)
    url = reverse("compliance_template", args=[pk])
    if not request.POST.get("confirmed"):
        return redirect(f"{url}?loeschen={version.pk}")
    try:
        catalog.delete_version(version, request.user)
    except catalog.CatalogError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(request, f"Version {number} gelöscht.")
    return redirect(url)
