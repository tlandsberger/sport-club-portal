"""Reihenfolge von Katalogwerten (Veranstaltungsarten, Rollen, Interessen …) per Pfeil oder Ziehen in der Liste.

Die Modelle haben ein Zahlenfeld für die Reihenfolge und sortieren in ``Meta.ordering`` danach. Neue Einträge kommen
ans Ende; beim Verschieben werden die Werte auf 1 … n neu durchnummeriert, damit gleiche Werte (früher 0) verschwinden.
Mit JavaScript schickt ``sortable-list.js`` die komplette neue Reihenfolge (``order``), ohne schickt der Pfeil-Knopf
``up`` bzw. ``down``.
"""

from __future__ import annotations

from django.contrib import messages
from django.db import models, transaction
from django.db.models import Max, QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse


def next_position(model: type[models.Model], field: str) -> int:
    """Wert für einen neuen Eintrag am Ende der Liste."""
    return int(model._default_manager.aggregate(top=Max(field))["top"] or 0) + 1


def append(instance: models.Model, field: str) -> None:
    """Beim Anlegen ans Ende stellen, solange keine Reihenfolge gesetzt ist. Aus ``save()`` der Modelle aufrufen."""
    if instance._state.adding and not getattr(instance, field):
        setattr(instance, field, next_position(type(instance), field))


def _rows(model: type[models.Model], queryset: QuerySet | None) -> QuerySet:
    """Die Liste, in der sortiert wird: alle Einträge des Modells oder nur ``queryset`` (z. B. Felder einer
    Abteilung)."""
    return queryset if queryset is not None else model._default_manager.all()


def move(model: type[models.Model], field: str, pk: int, step: int, *, queryset: QuerySet | None = None) -> bool:
    """Einen Eintrag um eine Stelle nach oben (-1) oder unten (+1) verschieben. False, wenn er schon am Rand steht."""
    with transaction.atomic():
        current = list(_rows(model, queryset).values_list("pk", flat=True))
        index = current.index(pk)
        target = index + step
        if not 0 <= target < len(current):
            return False
        current[index], current[target] = current[target], current[index]
        objects = model._default_manager.in_bulk(current)
        changed = []
        for position, key in enumerate(current, start=1):
            obj = objects[key]
            if getattr(obj, field) != position:
                setattr(obj, field, position)
                changed.append(obj)
        model._default_manager.bulk_update(changed, [field])
        return True


def set_order(model: type[models.Model], field: str, pks: list[int], *, queryset: QuerySet | None = None) -> None:
    """Die Reihenfolge komplett setzen: 1 … n in der Reihenfolge von ``pks``.

    Unbekannte und doppelte IDs werden ignoriert, fehlende Einträge kommen in ihrer bisherigen Reihenfolge hinten dran.
    Wiederholtes Senden derselben Liste ändert nichts.
    """
    with transaction.atomic():
        current = list(_rows(model, queryset).values_list("pk", flat=True))
        known = set(current)
        wanted: list[int] = []
        for pk in pks:
            if pk in known and pk not in wanted:
                wanted.append(pk)
        wanted += [pk for pk in current if pk not in wanted]
        objects = model._default_manager.in_bulk(wanted)
        changed = []
        for position, key in enumerate(wanted, start=1):
            obj = objects[key]
            if getattr(obj, field) != position:
                setattr(obj, field, position)
                changed.append(obj)
        model._default_manager.bulk_update(changed, [field])


def handle(
    request: HttpRequest,
    model: type[models.Model],
    field: str,
    list_url: str,
    *,
    queryset: QuerySet | None = None,
    url_args: tuple[object, ...] = (),
    back_url: str | None = None,
) -> HttpResponse:
    """POST der Liste: ``order`` (alle IDs, per JavaScript) antwortet mit 204; ``up``/``down`` (Pfeile ohne JavaScript)
    mit Weiterleitung zurück zur Liste an die verschobene Zeile. Mit ``queryset`` wird nur innerhalb dieser Einträge
    sortiert; Einträge außerhalb sind dann unbekannt (404 bzw. ignoriert). ``back_url`` statt ``list_url`` mit
    ``url_args``, wenn die Liste Parameter braucht (z. B. den Filter im Verein, ``areas.area_url``)."""
    rows = _rows(model, queryset)
    if "order" in request.POST:
        pks = [int(value) for value in request.POST.getlist("order") if value.isascii() and value.isdigit()]
        set_order(model, field, pks, queryset=queryset)
        return HttpResponse(status=204)
    step, value = (-1, request.POST.get("up")) if "up" in request.POST else (1, request.POST.get("down"))
    obj = get_object_or_404(rows, pk=value if str(value).isascii() and str(value).isdigit() else None)
    if move(model, field, obj.pk, step, queryset=queryset):
        messages.success(request, f"„{obj}“ nach {'oben' if step < 0 else 'unten'} verschoben.")
    return redirect(f"{back_url or reverse(list_url, args=url_args)}#sort-{obj.pk}")
