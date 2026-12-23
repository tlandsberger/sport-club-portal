from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from portal.core.admin import ReadOnlyAdmin

from .models import DeletionSchedule, UndatedCarry


@admin.register(DeletionSchedule)
class DeletionScheduleAdmin(ReadOnlyAdmin):
    """Nur lesend: Vormerkungen entstehen und verschwinden nur über ``lifecycle.refresh``."""

    list_display = ("person", "unbound_since", "due_on", "notice_sent_at", "created_at")
    search_fields = ("person__first_name", "person__last_name")
    readonly_fields = ("person", "unbound_since", "due_on", "notice_sent_at", "created_at")

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(UndatedCarry)
class UndatedCarryAdmin(ReadOnlyAdmin):
    """Nur lesend: den Tag setzt nur ``lifecycle.refresh``."""

    list_display = ("person", "last_on")
    search_fields = ("person__first_name", "person__last_name")
    readonly_fields = ("person", "last_on")

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False
