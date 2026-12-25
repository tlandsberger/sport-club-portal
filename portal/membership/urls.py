from django.urls import path

from . import apply_views, person_views, request_views, resignation_views, views

urlpatterns = [
    path("mitglied-werden/", apply_views.apply, name="membership_apply"),
    path("mitglied-werden/bestaetigen/<str:token>/", apply_views.apply_confirm, name="membership_apply_confirm"),
    path("verein/mitgliedschaft/", request_views.requests_page, name="membership_requests"),
    path("verein/mitgliedschaft/antraege/<int:pk>/", request_views.request_detail, name="membership_request"),
    path("mitgliedschaft/", resignation_views.my_membership, name="my_membership"),
    path("mitgliedschaft/beantragen/", apply_views.my_apply, name="my_membership_apply"),
    path("mitgliedschaft/<int:person_pk>/austritt/", resignation_views.my_resign, name="my_membership_resign"),
    path(
        "mitgliedschaft/<int:person_pk>/austritt/<int:department_pk>/",
        resignation_views.my_resign,
        name="my_membership_resign_department",
    ),
    path("verein/mitgliedschaft/austritte/", resignation_views.resignations_page, name="membership_resignations"),
    path(
        "verein/mitgliedschaft/austritte/eintragen/",
        resignation_views.resignation_new,
        name="membership_resignation_new",
    ),
    path(
        "verein/mitgliedschaft/austritte/<int:pk>/datum/",
        resignation_views.resignation_date,
        name="membership_resignation_date",
    ),
    path(
        "verein/mitgliedschaft/austritte/<int:pk>/kenntnis/",
        resignation_views.resignation_acknowledge,
        name="membership_resignation_acknowledge",
    ),
    path(
        "verein/mitgliedschaft/austritte/<int:pk>/zuruecknehmen/",
        resignation_views.resignation_withdraw,
        name="membership_resignation_withdraw",
    ),
    path("verein/mitgliedschaft/tarife/", views.tariffs_page, name="membership_tariffs"),
    path("verein/mitgliedschaft/tarife/neu/", views.tariff_new, name="membership_tariff_new"),
    path("verein/mitgliedschaft/tarife/<int:pk>/", views.tariff_edit, name="membership_tariff_edit"),
    path("verein/mitgliedschaft/kuendigungsregeln/", views.notice_rules_page, name="membership_notice_rules"),
    path(
        "verein/mitgliedschaft/kuendigungsregeln/<int:department_pk>/",
        views.notice_rule_department,
        name="membership_notice_rule_department",
    ),
    path(
        "verein/mitgliedschaft/kuendigungsregeln/<int:department_pk>/loeschen/",
        views.notice_rule_delete,
        name="membership_notice_rule_delete",
    ),
    path("verein/mitgliedschaft/sepa/", views.sepa_page, name="membership_sepa"),
    path("verein/mitgliedschaft/sepa/export/", person_views.sepa_export, name="membership_sepa_export"),
    path(
        "verein/mitgliedschaft/sepa/mandate/<int:pk>/kenntnis/",
        person_views.mandate_acknowledge,
        name="membership_mandate_acknowledge",
    ),
    path(
        "verein/mitgliedschaft/sepa/mandate/<int:pk>/iban/",
        person_views.mandate_reveal,
        name="membership_mandate_reveal",
    ),
    path(
        "verein/mitgliedschaft/personen/<int:person_pk>/tarif/",
        person_views.person_tariff,
        name="membership_person_tariff",
    ),
    path(
        "verein/mitgliedschaft/personen/<int:person_pk>/mandat/",
        person_views.mandate_paper,
        name="membership_mandate_paper",
    ),
    path("mitgliedschaft/<int:person_pk>/bankverbindung/", person_views.my_bank, name="my_membership_bank"),
    path("verein/mitgliedschaft/einstellungen/", views.settings_page, name="membership_settings"),
    path("verein/mitgliedschaft/antragsformular/qr.<str:kind>", views.apply_qr, name="membership_apply_qr"),
]
