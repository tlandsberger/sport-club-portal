"""Echte Client-IP hinter dem Reverse-Proxy.

Kommt eine Anfrage von einem vertrauenswürdigen Proxy (PORTAL_TRUSTED_PROXIES, Standard: private Netze), wird
REMOTE_ADDR durch die Quell-IP aus ``X-Forwarded-For`` ersetzt: von rechts der erste Eintrag, der kein
vertrauenswürdiger Proxy ist. Sind alle Einträge privat (Gerät im LAN), gilt der linke. Ohne Header bleibt die
Verbindungsadresse.

Der Proxy muss den Header vertrauenswürdig setzen. Der Reverse-Proxy übernimmt ein vorgelagertes
``X-Forwarded-For`` nur aus vertrauenswürdigen Netzen und setzt es sonst selbst. Herstellerspezifische Header wie
``CF-Connecting-IP`` wertet das Portal bewusst nicht aus: Ein Proxy entfernt sie nicht zwingend, sie wären fälschbar.

So verwenden „Angemeldete Geräte“ (allauth usersessions) und die Sperre gegen Durchprobieren (allauth-Ratelimits)
die echte IP. Anfragen von nicht vertrauenswürdigen Adressen können keine IP vortäuschen.

Außerdem ``AreaMiddleware``: Weiterleitung in den richtigen Bereich (``portal.core.areas.WrongArea``).
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable
from functools import cache

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


@cache
def trusted_networks() -> tuple[Network, ...]:
    return tuple(ipaddress.ip_network(net.strip(), strict=False) for net in settings.TRUSTED_PROXIES if net.strip())


def _parse(value: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not value:
        return None
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _trusted(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(ip in net for net in trusted_networks())


def client_ip(meta: dict[str, str]) -> str | None:
    remote = _parse(meta.get("REMOTE_ADDR"))
    if remote is None or not _trusted(remote):
        return meta.get("REMOTE_ADDR")
    chain = [ip for ip in (_parse(part) for part in meta.get("HTTP_X_FORWARDED_FOR", "").split(",")) if ip]
    for ip in reversed(chain):
        if not _trusted(ip):
            return str(ip)
    return str(chain[0]) if chain else str(remote)


class ClientIPMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        ip = client_ip(request.META)
        if ip and ip != request.META.get("REMOTE_ADDR"):
            request.META["PORTAL_PROXY_ADDR"] = request.META.get("REMOTE_ADDR", "")
            request.META["REMOTE_ADDR"] = ip
        return self.get_response(request)


class AreaMiddleware:
    """Leitet ``areas.WrongArea`` (Eintrag mit festem Veranstalter aus fremdem Bereich aufgerufen) in den richtigen
    Bereich um."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        return self.get_response(request)

    def process_exception(self, request: HttpRequest, exception: Exception) -> HttpResponse | None:
        from portal.core.areas import WrongArea

        if isinstance(exception, WrongArea):
            return HttpResponseRedirect(exception.url)
        return None
