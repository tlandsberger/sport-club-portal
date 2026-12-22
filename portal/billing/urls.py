from django.urls import path

from . import views

urlpatterns = [
    path("abrechnung/", views.my_claims, name="my_claims"),
    path("abrechnung/einreichen/", views.claim_submit, name="billing_claim_submit"),
    path("abrechnungen/", views.claims_start, name="billing_claims_start"),
    # Vor den Veranstalter-Pfaden, sonst passte „eintrag“ als Veranstalter.
    path("abrechnungen/eintrag/<int:pk>/", views.claim_detail, name="billing_claim"),
    path("abrechnungen/eintrag/<int:pk>/freigeben/", views.claim_approve, name="billing_claim_approve"),
    path("abrechnungen/eintrag/<int:pk>/zurueckgeben/", views.claim_return, name="billing_claim_return"),
    path("abrechnungen/eintrag/<int:pk>/zurueckziehen/", views.claim_withdraw, name="billing_claim_withdraw"),
    path("abrechnungen/eintrag/<int:pk>/pdf/", views.claim_pdf, name="billing_claim_pdf"),
    path("abrechnungen/alle/<str:month>/csv/", views.all_claims_csv, name="billing_csv_all"),
    path("abrechnungen/<str:scope>/<str:month>/csv/", views.claims_csv, name="billing_csv"),
    path("abrechnungen/<str:scope>/", views.claims_page, name="billing_claims"),
    path("abrechnungen/<str:scope>/<str:month>/", views.review_page, name="billing_review"),
    path("stundensaetze/", views.rates_start, name="billing_rates_start"),
    path("stundensaetze/<str:scope>/", views.rates_page, name="billing_rates"),
    path("stundensaetze/<str:scope>/<int:pk>/loeschen/", views.rate_delete, name="billing_rate_delete"),
]
