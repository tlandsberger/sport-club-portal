from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any, cast

from django import forms
from django.db.models import Q
from django.utils import timezone

from . import images
from .models import OrderLine, OrderRound, Product, ShopSettings, Variant
from .services import MAX_TOTAL, NOTE_LENGTH, KeptLine, LineInput

# Beträge als Text mit deutscher Formatierung (``localize``): zeigt 77,00 und nimmt „77,00“ wie „77.00“ an.
AMOUNT_ATTRS = {"inputmode": "decimal", "autocomplete": "off"}


class ProductForm(forms.ModelForm):
    """Produkt; das Bild prüft ``images.check``, gespeichert wird über ``catalog.save_product``."""

    layout = (("price", "partner"), ("shipping_cost", "note_label"))

    upload = forms.FileField(
        label="Bild (JPG, PNG oder WebP, höchstens 5 MB)",
        required=False,
        widget=forms.FileInput(attrs={"accept": ",".join(sorted(images.ALLOWED))}),
    )
    remove_image = forms.BooleanField(label="Bild entfernen", required=False)

    class Meta:
        model = Product
        fields = (
            "name",
            "description",
            "price",
            "partner",
            "single_order_allowed",
            "shipping_cost",
            "note_label",
            "is_active",
        )
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            "price": forms.TextInput(attrs=AMOUNT_ATTRS),
            "shipping_cost": forms.TextInput(attrs=AMOUNT_ATTRS),
        }
        localized_fields = ("price", "shipping_cost")
        labels = {"price": "Preis in €", "shipping_cost": "Versandkosten bei Einzelbestellung in €"}
        help_texts = {
            "partner": "Bei wem bestellt wird, z. B. der Name des Händlers.",
            "single_order_allowed": "Sonst nur in einer Bestellrunde (Sammelbestellung).",
            "shipping_cost": "Einmal je Produkt in einer Einzelbestellung. Leer oder 0 = trägt der Verein.",
            "note_label": "Erlaubt einen Freitext bei der Bestellung, z. B. „Namensdruck“. Leer = kein Freitext.",
            "is_active": "Nur aktive Produkte lassen sich bestellen; bestehende Bestellungen bleiben.",
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if not self.instance.image:
            del self.fields["remove_image"]

    def clean_upload(self) -> Any:
        upload = self.cleaned_data.get("upload")
        if upload:
            images.check(upload)
        return upload or None


class VariantForm(forms.Form):
    """Eine Zeile der Varianten; leere Zeilen zählen nicht."""

    id = forms.IntegerField(required=False, widget=forms.HiddenInput)
    name = forms.CharField(label="Variante", max_length=60, required=False)
    price = forms.DecimalField(
        label="Eigener Preis in €",
        max_digits=8,
        decimal_places=2,
        min_value=Decimal("0"),
        required=False,
        localize=True,
        widget=forms.TextInput(attrs=AMOUNT_ATTRS),
    )


class BaseVariantFormSet(forms.BaseFormSet):
    def __init__(self, *args: Any, product: Product, **kwargs: Any) -> None:
        self.product = product
        super().__init__(*args, **kwargs)

    def clean(self) -> None:
        if any(self.errors):
            return
        names = [
            form.cleaned_data["name"].strip()
            for form in self.forms
            if form.cleaned_data.get("name", "").strip() and not form.cleaned_data.get("DELETE")
        ]
        if len({name.casefold() for name in names}) != len(names):
            raise forms.ValidationError("Jede Variante darf nur einmal vorkommen.")
        for form in self.forms:
            data = form.cleaned_data
            if data.get("price") is not None and not data.get("name", "").strip():
                form.add_error("name", "Gib der Variante einen Namen.")

    def variants(self) -> list[Variant]:
        """Varianten in der Reihenfolge der Zeilen: vorhandene (per ID des Produkts) geändert, neue ungespeichert."""
        existing = {variant.pk: variant for variant in self.product.variants.all()} if self.product.pk else {}
        found: list[Variant] = []
        for form in self.forms:
            data = form.cleaned_data
            name = data.get("name", "").strip()
            if not name or data.get("DELETE"):
                continue
            variant = existing.get(data.get("id") or 0) or Variant(product=self.product)
            variant.name = name
            variant.price = data.get("price")
            found.append(variant)
        return found


VariantFormSet = forms.formset_factory(VariantForm, formset=BaseVariantFormSet, extra=3, can_delete=True)


def variant_formset(product: Product, data: Any = None) -> BaseVariantFormSet:
    initial = (
        [{"id": item.pk, "name": item.name, "price": item.price} for item in product.variants.all()]
        if product.pk
        else []
    )
    formset = VariantFormSet(data, initial=initial, prefix="varianten", product=product)  # type: ignore[call-arg]
    return cast(BaseVariantFormSet, formset)


class SettingsForm(forms.ModelForm):
    class Meta:
        model = ShopSettings
        fields = ("payment_info",)
        widgets = {"payment_info": forms.Textarea(attrs={"rows": 6})}


DATETIME_WIDGET = forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")


class RoundForm(forms.ModelForm):
    """Bestellrunde; gespeichert wird über ``catalog.save_round``. Bei geschlossenen Runden sind Frist und Auswahl
    gesperrt."""

    products = forms.ModelMultipleChoiceField(
        label="Produkte", queryset=Product.objects.none(), widget=forms.CheckboxSelectMultiple
    )

    class Meta:
        model = OrderRound
        fields = ("name", "closes_at")
        widgets = {"closes_at": DATETIME_WIDGET}
        help_texts = {"closes_at": "Danach schließt die Runde automatisch."}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        round_: OrderRound = self.instance
        current = list(round_.products.all()) if round_.pk else []
        field = cast("forms.ModelMultipleChoiceField", self.fields["products"])
        field.queryset = Product.objects.filter(department=round_.department).filter(
            Q(is_active=True) | Q(pk__in=[product.pk for product in current])
        )
        self.initial["products"] = current
        if round_.pk and not round_.is_open:
            self.fields["closes_at"].disabled = True
            field.disabled = True


class ReopenForm(forms.Form):
    """Wieder öffnen: die bisherige Frist ist vorbelegt; Pflicht ist eine neue nur, wenn sie abgelaufen ist (das prüft
    ``catalog.reopen_round``)."""

    closes_at = forms.DateTimeField(label="Neue Frist", required=False, widget=DATETIME_WIDGET)

    def __init__(self, *args: Any, round_: OrderRound | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if round_ is None:
            return
        if round_.closes_at > timezone.now():
            self.initial["closes_at"] = round_.closes_at
        else:
            self.fields["closes_at"].required = True


ROWS = 3
MAX_ROWS = 20
MAX_QUANTITY = 99


class OrderForm(forms.Form):
    """Bestellformular ohne JavaScript: je Produkt mit Varianten oder Freitext mehrere Zeilen (Variante, Anzahl,
    Freitext), sonst eine Zeile. Zeilen ohne Anzahl und Angaben zählen nicht."""

    def __init__(
        self,
        data: Any = None,
        *,
        products: Sequence[Product],
        existing: Sequence[OrderLine] = (),
    ) -> None:
        super().__init__(data)
        self.products = list(products)
        self.blocks: list[dict[str, Any]] = []
        self._rows: list[tuple[Product, str]] = []
        for product in self.products:
            variants = {str(variant.pk): variant for variant in product.variants.all()}
            lines = [line for line in existing if line.product_id == product.pk]
            if data is not None:
                sent = [index for index in range(MAX_ROWS) if f"p{product.pk}-{index}-quantity" in data]
                count = max(sent, default=-1) + 1
            elif variants or product.note_label:
                count = max(len(lines) + 1, ROWS)
            else:
                count = max(len(lines), 1)
            rows = []
            for index in range(count):
                prefix = f"p{product.pk}-{index}"
                line = lines[index] if index < len(lines) else None
                self._add(
                    f"{prefix}-quantity",
                    forms.IntegerField(
                        label="Anzahl",
                        required=False,
                        min_value=0,
                        max_value=MAX_QUANTITY,
                        widget=forms.NumberInput(attrs={"class": "input w-24", "inputmode": "numeric"}),
                    ),
                    line.quantity if line else None,
                )
                row = {"quantity": self[f"{prefix}-quantity"], "variant": None, "note": None}
                if variants:
                    choices = [("", "–")] + [
                        (key, f"{variant.name} ({_euro(variant.effective_price)})") for key, variant in variants.items()
                    ]
                    self._add(
                        f"{prefix}-variant",
                        forms.ChoiceField(
                            label="Variante",
                            required=False,
                            choices=choices,
                            widget=forms.Select(attrs={"class": "select min-w-40"}),
                        ),
                        line.variant_id if line else None,
                    )
                    row["variant"] = self[f"{prefix}-variant"]
                if product.note_label:
                    self._add(
                        f"{prefix}-note",
                        forms.CharField(
                            label=product.note_label,
                            required=False,
                            max_length=NOTE_LENGTH,
                            widget=forms.TextInput(attrs={"class": "input"}),
                        ),
                        line.note if line else None,
                    )
                    row["note"] = self[f"{prefix}-note"]
                rows.append(row)
                self._rows.append((product, prefix))
            self.blocks.append({"product": product, "rows": rows})

    def _add(self, name: str, field: forms.Field, initial: Any) -> None:
        self.fields[name] = field
        if initial not in (None, ""):
            self.initial[name] = initial

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        known = {f"p{product.pk}-" for product in self.products}
        for key, value in self.data.items():
            ordered = key.startswith("p") and key.endswith("-quantity") and value not in ("", "0")
            if ordered and not any(key.startswith(prefix) for prefix in known):
                raise forms.ValidationError("Ein Produkt ist inzwischen nicht mehr bestellbar.")
        if self.errors:
            return data
        lines: list[LineInput] = []
        for product, prefix in self._rows:
            quantity = data.get(f"{prefix}-quantity") or 0
            chosen = data.get(f"{prefix}-variant") or ""
            note = data.get(f"{prefix}-note") or ""
            if not quantity:
                if chosen or note:
                    self.add_error(f"{prefix}-quantity", "Gib die Anzahl an.")
                continue
            item: Product | Variant = product
            if f"{prefix}-variant" in self.fields:
                if not chosen:
                    self.add_error(f"{prefix}-variant", f"Wähle eine Variante für „{product.name}“.")
                    continue
                item = next(variant for variant in product.variants.all() if str(variant.pk) == chosen)
            lines.append(LineInput(item, quantity, note))
        if not lines and not self.errors:
            raise forms.ValidationError("Wähle mindestens ein Produkt aus.")
        self.lines = lines
        return data


class PaymentForm(forms.Form):
    """Zahlungsinformationen für alle Bestellungen einer Runde."""

    payment_info = forms.CharField(
        label="Zahlungsinformationen", widget=forms.Textarea(attrs={"rows": 5, "class": "textarea w-full"})
    )


class ConfirmForm(PaymentForm):
    """Betrag und Zahlungsinformationen einer Bestellung."""

    total = forms.DecimalField(
        label="Betrag in €",
        max_digits=8,
        decimal_places=2,
        min_value=Decimal("0"),
        max_value=MAX_TOTAL,
        localize=True,
        widget=forms.TextInput(attrs={**AMOUNT_ATTRS, "class": "input"}),
    )

    field_order = ("total", "payment_info")


NEW_ROWS = 3


class LinesForm(forms.Form):
    """Positionen ändern durch die Leitung: je vorhandene Position Anzahl (0 entfernt) und Freitext, dazu Zeilen für
    weitere Positionen aus ``products``."""

    def __init__(self, data: Any = None, *, existing: Sequence[OrderLine], products: Sequence[Product]) -> None:
        super().__init__(data)
        self._existing: list[tuple[OrderLine, str]] = []
        self.rows: list[dict[str, Any]] = []
        for line in existing:
            prefix = f"l{line.pk}"
            self.fields[f"{prefix}-quantity"] = self._quantity(required=True)
            self.initial[f"{prefix}-quantity"] = line.quantity
            row = {"line": line, "quantity": self[f"{prefix}-quantity"], "note": None}
            if line.note or line.product.note_label:
                self.fields[f"{prefix}-note"] = self._note(line.product.note_label or "Freitext")
                self.initial[f"{prefix}-note"] = line.note
                row["note"] = self[f"{prefix}-note"]
            self.rows.append(row)
            self._existing.append((line, prefix))

        self._items: dict[str, Product | Variant] = {}
        choices = [("", "–")]
        for product in products:
            items: list[Product | Variant] = [*product.variants.all()]
            for item in items or [product]:
                if isinstance(item, Variant):
                    key, label, price = f"v{item.pk}", f"{product.name}, {item.name}", item.effective_price
                else:
                    key, label, price = f"p{item.pk}", product.name, item.price
                self._items[key] = item
                choices.append((key, f"{label} ({_euro(price)})"))
        # Freitext nur, wenn ein Produkt ihn hat; ohne JavaScript nennt die Beschriftung, welche.
        labelled = [product.name for product in products if product.note_label]
        self.new_rows: list[dict[str, Any]] = []
        for index in range(NEW_ROWS if self._items else 0):
            self.fields[f"n{index}-item"] = forms.ChoiceField(
                label="Produkt", required=False, choices=choices, widget=forms.Select(attrs={"class": "select"})
            )
            self.fields[f"n{index}-quantity"] = self._quantity(required=False)
            row = {name: self[f"n{index}-{name}"] for name in ("item", "quantity")}
            row["note"] = None
            if labelled:
                self.fields[f"n{index}-note"] = self._note(f"Freitext (nur {', '.join(labelled)})")
                row["note"] = self[f"n{index}-note"]
            self.new_rows.append(row)

    @staticmethod
    def _quantity(*, required: bool) -> forms.IntegerField:
        widget = forms.NumberInput(attrs={"class": "input w-24", "inputmode": "numeric"})
        return forms.IntegerField(label="Anzahl", required=required, min_value=0, max_value=MAX_QUANTITY, widget=widget)

    @staticmethod
    def _note(label: str) -> forms.CharField:
        widget = forms.TextInput(attrs={"class": "input"})
        return forms.CharField(label=label, required=False, max_length=NOTE_LENGTH, widget=widget)

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if self.errors:
            return data
        lines: list[LineInput | KeptLine] = [
            KeptLine(line, data[f"{prefix}-quantity"], data.get(f"{prefix}-note", ""))
            for line, prefix in self._existing
        ]
        for index in range(len(self.new_rows)):
            chosen, quantity = data.get(f"n{index}-item"), data.get(f"n{index}-quantity") or 0
            note = data.get(f"n{index}-note") or ""
            if chosen and note:
                item = self._items[chosen]
                product = item.product if isinstance(item, Variant) else item
                if not product.note_label:
                    self.add_error(f"n{index}-note", f"„{product.name}“ hat keinen Freitext.")
                    continue
            if chosen and quantity:
                lines.append(LineInput(self._items[chosen], quantity, note))
            elif chosen:
                self.add_error(f"n{index}-quantity", "Gib die Anzahl an.")
            elif quantity or note:
                self.add_error(f"n{index}-item", "Wähle ein Produkt.")
        self.lines = lines
        return data


def _euro(value: Decimal) -> str:
    return f"{value:.2f} €".replace(".", ",")
