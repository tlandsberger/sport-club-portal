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
    path("nachweise/nachweis/<int:template_pk>/<int:person_pk>/", views.proof, name="compliance_proof"),
    # Alte Adresse ohne Bereich: leitet in den Bereich weiter.
    path("nachweise/pruefen/", views.review_start, name="compliance_review_start"),
    path("nachweise/pruefen/<str:scope>/", views.review_list, name="compliance_review"),
    path("nachweise/eintrag/<int:pk>/", views.proof_detail, name="compliance_proof_detail"),
    path("nachweise/eintrag/<int:pk>/datei/", views.proof_file, name="compliance_proof_file"),
    path("nachweise/eintrag/<int:pk>/annehmen/", views.proof_accept, name="compliance_proof_accept"),
    path("nachweise/eintrag/<int:pk>/ablehnen/", views.proof_reject, name="compliance_proof_reject"),
    path("nachweise/uebersicht/", views.overview_start, name="compliance_overview_start"),
    path("nachweise/uebersicht/<str:scope>/", views.overview_page, name="compliance_overview"),
    path(
        "einwilligungen/papier/<int:template_pk>/<int:person_pk>/",
        views.consent_paper,
        name="compliance_consent_paper",
    ),
    path("einwilligungen/<int:person_pk>/<int:template_pk>/", views.consent, name="compliance_consent"),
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
