"""Technische Verwaltung der Mitgliedschaft: nur ansehen. Einstellungen, Kündigungsregeln, Tarife und Austritte
ändern nur Vereinsleiter im Portal (``config``, ``tariffs``, ``resignation``); Vereinsadministratoren haben Zugang
zur technischen Verwaltung und dürfen das nicht (wie ``billing``). Bankdaten der Mitgliedsanträge und Mandate nur
maskiert."""

from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from portal.core.admin import ReadOnlyAdmin, ReadOnlyInline

from . import mandates, services
from .models import (
    Mandate,
    MandateNumber,
    MembershipRequest,
    MembershipSettings,
    NoticeRule,
    RequestItem,
    Resignation,
    Tariff,
    TariffAssignment,
)


class _NoDelete(ReadOnlyAdmin):
    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(MembershipSettings)
class MembershipSettingsAdmin(_NoDelete):
    list_display = ("accepting", "creditor_id", "age_mode")


@admin.register(NoticeRule)
class NoticeRuleAdmin(_NoDelete):
    list_display = ("__str__", "months", "period")


@admin.register(Tariff)
class TariffAdmin(_NoDelete):
    list_display = ("name", "department", "amount", "interval", "min_age", "max_age", "is_active")
    list_filter = ("department", "is_active", "interval")
    search_fields = ("name",)


@admin.register(Resignation)
class ResignationAdmin(_NoDelete):
    list_display = ("person", "department", "received_on", "left_on", "by_head", "acknowledged_at", "withdrawn_at")
    list_filter = ("department", "by_head")
    search_fields = ("person__first_name", "person__last_name")


class RequestItemInline(ReadOnlyInline):
    model = RequestItem
    fields = ("department", "tariff", "decision", "joined_on", "reason")


@admin.register(MembershipRequest)
class MembershipRequestAdmin(_NoDelete):
    list_display = ("__str__", "status", "created_at", "confirmed_at", "decided_at")
    list_filter = ("status",)
    list_select_related = ("person",)
    secret_fields = ("account_holder_encrypted", "iban_encrypted", "confirm_token")
    readonly_fields = ("iban_masked",)
    exclude = ("ip_hash",)
    inlines = [RequestItemInline]

    @admin.display(description="IBAN")
    def iban_masked(self, obj: MembershipRequest) -> str:
        return services.masked_iban(obj)


@admin.register(RequestItem)
class RequestItemAdmin(_NoDelete):
    list_display = ("request", "department", "tariff", "decision", "joined_on")
    list_filter = ("decision", "department")


@admin.register(TariffAssignment)
class TariffAssignmentAdmin(_NoDelete):
    list_display = ("person", "department", "tariff", "since")
    list_filter = ("department",)
    list_select_related = ("person", "department", "tariff")
    search_fields = ("person__first_name", "person__last_name")


@admin.register(Mandate)
class MandateAdmin(_NoDelete):
    list_display = ("reference", "person", "kind", "granted_on", "ended_on")
    list_filter = ("kind",)
    list_select_related = ("person",)
    search_fields = ("reference", "person__first_name", "person__last_name")
    secret_fields = ("holder_encrypted", "iban_encrypted")
    readonly_fields = ("iban_masked",)

    @admin.display(description="IBAN")
    def iban_masked(self, obj: Mandate) -> str:
        return mandates.masked(obj)


@admin.register(MandateNumber)
class MandateNumberAdmin(_NoDelete):
    list_display = ("year", "last")
