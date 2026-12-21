"""Hilfen für Ansichten. Fachliche Autorisierung liegt immer auf dem Server im Rechte-Modul
(``portal/people/rights.py``); hier wird sie nur an Ansichten gehängt."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import TYPE_CHECKING, Any

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse

if TYPE_CHECKING:
    from .models import User

__all__ = ["login_required", "rights_required"]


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
