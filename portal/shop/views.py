"""Verwaltungsseiten des Shops je Eigentümer mit den Reitern „Produkte“, „Bestellrunden“, „Einzelbestellungen“ und
„Einstellungen“, dazu die Bilder der Produkte (die Seiten in „Ich“ stehen in ``order_views``). Rechte über ``rights``,
Änderungen über ``catalog``."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBase
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from portal.club.models import Department
from portal.core import areas
from portal.events import organizers

from . import catalog, images, rights
from .forms import ProductForm, ReopenForm, RoundForm, SettingsForm, variant_formset
from .models import OrderRound, Product


def _owner(request: HttpRequest, scope: str, *, orders: bool = False) -> Department | None:
    """Eigentümer der URL, wenn der Benutzer seinen Shop verwaltet: unbekannte und deaktivierte Abteilungen 404;
    der Verein ohne Recht 403 für Benutzer, die einen anderen Shop verwalten, sonst 404. ``orders``: Seiten der
    Bestellungen (Reiter „Bestellrunden“ und „Einzelbestellungen“, Seite einer Runde und einer Bestellung) – dort
    auch deaktivierte Abteilungen für Vereinsleiter und -administratoren (``rights.can_manage_orders``)."""
    if not orders:
        department = organizers.parse_scope(scope)
        allowed = rights.can_manage_shop(request.user, department)
    else:
        department = None
        if scope != organizers.CLUB_SCOPE:
            if not (scope.isascii() and scope.isdigit()):
                raise Http404
            department = get_object_or_404(Department, pk=int(scope))
        allowed = rights.can_manage_orders(request.user, department)
    if allowed:
        return department
    if department is None and rights.managed_owners(request.user):
        raise PermissionDenied
    raise Http404


def _department_filter(request: HttpRequest, scope: str, *, orders: bool = False) -> areas.DepartmentFilter | None:
    """Filter „Abteilung“ im Verein; ``orders``: in den Reitern der Bestellungen auch deaktivierte Abteilungen mit
    offenen Bestellungen (``rights.order_owners``)."""
    if areas.current_area(request).kind != "club":
        return None
    owners = rights.order_owners(request.user) if orders else rights.managed_owners(request.user)
    return areas.department_filter(request, owners, current=scope)


def _tab_page(request: HttpRequest, template: str, scope: str, department: Department | None, **extra: Any) -> Any:
    """Reiter des Shops. Bei deaktivierten Abteilungen (nur Reiter der Bestellungen) zeigt ``manages_shop``
    (``False``), dass Produkte, Runden und Einstellungen gesperrt sind."""
    context = {
        "scope": scope,
        "department": department,
        "department_filter": _department_filter(request, scope, orders=extra.get("tab") in ("rounds", "single")),
        "manages_shop": department is None or department.is_active,
        **extra,
    }
    return render(request, template, context)


@login_required
@areas.area_scoped
def manage(request: HttpRequest, scope: str) -> HttpResponse:
    """Reiter „Produkte“: alle Produkte des Eigentümers, aktive zuerst."""
    department = _owner(request, scope)
    products = Product.objects.filter(department=department).prefetch_related("variants").order_by("-is_active", "name")
    return _tab_page(request, "shop/manage.html", scope, department, tab="products", products=products)


@login_required
@areas.area_scoped
def rounds(request: HttpRequest, scope: str) -> HttpResponse:
    """Reiter „Bestellrunden“: alle Runden des Eigentümers, neueste Frist zuerst."""
    department = _owner(request, scope, orders=True)
    items = (
        OrderRound.objects.filter(department=department)
        .annotate(
            product_count=Count("products", distinct=True),
            order_count=Count("orders", filter=Q(orders__cancelled_at__isnull=True), distinct=True),
        )
        .order_by("-closes_at", "pk")
    )
    return _tab_page(request, "shop/rounds.html", scope, department, tab="rounds", rounds=items)


def _round_form_page(request: HttpRequest, scope: str, department: Department | None, item: OrderRound) -> HttpResponse:
    is_new = item.pk is None
    name = item.name
    form = RoundForm(request.POST if request.method == "POST" else None, instance=item)
    if request.method == "POST" and form.is_valid():
        try:
            catalog.save_round(form.instance, [p.pk for p in form.cleaned_data["products"]], by=request.user)
        except ValidationError as problem:
            form.add_error(None, problem)
        else:
            verb = "angelegt" if is_new else "gespeichert"
            messages.success(request, f"Bestellrunde „{form.instance.name}“ {verb}.")
            return redirect(areas.area_url(request, "shop_rounds", department))
    # Stand aus der Datenbank: die ungültige Eingabe soll ihn nicht verändern.
    stored = None if is_new else OrderRound.objects.get(pk=item.pk)
    ordered = stored is not None and catalog.has_ordered(stored)
    return render(
        request,
        "shop/round_form.html",
        {
            "scope": scope,
            "department": department,
            "round": stored,
            "name_before": name,
            "form": form,
            "ordered": ordered,
            # Eigene IDs: „closes_at“ gibt es auf der Seite schon im Formular der Runde.
            "reopen_form": ReopenForm(round_=stored, auto_id="oeffnen_%s"),
            "list_url": areas.area_url(request, "shop_rounds", department),
            "page_url": None if stored is None else areas.area_url(request, "shop_round", department, stored.pk),
        },
    )


@login_required
@areas.area_scoped
def round_new(request: HttpRequest, scope: str) -> HttpResponse:
    department = _owner(request, scope)
    return _round_form_page(request, scope, department, OrderRound(department=department))


def _round(request: HttpRequest, scope: str, pk: int, *, orders: bool = False) -> tuple[Department | None, OrderRound]:
    department = _owner(request, scope, orders=orders)
    return department, get_object_or_404(OrderRound, pk=pk, department=department)


@login_required
@areas.area_scoped
def round_edit(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    department, item = _round(request, scope, pk)
    return _round_form_page(request, scope, department, item)


@login_required
@require_POST
@areas.area_scoped
def round_close(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    # Wie die Bestellungen: bei deaktivierten Abteilungen schließt die Vereinsleitung eine noch offene Runde.
    department, item = _round(request, scope, pk, orders=True)
    if catalog.close_round(item, by=request.user):
        messages.success(request, f"Bestellrunde „{item.name}“ geschlossen.")
    return redirect(areas.area_url(request, "shop_round", department, item.pk))


@login_required
@require_POST
@areas.area_scoped
def round_reopen(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    department, item = _round(request, scope, pk)
    form = ReopenForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Gib eine gültige neue Frist an.")
    else:
        try:
            catalog.reopen_round(item, by=request.user, closes_at=form.cleaned_data["closes_at"])
        except ValidationError as problem:
            messages.error(request, " ".join(problem.messages))
        else:
            messages.success(request, f"Bestellrunde „{item.name}“ wieder geöffnet.")
    return redirect(areas.area_url(request, "shop_round_edit", department, item.pk))


@login_required
@areas.area_scoped
def settings_page(request: HttpRequest, scope: str) -> HttpResponse:
    """Reiter „Einstellungen“: Vorlage der Zahlungsinformationen."""
    department = _owner(request, scope)
    settings = catalog.settings_for(department)
    form = SettingsForm(request.POST or None, instance=settings)
    if request.method == "POST" and form.is_valid():
        # Frisch laden: ``is_valid`` hat den Text schon in ``settings`` geschrieben (vorher → nachher im Protokoll).
        catalog.save_settings(catalog.settings_for(department), form.cleaned_data["payment_info"], by=request.user)
        messages.success(request, "Einstellungen gespeichert.")
        return redirect(areas.area_url(request, "shop_settings", department))
    return _tab_page(request, "shop/settings.html", scope, department, tab="settings", form=form)


def _product_form_page(
    request: HttpRequest, scope: str, department: Department | None, product: Product
) -> HttpResponse:
    is_new = product.pk is None
    name = product.name
    data = request.POST if request.method == "POST" else None
    form = ProductForm(data, request.FILES if data is not None else None, instance=product)
    formset = variant_formset(product, data)
    if data is not None and form.is_valid() and formset.is_valid():
        values = form.cleaned_data
        try:
            catalog.save_product(
                form.instance,
                formset.variants(),
                by=request.user,
                image=values.get("upload"),
                remove_image=bool(values.get("remove_image")),
            )
        except catalog.ImageError as problem:
            # Das Produkt ist gespeichert, nur das Bild nicht: weiter auf der Seite des Produkts.
            messages.error(request, " ".join(problem.messages))
            return redirect(areas.area_url(request, "shop_product_edit", department, form.instance.pk))
        except ValidationError as problem:
            form.add_error(None, problem)
        else:
            verb = "angelegt" if is_new else "gespeichert"
            messages.success(request, f"Produkt „{form.instance.name}“ {verb}.")
            return redirect(areas.area_url(request, "shop_manage", department))
    return render(
        request,
        "shop/product_form.html",
        {
            "scope": scope,
            "department": department,
            "product": None if is_new else product,
            "name_before": name,
            "form": form,
            "formset": formset,
            "list_url": areas.area_url(request, "shop_manage", department),
            "confirm": request.GET.get("loeschen") == "1",
        },
    )


@login_required
@areas.area_scoped
def product_new(request: HttpRequest, scope: str) -> HttpResponse:
    department = _owner(request, scope)
    return _product_form_page(request, scope, department, Product(department=department))


def _product(request: HttpRequest, scope: str, pk: int) -> tuple[Department | None, Product]:
    department = _owner(request, scope)
    return department, get_object_or_404(Product, pk=pk, department=department)


@login_required
@areas.area_scoped
def product_edit(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    department, product = _product(request, scope, pk)
    return _product_form_page(request, scope, department, product)


@login_required
@require_POST
@areas.area_scoped
def product_deactivate(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    department, product = _product(request, scope, pk)
    catalog.deactivate_product(product, by=request.user)
    messages.success(request, f"Produkt „{product.name}“ deaktiviert.")
    return redirect(areas.area_url(request, "shop_manage", department))


@login_required
@require_POST
@areas.area_scoped
def product_delete(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    """Produkt löschen; ohne Bestätigung (ohne JavaScript) zurück zur Seite mit offener Rückfrage."""
    department, product = _product(request, scope, pk)
    edit_url = areas.area_url(request, "shop_product_edit", department, product.pk)
    if not request.POST.get("confirmed"):
        return redirect(areas.with_query(edit_url, "loeschen=1"))
    name = product.name
    try:
        catalog.delete_product(product, by=request.user)
    except ValidationError as problem:
        messages.error(request, " ".join(problem.messages))
        return redirect(edit_url)
    messages.success(request, f"Produkt „{name}“ gelöscht.")
    return redirect(areas.area_url(request, "shop_manage", department))


@login_required
def product_image(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Bild eines Produkts für alle, die es sehen (``catalog.products_for``), eine Bestellung damit sehen
    (``rights.visible_orders``) oder den Shop verwalten; sonst 404."""
    product = get_object_or_404(Product.objects.select_related("department"), pk=pk)
    allowed = (
        rights.can_manage_shop(request.user, product.department)
        or catalog.products_for(request.user).filter(pk=product.pk).exists()
        or rights.visible_orders(request.user).filter(lines__product=product).exists()
    )
    if not allowed:
        raise Http404
    return images.response(product)
