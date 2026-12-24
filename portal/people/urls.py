from django.urls import path

from . import views

app_name = "people"

urlpatterns = [
    # Alte Adresse ohne Bereich: leitet in den Bereich weiter (ohne Amt: die Liste wie bisher).
    path("personen/", views.person_list_start, name="list_start"),
    path("personen/bereich/<str:scope>/", views.person_list, name="list"),
    path("personen/neu/", views.person_create, name="create"),
    path("personen/import/", views.import_csv, name="import"),
    path("personen/<int:pk>/", views.person_detail, name="detail"),
    path("personen/<int:pk>/bearbeiten/", views.person_edit, name="edit"),
    path("personen/<int:pk>/verein/", views.club_membership, name="club_membership"),
    path("personen/<int:pk>/abteilungen/neu/", views.department_join, name="department_join"),
    path("personen/<int:pk>/abteilungen/<int:mid>/austritt/", views.department_leave, name="department_leave"),
    path("personen/<int:pk>/rollen/neu/", views.role_add, name="role_add"),
    path("personen/<int:pk>/rollen/<int:rid>/entfernen/", views.role_remove, name="role_remove"),
    path("personen/<int:pk>/vertreter/neu/", views.representation_add, name="representation_add"),
    path(
        "personen/<int:pk>/vertreter/<int:rep_pk>/entfernen/",
        views.representation_remove,
        name="representation_remove",
    ),
    path("personen/<int:pk>/einladen/", views.invite, name="invite"),
    path("personen/<int:pk>/felder/<int:dept_pk>/", views.field_values, name="field_values"),
    path("abteilungen/<int:pk>/felder/", views.department_fields, name="department_fields"),
    path("abteilungen/<int:pk>/felder/sortieren/", views.department_fields_sort, name="department_fields_sort"),
    path("abteilungen/<int:pk>/felder/neu/", views.field_create, name="field_create"),
    path("abteilungen/<int:pk>/felder/<int:field_pk>/bearbeiten/", views.field_edit, name="field_edit"),
    path("abteilungen/<int:pk>/felder/<int:field_pk>/aktiv/", views.field_toggle, name="field_toggle"),
    path("abteilungen/<int:pk>/felder/<int:field_pk>/auswahlwerte/", views.field_options, name="field_options"),
    path(
        "abteilungen/<int:pk>/felder/<int:field_pk>/auswahlwerte/sortieren/",
        views.field_options_sort,
        name="field_options_sort",
    ),
    path(
        "abteilungen/<int:pk>/felder/<int:field_pk>/auswahlwerte/<int:option_pk>/umbenennen/",
        views.option_rename,
        name="option_rename",
    ),
    path(
        "abteilungen/<int:pk>/felder/<int:field_pk>/auswahlwerte/<int:option_pk>/loeschen/",
        views.option_delete,
        name="option_delete",
    ),
    path("meine-daten/", views.my_data, name="my_data"),
]
