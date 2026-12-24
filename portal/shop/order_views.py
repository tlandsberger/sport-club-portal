"""Seiten in „Ich“: „Shop“ (Produkte und offene Bestellrunden), Bestellformulare für Runde und Einzelbestellung,
„Meine Bestellungen“ (mit Familie), Stornieren. Rechte über ``rights``, Änderungen über ``services``."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from portal.core import areas
from portal.events import organizers
from portal.people import rights as people_rights
from portal.people import services as people_services
from portal.people.models import Person

from . import catalog, rights, services
from .forms import OrderForm
from .models import Order, OrderRound, Product

ORDERS_PER_PAGE = 50


def _family(user: Any) -> tuple[list[Person], dict[int, str]]:
    """Eigene und vertretene Personen (eigene zuerst) und ihre kurzen Namen."""
    ids = rights.own_person_ids(user)
    persons = sorted(Person.objects.filter(pk__in=ids), key=lambda person: person.pk != ids[0])
    return persons, people_services.family_names(persons)


def _round_links(
    items: list[OrderRound],
    persons: list[Person],
    orders: dict[tuple[int | None, int], Order],
    names: dict[int, str],
    own_pk: int | None,
) -> list[dict[str, Any]]:
    """Je offene Runde und Person der Link zum Formular bzw. zur Bestellung, die sich nicht mehr ändern lässt."""
    found = []
    for item in items:
        links = []
        for person in persons:
            whom = "dich" if person.pk == own_pk else names[person.pk]
            order = orders.get((item.pk, person.pk))
            if order is not None and not services.can_change(order):
                url, label = reverse("my_order", args=[order.pk]), f"Bestellung für {whom} ansehen"
            else:
                url = reverse("shop_round_order", args=[item.pk, person.pk])
                changing = order is not None and order.cancelled_at is None
                label = f"Bestellung für {whom} ändern" if changing else f"Für {whom} bestellen"
            links.append((label, url))
        found.append({"round": item, "links": links})
    return found


@login_required
def my_shop(request: HttpRequest) -> HttpResponse:
    """Produkte und offene Bestellrunden der eigenen Abteilungen und des Vereins (auch über vertretene Personen), je
    Eigentümer, mit den Personen, für die man bestellen darf."""
    products = list(
        catalog.products_for(request.user)
        .select_related("department")
        .prefetch_related("variants")
        .order_by("department__position", "department__name", "name", "pk")
    )
    groups: list[dict[str, Any]] = []
    for product in sorted(products, key=lambda item: item.department is not None):
        if not groups or groups[-1]["department"] != product.department:
            groups.append({"department": product.department, "products": []})
        groups[-1]["products"].append(product)
    own = people_rights.person_of(request.user)
    own_pk = own.pk if own else None
    open_rounds = list(
        OrderRound.objects.filter(closed_at__isnull=True, closes_at__gt=timezone.now(), products__in=products)
        .distinct()
        .order_by("closes_at", "pk")
    )
    # Personen und Bestellungen für alle Eigentümer auf einmal: feste Zahl Abfragen.
    family, orderable = rights.orderable_by_owner(request.user)
    names = people_services.family_names(family)
    orders = {
        (order.round_id, order.person_id): order
        for order in Order.objects.filter(round__in=open_rounds, person__in=family).prefetch_related("shipments")
    }
    for group in groups:
        department = group["department"]
        department_id = department.pk if department else None
        persons = orderable.get(department_id, [])
        rounds = [item for item in open_rounds if item.department_id == department_id]
        group["rounds"] = _round_links(rounds, persons, orders, names, own_pk)
        scope = organizers.scope_of(department)
        group["single"] = [
            (
                f"Für {'dich' if person.pk == own_pk else names[person.pk]} einzeln bestellen",
                reverse("shop_single_order", args=[scope, person.pk]),
            )
            for person in persons
            if any(product.single_order_allowed for product in group["products"])
        ]
    return render(
        request,
        "shop/my_shop.html",
        {"groups": groups, "notice": services.NOTICE, "has_orders": rights.visible_orders(request.user).exists()},
    )


def _orderable_person(request: HttpRequest, department: Any, person_pk: int) -> Person:
    for person in rights.orderable_persons(request.user, department):
        if person.pk == person_pk:
            return person
    raise Http404


def _submit(request: HttpRequest, form: OrderForm, person: Person, round_: OrderRound | None) -> Order | None:
    if not form.is_valid():
        return None
    try:
        order = services.place_order(person=person, lines=form.lines, by=request.user, round=round_)
    except ValidationError as problem:
        form.add_error(None, problem)
        return None
    messages.success(request, f"Bestellung {order.number} gespeichert.")
    return order


@login_required
def round_order(request: HttpRequest, pk: int, person_pk: int) -> HttpResponse:
    """Bestellformular einer Runde für eine Person; vorhandene Positionen sind vorbelegt."""
    item = get_object_or_404(OrderRound.objects.select_related("department"), pk=pk)
    person = _orderable_person(request, item.department, person_pk)
    order = Order.objects.filter(round=item, person=person).prefetch_related("lines", "shipments").first()
    products = list(item.products.filter(is_active=True).prefetch_related("variants"))
    blocked = ""
    if not item.is_open:
        blocked = services.ROUND_CLOSED
    elif order is not None and not services.can_change(order):
        blocked = "Diese Bestellung lässt sich nicht mehr ändern. Wende dich an die Leitung."
    form = None
    gone: list[Any] = []
    closed_text = ""
    if not blocked:
        existing = list(order.lines.all()) if order is not None else []
        offered = {product.pk for product in products}
        gone = [line for line in existing if line.product_id not in offered]
        # Bei schon bestellten Partner-Shops nur noch, was die eigene Bestellung schon enthält (verringern geht).
        closed = services.ordered_partners(item)
        if names := closed & {product.partner for product in products}:
            kept = set()
            if order is not None and order.cancelled_at is None:
                kept = {line.product_id for line in existing}
            products = [product for product in products if product.partner not in closed or product.pk in kept]
            closed_text = services.ordered_text(names)
        data = request.POST if request.method == "POST" else None
        form = OrderForm(data, products=products, existing=existing)
        if data is not None and (saved := _submit(request, form, person, item)) is not None:
            return redirect("my_order", pk=saved.pk)
    return _order_page(
        request,
        item.department,
        person,
        form,
        round=item,
        order=order,
        blocked=blocked,
        gone=gone,
        closed_text=closed_text,
    )


@login_required
def single_order(request: HttpRequest, scope: str, person_pk: int) -> HttpResponse:
    """Einzelbestellung bei einem Eigentümer für eine Person; ohne vollständige Adresse kein Formular."""
    department = organizers.parse_scope(scope)
    person = _orderable_person(request, department, person_pk)
    products = list(
        Product.objects.filter(department=department, is_active=True, single_order_allowed=True).prefetch_related(
            "variants"
        )
    )
    if not products:
        raise Http404
    form = None
    if services.has_address(person):
        data = request.POST if request.method == "POST" else None
        form = OrderForm(data, products=products)
        if data is not None and (saved := _submit(request, form, person, None)) is not None:
            return redirect("my_order", pk=saved.pk)
    return _order_page(request, department, person, form, address_missing=form is None)


def _order_page(
    request: HttpRequest, department: Any, person: Person, form: OrderForm | None, **extra: Any
) -> HttpResponse:
    own = people_rights.person_of(request.user)
    return render(
        request,
        "shop/order_form.html",
        {
            "department": department,
            "person": person,
            "is_own": own is not None and own.pk == person.pk,
            "form": form,
            "notice": services.NOTICE,
            **extra,
        },
    )


@login_required
def my_orders(request: HttpRequest) -> HttpResponse:
    """„Meine Bestellungen“: eigene und die vertretener Personen, mit Filter je Person, seitenweise (neueste
    zuerst)."""
    orders = rights.visible_orders(request.user).select_related("person", "round", "department")
    persons, names = _family(request.user) if people_rights.person_of(request.user) else ([], {})
    raw = request.GET.get("person", "")
    selected = next((person for person in persons if str(person.pk) == raw), None)
    if selected is not None:
        orders = orders.filter(person=selected)
    base = reverse("my_orders")
    tabs = []
    if len(persons) > 1:
        tabs = [("Alle", base, selected is None)] + [
            (names[person.pk], areas.with_query(base, f"person={person.pk}"), person == selected) for person in persons
        ]
    orders = orders.prefetch_related("lines", "shipments").order_by("-created_at", "-pk")
    page = Paginator(orders, ORDERS_PER_PAGE).get_page(request.GET.get("seite"))
    rows = [(order, services.status(order)) for order in page.object_list]
    return render(request, "shop/my_orders.html", {"rows": rows, "page": page, "tabs": tabs})


def _visible_order(request: HttpRequest, pk: int) -> Order:
    order = get_object_or_404(
        Order.objects.select_related("person", "round__department", "department", "created_by").prefetch_related(
            "lines", "shipments"
        ),
        pk=pk,
    )
    if not rights.can_view_order(request.user, order):
        raise Http404
    return order


@login_required
def my_order(request: HttpRequest, pk: int) -> HttpResponse:
    order = _visible_order(request, pk)
    change_url = ""
    if (
        order.round is not None
        and order.round.is_open
        and services.can_change(order)
        and order.person in rights.orderable_persons(request.user, order.department)
    ):
        change_url = reverse("shop_round_order", args=[order.round.pk, order.person_id])
    total = order.confirmed_total if order.confirmed_at else order.estimated_total
    return render(
        request,
        "shop/my_order.html",
        {
            "order": order,
            "status": services.status(order),
            "total": total,
            "shipping": sum(line.shipping_cost for line in order.lines.all()),
            "notice": services.NOTICE,
            "change_url": change_url,
            "can_cancel": services.can_cancel(order, request.user),
            "confirm": request.GET.get("stornieren") == "1",
        },
    )


@login_required
@require_POST
def order_cancel(request: HttpRequest, pk: int) -> HttpResponse:
    """Stornieren; ohne Bestätigung (ohne JavaScript) zurück zur Bestellung mit offener Rückfrage."""
    order = _visible_order(request, pk)
    url = reverse("my_order", args=[order.pk])
    if not request.POST.get("confirmed"):
        return redirect(areas.with_query(url, "stornieren=1"))
    try:
        services.cancel_order(order, by=request.user)
    except ValidationError as problem:
        messages.error(request, " ".join(problem.messages))
    else:
        messages.success(request, f"Bestellung {order.number} storniert.")
    return redirect(url)
