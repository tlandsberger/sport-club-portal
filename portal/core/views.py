from __future__ import annotations

import json

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import cache_control, never_cache

from portal.club import branding
from portal.club import services as club_services
from portal.club.models import Club
from portal.people import rights

from . import areas, overview, todo


@login_required
def home(request: HttpRequest) -> HttpResponse:
    """Startseite = Übersicht von „Ich“ (Spec 5.5): „Zu tun“ aus allen Bereichen, darunter die nächsten Termine."""
    mail_hint = rights.is_club_admin(request.user) and club_services.mail_needs_setup()
    context = {
        "now": timezone.now(),
        "mail_hint": mail_hint,
        "mail_unreadable": mail_hint and club_services.mail_password_unreadable(),
        "todos": todo.collect(request.user, areas.request_viewer(request)),
    }
    return render(request, "core/home.html", context)


@login_required
@areas.area_scoped(substitute=False)
def area_overview(request: HttpRequest, scope: str) -> HttpResponse:
    """Übersicht einer Abteilung bzw. des Vereins (Spec 5.4): Aufgaben dieses Bereichs, Kennzahlen und
    Schnellzugriffe auf seine Menüpunkte. Nur in eigenen Bereichen; Vereinsleitung ohne Amt in der Abteilung landet
    vorher im Verein mit Filter (``area_scoped``), sonst 404."""
    area = next((item for item in areas.request_areas(request) if item.scope == scope), None)
    if area is None or area.is_personal:
        raise Http404
    viewer = areas.request_viewer(request)
    items = [item for item in areas.menu(area, request.user, viewer) if item.tile]
    todos = todo.for_area(todo.collect(request.user, viewer), scope)
    # Im Verein der Filter „Abteilung“ (auch nach der Weiterleitung von der Übersicht einer Abteilung ohne Amt).
    department_filter = None
    if area.kind == "club":
        department_filter = areas.department_filter(request, overview.club_organizers(todos))
    context = {
        "area": area,
        "labels": area.kind == "club",
        "todos": overview.filter_todos(todos, department_filter),
        "figures": overview.figures(area, viewer, department_filter),
        "items": items,
        "department_filter": department_filter,
    }
    return render(request, "core/area_overview.html", context)


@login_required
def components(request: HttpRequest) -> HttpResponse:
    """Bausteine des Designs als visuelle Referenz (auch für die Screenshot-Tests). Nur für Vereinsadministratoren."""
    if not rights.is_club_admin(request.user):
        raise PermissionDenied
    tiles = [
        ("bi-people", "Personen", "Stammdaten und Zugänge"),
        ("bi-calendar-week", "Termine", "Zeiträume und Veranstaltungen"),
        ("bi-diagram-3", "Abteilungen", "Gruppen und Leitung"),
        ("bi-palette", "Erscheinungsbild", "Logo und Farben"),
    ]
    return render(request, "core/components.html", {"tiles": tiles})


@never_cache
def healthz(request: HttpRequest) -> HttpResponse:
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return HttpResponse("ok", content_type="text/plain")


@cache_control(max_age=3600)
def manifest(request: HttpRequest) -> HttpResponse:
    # Icons aus dem App-Icon des Vereins (Erscheinungsbild); ohne App-Icon keine.
    icons: list[dict[str, str]] = []
    if Club.load().app_icon:
        icons = [
            {"src": branding.icon_url("icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": branding.icon_url("icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {
                "src": branding.icon_url("icon-maskable-512.png"),
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "maskable",
            },
        ]
    # json.dumps maskiert alles, was in JSON nötig ist; die Werte sind eigene URLs.
    context = {"icons_json": json.dumps(icons, indent=2 if icons else None)}
    return render(request, "core/manifest.webmanifest", context, content_type="application/manifest+json")


@cache_control(no_cache=True)
def service_worker(request: HttpRequest) -> HttpResponse:
    # Am Wurzelpfad ausgeliefert, damit der Service Worker die ganze Seite abdeckt.
    # Icons der Push-Benachrichtigungen aus dem App-Icon des Vereins; ohne App-Icon zeigt der Browser seine eigenen.
    icons: dict[str, str] = {}
    if Club.load().app_icon:
        icons = {"icon": branding.icon_url("icon-192.png"), "round": branding.icon_url("icon-maskable-512.png")}
    # json.dumps maskiert alles, was in JavaScript nötig ist; die Werte sind eigene URLs.
    context = {"notification_icons_json": json.dumps(icons)}
    response = render(request, "core/sw.js", context, content_type="text/javascript")
    response["Service-Worker-Allowed"] = "/"
    return response


def offline(request: HttpRequest) -> HttpResponse:
    return render(request, "core/offline.html")
