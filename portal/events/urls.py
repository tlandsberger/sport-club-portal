from django.urls import URLPattern, path

from . import views


def _catalog(segment: str, name: str, catalog: views.Catalog) -> list[URLPattern]:
    base = f"veranstalter/<str:scope>/{segment}/"
    kwargs = {"catalog": catalog}
    return [
        path(base, views.catalog_list, kwargs, name=f"{name}s"),
        path(f"{base}neu/", views.catalog_form, kwargs, name=f"{name}_create"),
        path(f"{base}sortieren/", views.catalog_sort, kwargs, name=f"{name}_sort"),
        path(f"{base}<int:pk>/", views.catalog_form, kwargs, name=f"{name}_edit"),
        path(f"{base}<int:pk>/loeschen/", views.catalog_delete, kwargs, name=f"{name}_delete"),
    ]


urlpatterns = [
    path("q/", views.quick_code, name="quick_code"),
    path("q/<str:code>/", views.quick_link, name="quick_link"),
    path("termine/<int:pk>/qr.<str:kind>", views.occurrence_qr, name="occurrence_qr"),
    path("veranstaltungen/<int:pk>/qr.<str:kind>", views.event_qr, name="event_qr"),
    path("gaeste/anmelden/<str:token>/", views.guest_signup, name="guest_signup"),
    path("gast/<str:token>/", views.guest_page, name="guest_page"),
    path("gast/<str:token>/daten/", views.guest_data, name="guest_data"),
    path("veranstaltungen/<int:pk>/anhaenge/neu/", views.attachment_create, name="attachment_create"),
    path(
        "veranstaltungen/<int:pk>/anhaenge/<int:attachment_pk>/",
        views.attachment_download,
        name="attachment_download",
    ),
    path(
        "veranstaltungen/<int:pk>/anhaenge/<int:attachment_pk>/freigabe/",
        views.attachment_public,
        name="attachment_public",
    ),
    path(
        "veranstaltungen/<int:pk>/anhaenge/<int:attachment_pk>/loeschen/",
        views.attachment_delete,
        name="attachment_delete",
    ),
    path("extern/<str:token>/anhaenge/<int:attachment_pk>/", views.guest_attachment, name="guest_attachment"),
    path("veranstaltungen/<int:pk>/anmeldelink/", views.event_guest_link, name="event_guest_link"),
    path("termine/", views.agenda, name="agenda"),
    path("termine/kalender/", views.calendar_subscribe, name="calendar_subscribe"),
    path("termine/kalender/hinweis/", views.calendar_hint_dismiss, name="calendar_hint_dismiss"),
    path("termine/kalender/<int:pk>/neu/", views.calendar_renew, name="calendar_renew"),
    path("kalender/<str:token>.ics", views.calendar_feed, name="calendar_feed"),
    path("termine/<int:pk>/", views.occurrence_detail, name="occurrence_detail"),
    path("termine/<int:pk>/favorit/<int:person_pk>/", views.occurrence_favorite, name="occurrence_favorite"),
    path("termine/<int:pk>/anmelden/<int:person_pk>/", views.occurrence_register, name="occurrence_register"),
    path("termine/<int:pk>/abmelden/<int:person_pk>/", views.occurrence_unregister, name="occurrence_unregister"),
    path("termine/<int:pk>/export.xlsx", views.occurrence_export, name="occurrence_export"),
    path("termine/<int:pk>/teilnehmer/", views.occurrence_participants, name="occurrence_participants"),
    path("termine/<int:pk>/teilnehmer/eintragen/", views.occurrence_participant_add, name="occurrence_participant_add"),
    path("termine/<int:pk>/gaeste/neu/", views.occurrence_guest_add, name="occurrence_guest_add"),
    path("termine/<int:pk>/gaeste/<int:person_pk>/", views.occurrence_guest_edit, name="occurrence_guest_edit"),
    path("termine/<int:pk>/uebungsleiter/", views.occurrence_trainers, name="occurrence_trainers"),
    path(
        "termine/<int:pk>/uebungsleiter/<int:participation_pk>/uebertragen/",
        views.trainer_hand_over,
        name="trainer_hand_over",
    ),
    path(
        "termine/<int:pk>/uebungsleiter/<int:participation_pk>/vertreten/",
        views.trainer_substitute,
        name="trainer_substitute",
    ),
    path(
        "termine/<int:pk>/uebungsleiter/<int:participation_pk>/austragen/",
        views.trainer_withdraw,
        name="trainer_withdraw",
    ),
    path("termine/<int:pk>/stunden/", views.occurrence_hours, name="occurrence_hours"),
    path(
        "veranstaltungen/<int:pk>/zeitplaene/<int:schedule_pk>/uebungsleiter/",
        views.schedule_trainers,
        name="schedule_trainers",
    ),
    path("stunden/", views.my_hours, name="my_hours"),
    path("tagesplan/", views.day_plan, name="day_plan"),
    path("veranstaltungen/<int:pk>/angaben/", views.event_questions, name="event_questions"),
    path("veranstaltungen/<int:pk>/angaben/neu/", views.event_question_form, name="event_question_create"),
    path("veranstaltungen/<int:pk>/angaben/sortieren/", views.event_question_sort, name="event_question_sort"),
    path("veranstaltungen/<int:pk>/angaben/<int:question_pk>/", views.event_question_form, name="event_question_edit"),
    path(
        "veranstaltungen/<int:pk>/angaben/<int:question_pk>/loeschen/",
        views.event_question_delete,
        name="event_question_delete",
    ),
    # Alte Adressen ohne Bereich: leiten in den Bereich weiter.
    path("veranstaltungen/", views.event_list_start, name="event_list_start"),
    path("veranstaltungen/neu/", views.event_create_start, name="event_create_start"),
    path("veranstalter/<str:scope>/veranstaltungen/", views.event_list, name="event_list"),
    path("veranstalter/<str:scope>/veranstaltungen/neu/", views.event_create, name="event_create"),
    path("veranstaltungen/<int:pk>/", views.event_detail, name="event_detail"),
    path("veranstaltungen/<int:pk>/export/", views.event_export, name="event_export"),
    path("veranstaltungen/<int:pk>/bearbeiten/", views.event_edit, name="event_edit"),
    path("veranstaltungen/<int:pk>/loeschen/", views.event_delete, name="event_delete"),
    path("veranstaltungen/<int:pk>/absagen/", views.event_cancel_range, name="event_cancel_range"),
    path("veranstaltungen/<int:pk>/zeitplaene/neu/", views.schedule_form, name="schedule_create"),
    path("veranstaltungen/<int:pk>/zeitplaene/<int:schedule_pk>/", views.schedule_form, name="schedule_edit"),
    path(
        "veranstaltungen/<int:pk>/zeitplaene/<int:schedule_pk>/loeschen/",
        views.schedule_delete,
        name="schedule_delete",
    ),
    path("veranstaltungen/<int:pk>/termine/neu/", views.occurrence_create, name="occurrence_create"),
    path("termine/<int:pk>/bearbeiten/", views.occurrence_edit, name="occurrence_edit"),
    path("termine/<int:pk>/absagen/", views.occurrence_cancel, name="occurrence_cancel"),
    path("termine/<int:pk>/findet-statt/", views.occurrence_uncancel, name="occurrence_uncancel"),
    path("veranstaltungen/<int:pk>/zielgruppen/neu/", views.target_group_form, name="target_group_create"),
    path(
        "veranstaltungen/<int:pk>/zielgruppen/aus-vorlage/",
        views.target_group_apply_template,
        name="target_group_apply_template",
    ),
    path("veranstaltungen/<int:pk>/zielgruppen/<int:group_pk>/", views.target_group_form, name="target_group_edit"),
    path(
        "veranstaltungen/<int:pk>/zielgruppen/<int:group_pk>/loeschen/",
        views.target_group_delete,
        name="target_group_delete",
    ),
    path(
        "veranstaltungen/<int:pk>/zielgruppen/<int:group_pk>/als-vorlage/",
        views.target_group_save_template,
        name="target_group_save_template",
    ),
    path("termine/<int:pk>/zielgruppen/", views.occurrence_target_groups, name="occurrence_target_groups"),
    path(
        "termine/<int:pk>/zielgruppen/anpassen/",
        views.occurrence_target_groups_customize,
        name="occurrence_target_groups_customize",
    ),
    path(
        "termine/<int:pk>/zielgruppen/zuruecksetzen/",
        views.occurrence_target_groups_reset,
        name="occurrence_target_groups_reset",
    ),
    path(
        "termine/<int:pk>/zielgruppen/neu/", views.occurrence_target_group_form, name="occurrence_target_group_create"
    ),
    path(
        "termine/<int:pk>/zielgruppen/<int:group_pk>/",
        views.occurrence_target_group_form,
        name="occurrence_target_group_edit",
    ),
    path(
        "termine/<int:pk>/zielgruppen/<int:group_pk>/loeschen/",
        views.occurrence_target_group_delete,
        name="occurrence_target_group_delete",
    ),
    path("veranstalter/<str:scope>/zielgruppen/", views.target_group_templates, name="target_group_templates"),
    path(
        "veranstalter/<str:scope>/zielgruppen/neu/",
        views.target_group_template_form,
        name="target_group_template_create",
    ),
    path(
        "veranstalter/<str:scope>/zielgruppen/<int:pk>/",
        views.target_group_template_form,
        name="target_group_template_edit",
    ),
    path(
        "veranstalter/<str:scope>/zielgruppen/<int:pk>/loeschen/",
        views.target_group_template_delete,
        name="target_group_template_delete",
    ),
    path("veranstalter/<str:scope>/ferien-und-feiertage/", views.closure_list, name="closure_list"),
    path("veranstalter/<str:scope>/ferien-und-feiertage/import/", views.closure_import, name="closure_import"),
    path(
        "veranstalter/<str:scope>/ferien-und-feiertage/zeitraum/<int:pk>/loeschen/",
        views.closure_period_delete,
        name="closure_period_delete",
    ),
    path(
        "veranstalter/<str:scope>/ferien-und-feiertage/<int:pk>/loeschen/",
        views.closure_delete,
        name="closure_delete",
    ),
    *_catalog("arten", "event_type", views.TYPES),
    *_catalog("funktionen", "event_function", views.FUNCTIONS),
]
