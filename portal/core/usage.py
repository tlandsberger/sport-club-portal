"""Wird ein Katalogwert noch verwendet? Gemeinsame Bausteine für Interessen, Veranstaltungsarten und Rollen.

Die Zählungen kommen als Texte wie „3 Mitglieder“ aus den Services der Apps; hier steht nur, was alle brauchen:
Zahlen in Worte fassen, geschützte Verweise (``on_delete=PROTECT``) generisch zählen und die Meldung bauen.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from django.db import models
from django.db.models import Count
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse


def count_label(count: int, singular: str, plural: str) -> str:
    """„1 Mitglied“, „3 Mitglieder“."""
    return f"{count} {singular if count == 1 else plural}"


def protected_usage(model: type[models.Model]) -> dict[int, list[str]]:
    """Je Eintrag die Verweise anderer Modelle, die das Löschen verhindern (``PROTECT``), auch ohne Rückwärtsnamen.

    Eine Abfrage je Beziehung, nicht je Eintrag. Beispiel: ``{3: ["2 Teilnahmen", "1 Stundensatz"]}``.
    """
    result: dict[int, list[str]] = defaultdict(list)
    for field in model._meta.get_fields(include_hidden=True):
        rel: Any = field
        if not (rel.auto_created and rel.one_to_many and getattr(rel, "on_delete", None) is models.PROTECT):
            continue
        other: Any = rel.related_model
        name = rel.field.name
        rows = other._base_manager.values(name).annotate(total=Count("pk")).values_list(name, "total")
        for pk, total in rows:
            result[pk].append(count_label(total, str(other._meta.verbose_name), str(other._meta.verbose_name_plural)))
    return result


def blocked_text(parts: list[str], pronoun: str) -> str:
    """Grund, warum ein Eintrag nicht gelöscht werden kann; ``pronoun`` ist „es“ (Interesse) oder „sie“ (Art, Rolle)."""
    return f"Wird noch verwendet: {', '.join(parts)}. Du kannst {pronoun} deaktivieren."


def blocked_message(name: str, parts: list[str], pronoun: str) -> str:
    """Fehlermeldung nach dem Löschversuch eines verwendeten Eintrags."""
    return f"„{name}“ wird noch verwendet: {', '.join(parts)}. Du kannst {pronoun} deaktivieren."


def came_from_list(request: HttpRequest) -> bool:
    """Das Löschen kam vom Mülleimer in der Liste (nicht vom Bearbeiten-Bereich des Eintrags)."""
    return "from_list" in request.POST


def ask_first(request: HttpRequest, list_url: str, pk: int) -> HttpResponse | None:
    """Ohne JavaScript fragt der Server nach: Die Liste öffnet dann den Dialog zu diesem Eintrag (``?loeschen=``).

    ``list_url`` ist ein fester URL-Name, ``pk`` die ID des schon geladenen Eintrags; das Ziel bleibt im Portal.
    """
    if came_from_list(request) and "confirmed" not in request.POST:
        return redirect(reverse(list_url, query={"loeschen": int(pk)}))
    return None


def confirm_pk(request: HttpRequest) -> int | None:
    """Eintrag, dessen Lösch-Dialog in der Liste offen stehen soll (ohne JavaScript)."""
    value = request.GET.get("loeschen", "")
    return int(value) if value.isdigit() else None
