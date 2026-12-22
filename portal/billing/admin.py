from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from portal.core.admin import ReadOnlyAdmin

from .models import HourlyRate


@admin.register(HourlyRate)
class HourlyRateAdmin(ReadOnlyAdmin):
    """Nur lesend: Sätze pflegen nur Leiter im Portal, Administratoren nie (Spec 5.1)."""

    list_display = ("person", "function", "valid_from", "amount", "created_at")
    list_filter = ("function__department",)
    search_fields = ("person__first_name", "person__last_name", "function__name")
    readonly_fields = ("person", "function", "valid_from", "amount", "created_at", "created_by")

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False
