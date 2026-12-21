from typing import Any

from django import forms
from django.contrib import admin, messages
from django.http import HttpRequest

from portal.core.admin import PortalAdmin

from . import services
from .models import EventFunction, EventType


class CatalogAdmin(PortalAdmin):
    """Verwendete Einträge lassen sich auch hier nicht löschen, nur deaktivieren."""

    list_display: tuple[str, ...] = ("name", "department", "position", "is_active")
    list_filter = ("department", "is_active")
    search_fields = ("name",)

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> Any:
        """Der Veranstalter eines Eintrags steht nach dem Anlegen fest."""
        fields = super().get_readonly_fields(request, obj)
        return (*fields, "department") if obj else fields

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return super().has_delete_permission(request, obj) and not (obj and services.usage(obj))

    def remove(self, request: HttpRequest, obj: Any) -> None:
        if services.usage(obj):
            messages.error(request, f"„{obj}“ wird verwendet und wurde nicht gelöscht.")
            return
        super().remove(request, obj)


class EventFunctionAdminForm(forms.ModelForm):
    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        # Beim Ändern ist ``department`` schreibgeschützt, dann gilt der Veranstalter der Instanz.
        department = cleaned.get("department", self.instance.department)
        if any(item.department != department for item in cleaned.get("event_types") or []):
            self.add_error("event_types", "Nur Arten desselben Veranstalters.")
        return cleaned


@admin.register(EventType)
class EventTypeAdmin(CatalogAdmin):
    pass


@admin.register(EventFunction)
class EventFunctionAdmin(CatalogAdmin):
    form = EventFunctionAdminForm
    list_display = ("name", "department", "position", "is_billable", "is_active")
