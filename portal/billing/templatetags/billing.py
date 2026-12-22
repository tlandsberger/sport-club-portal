"""Anzeige von Beträgen: deutsch mit Tausenderpunkt und zwei Nachkommastellen, z. B. „3.000,00 €“."""

from __future__ import annotations

from decimal import Decimal

from django import template
from django.utils.formats import number_format

register = template.Library()


@register.filter
def euro(value: Decimal | None) -> str:
    if value is None:
        return ""
    return f"{number_format(value, 2, use_l10n=True, force_grouping=True)} €"
