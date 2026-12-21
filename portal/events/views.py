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
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Min, Q
from django.forms import ModelForm
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from portal.accounts.permissions import rights_required
from portal.club.models import Department
from portal.core import ordering
from portal.people import rights

from . import agenda as agenda_service
from . import organizers, participants, registration, schedules, services, targeting, visibility
from .forms import (
    CancelForm,
    CancelRangeForm,
    EventCreateForm,
    EventForm,
    EventFunctionForm,
    EventQuestionForm,
    EventTypeForm,
    OccurrenceForm,
    RegistrationFieldsForm,
    SaveAsTemplateForm,
    ScheduleForm,
    criteria_form,
)
from .models import (
    CatalogEntry,
    Criteria,
    Event,
    EventFunction,
    EventQuestion,
    EventType,
    Occurrence,
    OccurrenceTargetGroup,
    Participation,
    ParticipationStatus,
    Schedule,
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
    event = get_object_or_404(Event.objects.select_related("department", "event_type"), pk=pk)
    # Veranstaltungen deaktivierter Abteilungen sehen Vereinsleiter und -administratoren nur noch an (Spec 6.1).
    can_manage = rights.can_manage_events(request.user, event.department)
    inactive = event.department is not None and not event.department.is_active
    if not can_manage and not (inactive and rights.is_club_manager(request.user)):
        _require(request, event.department)
    schedules.ensure_generated()
    occurrences = event.occurrences.select_related("event")
    now = timezone.now()
    confirm = request.GET.get("loeschen", "")
    upcoming = occurrences.filter(ends_at__gt=now).order_by("starts_at")
    return render(
        request,
        "events/event_detail.html",
        {
            "event": event,
            "can_manage": can_manage,
            "target_groups": _described(event.target_groups.prefetch_related("departments")),
            "templates": TargetGroupTemplate.objects.filter(department=event.department),
            "can_configure": rights.can_configure_events(request.user, event.department),
            "confirm_group": confirm,
            "next_occurrence": upcoming.filter(cancelled_at__isnull=True).first(),
            "schedules": event.schedules.all(),
            "upcoming": upcoming,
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
    try:
        services.delete_event(event, request.user)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
        return redirect("event_detail", event.pk)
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
        return redirect(f"{back_url}?loeschen=zielgruppe-{group.pk}")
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
        back_url=reverse("event_detail", args=[event.pk]),
        back_label=event.title,
        heading="Zielgruppe anlegen" if group_pk is None else f"Zielgruppe „{group}“",
        intro="Innerhalb einer Zielgruppe gelten alle Kriterien zusammen, zwischen Zielgruppen genügt eine.",
    )


@login_required
def target_group_delete(request: HttpRequest, pk: int, group_pk: int) -> HttpResponse:
    group = _event_group(request, pk, group_pk)
    return _delete_group(request, group, reverse("event_detail", args=[pk]), "Zielgruppe")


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
        return redirect("event_detail", pk)
    return render(
        request, "events/target_group_save_template.html", {"form": form, "event": group.event, "group": group}
    )


@require_POST
@login_required
def target_group_apply_template(request: HttpRequest, pk: int) -> HttpResponse:
    """„Aus Vorlage übernehmen“: kopiert eine Vorlage desselben Veranstalters."""
    event = _event(request, pk)
    template_pk = request.POST.get("template", "")
    if not template_pk.isdigit():
        raise Http404
    template = get_object_or_404(TargetGroupTemplate, pk=int(template_pk), department=event.department)
    services.apply_template(event, template, by=request.user)
    messages.success(request, f"Zielgruppe aus der Vorlage „{template}“ übernommen.")
    return redirect("event_detail", event.pk)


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
    return redirect("occurrence_target_groups", occurrence.pk)


@require_POST
@login_required
def occurrence_target_groups_reset(request: HttpRequest, pk: int) -> HttpResponse:
    occurrence = _occurrence(request, pk)
    services.reset_target_groups(occurrence, by=request.user)
    messages.success(request, "Der Termin übernimmt wieder die Zielgruppen der Veranstaltung.")
    return redirect("occurrence_target_groups", occurrence.pk)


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
        back_url=reverse("occurrence_target_groups", args=[occurrence.pk]),
        back_label="Zielgruppen des Termins",
        heading="Zielgruppe anlegen" if group_pk is None else f"Zielgruppe „{group}“",
        intro=f"Gilt nur für den Termin am {timezone.localtime(occurrence.starts_at):%d.%m.%Y, %H:%M}.",
    )


@login_required
def occurrence_target_group_delete(request: HttpRequest, pk: int, group_pk: int) -> HttpResponse:
    occurrence = _custom_occurrence(request, pk)
    group = get_object_or_404(OccurrenceTargetGroup, pk=group_pk, occurrence=occurrence)
    group.occurrence = occurrence
    return _delete_group(request, group, reverse("occurrence_target_groups", args=[occurrence.pk]), "Zielgruppe")


@login_required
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
        },
    )


@login_required
def target_group_template_form(request: HttpRequest, scope: str, pk: int | None = None) -> HttpResponse:
    department = _organizer(request, scope)
    if pk is None:
        template = TargetGroupTemplate(department=department)
    else:
        template = get_object_or_404(TargetGroupTemplate, pk=pk, department=department)
    return _criteria_page(
        request,
        template,
        back_url=reverse("target_group_templates", args=[scope]),
        back_label="Zielgruppen-Vorlagen",
        heading="Vorlage anlegen" if pk is None else f"Vorlage „{template}“",
        intro="Veranstaltungen übernehmen eine Kopie der Kriterien; spätere Änderungen der Vorlage wirken dort nicht.",
    )


@login_required
def target_group_template_delete(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    department = _organizer(request, scope)
    template = get_object_or_404(TargetGroupTemplate, pk=pk, department=department)
    return _delete_group(request, template, reverse("target_group_templates", args=[scope]), "Vorlage")


# Termine für alle: Seite „Termine“, Termin-Seite, Favoriten


def get_visible_occurrence(request: HttpRequest, pk: int) -> Occurrence:
    """Termin, den der Benutzer sieht (``visibility.visible_occurrences``), sonst 404."""
    queryset = visibility.visible_occurrences(request.user).select_related("event__department", "event__event_type")
    return get_object_or_404(queryset, pk=pk)


def _int(value: str) -> int | None:
    return int(value) if value.isascii() and value.isdigit() else None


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
    organizer = request.GET.get("veranstalter", "")
    flt = agenda_service.AgendaFilter(
        mine=view != "alle",
        favorites=view == "favoriten",
        department=_organizer_filter(organizer),
        event=_int(request.GET.get("veranstaltung", "")),
    )
    result = agenda_service.agenda(request.user, flt)
    return render(
        request,
        "events/agenda.html",
        {
            "agenda": result,
            "view": view if view in ("alle", "favoriten") else "",
            "organizer": organizer,
            "organizer_choices": [(item, organizers.scope_of(item)) for item in result.organizers]
            if len(result.organizers) > 1
            else [],
            "event_pk": flt.event,
        },
    )


@login_required
def occurrence_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Termin-Seite für alle, die den Termin sehen; Verwaltung nur mit Recht am Veranstalter."""
    occurrence = get_visible_occurrence(request, pk)
    event = occurrence.event
    return render(
        request,
        "events/occurrence_detail.html",
        {
            "occurrence": occurrence,
            "event": event,
            "rows": agenda_service.occurrence_rows(request.user, occurrence),
            "can_manage": rights.can_manage_events(request.user, event.department),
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
        return reverse("occurrence_detail", args=[occurrence.pk])
    return target


def _own_person(request: HttpRequest, person_pk: int) -> Any:
    person = next((item for item in visibility.own_persons(request.user) if item.pk == person_pk), None)
    if person is None:
        raise Http404
    return person


def _registered_message(participation: Participation) -> str:
    if participation.status == ParticipationStatus.WAITLIST:
        return f"{participation.person} steht auf der Warteliste."
    return f"{participation.person} ist angemeldet."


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
                messages.success(request, _registered_message(found))
                return redirect(target)
    return render(
        request,
        "events/register.html",
        {
            "occurrence": occurrence,
            "event": occurrence.event,
            "person": person,
            "form": form,
            "error": error,
            "next": target,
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
        Participation.objects.select_related("person").exclude(status=ParticipationStatus.CANCELLED),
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
        messages.success(request, f"{participation.person} ist abgemeldet.")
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
                return redirect("occurrence_participants", occurrence.pk)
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
                return redirect("event_questions", event.pk)
    confirm = request.GET.get("loeschen", "")
    return render(
        request,
        "events/event_questions.html",
        {
            "event": event,
            "fields_form": fields_form,
            "has_fields": fields_form is not None and fields_form.fields["selected"].queryset.exists(),  # type: ignore[attr-defined]
            "questions": event.questions.all(),
            "confirm": int(confirm) if confirm.isdigit() else None,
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
        return redirect("event_questions", event.pk)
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
    list_url = reverse("event_questions", args=[event.pk])
    if "confirmed" not in request.POST:  # ohne JavaScript: erst die Rückfrage zeigen
        return redirect(f"{list_url}?loeschen={question.pk}#sort-{question.pk}")
    question.event = event
    label = str(question)
    services.delete_question(question, by=request.user)
    messages.success(request, f"Frage „{label}“ gelöscht.")
    return redirect(list_url)


@require_POST
@login_required
def event_question_sort(request: HttpRequest, pk: int) -> HttpResponse:
    event = _event(request, pk)
    return ordering.handle(
        request, EventQuestion, "position", "event_questions", queryset=event.questions.all(), url_args=(event.pk,)
    )
