from django.urls import path

from . import views

app_name = "privacy"

urlpatterns = [
    path("personen/<int:pk>/loeschen/", views.person_delete, name="person_delete"),
]
