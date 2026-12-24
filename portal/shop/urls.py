from django.urls import path

from . import manage_views, order_views, views

urlpatterns = [
    path("shop/", order_views.my_shop, name="my_shop"),
    path("shop/runde/<int:pk>/<int:person_pk>/", order_views.round_order, name="shop_round_order"),
    path("shop/einzeln/<str:scope>/<int:person_pk>/", order_views.single_order, name="shop_single_order"),
    path("shop/bestellungen/", order_views.my_orders, name="my_orders"),
    path("shop/bestellungen/<int:pk>/", order_views.my_order, name="my_order"),
    path("shop/bestellungen/<int:pk>/stornieren/", order_views.order_cancel, name="shop_order_cancel"),
    path("shop/produkt/<int:pk>/bild/", views.product_image, name="shop_product_image"),
    path("veranstalter/<str:scope>/shop/", views.manage, name="shop_manage"),
    path("veranstalter/<str:scope>/shop/produkte/neu/", views.product_new, name="shop_product_new"),
    path("veranstalter/<str:scope>/shop/produkte/<int:pk>/", views.product_edit, name="shop_product_edit"),
    path(
        "veranstalter/<str:scope>/shop/produkte/<int:pk>/deaktivieren/",
        views.product_deactivate,
        name="shop_product_deactivate",
    ),
    path("veranstalter/<str:scope>/shop/produkte/<int:pk>/loeschen/", views.product_delete, name="shop_product_delete"),
    path("veranstalter/<str:scope>/shop/bestellrunden/", views.rounds, name="shop_rounds"),
    path("veranstalter/<str:scope>/shop/bestellrunden/neu/", views.round_new, name="shop_round_new"),
    path("veranstalter/<str:scope>/shop/bestellrunden/<int:pk>/", views.round_edit, name="shop_round_edit"),
    path(
        "veranstalter/<str:scope>/shop/bestellrunden/<int:pk>/schliessen/",
        views.round_close,
        name="shop_round_close",
    ),
    path("veranstalter/<str:scope>/shop/bestellrunden/<int:pk>/oeffnen/", views.round_reopen, name="shop_round_reopen"),
    path(
        "veranstalter/<str:scope>/shop/bestellrunden/<int:pk>/bestellungen/",
        manage_views.round_page,
        name="shop_round",
    ),
    path(
        "veranstalter/<str:scope>/shop/bestellrunden/<int:pk>/bestaetigen/",
        manage_views.round_confirm,
        name="shop_round_confirm",
    ),
    path(
        "veranstalter/<str:scope>/shop/bestellrunden/<int:pk>/abhaken/",
        manage_views.round_mark,
        name="shop_round_mark",
    ),
    path(
        "veranstalter/<str:scope>/shop/bestellrunden/<int:pk>/export/",
        manage_views.round_export,
        name="shop_round_export",
    ),
    path("veranstalter/<str:scope>/shop/einzelbestellungen/", manage_views.single_orders, name="shop_single_orders"),
    path(
        "veranstalter/<str:scope>/shop/einzelbestellungen/abhaken/", manage_views.single_mark, name="shop_single_mark"
    ),
    path(
        "veranstalter/<str:scope>/shop/einzelbestellungen/export/",
        manage_views.single_export,
        name="shop_single_export",
    ),
    path("veranstalter/<str:scope>/shop/bestellungen/neu/", manage_views.order_create, name="shop_order_create"),
    path("veranstalter/<str:scope>/shop/bestellungen/<int:pk>/", manage_views.order_manage, name="shop_order_manage"),
    path(
        "veranstalter/<str:scope>/shop/bestellungen/<int:pk>/bestaetigen/",
        manage_views.order_confirm,
        name="shop_order_confirm",
    ),
    path(
        "veranstalter/<str:scope>/shop/bestellungen/<int:pk>/haken/",
        manage_views.order_step,
        name="shop_order_step",
    ),
    path(
        "veranstalter/<str:scope>/shop/bestellungen/<int:pk>/positionen/",
        manage_views.order_lines,
        name="shop_order_lines",
    ),
    path(
        "veranstalter/<str:scope>/shop/bestellungen/<int:pk>/stornieren/",
        manage_views.order_manage_cancel,
        name="shop_order_manage_cancel",
    ),
    path("veranstalter/<str:scope>/shop/einstellungen/", views.settings_page, name="shop_settings"),
]
