import pytest
from django.test import RequestFactory

from portal.core.middleware import ClientIPMiddleware, client_ip

PROXY = "172.18.0.11"


@pytest.mark.parametrize(
    ("meta", "expected"),
    [
        # Von außen: Ein vorgelagerter Dienst trägt die Besucher-IP ein, der Proxy hängt sich an
        ({"REMOTE_ADDR": PROXY, "HTTP_X_FORWARDED_FOR": "203.0.113.7, 10.250.0.3"}, "203.0.113.7"),
        # Vorgetäuschte Einträge stehen links und zählen nicht
        ({"REMOTE_ADDR": PROXY, "HTTP_X_FORWARDED_FOR": "6.6.6.6, 203.0.113.7, 10.250.0.3"}, "203.0.113.7"),
        # Im LAN: Der Proxy setzt den Header selbst auf die Geräte-IP
        ({"REMOTE_ADDR": PROXY, "HTTP_X_FORWARDED_FOR": "192.168.11.50"}, "192.168.11.50"),
        # CF-Connecting-IP wird nicht ausgewertet (ein Proxy entfernt ihn nicht zwingend, aus dem LAN fälschbar)
        (
            {"REMOTE_ADDR": PROXY, "HTTP_CF_CONNECTING_IP": "1.2.3.4", "HTTP_X_FORWARDED_FOR": "192.168.11.50"},
            "192.168.11.50",
        ),
        # Direkt von außen (kein vertrauenswürdiger Proxy): Header werden ignoriert
        ({"REMOTE_ADDR": "198.51.100.20", "HTTP_X_FORWARDED_FOR": "5.6.7.8"}, "198.51.100.20"),
        # Kaputte oder fehlende Header: Verbindungsadresse bleibt
        ({"REMOTE_ADDR": PROXY, "HTTP_X_FORWARDED_FOR": "auch-nicht"}, PROXY),
        ({"REMOTE_ADDR": PROXY}, PROXY),
        # IPv6
        ({"REMOTE_ADDR": PROXY, "HTTP_X_FORWARDED_FOR": "2001:db8::1, 10.250.0.3"}, "2001:db8::1"),
    ],
)
def test_client_ip(meta: dict[str, str], expected: str) -> None:
    assert client_ip(meta) == expected


def test_middleware_rewrites_remote_addr() -> None:
    request = RequestFactory().get("/", REMOTE_ADDR=PROXY, HTTP_X_FORWARDED_FOR="203.0.113.7, 10.250.0.3")
    seen = {}

    def view(req):
        seen["ip"] = req.META["REMOTE_ADDR"]
        seen["proxy"] = req.META["PORTAL_PROXY_ADDR"]
        return None

    ClientIPMiddleware(view)(request)
    assert seen == {"ip": "203.0.113.7", "proxy": PROXY}
