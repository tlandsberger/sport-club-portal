"""Verwaltung der Bestellungen: Seite einer Bestellrunde, Seite einer Bestellung, Reiter „Einzelbestellungen“,
Bestellung anlegen, Haken und Excel-Export. Eigentümer und Rechte wie in ``views`` (``_owner``), Änderungen über
``services``. Aktionen nur per POST."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import QuerySet
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from portal.club.models import Department
from portal.core import areas

from . import catalog, export, rights, services
from .forms import ConfirmForm, LinesForm, OrderForm, PaymentForm
from .models import Order, OrderRound, Product, open_orders_q
from .views import _owner, _round, _tab_page

DONE_PER_PAGE = 50
STEPS: dict[str, Callable[..., bool]] = {
    "ordered": services.set_ordered,
    "delivered": services.set_delivered,
    "handed_out": services.set_handed_out,
}


def _with_details(rows: QuerySet[Order]) -> QuerySet[Order]:
    """Alles, was die Listen zeigen (feste Zahl Abfragen)."""
    return rows.select_related("person", "round").prefetch_related("lines", "shipments")


def _orders(*conditions: Any, **filters: Any) -> list[Order]:
    rows = _with_details(Order.objects.filter(*conditions, **filters))
    return list(rows.order_by("person__last_name", "person__first_name", "number"))


def _row(order: Order) -> dict[str, Any]:
    return {
        "order": order,
        "status": services.status(order),
        "total": order.confirmed_total if order.confirmed_at else order.estimated_total,
        "paid": services.paid_step(order),
        "shipments": [(shipment, services.shipment_steps(order, shipment)) for shipment in order.shipments.all()],
    }


def _partners(orders: list[Order]) -> list[dict[str, Any]]:
    """Je Partner-Shop die Mengen (ohne stornierte Bestellungen) und was sich für alle abhaken lässt."""
    items: dict[str, Counter[tuple[str, str, str]]] = {}
    open_ordered: Counter[str] = Counter()
    open_delivered: Counter[str] = Counter()
    for order in orders:
        if order.cancelled_at:
            continue
        for line in order.lines.all():
            key = (line.product_name, line.variant_name, line.note)
            items.setdefault(line.partner, Counter())[key] += line.quantity
        for shipment in order.shipments.all():
            if shipment.ordered_at is None:
                open_ordered[shipment.partner] += 1
            elif shipment.delivered_at is None:
                open_delivered[shipment.partner] += 1
    return [
        {
            "name": name,
            "items": [(*key, quantity) for key, quantity in sorted(items[name].items())],
            "to_order": open_ordered[name],
            "to_deliver": open_delivered[name],
        }
        for name in sorted(items)
    ]


def _xlsx(content: bytes, filename: str) -> HttpResponse:
    response = HttpResponse(content, content_type=export.CONTENT_TYPE)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


# Bestellrunde


def _round_page(
    request: HttpRequest, scope: str, department: Department | None, item: OrderRound, form: PaymentForm | None = None
) -> HttpResponse:
    orders = _orders(round=item)
    active = [order for order in orders if order.cancelled_at is None]
    unconfirmed = sum(1 for order in active if order.confirmed_at is None)
    create_url = areas.area_url(request, "shop_order_create", department)
    if form is None and unconfirmed and not item.is_open:
        form = PaymentForm(initial={"payment_info": catalog.settings_for(department).payment_info})
    return render(
        request,
        "shop/round.html",
        {
            "scope": scope,
            "department": department,
            "round": item,
            "rows": [_row(order) for order in orders],
            "partners": _partners(orders),
            "unconfirmed": unconfirmed,
            "order_count": len(active),
            "cancelled_count": len(orders) - len(active),
            "create_url": areas.with_query(create_url, f"runde={item.pk}"),
            "confirm_form": form,
            "list_url": areas.area_url(request, "shop_rounds", department),
            "manages_shop": department is None or department.is_active,
        },
    )


@login_required
@areas.area_scoped
def round_page(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    department, item = _round(request, scope, pk, orders=True)
    return _round_page(request, scope, department, item)


@login_required
@require_POST
@areas.area_scoped
def round_confirm(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    """„Alle unverändert bestätigen“ mit einem Text für alle."""
    department, item = _round(request, scope, pk, orders=True)
    form = PaymentForm(request.POST)
    if form.is_valid():
        try:
            count = services.confirm_all(item, payment_info=form.cleaned_data["payment_info"], by=request.user)
        except ValidationError as problem:
            messages.error(request, " ".join(problem.messages))
        else:
            noun = "Betrag" if count == 1 else "Beträge"
            messages.success(request, f"{count} {noun} bestätigt.")
    else:
        return _round_page(request, scope, department, item, form)
    return redirect(areas.area_url(request, "shop_round", department, item.pk))


def _mark(request: HttpRequest, department: Department | None, item: OrderRound | None) -> None:
    step = request.POST.get("step")
    if step not in ("ordered", "delivered"):
        raise Http404
    count = services.mark_partner(
        item,
        request.POST.get("partner", ""),
        "ordered" if step == "ordered" else "delivered",
        by=request.user,
        department=department,
    )
    noun = "Bestellung" if count == 1 else "Bestellungen"
    label = services.step_label(step, single=item is None)
    messages.success(request, f"{count} {noun}: „{label}“ gesetzt.")


@login_required
@require_POST
@areas.area_scoped
def round_mark(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    department, item = _round(request, scope, pk, orders=True)
    _mark(request, department, item)
    return redirect(areas.area_url(request, "shop_round", department, item.pk))


@login_required
@areas.area_scoped
def round_export(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    _, item = _round(request, scope, pk, orders=True)
    content = export.round_xlsx(item)
    export.log_round_export(item, request.user)
    return _xlsx(content, export.round_filename(item))


# Einzelbestellungen


@login_required
@areas.area_scoped
def single_orders(request: HttpRequest, scope: str) -> HttpResponse:
    """Reiter „Einzelbestellungen“: offene zuerst, abgeschlossene und stornierte darunter, seitenweise (neueste
    zuerst)."""
    department = _owner(request, scope, orders=True)
    open_orders = _orders(open_orders_q(), round__isnull=True, department=department)
    closed = Order.objects.filter(~open_orders_q(), round__isnull=True, department=department)
    done = Paginator(_with_details(closed).order_by("-created_at", "-pk"), DONE_PER_PAGE).get_page(
        request.GET.get("seite")
    )
    return _tab_page(
        request,
        "shop/single_orders.html",
        scope,
        department,
        tab="single",
        rows=[_row(order) for order in open_orders],
        done=[_row(order) for order in done.object_list],
        done_page=done,
        partners=_partners(open_orders),
    )


@login_required
@require_POST
@areas.area_scoped
def single_mark(request: HttpRequest, scope: str) -> HttpResponse:
    department = _owner(request, scope, orders=True)
    _mark(request, department, None)
    return redirect(areas.area_url(request, "shop_single_orders", department))


@login_required
@areas.area_scoped
def single_export(request: HttpRequest, scope: str) -> HttpResponse:
    department = _owner(request, scope, orders=True)
    content = export.single_orders_xlsx(department)
    export.log_single_export(department, request.user)
    return _xlsx(content, export.single_filename())


# Eine Bestellung


def _order(request: HttpRequest, scope: str, pk: int) -> tuple[Department | None, Order]:
    department = _owner(request, scope, orders=True)
    rows = Order.objects.select_related("person", "round", "department", "created_by").prefetch_related(
        "lines__product", "shipments"
    )
    return department, get_object_or_404(rows, pk=pk, department=department)


def _offered(order_round: OrderRound | None, department: Department | None) -> list[Product]:
    """Produkte für neue Positionen: die der Runde bzw. die mit Einzelbestellung, nur aktive."""
    products = Product.objects.filter(department=department, is_active=True)
    if order_round is None:
        products = products.filter(single_order_allowed=True)
    else:
        products = products.filter(rounds=order_round)
    return list(products.prefetch_related("variants"))


def _lines_form(order: Order, data: Any = None) -> LinesForm:
    """In deaktivierten Abteilungen ohne Zeilen für weitere Positionen (dort nur verringern oder entfernen)."""
    inactive = order.department is not None and not order.department.is_active
    products = [] if inactive else _offered(order.round, order.department)
    return LinesForm(data, existing=list(order.lines.all()), products=products)


def _confirm_form(order: Order) -> ConfirmForm:
    info = order.payment_info if order.confirmed_at else catalog.settings_for(order.department).payment_info
    total = order.confirmed_total if order.confirmed_at else order.estimated_total
    return ConfirmForm(initial={"total": total, "payment_info": info})


def _order_page(
    request: HttpRequest,
    scope: str,
    department: Department | None,
    order: Order,
    *,
    confirm_form: ConfirmForm | None = None,
    lines_form: LinesForm | None = None,
) -> HttpResponse:
    lines_open = lines_form is not None
    if confirm_form is None and services.can_confirm(order):
        confirm_form = _confirm_form(order)
    if lines_form is None and not order.cancelled_at:
        lines_form = _lines_form(order)
    if order.round is None:
        back = (areas.area_url(request, "shop_single_orders", department), "Einzelbestellungen")
    else:
        back = (areas.area_url(request, "shop_round", department, order.round.pk), f"Bestellrunde „{order.round}“")
    return render(
        request,
        "shop/order_manage.html",
        {
            "scope": scope,
            "department": department,
            "order": order,
            "row": _row(order),
            "shipping": sum(line.shipping_cost for line in order.lines.all()),
            "confirm_form": confirm_form,
            "lines_form": lines_form,
            "lines_open": lines_open,
            "back_url": back[0],
            "back_label": back[1],
            "can_cancel": services.can_cancel(order, request.user),
            "confirm": request.GET.get("stornieren") == "1",
        },
    )


@login_required
@areas.area_scoped
def order_manage(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    department, order = _order(request, scope, pk)
    return _order_page(request, scope, department, order)


@login_required
@require_POST
@areas.area_scoped
def order_confirm(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    department, order = _order(request, scope, pk)
    form = ConfirmForm(request.POST)
    if form.is_valid():
        try:
            change = services.confirm(order, by=request.user, **form.cleaned_data)
        except ValidationError as problem:
            messages.error(request, " ".join(problem.messages))
        else:
            if change.changed:
                messages.success(request, f"Betrag der Bestellung {order.number} bestätigt.")
        return redirect(areas.area_url(request, "shop_order_manage", department, order.pk))
    return _order_page(request, scope, department, order, confirm_form=form)


@login_required
@require_POST
@areas.area_scoped
def order_step(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    """Einen Haken setzen oder zurücknehmen; ``weiter=liste`` führt zurück zur Runde bzw. zu den
    Einzelbestellungen."""
    department, order = _order(request, scope, pk)
    step, value = request.POST.get("step", ""), request.POST.get("value") == "1"
    try:
        if step == "paid":
            services.set_paid(order, value, by=request.user)
        elif step in STEPS:
            raw = request.POST.get("shipment", "")
            shipment = next((item for item in order.shipments.all() if str(item.pk) == raw), None)
            if shipment is None:
                raise Http404
            STEPS[step](shipment, value, by=request.user)
        else:
            raise Http404
    except ValidationError as problem:
        messages.error(request, " ".join(problem.messages))
    if request.POST.get("weiter") != "liste":
        return redirect(areas.area_url(request, "shop_order_manage", department, order.pk))
    if order.round is None:
        url = areas.area_url(request, "shop_single_orders", department)
    else:
        url = areas.area_url(request, "shop_round", department, order.round.pk)
    return redirect(f"{url}#bestellung-{order.pk}")


@login_required
@require_POST
@areas.area_scoped
def order_lines(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    department, order = _order(request, scope, pk)
    if order.cancelled_at:
        messages.error(request, "Die Bestellung ist storniert.")
        return redirect(areas.area_url(request, "shop_order_manage", department, order.pk))
    form = _lines_form(order, request.POST)
    if form.is_valid():
        try:
            change = services.update_lines(order, form.lines, by=request.user)
        except ValidationError as problem:
            form.add_error(None, problem)
        else:
            if change.changed:
                again = " Bestätige den Betrag erneut, wenn er sich geändert hat." if order.confirmed_at else ""
                messages.success(request, f"Positionen der Bestellung {order.number} geändert.{again}")
            return redirect(areas.area_url(request, "shop_order_manage", department, order.pk))
    return _order_page(request, scope, department, order, lines_form=form)


@login_required
@require_POST
@areas.area_scoped
def order_manage_cancel(request: HttpRequest, scope: str, pk: int) -> HttpResponse:
    """Stornieren durch die Leitung; ohne Bestätigung (ohne JavaScript) zurück mit offener Rückfrage."""
    department, order = _order(request, scope, pk)
    url = areas.area_url(request, "shop_order_manage", department, order.pk)
    if not request.POST.get("confirmed"):
        return redirect(areas.with_query(url, "stornieren=1"))
    try:
        services.cancel_order(order, by=request.user)
    except ValidationError as problem:
        messages.error(request, " ".join(problem.messages))
    else:
        messages.success(request, f"Bestellung {order.number} storniert.")
    return redirect(url)


# Anlegen


def _pk(raw: str) -> int:
    if not raw.isdecimal():
        raise Http404
    return int(raw)


@login_required
@areas.area_scoped
def order_create(request: HttpRequest, scope: str) -> HttpResponse:
    """Bestellung für eine Person anlegen, in der Runde ``?runde=`` oder als Einzelbestellung; erst die Person wählen
    (``?person=``), dann die Positionen."""
    department = _owner(request, scope)
    item = None
    if raw := request.GET.get("runde"):
        item = get_object_or_404(OrderRound, pk=_pk(raw), department=department)
    persons = list(rights.members(department))
    person, form, existing, address_missing = None, None, None, False
    if raw := request.GET.get("person"):
        wanted = _pk(raw)
        person = next((found for found in persons if found.pk == wanted), None)
        if person is None:
            raise Http404
        if item is not None:
            existing = Order.objects.filter(round=item, person=person, cancelled_at__isnull=True).first()
        address_missing = item is None and not services.has_address(person)
        if existing is None and not address_missing:
            data = request.POST if request.method == "POST" else None
            form = OrderForm(data, products=_offered(item, department))
            if data is not None and form.is_valid():
                try:
                    order = services.create_for(person, form.lines, by=request.user, round=item)
                except ValidationError as problem:
                    form.add_error(None, problem)
                else:
                    messages.success(request, f"Bestellung {order.number} angelegt.")
                    return redirect(areas.area_url(request, "shop_order_manage", department, order.pk))
    if item is None:
        back = (areas.area_url(request, "shop_single_orders", department), "Einzelbestellungen")
    else:
        back = (areas.area_url(request, "shop_round", department, item.pk), f"Bestellrunde „{item}“")
    return render(
        request,
        "shop/order_create.html",
        {
            "scope": scope,
            "department": department,
            "round": item,
            "persons": persons,
            "person": person,
            "form": form,
            "existing": existing,
            "address_missing": address_missing,
            "notice": services.NOTICE,
            # Das Formular zur Personenwahl (GET) ersetzt die Parameter: Filter im Verein mitführen.
            "department_filter_value": (
                department.pk if department and areas.current_area(request).kind == "club" else None
            ),
            "back_url": back[0],
            "back_label": back[1],
        },
    )
