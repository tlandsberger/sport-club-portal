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
    path("veranstaltungen/", views.event_list, name="event_list"),
    path("veranstaltungen/neu/", views.event_create, name="event_create"),
    path("veranstaltungen/<int:pk>/", views.event_detail, name="event_detail"),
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
    *_catalog("arten", "event_type", views.TYPES),
    *_catalog("funktionen", "event_function", views.FUNCTIONS),
]
