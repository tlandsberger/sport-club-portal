from django.urls import path

from . import views

app_name = "privacy"

urlpatterns = [
    path("personen/<int:pk>/loeschen/", views.person_delete, name="person_delete"),
    path("auskunft/<int:pk>/", views.export_page, name="export"),
    path("auskunft/<int:pk>/pdf/", views.export_pdf, name="export_pdf"),
    path("auskunft/<int:pk>/json/", views.export_json, name="export_json"),
]
