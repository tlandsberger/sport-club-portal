from django.urls import path

from . import views

urlpatterns = [
    path("nachweise/", views.my_records, name="compliance_my_records"),
    path("nachweise/erklaerung/<int:template_pk>/<int:person_pk>/", views.declaration, name="compliance_declaration"),
    path(
        "nachweise/erklaerung/<int:template_pk>/<int:person_pk>/papier/",
        views.declaration_paper,
        name="compliance_declaration_paper",
    ),
    path(
        "nachweise/erklaerung/eintrag/<int:pk>/loeschen/",
        views.declaration_delete,
        name="compliance_declaration_delete",
    ),
    path("vorlagen/", views.templates_start, name="compliance_start"),
    # Vor den Veranstalter-Pfaden, sonst passte „eintrag“ als Veranstalter.
    path("vorlagen/eintrag/<int:pk>/", views.template_edit, name="compliance_template"),
    path("vorlagen/eintrag/<int:pk>/version/", views.version_new, name="compliance_version_new"),
    path("vorlagen/eintrag/<int:pk>/version/<int:number>/", views.version_edit, name="compliance_version"),
    path(
        "vorlagen/eintrag/<int:pk>/version/<int:number>/loeschen/",
        views.version_delete,
        name="compliance_version_delete",
    ),
    path("vorlagen/<str:scope>/", views.template_list, name="compliance_templates"),
    path("vorlagen/<str:scope>/neu/", views.template_new, name="compliance_template_new"),
]
