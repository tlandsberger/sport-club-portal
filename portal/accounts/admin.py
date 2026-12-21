from typing import Any

from django.contrib import admin, messages
from django.contrib.admin.actions import delete_selected as django_delete_selected
from django.core.exceptions import ValidationError
from django.forms import ModelForm
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.urls import reverse

from portal.core import audit
from portal.core.admin import PortalAdmin
from portal.core.models import Area

from . import services
from .models import EmailChange, Invitation, KnownDevice, SetupCode, User


class UserAdminForm(ModelForm):
    """Der letzte aktive, eingerichtete Vereinsadministrator lässt sich nicht deaktivieren."""

    class Meta:
        model = User
        # Welche Felder angeboten werden, legt ``UserAdmin`` fest; hier zählt nur die Prüfung.
        fields = ("is_active",)

    def clean_is_active(self) -> bool:
        active = bool(self.cleaned_data.get("is_active"))
        user = self.instance
        if user.pk and user.is_active and not active and services.is_last_admin(user.person):
            raise ValidationError(services.LAST_ADMIN_MESSAGE.format(person=user.person))
        return active


@admin.register(User)
class UserAdmin(PortalAdmin):
    # Benutzer entstehen nur per Einladung. Person und Zugang zur technischen Verwaltung folgen den Rollen der Person
    # (``people.services.sync_staff``) und lassen sich hier nicht ändern. Der letzte aktive Vereinsadministrator
    # lässt sich weder löschen noch deaktivieren.
    form = UserAdminForm
    allow_add = False
    list_display = ("email", "person", "is_active", "is_staff", "date_joined")
    search_fields = ("email", "person__first_name", "person__last_name")
    list_filter = ("is_active",)
    exclude = ("password", "groups", "user_permissions")
    # Die Login-Adresse ändert sich nur über die protokollierte E-Mail-Änderung (Bestätigung, Hinweis an die alte).
    readonly_fields = ("email", "person", "is_staff", "is_superuser", "last_login", "date_joined")
    actions = ["delete_selected"]

    @admin.action(permissions=["delete"], description=django_delete_selected.short_description)  # type: ignore[attr-defined]
    def delete_selected(self, request: HttpRequest, queryset: Any) -> Any:
        if services.removes_last_admins(set(queryset.values_list("person_id", flat=True))):
            self.message_user(request, services.LAST_ADMINS_MESSAGE, messages.ERROR)
            return None
        return django_delete_selected(self, request, queryset)

    def delete_queryset(self, request: HttpRequest, queryset: Any) -> None:
        try:
            super().delete_queryset(request, queryset)
        except PermissionError as error:
            self.message_user(request, str(error), messages.ERROR)

    def delete_view(self, request: HttpRequest, object_id: str, extra_context: Any = None) -> HttpResponse:
        user = User.objects.filter(pk=object_id).select_related("person").first() if str(object_id).isdigit() else None
        if user is not None and services.is_last_admin(user.person):
            self.message_user(request, services.LAST_ADMIN_MESSAGE.format(person=user.person), messages.ERROR)
            return HttpResponseRedirect(reverse("admin:accounts_user_change", args=[user.pk]))
        try:
            return super().delete_view(request, object_id, extra_context)
        except PermissionError as error:
            # Zwischen Prüfung und Löschen wurde er doch zum letzten Admin: zurückgerollt, Meldung statt Fehler 500
            self.message_user(request, str(error), messages.ERROR)
            return HttpResponseRedirect(reverse("admin:accounts_user_change", args=[object_id]))

    def remove(self, request: HttpRequest, obj: Any) -> None:
        # Nur die Rolle Benutzer endet, die Person bleibt. Einträge über den Benutzer verschwinden aus dem Protokoll.
        # Läuft in einer Transaktion (delete_model, delete_queryset).
        if services.is_last_admin(obj.person):
            raise PermissionError(services.LAST_ADMIN_MESSAGE.format(person=obj.person))
        name, person_id, user_id = str(obj), obj.person_id, obj.pk
        obj.delete()
        audit.forget_user(user_id)
        audit.log(Area.ADMIN, "admin_delete", f"Benutzer „{name}“ gelöscht", actor=request.user, person_id=person_id)


@admin.register(Invitation)
class InvitationAdmin(PortalAdmin):
    list_display = ("email", "person", "created_at", "expires_at", "accepted_at")
    search_fields = ("email", "person__first_name", "person__last_name")
    raw_id_fields = ("person", "invited_by", "user")
    secret_fields = ("token",)


@admin.register(KnownDevice)
class KnownDeviceAdmin(PortalAdmin):
    allow_add = False
    list_display = ("user", "description", "first_seen", "last_seen")
    search_fields = ("user__email", "description")
    secret_fields = ("fingerprint",)


@admin.register(EmailChange)
class EmailChangeAdmin(PortalAdmin):
    allow_add = False
    list_display = ("user", "email", "created_at", "expires_at")
    search_fields = ("user__email", "email")
    secret_fields = ("token",)


@admin.register(SetupCode)
class SetupCodeAdmin(PortalAdmin):
    """Nur zur Ansicht und zum Löschen; einen neuen Code erzeugt ``manage.py setup_code``."""

    allow_add = False
    list_display = ("created_at", "failed_attempts", "locked_until")
    readonly_fields = ("created_at", "failed_attempts", "locked_until")
    secret_fields = ("code_hash",)
