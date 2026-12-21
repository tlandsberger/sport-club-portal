"""Veranstaltungen, Zeitpläne, Termine und Kataloge je Veranstalter.

Rechte nur über ``rights.py``. Veranstaltungen eines Veranstalters, den der Benutzer nicht verwaltet → 404; die des
Vereins → 403, wenn er die einer Abteilung verwaltet. Kataloge eines Veranstalters, dessen Veranstaltungen er nicht
verwaltet → 404, verwaltet ohne Recht zum Einrichten → 403.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Min, Q
from django.forms import ModelForm
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from portal.accounts.permissions import rights_required
from portal.club.models import Department
from portal.core import ordering
from portal.people import rights

from . import organizers, schedules, services
from .forms import (
    CancelForm,
    CancelRangeForm,
    EventCreateForm,
    EventForm,
    EventFunctionForm,
    EventTypeForm,
    OccurrenceForm,
    ScheduleForm,
)
from .models import CatalogEntry, Event, EventFunction, EventType, Occurrence, Schedule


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


@login_required
def catalog_list(request: HttpRequest, scope: str, *, catalog: Catalog) -> HttpResponse:
    department = _organizer(request, scope)
    entries = catalog.model._default_manager.filter(department=department)
    used = services.usage_map(catalog.model, entries)
    rows = []
    for entry in entries:
        blocked = "Wird verwendet, nur Deaktivieren möglich." if used[entry.pk] else ""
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


# Veranstaltungen

PAST_SHOWN = 20
KEPT_SHOWN = 10


def _require(request: HttpRequest, department: Department | None) -> None:
    """Zugriff auf die Veranstaltungen des Veranstalters, sonst 403 (Verein) bzw. 404."""
    if rights.can_manage_events(request.user, department):
        return
    if department is None and _manages_any(request.user):
        raise PermissionDenied
    raise Http404


def _event(request: HttpRequest, pk: int) -> Event:
    event = get_object_or_404(Event.objects.select_related("department", "event_type"), pk=pk)
    _require(request, event.department)
    return event


def _occurrence(request: HttpRequest, pk: int) -> Occurrence:
    occurrence = get_object_or_404(Occurrence.objects.select_related("event__department"), pk=pk)
    _require(request, occurrence.event.department)
    return occurrence


def _warn_kept(request: HttpRequest, kept: list[Occurrence]) -> None:
    if not kept:
        return
    ordered = sorted(kept, key=lambda item: item.starts_at)
    days = [f"{timezone.localtime(item.starts_at):%d.%m.%Y %H:%M}" for item in ordered]
    more = f" und {len(days) - KEPT_SHOWN} weitere" if len(days) > KEPT_SHOWN else ""
    messages.warning(
        request,
        "Diese Termine bleiben unverändert, weil sie abgesagt oder geändert sind: "
        f"{', '.join(days[:KEPT_SHOWN])}{more}.",
    )


@rights_required(_manages_any)
def event_list(request: HttpRequest) -> HttpResponse:
    schedules.ensure_generated()
    available = rights.event_organizers(request.user)
    shown = available
    selected = request.GET.get("veranstalter", "")
    if selected:
        department = organizers.parse_scope(selected)
        _require(request, department)
        shown = [department]
    wanted = Q(department__in=[item for item in shown if item is not None])
    if None in shown:
        wanted |= Q(department__isnull=True)
    upcoming = Q(occurrences__cancelled_at__isnull=True, occurrences__ends_at__gt=timezone.now())
    events = list(
        Event.objects.filter(wanted)
        .select_related("event_type")
        .annotate(next_start=Min("occurrences__starts_at", filter=upcoming))
        .order_by("title", "pk")
    )
    sections = [
        (
            department,
            organizers.scope_of(department),
            [event for event in events if event.department_id == (department.pk if department else None)],
        )
        for department in shown
    ]
    return render(
        request,
        "events/event_list.html",
        {
            "sections": sections,
            "selected": selected,
            "filters": [(item, organizers.scope_of(item)) for item in available] if len(available) > 1 else [],
            "configurable": [
                (item, organizers.scope_of(item))
                for item in available
                if rights.can_configure_events(request.user, item)
            ],
        },
    )


@rights_required(_manages_any)
def event_create(request: HttpRequest) -> HttpResponse:
    available = rights.event_organizers(request.user)
    scope = request.POST.get("organizer") or request.GET.get("veranstalter") or ""
    department = available[0]
    if scope:
        department = organizers.parse_scope(scope)
        _require(request, department)
    form = EventCreateForm(request.POST or None, organizers_available=available, department=department)
    if request.method == "POST" and form.is_valid():
        mode, once, weekly = form.dates()
        event = services.create_event(form.event_data(), dates_mode=mode, once=once, weekly=weekly, by=request.user)
        messages.success(request, f"Veranstaltung „{event}“ angelegt.")
        return redirect("event_detail", event.pk)
    return render(request, "events/event_form.html", {"form": form, "is_new": True})


@login_required
def event_detail(request: HttpRequest, pk: int) -> HttpResponse:
    event = _event(request, pk)
    schedules.ensure_generated()
    occurrences = event.occurrences.select_related("event")
    now = timezone.now()
    confirm = request.GET.get("loeschen", "")
    return render(
        request,
        "events/event_detail.html",
        {
            "event": event,
            "schedules": event.schedules.all(),
            "upcoming": occurrences.filter(ends_at__gt=now).order_by("starts_at"),
            "past": occurrences.filter(ends_at__lte=now).order_by("-starts_at")[:PAST_SHOWN],
            "confirm_event": confirm == "veranstaltung",
            "confirm": int(confirm) if confirm.isdigit() else None,
        },
    )


@login_required
def event_edit(request: HttpRequest, pk: int) -> HttpResponse:
    event = _event(request, pk)
    before = services.event_snapshot(event)
    title = event.title
    form = EventForm(request.POST or None, instance=event, department=event.department)
    if request.method == "POST" and form.is_valid():
        services.update_event(event, before, by=request.user)
        messages.success(request, f"Veranstaltung „{event}“ gespeichert.")
        return redirect("event_detail", event.pk)
    return render(
        request, "events/event_form.html", {"form": form, "is_new": False, "event": event, "title_before": title}
    )


@login_required
def event_delete(request: HttpRequest, pk: int) -> HttpResponse:
    event = _event(request, pk)
    if request.method != "POST" or "confirmed" not in request.POST:  # ohne JavaScript: erst die Rückfrage zeigen
        return redirect(f"{reverse('event_detail', args=[event.pk])}?loeschen=veranstaltung")
    title = event.title
    services.delete_event(event, request.user)
    messages.success(request, f"Veranstaltung „{title}“ gelöscht.")
    return redirect("event_list")


@login_required
def schedule_form(request: HttpRequest, pk: int, schedule_pk: int | None = None) -> HttpResponse:
    event = _event(request, pk)
    if schedule_pk is None:
        schedule = Schedule(event=event, valid_from=timezone.localdate())
        before: dict[str, Any] = {}
    else:
        schedule = get_object_or_404(Schedule, pk=schedule_pk, event=event)
        schedule.event = event
        before = services.schedule_snapshot(schedule)
    form = ScheduleForm(request.POST or None, instance=schedule)
    if request.method == "POST" and form.is_valid():
        kept = services.save_schedule(schedule, before, by=request.user)
        messages.success(request, "Zeitplan gespeichert.")
        _warn_kept(request, kept)
        return redirect("event_detail", event.pk)
    return render(request, "events/schedule_form.html", {"form": form, "event": event, "is_new": schedule_pk is None})


@login_required
def schedule_delete(request: HttpRequest, pk: int, schedule_pk: int) -> HttpResponse:
    event = _event(request, pk)
    schedule = get_object_or_404(Schedule, pk=schedule_pk, event=event)
    detail = reverse("event_detail", args=[event.pk])
    if request.method != "POST" or "confirmed" not in request.POST:
        return redirect(f"{detail}?loeschen={schedule.pk}")
    schedule.event = event
    kept = services.delete_schedule(schedule, request.user)
    messages.success(request, "Zeitplan gelöscht.")
    _warn_kept(request, kept)
    return redirect(detail)


@login_required
def occurrence_create(request: HttpRequest, pk: int) -> HttpResponse:
    event = _event(request, pk)
    form = OccurrenceForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        services.add_occurrence(event, form.values(), request.user)
        messages.success(request, "Termin angelegt.")
        return redirect("event_detail", event.pk)
    return render(request, "events/occurrence_form.html", {"form": form, "event": event, "occurrence": None})


@login_required
def occurrence_edit(request: HttpRequest, pk: int) -> HttpResponse:
    occurrence = _occurrence(request, pk)
    form = OccurrenceForm(request.POST or None, occurrence=occurrence)
    if request.method == "POST" and form.is_valid():
        services.update_occurrence(occurrence, form.values(), request.user)
        messages.success(request, "Termin gespeichert.")
        return redirect("event_detail", occurrence.event_id)
    return render(
        request, "events/occurrence_form.html", {"form": form, "event": occurrence.event, "occurrence": occurrence}
    )


@login_required
def occurrence_cancel(request: HttpRequest, pk: int) -> HttpResponse:
    occurrence = _occurrence(request, pk)
    form = CancelForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        # Nach Beginn („Hat nicht stattgefunden“) braucht es keine Nachricht mehr.
        services.cancel(occurrence, request.user, reason=form.cleaned_data["reason"], notify=not occurrence.has_started)
        messages.success(request, "Termin abgesagt.")
        return redirect("event_detail", occurrence.event_id)
    heading = "Hat nicht stattgefunden" if occurrence.has_started else "Termin absagen"
    return render(
        request,
        "events/cancel_form.html",
        {"form": form, "event": occurrence.event, "occurrence": occurrence, "heading": heading},
    )


@login_required
def occurrence_uncancel(request: HttpRequest, pk: int) -> HttpResponse:
    occurrence = _occurrence(request, pk)
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    services.uncancel(occurrence, request.user)
    messages.success(request, "Der Termin findet statt.")
    return redirect("event_detail", occurrence.event_id)


@login_required
def event_cancel_range(request: HttpRequest, pk: int) -> HttpResponse:
    event = _event(request, pk)
    form = CancelRangeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        count = services.cancel_range(event, data["first"], data["last"], request.user, reason=data["reason"])
        messages.success(request, f"{count} {'Termin' if count == 1 else 'Termine'} abgesagt.")
        return redirect("event_detail", event.pk)
    return render(
        request,
        "events/cancel_form.html",
        {"form": form, "event": event, "occurrence": None, "heading": "Zeitraum absagen"},
    )
