from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from portal.core.admin import PortalAdmin, ReadOnlyAdmin

from .models import PushNotificationSubscription, SentNotification, VapidKeys


@admin.register(PushNotificationSubscription)
class PushNotificationSubscriptionAdmin(PortalAdmin):
    allow_add = False
    list_display = ("user", "device", "created_at", "last_used_at")
    secret_fields = ("endpoint", "p256dh", "auth")


@admin.register(SentNotification)
class SentNotificationAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "kind", "user", "channel", "title")
    list_filter = ("kind", "channel")


@admin.register(VapidKeys)
class VapidKeysAdmin(ReadOnlyAdmin):
    """Nur ansehen: Ein gelöschtes oder geändertes Paar beendet alle Abos für Push-Benachrichtigungen."""

    list_display = ("__str__", "created_at")
    fields = ("public_key", "created_at")
    readonly_fields = ("public_key", "created_at")
    secret_fields = ("private_key",)

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False
