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
    *_catalog("arten", "event_type", views.TYPES),
    *_catalog("funktionen", "event_function", views.FUNCTIONS),
]
