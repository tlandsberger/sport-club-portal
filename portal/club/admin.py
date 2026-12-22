from typing import Any

from django import forms
from django.contrib import admin
from django.http import HttpRequest

from portal.core.admin import PortalAdmin

from .forms import DepartmentForm
from .models import Club, Department, MailSettings, Pictogram


@admin.register(Club)
class ClubAdmin(PortalAdmin):
    """Genau ein Verein (``Club.load``): weder anlegen noch löschen."""

    list_display = ("name", "short_name")
    allow_add = False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


class DepartmentAdminForm(forms.ModelForm):
    """Deaktivieren nur, wenn auch die Seite „Abteilungen“ es erlaubt."""

    clean_is_active = DepartmentForm.clean_is_active


@admin.register(Department)
class DepartmentAdmin(PortalAdmin):
    form = DepartmentAdminForm
    list_display = ("name", "short_name", "position", "is_active")
    list_filter = ("is_active",)


@admin.register(Pictogram)
class PictogramAdmin(PortalAdmin):
    list_display = ("name", "position")


@admin.register(MailSettings)
class MailSettingsAdmin(PortalAdmin):
    """Genau eine Einstellung (``MailSettings.load``): weder anlegen noch löschen."""

    list_display = ("host", "from_address")
    secret_fields = ("password_encrypted",)
    allow_add = False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False
