"""Hilfen für Ansichten. Fachliche Autorisierung liegt immer auf dem Server im Rechte-Modul
(``portal/people/rights.py``); hier wird sie nur an Ansichten gehängt."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import TYPE_CHECKING, Any

from allauth.account.adapter import get_adapter
from allauth.account.decorators import reauthentication_required
from allauth.core.exceptions import ReauthenticationRequired
from django.contrib.auth import REDIRECT_FIELD_NAME
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.urls import reverse
from django.utils.http import urlencode

if TYPE_CHECKING:
    from .models import User

__all__ = ["login_required", "reauthenticated_required", "rights_required"]


def rights_required(
    check: Callable[[User], bool],
) -> Callable[[Callable[..., HttpResponse]], Callable[..., HttpResponse]]:
    """Nur angemeldete Benutzer (sonst Anmeldung), die ``check`` erfüllen (sonst 403). ``check`` kommt aus
    ``portal.people.rights``, z. B. ``rights_required(is_club_manager)``."""

    def decorator(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
        @login_required
        @wraps(view)
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
            if not check(request.user):  # type: ignore[arg-type]
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


def _needs_reauthentication(request: HttpRequest) -> bool:
    """Fragt allauth (``reauthentication_required``), ob die letzte Anmeldung zu lange her ist."""
    try:
        reauthentication_required(lambda request: None)(request)
    except ReauthenticationRequired:
        return True
    return False


def reauthenticated_required(
    return_to: str,
) -> Callable[[Callable[..., HttpResponse]], Callable[..., HttpResponse]]:
    """Nur nach erneuter Anmeldung (allauth „Erneut anmelden“, Zeitfenster ``ACCOUNT_REAUTHENTICATION_TIMEOUT``).

    Innerhalb von ``rights_required`` verwenden, damit Benutzer ohne Recht ein 403 bekommen statt der Anmeldung.
    Anders als allauths Decorator merkt sich das hier keine POST-Daten in der Sitzung (sie können Geheimnisse
    enthalten): Nach der erneuten Anmeldung geht es auf die Seite ``return_to`` (URL-Name), die Aktion wird nicht
    nachgeholt."""

    def decorator(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
        @wraps(view)
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
            if _needs_reauthentication(request):
                methods = get_adapter().get_reauthentication_methods(request.user)
                if not methods:
                    raise PermissionDenied
                query = urlencode({REDIRECT_FIELD_NAME: reverse(return_to)})
                return HttpResponseRedirect(f"{methods[0]['url']}?{query}")
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
