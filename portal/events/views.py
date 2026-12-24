"""Veranstaltungen, Zeitpläne, Termine und Kataloge je Veranstalter.

Rechte nur über ``rights.py``. Veranstaltungen eines Veranstalters, den der Benutzer nicht verwaltet → 404; die des
Vereins → 403, wenn er die einer Abteilung verwaltet. Kataloge eines Veranstalters, dessen Veranstaltungen er nicht
verwaltet → 404, verwaltet ohne Recht zum Einrichten → 403.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Min, Q
from django.forms import ModelForm
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBase, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import formats, timezone
from django.utils.cache import add_never_cache_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST, require_safe

from portal.accounts.permissions import rights_required
from portal.club import branding as club_branding
from portal.club.models import Club, Department
from portal.core import areas, ordering
from portal.core.middleware import client_ip
from portal.people import fields as people_fields
from portal.people import rights
from portal.people import services as people_services
from portal.people.models import DepartmentProfile, Person

from . import agenda as agenda_service
from . import (
    attachments,
    closures,
    export,
    guests,
    organizers,
    participants,
    quicklinks,
    registration,
    schedules,
    services,
    targeting,
    trainers,
    visibility,
)
from . import calendar as calendar_service
from .forms import (
    AttachmentForm,
    CancelForm,
    CancelRangeForm,
    ClosureImportForm,
    ClosurePeriodForm,
    EventCreateForm,
    EventForm,
    EventFunctionForm,
    EventQuestionForm,
    EventTypeForm,
    ExportForm,
    GuestForm,
    GuestSelfForm,
    GuestSignupForm,
    OccurrenceForm,
    RegistrationFieldsForm,
    SaveAsTemplateForm,
    ScheduleForm,
    criteria_form,
)
from .models import (
    INACTIVE_STATUSES,
    CalendarFeed,
    CatalogEntry,
    Closure,
    ClosurePeriod,
    Criteria,
    Event,
    EventAttachment,
    EventFunction,
    EventQuestion,
    EventType,
    Occurrence,
    OccurrenceTargetGroup,
    Participation,
    ParticipationStatus,
    Schedule,
    ScheduleTrainer,
    TargetGroup,
    TargetGroupTemplate,
)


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


def _club_department_filter(
    request: HttpRequest, scope: str, *, configure: bool = False
) -> areas.DepartmentFilter | None:
    """Filter „Abteilung“ für Seiten je Veranstalter im Verein: Veranstalter, deren Veranstaltungen der Benutzer
    verwaltet bzw. (``configure``) deren Kataloge er pflegt."""
    if areas.current_area(request).kind != "club":
        return None
    available = rights.event_organizers(request.user)
    if configure:
        offices = areas.request_viewer(request).offices
        available = [item for item in available if offices.administers(item)]
    return areas.department_filter(request, available, current=scope)


@login_required
@areas.area_scoped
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
                areas.area_url(request, catalog.edit_url, scope, entry.pk),
                areas.area_url(request, catalog.delete_url, scope, entry.pk),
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
            "list_url": areas.area_url(request, catalog.list_url, scope),
            "create_url": areas.area_url(request, catalog.create_url, scope),
            "sort_url": areas.area_url(request, catalog.sort_url, scope),
            "confirm": int(confirm) if confirm.isascii() and confirm.isdigit() else None,
            "without_access": trainers.trainers_without_access(department) if catalog is FUNCTIONS else [],
            "department_filter": _club_department_filter(request, scope, configure=True),
        },
    )


@login_required
@areas.area_scoped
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
        return redirect(areas.area_url(request, catalog.list_url, scope))
    return render(
        request,
        "events/catalog_form.html",
        {
            "catalog": catalog,
            "department": department,
            "form": form,
            "is_new": pk is None,
            "name": before.get("name", ""),
            "list_url": areas.area_url(request, catalog.list_url, scope),
        },
    )


@require_POST
@login_required
@areas.area_scoped
def catalog_delete(request: HttpRequest, scope: str, pk: int, *, catalog: Catalog) -> HttpResponse:
    department = _organizer(request, scope)
    entry = get_object_or_404(catalog.model, pk=pk, department=department)
    list_url = areas.area_url(request, catalog.list_url, scope)
    if "confirmed" not in request.POST:  # ohne JavaScript: erst die Rückfrage zeigen
        return redirect(f"{areas.with_query(list_url, f'loeschen={entry.pk}')}#sort-{entry.pk}")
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
@areas.area_scoped
def catalog_sort(request: HttpRequest, scope: str, *, catalog: Catalog) -> HttpResponse:
    department = _organizer(request, scope)
    return ordering.handle(
        request,
        catalog.model,
        "position",
        catalog.list_url,
        queryset=catalog.model._default_manager.filter(department=department),
        back_url=areas.area_url(request, catalog.list_url, scope),
    )


# Ferien und Feiertage


def _closure_organizer(request: HttpRequest, scope: str) -> Department | None:
    department = organizers.parse_scope(scope)
    _require(request, department)
    return department


def _closure_page(
    request: HttpRequest, scope: str, department: Department | None, form: ClosurePeriodForm
) -> HttpResponse:
    entries = Closure.objects.filter(department=department).prefetch_related("periods")
    return render(
        request,
        "events/closure_list.html",
        {
            "department": department,
            "scope": scope,
            "entries": entries,
            "form": form,
            "list_url": areas.area_url(request, "closure_list", scope),
            "confirm": request.GET.get("loeschen", ""),
            "department_filter": _club_department_filter(request, scope),
        },
    )


@login_required
@areas.area_scoped
def closure_list(request: HttpRequest, scope: str) -> HttpResponse:
    department = _closure_organizer(request, scope)
    form = ClosurePeriodForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        period = closures.add_period(
            department, data["closure_name"], data["name"], data["first"], data["last"], request.user
        )
        messages.success(request, f"Zeitraum „{period.name}“ angelegt.")
        return redirect(areas.area_url(request, "closure_list", scope))
    return _closure_page(request, scope, department, form)


CLOSURE_SESSION_KEY = "events_closure_import"


def _stored_rows(request: HttpRequest, scope: str) -> list[closures.Row]:
    """Zeilen der hochgeladenen Datei aus der Sitzung, nur für denselben Veranstalter."""
    state = request.session.get(CLOSURE_SESSION_KEY)
    if not isinstance(state, dict) or state.get("scope") != scope:
        return []
    return [
        closures.Row(name, date.fromisoformat(first), date.fromisoformat(last), uid, recurring)
        for name, first, last, uid, recurring in state["rows"]
    ]


@login_required
@areas.area_scoped
def closure_import(request: HttpRequest, scope: str) -> HttpResponse:
    department = _closure_organizer(request, scope)
    step = request.POST.get("step", "")
    rows = _stored_rows(request, scope)
    form = ClosureImportForm()
    if step == "upload":
        form = ClosureImportForm(request.POST, request.FILES)
        if form.is_valid():
            request.session[CLOSURE_SESSION_KEY] = {
                "scope": scope,
                "rows": [
                    [row.name, row.first.isoformat(), row.last.isoformat(), row.uid, row.recurring] for row in form.rows
                ],
            }
            return redirect(areas.area_url(request, "closure_import", scope))
        rows = []
    elif step == "apply":
        if not rows:
            return redirect(areas.area_url(request, "closure_import", scope))
        count = closures.import_rows(department, rows, request.user)
        del request.session[CLOSURE_SESSION_KEY]
        messages.success(request, f"{count} {'Zeitraum' if count == 1 else 'Zeiträume'} übernommen.")
        return redirect(areas.area_url(request, "closure_list", scope))
    elif step == "reset":
        request.session.pop(CLOSURE_SESSION_KEY, None)
        return redirect(areas.area_url(request, "closure_import", scope))
    return render(
        request,
        "events/closure_import.html",
        {
            "department": department,
            "scope": scope,
            "form": form,
            "preview": closures.preview(department, rows) if rows else None,
        },
    )


@require_POST
@login_required
@areas.area_scoped
def closure_period_delete(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    department = _closure_organizer(request, scope)
    period = get_object_or_404(
        ClosurePeriod.objects.select_related("closure__department"), pk=pk, closure__department=department
    )
    list_url = areas.area_url(request, "closure_list", scope)
    if "confirmed" not in request.POST:  # ohne JavaScript: erst die Rückfrage zeigen
        return redirect(areas.with_query(list_url, f"loeschen=z{period.pk}"))
    closures.delete_periods([period], request.user)
    messages.success(request, f"Zeitraum „{period.name}“ gelöscht.")
    return redirect(list_url)


@require_POST
@login_required
@areas.area_scoped
def closure_delete(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    department = _closure_organizer(request, scope)
    closure = get_object_or_404(Closure.objects.select_related("department"), pk=pk, department=department)
    list_url = areas.area_url(request, "closure_list", scope)
    if "confirmed" not in request.POST:
        return redirect(areas.with_query(list_url, f"loeschen=e{closure.pk}"))
    name = closure.name
    closures.delete_closure(closure, request.user)
    messages.success(request, f"Eintrag „{name}“ gelöscht.")
    return redirect(list_url)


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
    """Veranstaltung, die der Benutzer verwaltet; die Seite gehört zum Bereich ihres Veranstalters."""
    event = get_object_or_404(Event.objects.select_related("department", "event_type"), pk=pk)
    _require(request, event.department)
    areas.assign_area(request, event.department, strict=True)
    return event


def _occurrence(request: HttpRequest, pk: int) -> Occurrence:
    occurrence = get_object_or_404(Occurrence.objects.select_related("event__department"), pk=pk)
    _require(request, occurrence.event.department)
    areas.assign_area(request, occurrence.event.department)
    return occurrence


def _assign_if_managed(request: HttpRequest, occurrence: Occurrence) -> None:
    """Seiten am Termin, die auch Übungsleiter nutzen: im Bereich des Veranstalters nur für dessen Verwaltung, sonst
    „Ich“ (bzw. die Herkunft, ``?bereich=``)."""
    if rights.can_manage_events(request.user, occurrence.event.department):
        areas.assign_area(request, occurrence.event.department)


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


def _start_url(request: HttpRequest, name: str) -> str:
    """Alte Adresse ohne Bereich: Filter ``veranstalter`` → dessen Segment (Ungültiges → 404), sonst der aktuelle bzw.
    erste Bereich, in dem der Benutzer Veranstaltungen verwaltet; weitere Parameter bleiben."""
    query = request.GET.copy()
    wanted = query.pop("veranstalter", [""])[-1]
    if wanted:
        scope = areas.check_scope(wanted)
    else:
        scope = areas.first_scope(request, rights.event_organizers(request.user)) or organizers.CLUB_SCOPE
    return areas.with_query(reverse(name, args=[scope]), query.urlencode())


@rights_required(_manages_any)
def event_list_start(request: HttpRequest) -> HttpResponse:
    return areas.keep_method_redirect(request, _start_url(request, "event_list"))


@rights_required(_manages_any)
def event_create_start(request: HttpRequest) -> HttpResponse:
    return areas.keep_method_redirect(request, _start_url(request, "event_create"))


def _club_choice(request: HttpRequest, scope: str) -> tuple[str, Department | None]:
    """Gewählter Veranstalter auf Seiten des Vereins: Filter ``abteilung`` (auch aus der Weiterleitung) oder
    ``veranstalter=verein``; ("", None) ohne Filter. Nur Veranstalter, die der Benutzer verwaltet."""
    chosen = areas.club_filter(request, scope)
    selected = str(chosen.pk) if chosen is not None else request.GET.get("veranstalter", "")
    if not selected:
        return "", None
    department = organizers.parse_scope(selected)
    _require(request, department)
    return selected, department


@rights_required(_manages_any)
@areas.area_scoped(substitute=False)
def event_list(request: HttpRequest, scope: str) -> HttpResponse:
    """Veranstaltungen eines Bereichs: in einer Abteilung ihre, im Verein die des Vereins und aller Abteilungen, die der
    Benutzer verwaltet, mit Filter „Abteilung“ und Etikett je Zeile (Spec 5.4). Feste Zahl Abfragen."""
    department = organizers.parse_scope(scope)
    _require(request, department)
    schedules.ensure_generated()
    department_filter = None
    if scope == organizers.CLUB_SCOPE:
        department_filter = areas.department_filter(request, rights.event_organizers(request.user))
    shown = list(department_filter.shown) if department_filter is not None else [department]
    wanted = Q(department__in=[item for item in shown if item is not None])
    if None in shown:
        wanted |= Q(department__isnull=True)
    upcoming = Q(occurrences__cancelled_at__isnull=True, occurrences__ends_at__gt=timezone.now())
    events = list(
        Event.objects.filter(wanted)
        .select_related("event_type", "department")
        .annotate(next_start=Min("occurrences__starts_at", filter=upcoming))
        .order_by("title", "pk")
    )
    # Anlegen und die Seiten je Veranstalter („Weitere Aktionen“) für den gewählten Veranstalter, sonst den Verein
    target = department_filter.department if department_filter is not None else department
    create_url = areas.area_url(request, "event_create", target)
    offices = areas.request_viewer(request).offices
    return render(
        request,
        "events/event_list.html",
        {
            "scope": scope,
            "department": department,
            "events": events,
            "department_filter": department_filter,
            "create_url": create_url,
            "target": target,
            "can_configure": offices.administers(target),
        },
    )


@rights_required(_manages_any)
@areas.area_scoped(substitute=False)
def event_create(request: HttpRequest, scope: str) -> HttpResponse:
    """Veranstaltung anlegen: in einer Abteilung für sie; im Verein für den Verein, außer die Abteilung wird im
    Formular gewählt (vorgewählt mit dem Filter ``abteilung``)."""
    department = organizers.parse_scope(scope)
    _require(request, department)
    if scope == organizers.CLUB_SCOPE:
        offered = rights.event_organizers(request.user)
        posted = request.POST.get("organizer", "")
        if posted:
            department = organizers.parse_scope(posted)
            _require(request, department)
        else:
            department = _club_choice(request, scope)[1]
        list_url = areas.area_url(request, "event_list", department)
    else:
        offered = [department]
        list_url = reverse("event_list", args=[scope])
    form = EventCreateForm(request.POST or None, organizers_available=offered, department=department)
    if request.method == "POST" and form.is_valid():
        mode, once, weekly = form.dates()
        try:
            event = services.create_event(
                form.event_data(),
                dates_mode=mode,
                once=once,
                weekly=weekly,
                by=request.user,
                fixed_trainers=form.fixed_trainers(),
            )
        except ValidationError as problem:
            form.add_error(None, problem)
        else:
            messages.success(request, f"Veranstaltung „{event}“ angelegt.")
            # Im Verein angelegt bleibt sie im Verein, auch wenn der Benutzer in ihrer Abteilung ein Amt hat.
            club = areas.current_area(request).kind == "club"
            return redirect(reverse("event_detail", args=[event.pk]) + (areas.origin_query(request) if club else ""))
    return render(request, "events/event_form.html", {"form": form, "is_new": True, "list_url": list_url})


def _detail_url(request: HttpRequest, pk: int) -> str:
    """Veranstaltung mit der Herkunft der Anfrage (``areas.keep_origin``): Zurück-Links und Weiterleitungen der Seiten
    einer Veranstaltung bleiben im Bereich, aus dem man kommt."""
    return areas.keep_origin(request, reverse("event_detail", args=[pk]))


def _list_url(request: HttpRequest, department: Department | None) -> str:
    """Veranstaltungsliste im aktuellen Bereich (Zurück-Links); deaktivierte Abteilungen ohne Filter."""
    if department is not None and not department.is_active:
        return reverse("event_list", args=[organizers.CLUB_SCOPE])
    return areas.area_url(request, "event_list", department)


@login_required
def event_detail(request: HttpRequest, pk: int) -> HttpResponse:
    event = get_object_or_404(Event.objects.select_related("department", "event_type"), pk=pk)
    # Veranstaltungen deaktivierter Abteilungen sehen Vereinsleiter und -administratoren nur noch an (Spec 6.1).
    can_manage = rights.can_manage_events(request.user, event.department)
    inactive = event.department is not None and not event.department.is_active
    if not can_manage and not (inactive and rights.is_club_manager(request.user)):
        _require(request, event.department)
    areas.assign_area(request, event.department, strict=True)
    schedules.ensure_generated()
    occurrences = event.occurrences.select_related("event")
    now = timezone.now()
    confirm = request.GET.get("loeschen", "")
    upcoming = occurrences.filter(ends_at__gt=now).order_by("starts_at")
    show_link = can_manage and event.guests_welcome
    return render(
        request,
        "events/event_detail.html",
        {
            "event": event,
            "can_manage": can_manage,
            "signup_url": guests.signup_link(event) if show_link else "",
            "signup_problem": guests.signup_problem(event) if show_link else "",
            "target_groups": _described(event.target_groups.prefetch_related("departments")),
            "templates": TargetGroupTemplate.objects.filter(department=event.department),
            "can_configure": rights.can_configure_events(request.user, event.department),
            "confirm_group": confirm,
            "next_occurrence": upcoming.filter(cancelled_at__isnull=True).first(),
            "schedules": event.schedules.prefetch_related("trainers__person", "trainers__function"),
            "upcoming": upcoming,
            "past": occurrences.filter(ends_at__lte=now).order_by("-starts_at")[:PAST_SHOWN],
            "confirm_event": confirm == "veranstaltung",
            "confirm": int(confirm) if confirm.isascii() and confirm.isdigit() else None,
            "quick": _quick_access(event, "event_qr") if can_manage and occurrences.exists() else None,
            "attachments": _attachment_items(event.attachments.all(), "attachment_download", event.pk),
            "confirm_attachment": confirm,
            "list_url": _list_url(request, event.department),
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
        return redirect(_detail_url(request, event.pk))
    return render(
        request, "events/event_form.html", {"form": form, "is_new": False, "event": event, "title_before": title}
    )


@login_required
def event_delete(request: HttpRequest, pk: int) -> HttpResponse:
    event = _event(request, pk)
    if request.method != "POST" or "confirmed" not in request.POST:  # ohne JavaScript: erst die Rückfrage zeigen
        return redirect(areas.with_query(_detail_url(request, event.pk), "loeschen=veranstaltung"))
    title = event.title
    try:
        services.delete_event(event, request.user)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
        return redirect(_detail_url(request, event.pk))
    messages.success(request, f"Veranstaltung „{title}“ gelöscht.")
    return redirect(_list_url(request, event.department))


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
        chosen = list(form.cleaned_data.get("closures", []))
        kept = services.save_schedule(schedule, before, by=request.user, closures=chosen)
        messages.success(request, "Zeitplan gespeichert.")
        _warn_kept(request, kept)
        return redirect(_detail_url(request, event.pk))
    return render(request, "events/schedule_form.html", {"form": form, "event": event, "is_new": schedule_pk is None})


@login_required
def schedule_delete(request: HttpRequest, pk: int, schedule_pk: int) -> HttpResponse:
    event = _event(request, pk)
    schedule = get_object_or_404(Schedule, pk=schedule_pk, event=event)
    detail = _detail_url(request, event.pk)
    if request.method != "POST" or "confirmed" not in request.POST:
        return redirect(areas.with_query(detail, f"loeschen={schedule.pk}"))
    schedule.event = event
    kept = services.delete_schedule(schedule, request.user)
    messages.success(request, "Zeitplan gelöscht.")
    _warn_kept(request, kept)
    return redirect(detail)


def _lead_occurrence(request: HttpRequest, pk: int) -> Occurrence:
    """Termin, den der Benutzer leitet (Leitung des Veranstalters oder Übungsleiter mit Funktion); sichtbar ohne
    dieses Recht → 403, sonst wie bei der Verwaltung 403 (Verein) bzw. 404."""
    occurrence = get_object_or_404(Occurrence.objects.select_related("event__department"), pk=pk)
    if participants.can_lead(request.user, occurrence):
        _assign_if_managed(request, occurrence)
        return occurrence
    if visibility.can_view_occurrence(request.user, occurrence):
        raise PermissionDenied
    _require(request, occurrence.event.department)
    raise Http404


def _after_lead(request: HttpRequest, occurrence: Occurrence) -> str:
    """Zurück zur Veranstaltung, wer sie verwaltet; sonst zur Termin-Seite."""
    if rights.can_manage_events(request.user, occurrence.event.department):
        return _detail_url(request, occurrence.event_id)
    return areas.keep_origin(request, reverse("occurrence_detail", args=[occurrence.pk]))


def _back_label(request: HttpRequest, occurrence: Occurrence) -> str:
    return "" if rights.can_manage_events(request.user, occurrence.event.department) else "Termin"


@login_required
def occurrence_create(request: HttpRequest, pk: int) -> HttpResponse:
    """Einzelnen Termin anlegen: Leitung oder Übungsleiter, die in einem laufenden Zeitplan fest eingeteilt sind."""
    event = get_object_or_404(Event.objects.select_related("department", "event_type"), pk=pk)
    manages = rights.can_manage_events(request.user, event.department)
    if not manages and not trainers.can_add_occurrence(request.user, event):
        if visibility.visible_events(request.user).filter(pk=event.pk).exists():
            raise PermissionDenied
        _require(request, event.department)
    if manages:
        areas.assign_area(request, event.department)
    form = OccurrenceForm(request.POST or None)
    back = _detail_url(request, event.pk) if manages else reverse("agenda")
    if request.method == "POST" and form.is_valid():
        added = services.add_occurrence(event, form.values(), request.user)
        messages.success(request, "Termin angelegt.")
        return redirect(back if manages else reverse("occurrence_detail", args=[added.pk]))
    return render(
        request,
        "events/occurrence_form.html",
        {
            "form": form,
            "event": event,
            "occurrence": None,
            "back_url": back,
            "back_label": "" if manages else "Termine",
        },
    )


@login_required
def occurrence_edit(request: HttpRequest, pk: int) -> HttpResponse:
    occurrence = _lead_occurrence(request, pk)
    form = OccurrenceForm(request.POST or None, occurrence=occurrence)
    back = _after_lead(request, occurrence)
    if request.method == "POST" and form.is_valid():
        try:
            services.update_occurrence(occurrence, form.values(), request.user)
        except ValidationError as problem:
            form.add_error(None, problem)
        else:
            messages.success(request, "Termin gespeichert.")
            return redirect(back)
    return render(
        request,
        "events/occurrence_form.html",
        {
            "form": form,
            "event": occurrence.event,
            "occurrence": occurrence,
            "back_url": back,
            "back_label": _back_label(request, occurrence),
        },
    )


@login_required
def occurrence_cancel(request: HttpRequest, pk: int) -> HttpResponse:
    occurrence = _lead_occurrence(request, pk)
    form = CancelForm(request.POST or None)
    back = _after_lead(request, occurrence)
    if request.method == "POST" and form.is_valid():
        reason = form.cleaned_data["reason"]
        if occurrence.has_started:
            # „Hat nicht stattgefunden“: ohne Nachricht, nicht bei Sperre oder bestätigten Stunden.
            try:
                trainers.cancel_after(occurrence, request.user, reason=reason)
            except trainers.TrainerError as problem:
                messages.error(request, str(problem))
                return redirect(back)
        else:
            services.cancel(occurrence, request.user, reason=reason)
        messages.success(request, "Termin abgesagt.")
        return redirect(back)
    heading = "Hat nicht stattgefunden" if occurrence.has_started else "Termin absagen"
    return render(
        request,
        "events/cancel_form.html",
        {
            "form": form,
            "event": occurrence.event,
            "occurrence": occurrence,
            "heading": heading,
            "back_url": back,
            "back_label": _back_label(request, occurrence),
        },
    )


@login_required
def occurrence_uncancel(request: HttpRequest, pk: int) -> HttpResponse:
    occurrence = _lead_occurrence(request, pk)
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    closures.exempt(occurrence, request.user)
    messages.success(request, "Der Termin findet statt.")
    return redirect(_after_lead(request, occurrence))


@login_required
def event_cancel_range(request: HttpRequest, pk: int) -> HttpResponse:
    event = _event(request, pk)
    form = CancelRangeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        count = services.cancel_range(event, data["first"], data["last"], request.user, reason=data["reason"])
        messages.success(request, f"{count} {'Termin' if count == 1 else 'Termine'} abgesagt.")
        return redirect(_detail_url(request, event.pk))
    return render(
        request,
        "events/cancel_form.html",
        {
            "form": form,
            "event": event,
            "occurrence": None,
            "heading": "Zeitraum absagen",
            "back_url": _detail_url(request, event.pk),
        },
    )


# Zielgruppen


def _described(groups: Any) -> list[tuple[Criteria, list[str]]]:
    return targeting.describe_all(groups)


def _criteria_page(
    request: HttpRequest,
    group: Criteria,
    *,
    back_url: str,
    back_label: str,
    heading: str,
    intro: str,
) -> HttpResponse:
    """Formular für Zielgruppe, Termin-Zielgruppe oder Vorlage; speichert über ``services.save_target_group``."""
    department = services.criteria_department(group)
    before = services.criteria_snapshot(group) if group.pk else None
    form = criteria_form(group)(request.POST or None, instance=group, department=department)
    if request.method == "POST" and form.is_valid():
        try:
            services.save_target_group(group, departments=form.selected_departments(), before=before, by=request.user)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(
                request,
                "Zielgruppe gespeichert." if not isinstance(group, TargetGroupTemplate) else "Vorlage gespeichert.",
            )
            return redirect(back_url)
    return render(
        request,
        "events/target_group_form.html",
        {
            "form": form,
            "is_new": before is None,
            "back_url": back_url,
            "back_label": back_label,
            "heading": heading,
            "intro": intro,
            "club_event": department is None,
        },
    )


def _delete_group(request: HttpRequest, group: Criteria, back_url: str, kind: str) -> HttpResponse:
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    if "confirmed" not in request.POST:  # ohne JavaScript: erst die Rückfrage zeigen
        return redirect(areas.with_query(back_url, f"loeschen=zielgruppe-{group.pk}"))
    services.delete_target_group(group, by=request.user)
    messages.success(request, f"{kind} gelöscht.")
    return redirect(back_url)


def _event_group(request: HttpRequest, pk: int, group_pk: int) -> TargetGroup:
    event = _event(request, pk)
    group = get_object_or_404(TargetGroup, pk=group_pk, event=event)
    group.event = event
    return group


@login_required
def target_group_form(request: HttpRequest, pk: int, group_pk: int | None = None) -> HttpResponse:
    group = TargetGroup(event=_event(request, pk)) if group_pk is None else _event_group(request, pk, group_pk)
    event = group.event
    return _criteria_page(
        request,
        group,
        back_url=_detail_url(request, event.pk),
        back_label=event.title,
        heading="Zielgruppe anlegen" if group_pk is None else f"Zielgruppe „{group}“",
        intro="Innerhalb einer Zielgruppe gelten alle Kriterien zusammen, zwischen Zielgruppen genügt eine.",
    )


@login_required
def target_group_delete(request: HttpRequest, pk: int, group_pk: int) -> HttpResponse:
    group = _event_group(request, pk, group_pk)
    return _delete_group(request, group, _detail_url(request, pk), "Zielgruppe")


@login_required
def target_group_save_template(request: HttpRequest, pk: int, group_pk: int) -> HttpResponse:
    """„Als Vorlage speichern“: nur, wer die Vorlagen des Veranstalters pflegt."""
    group = _event_group(request, pk, group_pk)
    if not rights.can_configure_events(request.user, group.event.department):
        raise PermissionDenied
    form = SaveAsTemplateForm(request.POST or None, initial={"name": group.name})
    if request.method == "POST" and form.is_valid():
        template = services.save_as_template(group, form.cleaned_data["name"], by=request.user)
        messages.success(request, f"Vorlage „{template}“ gespeichert.")
        return redirect(_detail_url(request, pk))
    return render(
        request, "events/target_group_save_template.html", {"form": form, "event": group.event, "group": group}
    )


@require_POST
@login_required
def target_group_apply_template(request: HttpRequest, pk: int) -> HttpResponse:
    """„Aus Vorlage übernehmen“: kopiert eine Vorlage desselben Veranstalters."""
    event = _event(request, pk)
    template_pk = request.POST.get("template", "")
    if not (template_pk.isascii() and template_pk.isdigit()):
        raise Http404
    template = get_object_or_404(TargetGroupTemplate, pk=int(template_pk), department=event.department)
    services.apply_template(event, template, by=request.user)
    messages.success(request, f"Zielgruppe aus der Vorlage „{template}“ übernommen.")
    return redirect(_detail_url(request, event.pk))


@login_required
def occurrence_target_groups(request: HttpRequest, pk: int) -> HttpResponse:
    """Zielgruppen eines Termins und „Wer passt?“ (Name und Jahrgang) für Leitung und Administration."""
    occurrence = _occurrence(request, pk)
    groups = targeting.target_groups(occurrence)
    confirm = request.GET.get("loeschen", "")
    return render(
        request,
        "events/occurrence_target_groups.html",
        {
            "occurrence": occurrence,
            "event": occurrence.event,
            "target_groups": _described(groups),
            "matches": targeting.matching_persons(occurrence),
            "maybe": targeting.Match.MAYBE,
            "confirm_group": confirm,
        },
    )


@require_POST
@login_required
def occurrence_target_groups_customize(request: HttpRequest, pk: int) -> HttpResponse:
    occurrence = _occurrence(request, pk)
    services.customize_target_groups(occurrence, by=request.user)
    messages.success(request, "Der Termin hat jetzt eigene Zielgruppen.")
    return redirect(areas.keep_origin(request, reverse("occurrence_target_groups", args=[occurrence.pk])))


@require_POST
@login_required
def occurrence_target_groups_reset(request: HttpRequest, pk: int) -> HttpResponse:
    occurrence = _occurrence(request, pk)
    services.reset_target_groups(occurrence, by=request.user)
    messages.success(request, "Der Termin übernimmt wieder die Zielgruppen der Veranstaltung.")
    return redirect(areas.keep_origin(request, reverse("occurrence_target_groups", args=[occurrence.pk])))


def _custom_occurrence(request: HttpRequest, pk: int) -> Occurrence:
    occurrence = _occurrence(request, pk)
    if not occurrence.custom_target_groups:
        raise Http404
    return occurrence


@login_required
def occurrence_target_group_form(request: HttpRequest, pk: int, group_pk: int | None = None) -> HttpResponse:
    occurrence = _custom_occurrence(request, pk)
    if group_pk is None:
        group = OccurrenceTargetGroup(occurrence=occurrence)
    else:
        group = get_object_or_404(OccurrenceTargetGroup, pk=group_pk, occurrence=occurrence)
        group.occurrence = occurrence
    return _criteria_page(
        request,
        group,
        back_url=areas.keep_origin(request, reverse("occurrence_target_groups", args=[occurrence.pk])),
        back_label="Zielgruppen des Termins",
        heading="Zielgruppe anlegen" if group_pk is None else f"Zielgruppe „{group}“",
        intro=f"Gilt nur für den Termin am {timezone.localtime(occurrence.starts_at):%d.%m.%Y, %H:%M}.",
    )


@login_required
def occurrence_target_group_delete(request: HttpRequest, pk: int, group_pk: int) -> HttpResponse:
    occurrence = _custom_occurrence(request, pk)
    group = get_object_or_404(OccurrenceTargetGroup, pk=group_pk, occurrence=occurrence)
    group.occurrence = occurrence
    return _delete_group(
        request,
        group,
        areas.keep_origin(request, reverse("occurrence_target_groups", args=[occurrence.pk])),
        "Zielgruppe",
    )


@login_required
@areas.area_scoped
def target_group_templates(request: HttpRequest, scope: str) -> HttpResponse:
    department = _organizer(request, scope)
    confirm = request.GET.get("loeschen", "")
    return render(
        request,
        "events/target_group_templates.html",
        {
            "department": department,
            "scope": scope,
            "templates": _described(
                TargetGroupTemplate.objects.filter(department=department).prefetch_related("departments")
            ),
            "confirm_group": confirm,
            "department_filter": _club_department_filter(request, scope, configure=True),
        },
    )


@login_required
@areas.area_scoped
def target_group_template_form(request: HttpRequest, scope: str, pk: int | None = None) -> HttpResponse:
    department = _organizer(request, scope)
    if pk is None:
        template = TargetGroupTemplate(department=department)
    else:
        template = get_object_or_404(TargetGroupTemplate, pk=pk, department=department)
    return _criteria_page(
        request,
        template,
        back_url=areas.area_url(request, "target_group_templates", scope),
        back_label="Zielgruppen-Vorlagen",
        heading="Vorlage anlegen" if pk is None else f"Vorlage „{template}“",
        intro="Veranstaltungen übernehmen eine Kopie der Kriterien; spätere Änderungen der Vorlage wirken dort nicht.",
    )


@login_required
@areas.area_scoped
def target_group_template_delete(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    department = _organizer(request, scope)
    template = get_object_or_404(TargetGroupTemplate, pk=pk, department=department)
    return _delete_group(request, template, areas.area_url(request, "target_group_templates", scope), "Vorlage")


# Termine für alle: Seite „Termine“, Termin-Seite, Favoriten


def get_visible_occurrence(request: HttpRequest, pk: int) -> Occurrence:
    """Termin, den der Benutzer sieht (``visibility.visible_occurrences``), sonst 404."""
    queryset = visibility.visible_occurrences(request.user).select_related("event__department", "event__event_type")
    return get_object_or_404(queryset, pk=pk)


def _int(value: str) -> int | None:
    return int(value) if value.isascii() and value.isdigit() else None


def _agenda_url(request: HttpRequest, keep: tuple[str, ...] | None = None, **changes: Any) -> str:
    """Adresse von „Termine“ mit den Parametern der Anfrage (nur ``keep``, wenn angegeben) und den Änderungen
    ``changes`` (``None`` oder leer entfernt den Parameter)."""
    query = request.GET.copy()
    if keep is not None:
        for key in list(query):
            if key not in keep:
                del query[key]
    for key, value in changes.items():
        if value in (None, ""):
            query.pop(key, None)
        else:
            query[key] = str(value)
    return areas.with_query(reverse("agenda"), query.urlencode())


def _organizer_filter(value: str) -> int | None:
    """Veranstalter-Filter: „verein“ oder die ID einer Abteilung; alles andere (auch „0“) filtert nicht."""
    if value == organizers.CLUB_SCOPE:
        return agenda_service.CLUB
    department = _int(value)
    return department or None


@login_required
def agenda(request: HttpRequest) -> HttpResponse:
    schedules.ensure_generated()
    view = request.GET.get("ansicht", "")
    view = view if view in ("alle", "favoriten") else ""
    organizer = request.GET.get("veranstalter", "")
    flt = agenda_service.AgendaFilter(
        mine=view != "alle",
        favorites=view == "favoriten",
        department=_organizer_filter(organizer),
        event=_int(request.GET.get("veranstaltung", "")),
        person=_int(request.GET.get("person", "")),
    )
    result = agenda_service.agenda(request.user, flt)
    person = result.person
    if result.department != flt.department:
        organizer = ""  # nicht in der Auswahl der gewählten Person (``Agenda.department``)
    return render(
        request,
        "events/agenda.html",
        {
            "agenda": result,
            "family_bar": [
                # Die Veranstaltung fehlt vielleicht in der Auswahl der anderen Person: beim Wechsel nicht mitnehmen.
                (label, _agenda_url(request, person=pk, veranstaltung=None), current)
                for label, pk, current in [
                    ("Alle", None, person is None),
                    *((result.names[item.pk], item.pk, item == person) for item in result.family),
                ]
            ],
            "view_links": [
                (label, _agenda_url(request, keep=("person",), ansicht=value), view == value)
                for label, value in (("Meine Termine", ""), ("Favoriten", "favoriten"), ("Alle", "alle"))
            ],
            "person": person,
            "view": view,
            "organizer": organizer,
            "organizer_choices": [(item, organizers.scope_of(item)) for item in result.organizers]
            if len(result.organizers) > 1
            else [],
            "event_pk": flt.event,
            "calendar_hint": bool(result.persons) and calendar_service.show_hint(request.user),
        },
    )


# Kalender-Abo


def _calendar_page(request: HttpRequest, confirm: int | None = None) -> HttpResponse:
    feeds = []
    for feed in calendar_service.feeds_for(request.user):
        url = settings.BASE_URL + reverse("calendar_feed", args=[feed.token])
        feeds.append({"feed": feed, "url": url, "webcal": f"webcal://{url.split('://', 1)[-1]}"})
    own = rights.person_of(request.user)
    response = render(request, "events/calendar_subscribe.html", {"feeds": feeds, "own": own, "confirm": confirm})
    add_never_cache_headers(response)  # die Seite enthält die Schlüssel
    return response


@login_required
def calendar_subscribe(request: HttpRequest) -> HttpResponse:
    return _calendar_page(request)


@require_POST
@login_required
def calendar_hint_dismiss(request: HttpRequest) -> HttpResponse:
    calendar_service.dismiss_hint(request.user)
    return redirect("agenda")


@require_POST
@login_required
def calendar_renew(request: HttpRequest, pk: int) -> HttpResponse:
    feed = get_object_or_404(CalendarFeed.objects.select_related("person"), pk=pk, user=request.user)
    if not calendar_service.may_use(feed):
        raise Http404
    if "confirmed" not in request.POST:  # ohne JavaScript: erst die Rückfrage zeigen
        return _calendar_page(request, confirm=feed.pk)
    calendar_service.renew(feed, request.user)
    messages.success(request, "Neuer Link erzeugt. Abonniere den Kalender damit neu.")
    return redirect("calendar_subscribe")


@require_safe
def calendar_feed(request: HttpRequest, token: str) -> HttpResponse:
    """Der Feed ohne Anmeldung: Der Schlüssel ist der Zugang, die Berechtigung wird bei jedem Abruf geprüft."""
    feed = get_object_or_404(CalendarFeed.objects.select_related("user__person", "person"), token=token)
    if not calendar_service.use_or_drop(feed):
        raise Http404
    response = HttpResponse(calendar_service.feed_ics(feed), content_type="text/calendar; charset=utf-8")
    calendar_service.record_fetch(feed)
    response["Content-Disposition"] = 'inline; filename="termine.ics"'
    response["Cache-Control"] = "private"
    response["X-Robots-Tag"] = NOINDEX
    return response


@login_required
def occurrence_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Termin-Seite für alle, die den Termin sehen; Verwaltung nur mit Recht am Veranstalter."""
    occurrence = get_visible_occurrence(request, pk)
    event = occurrence.event
    can_lead = participants.can_lead(request.user, occurrence)
    can_manage = rights.can_manage_events(request.user, event.department)
    # Die Termin-Seite öffnet sich im Bereich, aus dem man kommt (``?bereich=``, Spec 5.6); zurück geht es dorthin.
    from_area = not areas.current_area(request).is_personal
    if from_area and can_manage:
        back_url, back_label = reverse("event_detail", args=[event.pk]) + areas.origin_query(request), event.title
    else:
        back_url, back_label = reverse("agenda"), "Termine"
    return render(
        request,
        "events/occurrence_detail.html",
        {
            "occurrence": occurrence,
            "event": event,
            "back_url": back_url,
            "back_label": back_label,
            "rows": agenda_service.occurrence_rows(request.user, occurrence),
            "can_manage": can_manage,
            "can_lead": can_lead,
            "quick": _quick_access(occurrence, "occurrence_qr") if can_lead else None,
            "attachments": _attachment_items(event.attachments.all(), "attachment_download", event.pk),
            "can_add_guest": guests.can_add_guest(request.user, occurrence),
            "can_add_occurrence": trainers.can_add_occurrence(request.user, event),
            "trainers": trainers.section(request.user, occurrence),
            "can_see_participants": participants.can_see_participants(request.user, occurrence),
            "taken": registration.taken(occurrence),
            "waiting": registration.waiting(occurrence),
        },
    )


@require_POST
@login_required
def occurrence_favorite(request: HttpRequest, pk: int, person_pk: int) -> HttpResponse:
    """Stern je eigener Person; mit htmx nur den Knopf neu, sonst zurück zur Seite."""
    occurrence = get_visible_occurrence(request, pk)
    person = next((item for item in visibility.own_persons(request.user) if item.pk == person_pk), None)
    if person is None:
        raise Http404
    on = request.POST.get("on") == "1"
    agenda_service.set_favorite(person, occurrence.event, on, by=request.user)
    target = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
        target = reverse("occurrence_detail", args=[occurrence.pk])
    if getattr(request, "htmx", False):
        return render(
            request,
            "events/_favorite.html",
            {"occurrence": occurrence, "person": person, "favorite": on, "next": target},
        )
    return redirect(target)


# Anmelden, Abmelden, Teilnehmerliste, Ausnahmen


def _next(request: HttpRequest, occurrence: Occurrence) -> str:
    """Sicheres Rücksprungziel aus ``next``, sonst die Termin-Seite."""
    target = request.POST.get("next") or request.GET.get("next") or ""
    if not url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
        return areas.keep_origin(request, reverse("occurrence_detail", args=[occurrence.pk]))
    return target


def _own_person(request: HttpRequest, person_pk: int) -> Any:
    person = next((item for item in visibility.own_persons(request.user) if item.pk == person_pk), None)
    if person is None:
        raise Http404
    return person


def _family_name(request: HttpRequest, person: Person) -> str | None:
    """Name der Person in Knöpfen und Meldungen (Spec 5.3): ``None`` für die eigene Person ohne vertretene Personen
    (Meldung in Du-Form), der kurze Name in der Familie (``people.services.family_names``) bei mehreren Personen,
    sonst (fremde Person, z. B. beim Abmelden durch die Übungsleitung) der volle Name."""
    persons = visibility.own_persons(request.user)
    if person.pk not in {item.pk for item in persons}:
        return person.display_name
    if len(persons) < 2:
        return None
    return people_services.family_names(persons)[person.pk]


def _registered_message(request: HttpRequest, participation: Participation) -> str:
    name = _family_name(request, participation.person)
    if participation.status == ParticipationStatus.WAITLIST:
        return "Du stehst auf der Warteliste." if name is None else f"{name} steht auf der Warteliste."
    return "Du bist angemeldet." if name is None else f"{name} ist angemeldet."


@login_required
def occurrence_register(request: HttpRequest, pk: int, person_pk: int) -> HttpResponse:
    """Eigene Person anmelden; fragt die Veranstaltung etwas ab, erst das Formular der Angaben."""
    occurrence = get_visible_occurrence(request, pk)
    person = _own_person(request, person_pk)
    target = _next(request, occurrence)
    error = ""
    try:
        registration.check_register(occurrence, person, request.user)
    except registration.RegistrationError as problem:
        error = str(problem)
    data = request.POST if request.method == "POST" else None
    form = registration.answers_form(occurrence.event, person, data=data)
    if request.method == "POST":
        if error:
            messages.error(request, error)
            return redirect(target)
        if form.is_valid():
            try:
                found = registration.register(
                    occurrence, person, request.user, answers=form.answers(), note=form.cleaned_data["note"]
                )
            except registration.RegistrationError as problem:
                messages.error(request, str(problem))
                return redirect(target)
            except ValidationError as problem:
                form.add_error(None, problem)
            else:
                messages.success(request, _registered_message(request, found))
                return redirect(target)
    return render(
        request,
        "events/register.html",
        {
            "occurrence": occurrence,
            "event": occurrence.event,
            "person": person,
            "name": _family_name(request, person),
            "form": form,
            "error": error,
            "next": target,
            "missing": "" if error else targeting.missing_value(occurrence, person),
            "full": occurrence.event.capacity is not None
            and registration.taken(occurrence) >= occurrence.event.capacity,
        },
    )


@require_POST
@login_required
def occurrence_unregister(request: HttpRequest, pk: int, person_pk: int) -> HttpResponse:
    """Abmelden: eigene Personen bis zum Anmeldeschluss, wer den Termin leitet jede Person zu jeder Zeit."""
    occurrence = get_visible_occurrence(request, pk)
    participation = get_object_or_404(
        Participation.objects.select_related("person").exclude(status__in=INACTIVE_STATUSES),
        occurrence=occurrence,
        person_id=person_pk,
    )
    own = any(item.pk == person_pk for item in visibility.own_persons(request.user))
    leads = participants.can_lead(request.user, occurrence)
    if not own and not leads:
        raise Http404
    if participation.function_id is not None:
        messages.error(request, "Funktionen der Übungsleiter änderst du über die Einteilung am Termin.")
        return redirect(_next(request, occurrence))
    force = leads and (not own or not registration.can_self_unregister(occurrence))
    try:
        registration.unregister(participation, request.user, force=force)
    except registration.RegistrationError as problem:
        messages.error(request, str(problem))
    else:
        name = _family_name(request, participation.person)
        messages.success(request, "Du bist abgemeldet." if name is None else f"{name} ist abgemeldet.")
    return redirect(_next(request, occurrence))


def _participants_occurrence(request: HttpRequest, pk: int) -> Occurrence:
    """Sichtbarer Termin, dessen Teilnehmerliste der Benutzer sieht; sonst 404 bzw. 403."""
    occurrence = get_visible_occurrence(request, pk)
    if not participants.can_see_participants(request.user, occurrence):
        raise PermissionDenied
    return occurrence


@login_required
def occurrence_participants(request: HttpRequest, pk: int) -> HttpResponse:
    occurrence = _participants_occurrence(request, pk)
    found = participants.participants(occurrence)
    return render(
        request,
        "events/participants.html",
        {
            "occurrence": occurrence,
            "event": occurrence.event,
            "participants": found,
            "registered": sum(1 for item in found if item.participation.status == ParticipationStatus.REGISTERED),
            "waiting": sum(1 for item in found if item.participation.status == ParticipationStatus.WAITLIST),
            "can_lead": participants.can_lead(request.user, occurrence),
            "can_add_guest": guests.can_add_guest(request.user, occurrence),
        },
    )


@login_required
def occurrence_participant_add(request: HttpRequest, pk: int) -> HttpResponse:
    """„Ausnahme eintragen“: Suche (htmx, nur Name und Jahrgang), dann Angaben (optional) und Eintragen."""
    occurrence = get_visible_occurrence(request, pk)
    if not participants.can_lead(request.user, occurrence):
        raise PermissionDenied
    query = request.GET.get("suche", "")
    candidates = registration.exception_candidates(occurrence, query, request.user)
    if getattr(request, "htmx", False):
        return render(
            request,
            "events/_candidates.html",
            {"occurrence": occurrence, "candidates": candidates, "query": query.strip()},
        )
    person = None
    form = None
    selected = _int(request.GET.get("person", ""))
    if selected is not None:
        person = get_object_or_404(targeting.base_circle(occurrence), pk=selected)
        data = request.POST if request.method == "POST" else None
        form = registration.answers_form(occurrence.event, person, exception=True, data=data, by=request.user)
        if request.method == "POST" and form.is_valid():
            try:
                found = registration.register(
                    occurrence,
                    person,
                    request.user,
                    answers=form.answers(),
                    exception=True,
                    note=form.cleaned_data["note"],
                )
            except registration.RegistrationError as problem:
                form.add_error(None, str(problem))
            except ValidationError as problem:
                form.add_error(None, problem)
            else:
                messages.success(request, f"{found.person} ist als Ausnahme eingetragen.")
                return redirect(areas.keep_origin(request, reverse("occurrence_participants", args=[occurrence.pk])))
    return render(
        request,
        "events/participant_add.html",
        {
            "occurrence": occurrence,
            "event": occurrence.event,
            "query": query.strip(),
            "candidates": candidates,
            "person": person,
            "form": form,
            "min_chars": registration.CANDIDATES_MIN_CHARS,
        },
    )


# Gäste


@login_required
def occurrence_guest_add(request: HttpRequest, pk: int) -> HttpResponse:
    """„Gast eintragen“: Daten des Gastes, Angaben der Veranstaltung (optional) und Einverständnis."""
    occurrence = get_visible_occurrence(request, pk)
    if not guests.can_add_guest(request.user, occurrence):
        raise PermissionDenied
    data = request.POST if request.method == "POST" else None
    form = GuestForm(data)
    answers = registration.answers_form(occurrence.event, None, exception=True, data=data, by=request.user)
    if request.method == "POST" and all([form.is_valid(), answers.is_valid()]):
        values = {**form.cleaned_data, "answers": answers.answers(), "note": answers.cleaned_data["note"]}
        try:
            found = guests.add_guest(occurrence, values, request.user)
        except registration.RegistrationError as problem:
            form.add_error(None, str(problem))
        except ValidationError as problem:
            form.add_error(None, problem)
        else:
            messages.success(request, f"{found.person} ist als Gast eingetragen.")
            return redirect(areas.keep_origin(request, reverse("occurrence_participants", args=[occurrence.pk])))
    return render(
        request,
        "events/guest_form.html",
        {"occurrence": occurrence, "event": occurrence.event, "form": form, "answers": answers, "is_new": True},
    )


@login_required
def occurrence_guest_edit(request: HttpRequest, pk: int, person_pk: int) -> HttpResponse:
    """Daten eines Gastes dieses Termins ändern; andere Personen → 404, ohne Recht → 403."""
    occurrence = get_visible_occurrence(request, pk)
    if not participants.can_see_participants(request.user, occurrence):
        raise PermissionDenied
    person = get_object_or_404(
        Person.objects.filter(
            event_participations__occurrence=occurrence,
            event_participations__status__in=[ParticipationStatus.REGISTERED, ParticipationStatus.WAITLIST],
        ).distinct(),
        pk=person_pk,
    )
    if not guests.can_edit_guest(request.user, person):
        raise PermissionDenied
    profile = guests.profile_of(person)
    initial = {name: getattr(person, name) for name in guests.PERSON_FIELDS}
    initial |= {name: getattr(profile, name) for name in guests.PROFILE_FIELDS}
    form = GuestForm(request.POST if request.method == "POST" else None, initial=initial, with_consent=False)
    if request.method == "POST" and form.is_valid():
        try:
            guests.update_guest(person, form.cleaned_data, request.user)
        except ValidationError as problem:
            form.add_error(None, problem)
        else:
            messages.success(request, f"Daten von {person} gespeichert.")
            return redirect(areas.keep_origin(request, reverse("occurrence_participants", args=[occurrence.pk])))
    return render(
        request,
        "events/guest_form.html",
        {"occurrence": occurrence, "event": occurrence.event, "form": form, "person": person, "is_new": False},
    )


# Übungsleiter: Funktionen, Vertretungen, Stunden


def _function_row(request: HttpRequest, pk: int, participation_pk: int) -> tuple[Occurrence, Participation]:
    occurrence = get_visible_occurrence(request, pk)
    participation = get_object_or_404(
        Participation.objects.select_related("person", "function", "occurrence__event")
        .exclude(status__in=INACTIVE_STATUSES)
        .filter(function__isnull=False),
        pk=participation_pk,
        occurrence=occurrence,
    )
    return occurrence, participation


def _own_row_or_lead(request: HttpRequest, occurrence: Occurrence, participation: Participation) -> None:
    own = rights.person_of(request.user)
    if (own is None or own.pk != participation.person_id) and not participants.can_lead(request.user, occurrence):
        raise PermissionDenied


@require_POST
@login_required
def occurrence_trainers(request: HttpRequest, pk: int) -> HttpResponse:
    """„Mich als … eintragen“ und „Übungsleiter einteilen“ (Leitung des Termins)."""
    occurrence = get_visible_occurrence(request, pk)
    person = get_object_or_404(Person, pk=_int(request.POST.get("person", "")) or 0)
    function = get_object_or_404(EventFunction, pk=_int(request.POST.get("function", "")) or 0)
    try:
        trainers.set_function(occurrence, person, function, request.user)
    except trainers.TrainerError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(request, f"{person} ist als {function} eingetragen.")
    return redirect(_next(request, occurrence))


@login_required
def trainer_hand_over(request: HttpRequest, pk: int, participation_pk: int) -> HttpResponse:
    """„Übertragen“: eigene Zeile oder Leitung des Termins."""
    occurrence, participation = _function_row(request, pk, participation_pk)
    _own_row_or_lead(request, occurrence, participation)
    target = _next(request, occurrence)
    error = ""
    if request.method == "POST":
        person = get_object_or_404(Person, pk=_int(request.POST.get("person", "")) or 0)
        try:
            found = trainers.hand_over(participation, person, request.user)
        except trainers.TrainerError as problem:
            error = str(problem)
        else:
            messages.success(request, f"Funktion {found.function} an {found.person} übertragen.")
            return redirect(target)
    assigned = set(
        Participation.objects.filter(occurrence=occurrence, function__isnull=False)
        .exclude(status__in=INACTIVE_STATUSES)
        .values_list("person_id", flat=True)
    )
    candidates = [person for person in trainers.eligible_trainers(occurrence.event) if person.pk not in assigned]
    return render(
        request,
        "events/hand_over.html",
        {
            "occurrence": occurrence,
            "event": occurrence.event,
            "participation": participation,
            "candidates": candidates,
            "error": error,
            "next": target,
        },
    )


@require_POST
@login_required
def trainer_substitute(request: HttpRequest, pk: int, participation_pk: int) -> HttpResponse:
    """„Vertreten“: die eigene Person übernimmt die Funktion."""
    occurrence, participation = _function_row(request, pk, participation_pk)
    own = rights.person_of(request.user)
    if own is None:
        raise PermissionDenied
    try:
        found = trainers.substitute(participation, own, request.user)
    except trainers.TrainerError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(request, f"Du vertrittst {participation.person} als {found.function}.")
    return redirect(_next(request, occurrence))


@login_required
def trainer_withdraw(request: HttpRequest, pk: int, participation_pk: int) -> HttpResponse:
    """„Austragen“ mit Rückfrage; beim letzten abrechnungsrelevanten Übungsleiter vor dem Termin mit Hinweis."""
    occurrence, participation = _function_row(request, pk, participation_pk)
    _own_row_or_lead(request, occurrence, participation)
    target = _next(request, occurrence)
    if request.method == "POST":
        try:
            trainers.withdraw(participation, request.user)
        except trainers.TrainerError as problem:
            messages.error(request, str(problem))
        else:
            messages.success(request, f"{participation.person} ist als {participation.function} ausgetragen.")
        return redirect(target)
    return render(
        request,
        "events/withdraw_confirm.html",
        {
            "occurrence": occurrence,
            "event": occurrence.event,
            "participation": participation,
            "last": trainers.leaves_without_billable(participation),
            "own": rights.person_of(request.user) == participation.person,
            "blocked": trainers.locked_reason(participation)
            or (trainers.CONFIRMED if participation.confirmed_at is not None else ""),
            "next": target,
        },
    )


@require_POST
@login_required
def occurrence_hours(request: HttpRequest, pk: int) -> HttpResponse:
    """Stunden bestätigen, anpassen (``action=adjust``) oder zurücknehmen (``action=unconfirm``): die Person selbst
    und ihre Vertreter."""
    occurrence = get_visible_occurrence(request, pk)
    participation = get_object_or_404(
        Participation.objects.select_related("person", "function", "occurrence"),
        occurrence=occurrence,
        person_id=_int(request.POST.get("person", "")) or 0,
    )
    target = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
        target = reverse("my_claims")
    action = request.POST.get("action", "confirm")
    minutes = _int(request.POST.get("minutes", "").strip())
    try:
        if action == "unconfirm":
            trainers.unconfirm(participation, request.user)
            messages.success(request, "Bestätigung zurückgenommen.")
        elif minutes is None:
            trainers.check_hours_right(participation, request.user)
            messages.error(request, "Bitte gib die Minuten als ganze Zahl an.")
        elif action == "adjust":
            trainers.adjust_minutes(participation, minutes, request.user)
            messages.success(request, "Stunden angepasst.")
        else:
            trainers.confirm(participation, minutes, request.user)
            messages.success(request, "Stunden bestätigt.")
    except trainers.TrainerError as problem:
        messages.error(request, str(problem))
    return redirect(target)


@login_required
def schedule_trainers(request: HttpRequest, pk: int, schedule_pk: int) -> HttpResponse:
    """Fest eingeteilte Übungsleiter eines Zeitplans (Leitung des Veranstalters)."""
    event = _event(request, pk)
    schedule = get_object_or_404(Schedule, pk=schedule_pk, event=event)
    schedule.event = event
    url = areas.keep_origin(request, reverse("schedule_trainers", args=[event.pk, schedule.pk]))
    if request.method == "POST":
        remove = _int(request.POST.get("remove", ""))
        try:
            if remove is not None:
                entry = get_object_or_404(
                    ScheduleTrainer.objects.select_related("person", "function"), pk=remove, schedule=schedule
                )
                trainers.remove_schedule_trainer(entry, request.user)
                messages.success(request, f"{entry.person} ist nicht mehr fest eingeteilt.")
            else:
                person = get_object_or_404(Person, pk=_int(request.POST.get("person", "")) or 0)
                function = get_object_or_404(EventFunction, pk=_int(request.POST.get("function", "")) or 0)
                trainers.save_schedule_trainer(schedule, person, function, request.user)
                messages.success(request, f"{person} ist als {function} fest eingeteilt.")
        except trainers.TrainerError as problem:
            messages.error(request, str(problem))
        return redirect(url)
    entries = list(schedule.trainers.select_related("person", "function"))
    allowed = trainers.access_ids([entry.person_id for entry in entries])
    return render(
        request,
        "events/schedule_trainers.html",
        {
            "event": event,
            "schedule": schedule,
            "entries": [(entry, entry.person_id in allowed) for entry in entries],
            "candidates": trainers.eligible_trainers(event),
            "functions": trainers.functions_for(event),
            "can_configure": rights.can_configure_events(request.user, event.department),
            "scope": organizers.scope_of(event.department),
        },
    )


@login_required
def my_hours(request: HttpRequest) -> HttpResponse:
    """Früher „Meine Stunden“: Die Seite heißt jetzt „Meine Abrechnung“ (``my_claims``); alte Links leiten weiter."""
    return redirect("my_claims")


@rights_required(trainers.is_trainer)
def day_plan(request: HttpRequest) -> HttpResponse:
    """„Tagesplan“: Termine des Tages bei Veranstaltern, für die die eigene Person Übungsleiter ist."""
    try:
        day = date.fromisoformat(request.GET.get("tag", ""))
    except ValueError:
        day = timezone.localdate()
    if not schedules.in_range(day):
        day = timezone.localdate()
    schedules.ensure_generated()
    occurrences = trainers.day_plan(request.user, day)
    return render(
        request,
        "events/day_plan.html",
        {
            "day": day,
            "previous": day - timedelta(days=1),
            "following": day + timedelta(days=1),
            "is_today": day == timezone.localdate(),
            "entries": list(zip(occurrences, trainers.sections(request.user, occurrences), strict=True)),
        },
    )


# Angaben bei der Anmeldung


@login_required
def event_questions(request: HttpRequest, pk: int) -> HttpResponse:
    """Seite „Angaben“: abgefragte Abteilungsfelder und eigene Fragen."""
    event = _event(request, pk)
    fields_form = None
    if event.department is not None:
        data = request.POST if request.method == "POST" and request.POST.get("action") == "fields" else None
        fields_form = RegistrationFieldsForm(data, event=event)
        if data is not None and fields_form.is_valid():
            try:
                services.set_registration_fields(event, list(fields_form.cleaned_data["selected"]), by=request.user)
            except ValidationError as error:
                fields_form.add_error(None, error)
            else:
                messages.success(request, "Abgefragte Abteilungsfelder gespeichert.")
                return redirect(areas.keep_origin(request, reverse("event_questions", args=[event.pk])))
    confirm = request.GET.get("loeschen", "")
    return render(
        request,
        "events/event_questions.html",
        {
            "event": event,
            "fields_form": fields_form,
            "has_fields": fields_form is not None and fields_form.fields["selected"].queryset.exists(),  # type: ignore[attr-defined]
            "questions": event.questions.all(),
            "confirm": int(confirm) if confirm.isascii() and confirm.isdigit() else None,
        },
    )


@login_required
def event_question_form(request: HttpRequest, pk: int, question_pk: int | None = None) -> HttpResponse:
    event = _event(request, pk)
    if question_pk is None:
        question = EventQuestion(event=event)
        before: dict[str, Any] = {}
    else:
        question = get_object_or_404(EventQuestion, pk=question_pk, event=event)
        question.event = event
        before = services.question_snapshot(question)
    label = question.label
    form = EventQuestionForm(request.POST or None, instance=question)
    if request.method == "POST" and form.is_valid():
        services.save_question(question, before, by=request.user)
        messages.success(request, f"Frage „{question}“ gespeichert.")
        return redirect(areas.keep_origin(request, reverse("event_questions", args=[event.pk])))
    return render(
        request,
        "events/question_form.html",
        {"event": event, "form": form, "is_new": question_pk is None, "label": label},
    )


@require_POST
@login_required
def event_question_delete(request: HttpRequest, pk: int, question_pk: int) -> HttpResponse:
    event = _event(request, pk)
    question = get_object_or_404(EventQuestion, pk=question_pk, event=event)
    list_url = areas.keep_origin(request, reverse("event_questions", args=[event.pk]))
    if "confirmed" not in request.POST:  # ohne JavaScript: erst die Rückfrage zeigen
        return redirect(f"{areas.with_query(list_url, f'loeschen={question.pk}')}#sort-{question.pk}")
    question.event = event
    label = str(question)
    services.delete_question(question, by=request.user)
    messages.success(request, f"Frage „{label}“ gelöscht.")
    return redirect(list_url)


@require_POST
@login_required
def event_question_sort(request: HttpRequest, pk: int) -> HttpResponse:
    event = _event(request, pk)
    back = areas.keep_origin(request, reverse("event_questions", args=[event.pk]))
    return ordering.handle(
        request, EventQuestion, "position", "event_questions", queryset=event.questions.all(), back_url=back
    )


# Öffentlich: Anmeldelink und Gast-Seite (ohne Anmeldung)

NOINDEX = "noindex, nofollow"


def _guest_render(
    request: HttpRequest, template: str, context: dict[str, Any], *, department: Any, status: int = 200
) -> HttpResponse:
    """Öffentliche Seite im Branding des Veranstalters; nicht für Suchmaschinen, nicht zwischenspeichern."""
    response = render(request, template, {"guest_brand": club_branding.effective(department), **context}, status=status)
    response["X-Robots-Tag"] = NOINDEX
    add_never_cache_headers(response)
    return response


def _occurrence_choices(occurrences: list[Occurrence]) -> list[tuple[int, str]]:
    """Auswahl der Termine für den Anmeldelink; belegte Plätze in einer Abfrage."""
    counts = registration.taken_many(occurrences)
    choices = []
    for occurrence in occurrences:
        starts = timezone.localtime(occurrence.starts_at)
        ends = timezone.localtime(occurrence.ends_at)
        text = f"{formats.date_format(starts, 'l, d.m.Y')}, {starts:%H:%M}–{ends:%H:%M} Uhr"
        capacity = occurrence.event.capacity
        if capacity is not None and counts[occurrence.pk] >= capacity:
            text += " (ausgebucht, Warteliste)"
        choices.append((occurrence.pk, text))
    return choices


def guest_signup(request: HttpRequest, token: str) -> HttpResponse:
    """Öffentlicher Anmeldelink: Termine wählen, Daten, Datenschutzhinweis; legt einen unbestätigten Gast an."""
    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])
    event = guests.event_for_token(token)
    if event is None:
        return _guest_render(request, "events/guest_link_invalid.html", {"state": "link"}, department=None, status=404)
    department = event.department
    if guests.signup_problem(event):
        return _guest_render(
            request, "events/guest_link_invalid.html", {"state": "unavailable", "event": event}, department=department
        )
    choices = _occurrence_choices(guests.signup_occurrences(event))
    data = request.POST if request.method == "POST" else None
    form = GuestSignupForm(data, occurrences=choices)
    answers = registration.answers_form(event, None, data=data)
    context: dict[str, Any] = {"event": event, "form": form, "answers": answers, "occurrence_choices": choices}
    if request.method == "POST":
        if form.is_spam:
            # Honeypot ausgefüllt: so tun, als hätte es geklappt, nichts speichern.
            return _guest_render(
                request, "events/guest_signup_done.html", {**context, "done": True}, department=department
            )
        ip = client_ip(request.META)
        if guests.is_rate_limited(ip):
            form.add_error(None, guests.TOO_MANY)
        # Beide Formulare prüfen, damit alle Fehler auf einmal erscheinen.
        elif all([form.is_valid(), answers.is_valid()]):
            values = {**form.cleaned_data, "answers": answers.answers(), "note": answers.cleaned_data["note"]}
            try:
                guests.signup(event, values, ip=ip)
            except ValidationError as problem:
                form.add_error(None, problem)
            else:
                return _guest_render(
                    request, "events/guest_signup_done.html", {**context, "done": True}, department=department
                )
    context["privacy_text"] = Club.load().guest_privacy_text
    context["attachments"] = _attachment_items(attachments.signup_attachments(event), "guest_attachment", token)
    return _guest_render(request, "events/guest_signup.html", context, department=department)


def _guest_profile(request: HttpRequest, token: str) -> Any:
    profile = guests.profile_for_token(token)
    if profile is None:
        return None, _guest_render(
            request, "events/guest_link_invalid.html", {"state": "page"}, department=None, status=404
        )
    return profile, None


def guest_page(request: HttpRequest, token: str) -> HttpResponse:
    """Gast-Seite: GET zeigt nur an (Mail-Scanner bestätigen nichts); bestätigen, absagen und weitere Termine
    anmelden nur per POST."""
    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])
    profile, missing = _guest_profile(request, token)
    if missing is not None:
        return missing
    if not guests.page_open(profile):
        # Ruling R18: Die Person ist kein reiner Gast mehr – nur der Hinweis, ohne Termine, Daten oder Aktionen.
        if request.method == "POST":
            raise Http404
        return _guest_render(request, "events/guest_link_invalid.html", {"state": "portal"}, department=None)
    if request.method == "POST":
        handled = guests.handle_page_section(request, profile)
        if handled is not None:
            return handled
        action = request.POST.get("action", "")
        try:
            if action == "confirm":
                rows = guests.confirm(profile)
                active = [row for row in rows if row.status in guests.ACTIVE_STATUSES]
                if active:
                    messages.success(
                        request, "Danke, deine Anmeldung ist bestätigt. Du bekommst eine Mail mit der Kalenderdatei."
                    )
                elif rows:
                    messages.warning(
                        request,
                        "Deine Anmeldung ist bestätigt, aber keiner der gewählten Termine ist mehr offen. "
                        "Du bist für keinen Termin angemeldet.",
                    )
            elif action == "cancel":
                row = guests.cancel(profile, request.POST.get("participation"))
                messages.success(request, f"Du hast für {row.occurrence} abgesagt.")
            elif action == "register":
                row = guests.register_further(profile, request.POST.get("occurrence"))
                where = "auf der Warteliste" if row.status == ParticipationStatus.WAITLIST else "angemeldet"
                messages.success(request, f"Du bist für {row.occurrence} {where}.")
        except registration.RegistrationError as problem:
            messages.error(request, str(problem))
        except ValidationError as problem:
            messages.error(request, " ".join(problem.messages))
        return redirect("guest_page", profile.token)
    entries = [
        {"participation": row, "can_cancel": guests.can_cancel(row)} for row in guests.page_participations(profile)
    ]
    pending = guests.needs_confirmation(profile)
    context = {
        "profile": profile,
        "person": profile.person,
        "participations": entries,
        "pending": pending,
        "further": [] if pending else guests.further_occurrences(profile),
        "can_edit": guests.can_edit_own(profile),
        "attachments": _attachment_items(attachments.guest_attachments(profile), "guest_attachment", profile.token),
        "sections": guests.page_sections(request, profile),
    }
    return _guest_render(request, "events/guest_page.html", context, department=guests.page_department(profile))


def guest_data(request: HttpRequest, token: str) -> HttpResponse:
    """„Meine Daten ändern“ auf der Gast-Seite: Rumpf-, Kontakt- und Gastdaten, selbst änderbare Felder."""
    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])
    profile, missing = _guest_profile(request, token)
    if missing is not None:
        return missing
    if not guests.can_edit_own(profile):
        return redirect("guest_page", profile.token)
    person = profile.person
    definitions = guests.own_fields(profile)
    stored = {
        item.department_id: item.values
        for item in DepartmentProfile.objects.filter(
            person=person, department_id__in={d.department_id for d in definitions}
        )
    }
    extra = {}
    initial = {name: getattr(person, name) for name in guests.PERSON_FIELDS}
    initial |= {name: getattr(profile, name) for name in guests.PROFILE_FIELDS}
    for definition in definitions:
        key = f"f{definition.pk}"
        extra[key] = people_fields.form_field(definition, False)
        value = (stored.get(definition.department_id) or {}).get(definition.key)
        if value is not None:
            initial[key] = registration.initial_field_value(definition, value)
    form = GuestSelfForm(request.POST if request.method == "POST" else None, initial=initial, extra=extra)
    if request.method == "POST" and form.is_valid():
        try:
            guests.update_own(profile, form.cleaned_data)
        except ValidationError as problem:
            form.add_error(None, problem)
        else:
            messages.success(request, "Deine Daten sind gespeichert.")
            return redirect("guest_page", profile.token)
    context = {"profile": profile, "form": form, "extra_fields": [form[name] for name in form.extra_names]}
    return _guest_render(request, "events/guest_data.html", context, department=guests.page_department(profile))


@require_POST
@login_required
def event_guest_link(request: HttpRequest, pk: int) -> HttpResponse:
    """Neuen Anmeldelink für Gäste erzeugen (Leitung); der alte gilt dann nicht mehr."""
    event = _event(request, pk)
    guests.renew_signup_link(event, request.user)
    messages.success(request, "Neuer Anmeldelink erzeugt. Der bisherige Link gilt nicht mehr.")
    return redirect(_detail_url(request, event.pk))


# Anhänge


def _attachment_items(rows: Iterable[EventAttachment], url: str, key: Any) -> list[dict[str, Any]]:
    """Zeilen für ``_attachments.html``; ``url`` bekommt ``key`` (Veranstaltung oder Schlüssel) und den Anhang."""
    return [
        {
            "attachment": row,
            "url": reverse(url, args=[key or row.event_id, row.pk]),
            "dialog": f"anhang-{row.pk}",
        }
        for row in rows
    ]


def _managed_attachment(request: HttpRequest, pk: int, attachment_pk: int) -> EventAttachment:
    return get_object_or_404(EventAttachment, pk=attachment_pk, event=_attachment_event(request, pk))


def _attachment_event(request: HttpRequest, pk: int) -> Event:
    """Veranstaltung für die Pflege der Anhänge: ohne Sicht 404, ohne Recht 403."""
    event = get_object_or_404(Event.objects.select_related("department"), pk=pk)
    if not rights.can_manage_events(request.user, event.department):
        if attachments.can_view(request.user, event):
            raise PermissionDenied
        raise Http404
    return event


@login_required
def attachment_create(request: HttpRequest, pk: int) -> HttpResponse:
    event = _attachment_event(request, pk)
    posted = request.method == "POST"
    form = AttachmentForm(request.POST if posted else None, request.FILES if posted else None)
    if posted and form.is_valid():
        data = form.cleaned_data
        try:
            attachment = attachments.add(event, data["file"], data["title"], data["public"], request.user)
        except ValidationError as problem:
            form.add_error("file", problem)
        else:
            messages.success(request, f"Anhang „{attachment}“ hochgeladen.")
            return redirect(_detail_url(request, event.pk))
    return render(request, "events/attachment_form.html", {"form": form, "event": event})


@require_safe
@login_required
def attachment_download(request: HttpRequest, pk: int, attachment_pk: int) -> HttpResponseBase:
    event = get_object_or_404(Event.objects.select_related("department"), pk=pk)
    if not attachments.can_view(request.user, event):
        raise Http404
    return attachments.response(get_object_or_404(EventAttachment, pk=attachment_pk, event=event))


@require_POST
@login_required
def attachment_public(request: HttpRequest, pk: int, attachment_pk: int) -> HttpResponse:
    attachment = _managed_attachment(request, pk, attachment_pk)
    public = request.POST.get("public") == "1"
    attachments.set_public(attachment, public, request.user)
    state = "jetzt" if public else "nicht mehr"
    messages.success(request, f"Anhang „{attachment}“ ist {state} für Gäste sichtbar.")
    return redirect(_detail_url(request, pk))


@login_required
def attachment_delete(request: HttpRequest, pk: int, attachment_pk: int) -> HttpResponse:
    attachment = _managed_attachment(request, pk, attachment_pk)
    detail = _detail_url(request, pk)
    if request.method != "POST" or "confirmed" not in request.POST:  # ohne JavaScript: erst die Rückfrage zeigen
        return redirect(areas.with_query(detail, f"loeschen=anhang-{attachment.pk}"))
    title = attachment.title
    attachments.delete(attachment, request.user)
    messages.success(request, f"Anhang „{title}“ gelöscht.")
    return redirect(detail)


@require_safe
def guest_attachment(request: HttpRequest, token: str, attachment_pk: int) -> HttpResponseBase:
    """Anhang für Gäste (Gast-Schlüssel oder Anmeldelink statt Anmeldung)."""
    attachment = attachments.guest_attachment(token, attachment_pk)
    if attachment is None:
        raise Http404
    result = attachments.response(attachment)
    result["X-Robots-Tag"] = NOINDEX
    return result


# Schnellzugang per Code und QR-Code


def _quick_access(target: Event | Occurrence, qr_view: str) -> dict[str, str]:
    """Angaben für ``_quick_link.html``; erzeugt den Code beim ersten Anzeigen."""
    code = quicklinks.code_for(target)
    return {
        "code": code,
        "link": quicklinks.link_url(code),
        "svg": reverse(qr_view, args=[target.pk, "svg"]),
        "png": reverse(qr_view, args=[target.pk, "png"]),
    }


def _follow_code(request: HttpRequest, code: str) -> HttpResponse:
    schedules.ensure_generated()
    url = quicklinks.resolve(request.user, code)
    if url is None:
        messages.error(request, "Code nicht gefunden.")
        return redirect("agenda")
    return redirect(url)


@login_required
def quick_code(request: HttpRequest) -> HttpResponse:
    """Ziel des Eingabefelds auf „Termine“."""
    code = request.GET.get("code", "")
    return _follow_code(request, code) if code.strip() else redirect("agenda")


@login_required
def quick_link(request: HttpRequest, code: str) -> HttpResponse:
    return _follow_code(request, code)


def _qr_response(request: HttpRequest, target: Event | Occurrence, kind: str) -> HttpResponse:
    if kind not in quicklinks.IMAGE_TYPES:
        raise Http404
    code = quicklinks.code_for(target)
    response = HttpResponse(quicklinks.qr_image(code, kind), content_type=quicklinks.IMAGE_TYPES[kind])
    if request.GET.get("download"):
        response["Content-Disposition"] = f'attachment; filename="qr-{code}.{kind}"'
    return response


@login_required
def occurrence_qr(request: HttpRequest, pk: int, kind: str) -> HttpResponse:
    occurrence = get_visible_occurrence(request, pk)
    if not participants.can_lead(request.user, occurrence):
        raise PermissionDenied
    return _qr_response(request, occurrence, kind)


@login_required
def event_qr(request: HttpRequest, pk: int, kind: str) -> HttpResponse:
    return _qr_response(request, _event(request, pk), kind)


# Excel-Export


def _xlsx_response(content: bytes, filename: str) -> HttpResponse:
    response = HttpResponse(content, content_type=export.CONTENT_TYPE)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
@require_GET
def occurrence_export(request: HttpRequest, pk: int) -> HttpResponse:
    occurrence = _participants_occurrence(request, pk)
    content = export.occurrence_xlsx(occurrence)
    export.log_occurrence_export(occurrence, request.user)
    return _xlsx_response(content, export.occurrence_filename(occurrence))


@login_required
def event_export(request: HttpRequest, pk: int) -> HttpResponse:
    event = _event(request, pk)
    form = ExportForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        first, last = form.cleaned_data["first"], form.cleaned_data["last"]
        content = export.event_xlsx(event, first, last)
        export.log_event_export(event, first, last, request.user)
        return _xlsx_response(content, export.event_filename(event))
    return render(request, "events/event_export.html", {"form": form, "event": event})
