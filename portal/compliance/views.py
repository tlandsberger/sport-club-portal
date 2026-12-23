"""Seiten „Vorlagen“ je Veranstalter (Spec 5.1), „Meine Nachweise“, Erklärungen, Nachweise und Einwilligungen
(Spec 5.3–5.6). Rechte über ``rights``, ``declarations``, ``proofs`` und ``consents``, Änderungen über ``catalog``,
``declarations``, ``proofs`` und ``consents``."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Max
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBadRequest, HttpResponseBase
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from portal.billing import services as billing
from portal.club.models import Department
from portal.core import areas
from portal.events import organizers, visibility
from portal.events.models import GuestProfile
from portal.people import rights as people_rights
from portal.people.models import Person

from . import audience, catalog, consents, declarations, overview, proofs, rights, status
from .forms import (
    AcceptForm,
    ConsentPaperForm,
    PaperForm,
    ProofForm,
    RejectForm,
    TemplateForm,
    VersionForm,
)
from .models import (
    Audience,
    ConsentRecord,
    Declaration,
    Feature,
    Kind,
    Proof,
    ProofStatus,
    Template,
    TemplateVersion,
)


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
    """Vorlage, die der Benutzer pflegt; die Seite gehört zum Bereich ihres Veranstalters."""
    template = get_object_or_404(Template.objects.select_related("department"), pk=pk)
    _require(request, template.department)
    areas.assign_area(request, template.department, strict=True)
    return template


def _template_url(request: HttpRequest, pk: int) -> str:
    """Vorlage mit der Herkunft der Anfrage (``areas.keep_origin``), damit Weiterleitungen im Bereich bleiben."""
    return areas.keep_origin(request, reverse("compliance_template", args=[pk]))


def _version(template: Template, number: int) -> TemplateVersion:
    return get_object_or_404(template.versions, number=number)


def _organizer_filter(
    request: HttpRequest, available: Callable[[Any], list[Department | None]], *, current: str | None = None
) -> areas.DepartmentFilter | None:
    """Filter „Abteilung“ im Verein (``available(user)``: Veranstalter mit Recht); ``current`` auf Seiten je
    Veranstalter (``areas.department_filter``)."""
    if areas.current_area(request).kind != "club":
        return None
    return areas.department_filter(request, available(request.user), current=current)


@login_required
def templates_start(request: HttpRequest) -> HttpResponse:
    """Menüpunkt „Vorlagen“: zum ersten Veranstalter, dessen Vorlagen der Benutzer pflegt."""
    available = rights.template_organizers(request.user)
    if not available:
        raise Http404
    return redirect("compliance_templates", areas.first_scope(request, available))


@login_required
@areas.area_scoped
def template_list(request: HttpRequest, scope: str) -> HttpResponse:
    department = _organizer(request, scope)
    # Mit Aggregat gilt ``Meta.ordering`` nicht, deshalb ausdrücklich sortieren.
    rows = (
        Template.objects.filter(department=department)
        .annotate(version=Max("versions__number"))
        .order_by("kind", "name", "pk")
    )
    return render(
        request,
        "compliance/template_list.html",
        {
            "department": department,
            "scope": scope,
            "rows": rows,
            "department_filter": _organizer_filter(request, rights.template_organizers, current=scope),
        },
    )


def _versions(template: Template) -> list[tuple[TemplateVersion, bool]]:
    """Versionen, die neueste zuerst, je mit „beantwortet“."""
    versions = list(template.versions.order_by("-number"))
    answered = catalog.answered_ids(versions)
    return [(item, item.pk in answered) for item in versions]


def _form_page(
    request: HttpRequest,
    form: TemplateForm,
    department: Department | None,
    template: Template | None,
    versions: list[tuple[TemplateVersion, bool]] | None = None,
) -> HttpResponse:
    context: dict[str, Any] = {
        "form": form,
        "department": department,
        "template": template,
        "list_url": areas.area_url(request, "compliance_templates", department),
    }
    if template is not None:
        confirm = request.GET.get("loeschen", "")
        context["confirm"] = int(confirm) if confirm.isascii() and confirm.isdigit() else None
        context["url"] = _template_url(request, template.pk)
        context["versions"] = versions
        if template.kind == Kind.CONSENT:
            context["audience_labels"] = ", ".join(Audience(value).label for value in template.audience)
    return render(request, "compliance/template_form.html", context)


@login_required
@areas.area_scoped
def template_new(request: HttpRequest, scope: str) -> HttpResponse:
    department = _organizer(request, scope)
    form = TemplateForm(request.POST or None, department=department)
    if request.method == "POST" and form.is_valid():
        # Erklärungen und Nachweise richten sich nur an Übungsleiter; die Zielgruppe wählt man bei Einwilligungen.
        data = form.cleaned_data
        if data["kind"] != Kind.CONSENT:
            data = data | {"audience": [Audience.TRAINERS]}
        try:
            template = catalog.create_template(department, data, request.user)
        except catalog.CatalogError as problem:
            form.add_error(None, str(problem))
        else:
            messages.success(request, f"Vorlage „{template}“ angelegt. Lege jetzt die erste Version an.")
            # Im Verein angelegt bleibt die Vorlage im Verein, auch wenn der Benutzer in ihrer Abteilung ein Amt hat.
            club = areas.current_area(request).kind == "club"
            url = reverse("compliance_template", args=[template.pk])
            return redirect(url + (areas.origin_query(request) if club else ""))
    return _form_page(request, form, department, None)


@login_required
def template_edit(request: HttpRequest, pk: int) -> HttpResponse:
    template = _template(request, pk)
    versions = _versions(template)
    in_use = any(answered for _, answered in versions)
    form = TemplateForm(request.POST or None, department=template.department, template=template, in_use=in_use)
    if request.method == "POST" and form.is_valid():
        try:
            catalog.update_template(Template.objects.get(pk=pk), form.cleaned_data, request.user)
        except catalog.CatalogError as problem:
            form.add_error(None, str(problem))
        else:
            messages.success(request, f"Vorlage „{form.cleaned_data['name']}“ gespeichert.")
            return redirect(_template_url(request, pk))
    return _form_page(request, form, template.department, template, versions)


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
            "back": _template_url(request, template.pk),
        },
    )


@login_required
def version_new(request: HttpRequest, pk: int) -> HttpResponse:
    template = _template(request, pk)
    current = catalog.current_version(template)
    initial = {"text": current.text if current else ""}
    form = VersionForm(
        request.POST or None,
        initial=initial,
        ask_change=current is not None and template.kind in (Kind.DECLARATION, Kind.CONSENT),
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        version = catalog.add_version(template, data["text"], data.get("content_changed", False), request.user)
        messages.success(request, f"Version {version.number} angelegt.")
        return redirect(_template_url(request, pk))
    return _version_page(request, form, template, None)


@login_required
def version_edit(request: HttpRequest, pk: int, number: int) -> HttpResponse:
    template = _template(request, pk)
    version = _version(template, number)
    if catalog.has_answers(version):
        messages.error(request, "Auf diese Version wurde schon geantwortet. Lege stattdessen eine neue Version an.")
        return redirect(_template_url(request, pk))
    form = VersionForm(request.POST or None, initial={"text": version.text}, ask_change=False)
    if request.method == "POST" and form.is_valid():
        try:
            catalog.edit_version(version, form.cleaned_data["text"], request.user)
        except catalog.CatalogError as problem:
            form.add_error(None, str(problem))
        else:
            messages.success(request, f"Version {number} gespeichert.")
            return redirect(_template_url(request, pk))
    return _version_page(request, form, template, version)


@login_required
@require_POST
def version_delete(request: HttpRequest, pk: int, number: int) -> HttpResponse:
    """Version löschen; ohne Bestätigung (ohne JavaScript) zurück zur Seite mit offener Rückfrage."""
    template = _template(request, pk)
    version = _version(template, number)
    url = _template_url(request, pk)
    if not request.POST.get("confirmed"):
        return redirect(areas.with_query(url, f"loeschen={version.pk}"))
    try:
        catalog.delete_version(version, request.user)
    except catalog.CatalogError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(request, f"Version {number} gelöscht.")
    return redirect(url)


# Übersicht für Leiter und Administratoren


@login_required
def overview_start(request: HttpRequest) -> HttpResponse:
    """Menüpunkt „Übersicht Nachweise“: zum ersten Veranstalter, dessen Vorlagen der Benutzer pflegt."""
    available = rights.template_organizers(request.user)
    if not available:
        raise Http404
    return redirect("compliance_overview", areas.first_scope(request, available))


@login_required
@areas.area_scoped(substitute=False)
def overview_page(request: HttpRequest, scope: str) -> HttpResponse:
    """Übersicht Nachweise: in einer Abteilung – und im Verein mit Filter auf sie – ihre Vorlagen und die
    Vereinsvorlagen für ihre Personen; im Verein sonst die Vorlagen des Vereins und aller Abteilungen, deren Vorlagen
    der Benutzer pflegt (Filter „Verein“: nur Vereinsvorlagen), mit Etikett je Zeile (Spec 5.4, Ruling R8)."""
    department = _organizer(request, scope)
    department_filter = None
    if scope == organizers.CLUB_SCOPE:
        department_filter = _organizer_filter(request, rights.template_organizers)
    if department_filter is not None and department_filter.department is not None:
        # Mit Filter auf eine Abteilung wie ihr Bereich: auch Vereinsvorlagen für ihre Personen (Ruling R8)
        target = department_filter.department
        rows = overview.rows(request.user, target)
    elif department_filter is not None:
        rows = overview.rows(request.user, None, organizers=department_filter.shown)
        target = None
    else:
        rows, target = overview.rows(request.user, department), department
    reviewed = {organizers.scope_of(item) for item in _review_organizers(request)}
    return render(
        request,
        "compliance/overview.html",
        {
            "department": department,
            "scope": scope,
            "rows": rows,
            "target": target,
            "review_link": organizers.scope_of(target) in reviewed,
            "department_filter": department_filter,
        },
    )


# Meine Nachweise und Erklärungen


def _visible_person(request: HttpRequest, template: Template, person: Person) -> None:
    """404 für alle, die die Person weder sehen noch für sie erfassen dürfen."""
    user = request.user
    if not (
        person in visibility.own_persons(user)
        or people_rights.can_view_person(user, person)
        or rights.can_record(user, template, person)
    ):
        raise Http404


def _declaration_target(request: HttpRequest, template_pk: int, person_pk: int) -> tuple[Template, Person]:
    template = get_object_or_404(Template.objects.select_related("department"), pk=template_pk, kind=Kind.DECLARATION)
    person = get_object_or_404(Person, pk=person_pk)
    _visible_person(request, template, person)
    return template, person


@login_required
def my_records(request: HttpRequest) -> HttpResponse:
    persons = declarations.my_records(request.user)
    own = people_rights.person_of(request.user)
    return render(request, "compliance/my_records.html", {"persons": persons, "own": own})


@login_required
def declaration(request: HttpRequest, template_pk: int, person_pk: int) -> HttpResponse:
    """Text lesen und abgeben; nach der Abgabe die abgegebene Version."""
    template, person = _declaration_target(request, template_pk, person_pk)
    entry = declarations.entry_for(person, template)
    # Eine Abgabe bleibt einsehbar, auch wenn die Erklärung nicht mehr verlangt wird.
    latest = (
        Declaration.objects.filter(person=person, version__template=template)
        .select_related("version")
        .order_by("-version__number", "-given_at", "-pk")
        .first()
    )
    if entry is None and (latest is None or request.method == "POST"):
        raise Http404
    if not declarations.can_answer(request.user, person):
        raise PermissionDenied
    if request.method == "POST":
        number = request.POST.get("version", "")
        read = int(number) if number.isascii() and number.isdigit() else 0
        try:
            declarations.give(person, template, request.user, read_version=read)
        except declarations.DeclarationError as problem:
            messages.error(request, str(problem))
        else:
            messages.success(request, f"Erklärung „{template}“ abgegeben.")
        return redirect("compliance_declaration", template_pk, person_pk)
    given = latest if entry is None else entry.answer if entry.state == status.State.VALID else None
    context: dict[str, Any] = {
        "template": template,
        "person": person,
        "given": given,
        "demanded": entry is not None,
        "version": given.version if given else catalog.current_version(template),
        "year": given.year if given and given.year else timezone.localdate().year,
    }
    if template.feature == Feature.TRAINER_ALLOWANCE:
        context["allowance"] = billing.allowance()
        context["year_total"] = billing.year_total(person, context["year"])
    return render(request, "compliance/declaration.html", context)


def _overview_url(request: HttpRequest) -> str:
    """``next`` aus der Übersicht für den Zurück-Link; alles andere zählt nicht."""
    target = request.GET.get("next", "")
    if target.startswith(reverse("compliance_overview_start")) and url_has_allowed_host_and_scheme(
        target, {request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return ""


def _next_query(request: HttpRequest, overview_url: str) -> str:
    """Anhang, der den Zurück-Link und die Herkunft (``bereich``) über Erfassen und Löschen hinweg behält."""
    return areas.keep_origin(request, f"?next={quote(overview_url)}" if overview_url else "")


def _paper_url(request: HttpRequest, template: Template, person: Person, overview_url: str) -> str:
    query = _next_query(request, overview_url)
    return reverse("compliance_declaration_paper", args=[template.pk, person.pk]) + query


@login_required
def declaration_paper(request: HttpRequest, template_pk: int, person_pk: int) -> HttpResponse:
    """Für Leiter: auf Papier erfassen und falsche Einträge löschen."""
    template, person = _declaration_target(request, template_pk, person_pk)
    if not rights.can_record(request.user, template, person):
        raise PermissionDenied
    _assign_review(request, template, person)
    entry = declarations.entry_for(person, template)
    rows = list(Declaration.objects.filter(person=person, version__template=template).select_related("version"))
    if entry is None and not rows:
        raise Http404
    form = PaperForm(request.POST or None)
    overview_url = _overview_url(request)
    paper_url = _paper_url(request, template, person, overview_url)
    if request.method == "POST" and form.is_valid():
        try:
            declarations.record_paper(person, template, request.user, form.cleaned_data["given_on"])
        except declarations.DeclarationError as problem:
            form.add_error(None, str(problem))
        else:
            messages.success(request, f"Erklärung „{template}“ für {person} erfasst.")
            return redirect(paper_url)
    confirm = request.GET.get("loeschen", "")
    return render(
        request,
        "compliance/declaration_paper.html",
        {
            "template": template,
            "person": person,
            "form": form if entry is not None else None,
            "rows": rows,
            "confirm": int(confirm) if confirm.isascii() and confirm.isdigit() else None,
            "back_to_person": people_rights.can_view_person(request.user, person),
            "overview_url": overview_url,
            "list_url": paper_url,
            "query": _next_query(request, overview_url),
        },
    )


@login_required
@require_POST
def declaration_delete(request: HttpRequest, pk: int) -> HttpResponse:
    row = get_object_or_404(Declaration.objects.select_related("version__template__department", "person"), pk=pk)
    template, person = row.version.template, row.person
    _visible_person(request, template, person)
    if not rights.can_record(request.user, template, person):
        raise PermissionDenied
    overview_url = _overview_url(request)
    url = _paper_url(request, template, person, overview_url)
    if not request.POST.get("confirmed"):
        return redirect(areas.with_query(url, f"loeschen={row.pk}"))
    declarations.delete(row, request.user)
    messages.success(request, f"Erklärung „{template}“ für {person} gelöscht.")
    if declarations.entry_for(person, template) is None and not person.declarations.filter(version__template=template):
        return redirect(overview_url or "home")
    return redirect(url)


# Einwilligungen


def my_data_section(request: HttpRequest, person: Person) -> str | None:
    """Abschnitt „Einwilligungen“ unter „Meine Daten“ (``people.services.register_my_data_section``)."""
    items = consents.my_consents(person)
    if not items:
        return None
    context = {
        "items": items,
        "person": person,
        "allowed": consents.can_answer(request.user, person),
        "own": person == people_rights.person_of(request.user),
    }
    return render_to_string("compliance/_my_consents.html", context, request)


def _answered(template: Template, record: ConsentRecord) -> str:
    """Meldung nach dem Antworten, aus dem Ergebnis statt aus dem Stand davor."""
    if record.unchanged:
        return f"Einwilligung „{template}“ ist schon so gespeichert."
    verb = "erteilt" if record.granted else "widerrufen" if record.withdrawal else "abgelehnt"
    return f"Einwilligung „{template}“ {verb}."


def guest_section(request: HttpRequest, profile: GuestProfile) -> str | None:
    """Abschnitt „Einwilligungen“ auf der Gast-Seite (``events.guests.register_guest_page_section``)."""
    items = consents.guest_consents(profile.person)
    if not items:
        return None
    versions = catalog.current_versions([item.entry.template for item in items])
    rows = [(item, versions[item.entry.template.pk]) for item in items]
    context = {
        "rows": rows,
        "profile": profile,
        "needs_guardian": consents.needs_guardian(profile.person),
        "url": reverse("guest_page", args=[profile.token]),
        "guardian_max": consents.GUARDIAN_MAX,
    }
    return render_to_string("compliance/_guest_consents.html", context, request)


def guest_handle(request: HttpRequest, profile: GuestProfile) -> HttpResponse | None:
    """POST des Abschnitts „Einwilligungen“ der Gast-Seite: einwilligen, ablehnen oder widerrufen. Vorlagen, die den
    Gast nicht betreffen, gibt es für ihn nicht (404)."""
    if request.POST.get("abschnitt") != "einwilligungen":
        return None
    number = request.POST.get("template", "")
    if not (number.isascii() and number.isdigit()):
        raise Http404
    item = next(
        (found for found in consents.guest_consents(profile.person) if found.entry.template.pk == int(number)), None
    )
    value = request.POST.get("granted")
    # Nicht (mehr) abgefragt: nur der Widerruf einer geltenden Einwilligung.
    if item is None or (item.retired and value == "1"):
        raise Http404
    if value not in ("0", "1"):
        return HttpResponseBadRequest()
    template = item.entry.template
    version = request.POST.get("version", "")
    read = int(version) if version.isascii() and version.isdigit() else 0
    try:
        record = consents.answer_as_guest(
            profile, template, value == "1", request.POST.get("guardian_name", ""), read_version=read
        )
    except consents.ConsentError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(request, _answered(template, record))
    return redirect(reverse("guest_page", args=[profile.token]) + "#einwilligungen")


@login_required
def consent(request: HttpRequest, person_pk: int, template_pk: int) -> HttpResponse:
    """Text lesen, einwilligen, ablehnen oder widerrufen; darunter der Verlauf. Wer die Person nur vertritt oder
    selbst ist, ohne zu antworten, liest nur."""
    template = get_object_or_404(Template.objects.select_related("department"), pk=template_pk, kind=Kind.CONSENT)
    person = get_object_or_404(Person, pk=person_pk)
    allowed = consents.can_answer(request.user, person)
    if not allowed and person not in visibility.own_persons(request.user):
        if people_rights.can_view_person(request.user, person):
            raise PermissionDenied
        raise Http404
    items = consents.my_consents(person)
    item = next((found for found in items if found.entry.template.pk == template.pk), None)
    rows = consents.history(person, [template]).get(template.pk, [])
    # Einträge bleiben einsehbar, auch wenn die Einwilligung die Person nicht mehr betrifft.
    if item is None and not rows:
        raise Http404
    url = reverse("compliance_consent", args=[person_pk, template_pk])
    granted = item is not None and item.entry.state == status.State.GRANTED
    if request.method == "POST":
        value = request.POST.get("granted")
        # Nicht (mehr) abgefragt: nur der Widerruf einer geltenden Einwilligung.
        if item is None or (item.retired and value == "1"):
            raise Http404
        if not allowed:
            raise PermissionDenied
        if value not in ("0", "1"):
            return HttpResponseBadRequest()
        number = request.POST.get("version", "")
        read = int(number) if number.isascii() and number.isdigit() else 0
        if value == "0" and granted and not request.POST.get("confirmed"):
            return redirect(f"{url}?widerrufen=1")
        try:
            record = consents.answer(person, template, value == "1", request.user, read_version=read)
        except consents.ConsentError as problem:
            messages.error(request, str(problem))
        else:
            messages.success(request, _answered(template, record))
        return redirect(url)
    version = catalog.current_version(template) if item is not None else rows[0].record.version
    return render(
        request,
        "compliance/my_consents.html",
        {
            "template": template,
            "person": person,
            "version": version,
            "rows": rows,
            "state": item.label if item is not None else "",
            "retired": item is not None and item.retired,
            "granted": granted,
            "open": item is not None and item.entry.state == status.State.OPEN,
            "can_answer": allowed and item is not None,
            "allowed": allowed,
            "own": person == people_rights.person_of(request.user),
            "confirm": request.GET.get("widerrufen") == "1",
            "url": url,
            "back": reverse("people:my_data") + f"?person={person.pk}#einwilligungen",
            "menu_url_name": "people:my_data",
        },
    )


@login_required
def consent_paper(request: HttpRequest, template_pk: int, person_pk: int) -> HttpResponse:
    """Für Leiter und Administratoren: Einwilligung oder Widerruf auf Papier erfassen, darunter der Verlauf."""
    template = get_object_or_404(Template.objects.select_related("department"), pk=template_pk, kind=Kind.CONSENT)
    person = get_object_or_404(Person, pk=person_pk)
    # Erst die Sicht (404), dann das Recht (403), dann der Service.
    allowed = rights.can_record_consent(request.user, template, person)
    if not (
        allowed or person in visibility.own_persons(request.user) or people_rights.can_view_person(request.user, person)
    ):
        raise Http404
    if not allowed:
        raise PermissionDenied
    _assign_review(request, template, person)
    entry = consents.entry_for(person, template)
    rows = consents.history(person, [template]).get(template.pk, [])
    if entry is None and not rows:
        raise Http404
    record = consents.current([person.pk], [template])[(person.pk, template.pk)]
    # Nicht mehr abgefragt: nur eine geltende Einwilligung lässt sich noch widerrufen.
    retired = entry is None and record is not None and record.granted
    form = None
    if entry is not None or retired:
        form = ConsentPaperForm(request.POST or None, retired=retired)
    overview_url = _overview_url(request)
    url = reverse("compliance_consent_paper", args=[template.pk, person.pk]) + _next_query(request, overview_url)
    if request.method == "POST":
        if form is None:
            raise Http404
        if form.is_valid():
            data = form.cleaned_data
            try:
                record = consents.record_paper(person, template, data["granted"] == "1", request.user, data["given_on"])
            except consents.ConsentError as problem:
                form.add_error(None, str(problem))
            else:
                done = "ist schon so gespeichert" if record.unchanged else f"erfasst{record.standing_note}"
                messages.success(request, f"Einwilligung „{template}“ für {person} {done}.")
                return redirect(url)
    return render(
        request,
        "compliance/consent_paper.html",
        {
            "template": template,
            "person": person,
            "form": form,
            "rows": rows,
            "back_to_person": people_rights.can_view_person(request.user, person),
            "overview_url": overview_url,
        },
    )


# Nachweise


def _proof_target(request: HttpRequest, template_pk: int, person_pk: int) -> tuple[Template, Person]:
    template = get_object_or_404(Template.objects.select_related("department"), pk=template_pk, kind=Kind.PROOF)
    person = get_object_or_404(Person, pk=person_pk)
    _visible_person(request, template, person)
    return template, person


@login_required
def proof(request: HttpRequest, template_pk: int, person_pk: int) -> HttpResponse:
    """Nachweis einreichen (Person bzw. Vertreter) oder direkt erfassen (Prüfer); darunter die bisherigen."""
    template, person = _proof_target(request, template_pk, person_pk)
    recording = rights.can_record(request.user, template, person)
    if not (recording or declarations.can_answer(request.user, person)):
        raise PermissionDenied
    entry = proofs.entry_for(person, template)
    rows = proofs.proofs_of(person, template)
    if entry is None and (not rows or request.method == "POST"):
        raise Http404
    pending = any(row.status == ProofStatus.SUBMITTED for row in rows)
    form = ProofForm(request.POST or None, request.FILES or None, template=template, record=recording)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        upload = request.FILES.get("attachment")
        try:
            if recording:
                proofs.record(
                    person,
                    template,
                    data["issued_on"],
                    upload,
                    request.user,
                    seen_on=data.get("seen_on"),
                    no_entry=bool(data.get("no_entry")),
                )
            else:
                proofs.submit(person, template, data["issued_on"], upload, request.user)
        except proofs.ProofError as problem:
            form.add_error(None, str(problem))
        else:
            done = "erfasst" if recording else "eingereicht"
            messages.success(request, f"Nachweis „{template}“ für {person} {done}.")
            return redirect(areas.keep_origin(request, reverse("compliance_proof", args=[template_pk, person_pk])))
    own = declarations.can_answer(request.user, person)
    if not own:
        _assign_review(request, template, person)
    return render(
        request,
        "compliance/proof_form.html",
        {
            "template": template,
            "person": person,
            "entry": entry,
            "rows": rows,
            "form": form if entry is not None and not pending else None,
            "pending": pending,
            "recording": recording,
            "police": proofs.is_police(template),
            "back_to_review": recording,
            "review_url": _review_url(request),
            # Die Seite gehört je nach Benutzer zu einem von zwei Menüpunkten (``partials/sidebar.html``).
            "menu_url_name": "compliance_my_records" if own else "compliance_review",
        },
    )


def _review_organizers(request: HttpRequest) -> list[Department | None]:
    """Veranstalter, deren Nachweise der Benutzer prüft (``ReviewScope``: Vereinsleiter alle, Abteilungsleiter ihre
    aktiven Abteilungen); leer ohne Prüfrecht."""
    if not rights.reviews_any(request.user):
        return []
    scope = rights.ReviewScope.of(request.user)
    if scope is None:
        return []
    if scope.club_head:  # Vereinsleiter prüfen in jeder aktiven Abteilung
        return [None, *Department.objects.filter(is_active=True).order_by("position", "name")]
    return list(Department.objects.filter(pk__in=scope.led, is_active=True).order_by("position", "name"))


@login_required
def review_start(request: HttpRequest) -> HttpResponse:
    """Alte Adresse ohne Bereich: zur Prüfliste des aktuellen bzw. ersten Bereichs, in dem der Benutzer prüft."""
    target = areas.first_scope(request, _review_organizers(request))
    if target is None:
        raise Http404
    query = request.GET.copy()
    query.pop(areas.ORIGIN_PARAM, None)
    url = areas.with_query(reverse("compliance_review", args=[target]), query.urlencode())
    return areas.keep_method_redirect(request, url)


@login_required
@areas.area_scoped(substitute=False)
def review_list(request: HttpRequest, scope: str) -> HttpResponse:
    """Prüfliste eines Bereichs: im Verein alle Nachweise, die der Benutzer prüft, mit Filter „Abteilung“ und Etikett
    je Zeile (Veranstalter der Vorlage); in einer Abteilung – und im Verein mit Filter auf sie – die zu ihren Vorlagen
    und zu Vereinsvorlagen ihrer Übungsleiter; Filter „Verein“ nur Vereinsvorlagen. Ohne Prüfrecht dort 404."""
    available = _review_organizers(request)
    allowed = {organizers.scope_of(item): item for item in available}
    if scope not in allowed:
        raise Http404
    department = allowed[scope]
    department_filter = None
    if scope == organizers.CLUB_SCOPE and areas.current_area(request).kind == "club":
        department_filter = areas.department_filter(request, available)
    if department_filter is not None and department_filter.department is not None:
        # Mit Filter auf eine Abteilung wie ihr Bereich: auch Vereinsvorlagen ihrer Übungsleiter (Ruling R8)
        items = proofs.review_list(request.user, department=department_filter.department)
    else:
        items = proofs.review_list(request.user, department=department)
        if department_filter is not None and department_filter.selected:
            items = [item for item in items if item.proof.version.template.department_id is None]
    return render(
        request,
        "compliance/review_list.html",
        {
            "items": items,
            "second_person": proofs.SECOND_PERSON,
            "department": department,
            "department_filter": department_filter,
        },
    )


def _assign_review(request: HttpRequest, template: Template, person: Person) -> None:
    """Prüf- und Erfassungsseiten gehören zum Bereich des Veranstalters der Vorlage; Vereinsvorlagen ohne Bereich
    „Verein“ zu einer Abteilung, die der Benutzer leitet und in der die Person Übungsleiter ist."""
    more: list[Department] = []
    if template.department is None:
        found = audience.organizers_of(timezone.localdate(), [person.pk]).get(person.pk, set())
        more = [item for item in people_rights.led_departments(request.user) if item.pk in found]
    areas.assign_area(request, template.department, *more)


def _review_url(request: HttpRequest) -> str:
    """Prüfliste im aktuellen Bereich; ohne Bereich die alte Adresse (sie leitet weiter)."""
    scope = areas.current_area(request).scope
    return reverse("compliance_review", args=[scope]) if scope else reverse("compliance_review_start")


def _proof(request: HttpRequest, pk: int) -> Proof:
    """404 für alle, die den Nachweis nicht sehen."""
    row = get_object_or_404(
        Proof.objects.select_related("person", "version__template__department").prefetch_related("reviews"), pk=pk
    )
    if not proofs.can_see(request.user, row):
        raise Http404
    return row


@login_required
def proof_detail(request: HttpRequest, pk: int) -> HttpResponse:
    row = _proof(request, pk)
    template = row.version.template
    reviewer = rights.can_review(request.user, row)
    if reviewer:
        _assign_review(request, template, row.person)
    reviews, needed = proofs.review_state(row)
    mine = any(review.reviewer_id == request.user.pk for review in row.reviews.all())
    police = proofs.is_police(template)
    # Wer schon geprüft hat, schließt nur ab, wenn die Prüfungen inzwischen reichen (Ablehnen braucht keine).
    can_act = reviewer and row.status == ProofStatus.SUBMITTED and (not mine or reviews >= needed)
    return render(
        request,
        "compliance/proof_detail.html",
        {
            "proof": row,
            "template": template,
            "person": row.person,
            "police": police,
            "reviewer": reviewer,
            "reviews": reviews,
            "needed": needed,
            "mine": mine,
            "can_act": can_act,
            "can_decline": can_act and not mine,
            "accept_form": AcceptForm(police=police, initial={"seen_on": timezone.localdate()}) if can_act else None,
            "reject_form": RejectForm() if can_act and not mine and not police else None,
            "second_person": proofs.SECOND_PERSON,
            "review_url": _review_url(request),
        },
    )


@login_required
def proof_file(request: HttpRequest, pk: int) -> HttpResponseBase:
    return proofs.response(_proof(request, pk))


def _reviewed(request: HttpRequest, pk: int) -> Proof:
    row = _proof(request, pk)
    if not rights.can_review(request.user, row):
        raise PermissionDenied
    return row


def _accept_errors(form: AcceptForm) -> list[str]:
    """Alle Fehler des Formulars als Meldungen; für die beiden Felder des Vermerks mit eigenem Text."""
    texts = {
        "no_entry": "Bestätige, dass kein einschlägiger Eintrag vorliegt.",
        "seen_on": "Gib an, wann du das Führungszeugnis eingesehen hast.",
    }
    found = []
    for name, errors in form.errors.items():
        if name in texts and "required" in {error.code for error in errors.as_data()}:
            found.append(texts[name])
        else:
            label = form.fields[name].label if name in form.fields else ""
            found += [f"{label}: {error}" if label else str(error) for error in errors]
    return found


@login_required
@require_POST
def proof_accept(request: HttpRequest, pk: int) -> HttpResponse:
    row = _reviewed(request, pk)
    police = proofs.is_police(row.version.template)
    form = AcceptForm(request.POST, police=police)
    if not form.is_valid():
        for problem in _accept_errors(form):
            messages.error(request, problem)
        return redirect(areas.keep_origin(request, reverse("compliance_proof_detail", args=[pk])))
    data = form.cleaned_data
    try:
        proofs.accept(row, request.user, seen_on=data.get("seen_on"), no_entry=bool(data.get("no_entry")))
    except proofs.ProofError as problem:
        messages.error(request, str(problem))
        return redirect(areas.keep_origin(request, reverse("compliance_proof_detail", args=[pk])))
    if row.status == ProofStatus.ACCEPTED:
        verb = "bestätigt" if police else "angenommen"
        messages.success(request, f"Nachweis „{row.version.template}“ von {row.person} {verb}.")
    else:
        messages.success(request, f"Deine Prüfung ist vermerkt (1 von 2 Prüfungen). {proofs.SECOND_PERSON}")
    _assign_review(request, row.version.template, row.person)
    return redirect(_review_url(request))


@login_required
@require_POST
def proof_reject(request: HttpRequest, pk: int) -> HttpResponse:
    """Ablehnen mit Begründung, beim Führungszeugnis „nicht bestätigen“ ohne Grund."""
    row = _reviewed(request, pk)
    template, person = row.version.template, row.person
    try:
        if proofs.is_police(template):
            proofs.police_decline(row, request.user)
            messages.success(request, f"Führungszeugnis von {person} nicht bestätigt. Die Meldung ist gelöscht.")
        else:
            form = RejectForm(request.POST)
            if not form.is_valid():
                messages.error(request, "Gib eine Begründung an.")
                return redirect(areas.keep_origin(request, reverse("compliance_proof_detail", args=[pk])))
            proofs.reject(row, request.user, form.cleaned_data["reason"])
            messages.success(request, f"Nachweis „{template}“ von {person} abgelehnt.")
    except proofs.ProofError as problem:
        messages.error(request, str(problem))
        return redirect(areas.keep_origin(request, reverse("compliance_proof_detail", args=[pk])))
    _assign_review(request, template, person)
    return redirect(_review_url(request))
