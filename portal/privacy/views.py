"""„Person löschen“ auf Wunsch (Spec 5.3) und Auskunft (Spec 5.6).

Löschen: Person außerhalb der Sicht → 404, sichtbar ohne Recht → 403; bei eigener Person ist das Recht nicht da, beim
letzten Vereinsadministrator und bei einer Löschsperre nennt die Seite den Grund und ein POST endet mit 403.
Auskunft: Person außerhalb der Sicht → 404, sichtbar ohne ``rights.can_export`` → 403; jeder Abruf wird
protokolliert."""

from __future__ import annotations

import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from portal.core import areas
from portal.core.areas import CLUB_SCOPE
from portal.people import rights as people_rights
from portal.people.models import Person, Representation

from . import deletion, export, pdf, rights

CONFIRM_MISSING = "Bitte bestätige, dass du das Löschen nicht rückgängig machen kannst."


@login_required
def person_delete(request: HttpRequest, pk: int) -> HttpResponse:
    person = get_object_or_404(Person, pk=pk)
    if not people_rights.can_view_person(request.user, person):
        raise Http404
    if not rights.can_delete(request.user, person):
        raise PermissionDenied
    user = request.user
    blocked = deletion.blocked_reason(person, user)  # type: ignore[arg-type]
    error = ""
    if request.method == "POST":
        if blocked:
            raise PermissionDenied
        if request.POST.get("understood") != "1":
            error = CONFIRM_MISSING
        else:
            name = person.display_name
            try:
                deletion.delete_person(person, user, deletion.REASON_REQUEST)  # type: ignore[arg-type]
            except deletion.DeletionBlocked as reason:
                # Zwischen Seite und Abschicken kam eine Sperre hinzu
                blocked = str(reason)
            except deletion.AlreadyDeleted:
                # Eine gleichzeitige Anfrage hat die Person schon gelöscht
                messages.info(request, f"{name} ist bereits gelöscht.")
                return redirect("people:list", CLUB_SCOPE)
            else:
                messages.success(request, f"{name} wurde gelöscht.")
                return redirect("people:list", CLUB_SCOPE)
    context = {"person": person, "preview": deletion.preview(person), "blocked": blocked, "error": error}
    return render(request, "privacy/delete_confirm.html", context)


# Auskunft


def _export_subject(request: HttpRequest, pk: int) -> Person:
    person = get_object_or_404(Person, pk=pk)
    if rights.can_export(request.user, person):
        return person
    if not people_rights.can_view_person(request.user, person):
        raise Http404
    raise PermissionDenied


def _no_store(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "private, no-store"
    return response


def _download(content: bytes, content_type: str, filename: str) -> HttpResponse:
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return _no_store(response)


@login_required
def export_page(request: HttpRequest, pk: int) -> HttpResponse:
    person = _export_subject(request, pk)
    today = timezone.localdate()
    data = export.collect(person, today, viewer=request.user)
    export.log_access(person, request.user, "page", full_iban=export.contains_full_iban(person, request.user))
    own = people_rights.person_of(request.user)
    mine = own is not None and (
        own.pk == person.pk or Representation.objects.filter(representative=own, represented=person).exists()
    )
    if mine:
        back_url, back_label = f"{reverse('people:my_data')}?person={person.pk}", "Meine Daten"
    else:  # Auskunft für die Vereinsleitung: Seite des Vereins
        areas.assign_area(request, None)
        back_url, back_label = reverse("people:detail", args=[person.pk]), person.display_name or "Person"
    context = {
        "person": person,
        "today": today,
        "blocks": export.blocks(data),
        "back_url": back_url,
        "back_label": back_label,
    }
    return _no_store(render(request, "privacy/export.html", context))


@login_required
def export_pdf(request: HttpRequest, pk: int) -> HttpResponse:
    person = _export_subject(request, pk)
    today = timezone.localdate()
    content = pdf.render(person, export.collect(person, today, viewer=request.user), today)
    export.log_access(person, request.user, "pdf", full_iban=export.contains_full_iban(person, request.user))
    return _download(content, pdf.CONTENT_TYPE, export.filename(person, today, "pdf"))


@login_required
def export_json(request: HttpRequest, pk: int) -> HttpResponse:
    person = _export_subject(request, pk)
    today = timezone.localdate()
    content = json.dumps(export.collect(person, today, viewer=request.user), ensure_ascii=False, indent=2).encode()
    export.log_access(person, request.user, "json", full_iban=export.contains_full_iban(person, request.user))
    return _download(content, "application/json; charset=utf-8", export.filename(person, today, "json"))


def my_data_section(request: HttpRequest, person: Person) -> str | None:
    """Abschnitt „Auskunft“ unter „Meine Daten“ (``people.services.register_my_data_section``)."""
    if not rights.can_export(request.user, person):
        return None
    own = people_rights.person_of(request.user)
    context = {"person": person, "own": own is not None and own.pk == person.pk}
    return render_to_string("privacy/_my_data_export.html", context, request)
