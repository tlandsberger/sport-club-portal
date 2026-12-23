"""„Person löschen“ auf Wunsch (Spec 5.3). Person außerhalb der Sicht → 404, sichtbar ohne Recht → 403; bei
eigener Person ist das Recht nicht da, beim letzten Vereinsadministrator und bei einer Löschsperre nennt die Seite den
Grund und ein POST endet mit 403."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from portal.people import rights as people_rights
from portal.people.models import Person

from . import deletion, rights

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
            else:
                messages.success(request, f"{name} wurde gelöscht.")
                return redirect("people:list")
    context = {"person": person, "preview": deletion.preview(person), "blocked": blocked, "error": error}
    return render(request, "privacy/delete_confirm.html", context)
