"""Veranstaltungen: Übersicht und Kataloge je Veranstalter.

Rechte nur über ``rights.py``: Kataloge eines Veranstalters, dessen Veranstaltungen der Benutzer nicht verwaltet → 404,
verwaltet ohne Recht zum Einrichten → 403.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.forms import ModelForm
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from portal.accounts.permissions import rights_required
from portal.club.models import Department
from portal.core import ordering
from portal.people import rights

from . import organizers, services
from .forms import EventFunctionForm, EventTypeForm
from .models import CatalogEntry, EventFunction, EventType


@dataclass(frozen=True)
class Catalog:
    model: type[CatalogEntry]
    form: type[ModelForm]
    list_url: str
    create_url: str
    edit_url: str
    delete_url: str
    sort_url: str
    title: str
    singular: str
    intro: str


TYPES = Catalog(
    EventType,
    EventTypeForm,
    "event_types",
    "event_type_create",
    "event_type_edit",
    "event_type_delete",
    "event_type_sort",
    "Arten",
    "Art",
    "Arten von Veranstaltungen. Die Reihenfolge gilt für Auswahllisten.",
)
FUNCTIONS = Catalog(
    EventFunction,
    EventFunctionForm,
    "event_functions",
    "event_function_create",
    "event_function_edit",
    "event_function_delete",
    "event_function_sort",
    "Funktionen",
    "Funktion",
    "Funktionen der Übungsleiter an Terminen. Die Reihenfolge gilt für Auswahllisten.",
)


def _manages_any(user: Any) -> bool:
    return bool(rights.event_organizers(user))


def _organizer(request: HttpRequest, scope: str) -> Department | None:
    """Der Veranstalter der URL, wenn der Benutzer seine Kataloge pflegen darf."""
    department = organizers.parse_scope(scope)
    if not rights.can_manage_events(request.user, department):
        raise Http404
    if not rights.can_configure_events(request.user, department):
        raise PermissionDenied
    return department


@rights_required(_manages_any)
def event_list(request: HttpRequest) -> HttpResponse:
    sections = [
        (department, organizers.scope_of(department), rights.can_configure_events(request.user, department))
        for department in rights.event_organizers(request.user)
    ]
    return render(request, "events/event_list.html", {"sections": sections})


@login_required
def catalog_list(request: HttpRequest, scope: str, *, catalog: Catalog) -> HttpResponse:
    department = _organizer(request, scope)
    rows = []
    for entry in catalog.model._default_manager.filter(department=department):
        blocked = "Wird verwendet, nur Deaktivieren möglich." if services.usage(entry) else ""
        rows.append(
            (
                entry,
                reverse(catalog.edit_url, args=[scope, entry.pk]),
                reverse(catalog.delete_url, args=[scope, entry.pk]),
                blocked,
            )
        )
    confirm = request.GET.get("loeschen", "")
    return render(
        request,
        "events/catalog_list.html",
        {
            "catalog": catalog,
            "department": department,
            "rows": rows,
            "list_url": reverse(catalog.list_url, args=[scope]),
            "create_url": reverse(catalog.create_url, args=[scope]),
            "sort_url": reverse(catalog.sort_url, args=[scope]),
            "confirm": int(confirm) if confirm.isdigit() else None,
        },
    )


@login_required
def catalog_form(request: HttpRequest, scope: str, pk: int | None = None, *, catalog: Catalog) -> HttpResponse:
    department = _organizer(request, scope)
    if pk is None:
        entry = catalog.model(department=department)
        before: dict[str, Any] = {}
    else:
        entry = get_object_or_404(catalog.model, pk=pk, department=department)
        before = services.snapshot(entry)
    form = catalog.form(request.POST or None, instance=entry)
    if request.method == "POST" and form.is_valid():
        saved = services.save_entry(form, before, actor=request.user)
        messages.success(request, f"{catalog.singular} „{saved}“ gespeichert.")
        return redirect(catalog.list_url, scope)
    return render(
        request,
        "events/catalog_form.html",
        {
            "catalog": catalog,
            "department": department,
            "form": form,
            "is_new": pk is None,
            "name": before.get("name", ""),
            "list_url": reverse(catalog.list_url, args=[scope]),
        },
    )


@require_POST
@login_required
def catalog_delete(request: HttpRequest, scope: str, pk: int, *, catalog: Catalog) -> HttpResponse:
    department = _organizer(request, scope)
    entry = get_object_or_404(catalog.model, pk=pk, department=department)
    list_url = reverse(catalog.list_url, args=[scope])
    if "confirmed" not in request.POST:  # ohne JavaScript: erst die Rückfrage zeigen
        return redirect(f"{list_url}?loeschen={entry.pk}#sort-{entry.pk}")
    name = str(entry)
    try:
        services.delete_entry(entry, actor=request.user)
    except services.InUseError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"{catalog.singular} „{name}“ gelöscht.")
    return redirect(list_url)


@require_POST
@login_required
def catalog_sort(request: HttpRequest, scope: str, *, catalog: Catalog) -> HttpResponse:
    department = _organizer(request, scope)
    return ordering.handle(
        request,
        catalog.model,
        "position",
        catalog.list_url,
        queryset=catalog.model._default_manager.filter(department=department),
        url_args=(scope,),
    )
