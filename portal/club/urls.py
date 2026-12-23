from django.urls import path, re_path

from . import views

# Ohne Namensraum: Die Branding-URLs nutzen Vorlagen und Mails überall.
urlpatterns = [
    path("branding/verein.css", views.club_css, name="branding_club_css"),
    path("branding/abteilung/<int:pk>.css", views.department_css, name="branding_department_css"),
    re_path(r"^branding/logo/(?P<scope>verein|\d+)/(?P<variant>light|dark)\.png$", views.logo, name="branding_logo"),
    path("branding/icons/<str:name>", views.icon, name="branding_icon"),
    path("branding/piktogramme/<int:pk>.png", views.pictogram_image, name="branding_pictogram"),
    path("verein/", views.settings_general, name="club_settings"),
    path("verein/erscheinungsbild/", views.settings_appearance, name="club_appearance"),
    path("verein/e-mail/", views.settings_mail, name="club_mail"),
    path("verein/e-mail/test/", views.mail_test, name="club_mail_test"),
    path("verein/schluessel/", views.settings_keys, name="club_keys"),
    path("verein/schluessel/export/", views.keys_export, name="club_keys_export"),
    path("verein/abteilungen/", views.department_list, name="club_departments"),
    path("verein/abteilungen/neu/", views.department_form, name="club_department_create"),
    path("verein/abteilungen/sortieren/", views.department_sort, name="club_department_sort"),
    path("verein/abteilungen/<int:pk>/bearbeiten/", views.department_form, name="club_department_edit"),
    path("verein/abteilungen/<int:pk>/erscheinungsbild/", views.department_branding, name="club_department_branding"),
    path("verein/piktogramme/", views.pictograms, name="club_pictograms"),
    path("verein/piktogramme/sortieren/", views.pictogram_sort, name="club_pictogram_sort"),
    path("verein/piktogramme/<int:pk>/loeschen/", views.pictogram_delete, name="club_pictogram_delete"),
]
