from django.urls import path

from . import views

urlpatterns = [
    path("abrechnung/", views.my_claims, name="my_claims"),
    path("abrechnung/einreichen/", views.claim_submit, name="billing_claim_submit"),
    path("stundensaetze/", views.rates_start, name="billing_rates_start"),
    path("stundensaetze/<str:scope>/", views.rates_page, name="billing_rates"),
    path("stundensaetze/<str:scope>/<int:pk>/loeschen/", views.rate_delete, name="billing_rate_delete"),
]
