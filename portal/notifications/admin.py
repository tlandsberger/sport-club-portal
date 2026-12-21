from django.contrib import admin

from portal.core.admin import PortalAdmin, ReadOnlyAdmin

from .models import PushNotificationSubscription, SentNotification


@admin.register(PushNotificationSubscription)
class PushNotificationSubscriptionAdmin(PortalAdmin):
    allow_add = False
    list_display = ("user", "device", "created_at", "last_used_at")
    secret_fields = ("endpoint", "p256dh", "auth")


@admin.register(SentNotification)
class SentNotificationAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "kind", "user", "channel", "title")
    list_filter = ("kind", "channel")
