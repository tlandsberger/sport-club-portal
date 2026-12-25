from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from portal.accounts.views import PasskeyAddView, PasskeyEditView
from portal.core import views as core

admin.site.site_header = "Technische Verwaltung"
admin.site.site_title = "Technische Verwaltung"

urlpatterns = [
    path("", core.home, name="home"),
    path("uebersicht/<str:scope>/", core.area_overview, name="area_overview"),
    path("bausteine/", core.components, name="components"),
    path("healthz", core.healthz, name="healthz"),
    path("manifest.webmanifest", core.manifest, name="manifest"),
    path("sw.js", core.service_worker, name="service_worker"),
    path("offline/", core.offline, name="offline"),
    path("", include("portal.accounts.urls")),
    path("", include("portal.people.urls")),
    path("", include("portal.club.urls")),
    path("", include("portal.events.urls")),
    path("", include("portal.billing.urls")),
    path("", include("portal.compliance.urls")),
    path("", include("portal.shop.urls")),
    path("", include("portal.membership.urls")),
    path("", include("portal.privacy.urls")),
    path("", include("portal.notifications.urls")),
    path("", include("portal.help.urls")),
    # allauths Übersicht „Zwei-Faktor-Authentifizierung“ ersetzt die eigene Seite „Meine Anmeldung“.
    path("anmeldung/2fa/", RedirectView.as_view(pattern_name="security"), name="mfa_index_redirect"),
    # Passkey anlegen und danach benennen; gleiche Pfade und Namen wie bei allauth, darum vor allauth.urls.
    path("anmeldung/2fa/webauthn/add/", PasskeyAddView.as_view(), name="mfa_add_webauthn"),
    path("anmeldung/2fa/webauthn/keys/<int:pk>/edit/", PasskeyEditView.as_view(), name="mfa_edit_webauthn"),
    path("anmeldung/", include("allauth.urls")),
    path("technik/", admin.site.urls),
]
