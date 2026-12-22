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
from .models import (
    ClubMembership,
    DepartmentMembership,
    DepartmentProfile,
    FieldDefinition,
    FieldOption,
    Person,
    Representation,
    RoleAssignment,
    RoleKind,
)


def _accounts() -> Any:
    # ``portal.accounts`` hängt von ``portal.people`` ab, deshalb erst zur Laufzeit importieren.
    from portal.accounts import services as accounts

    return accounts


def is_last_admin(person: Person) -> bool:
    return bool(_accounts().is_last_admin(person))


def removes_last_admins(person_ids: set[int]) -> bool:
    return bool(_accounts().removes_last_admins(person_ids))


def last_admin_message(person: Any) -> str:
    return str(_accounts().LAST_ADMIN_MESSAGE.format(person=person))


def last_admins_message() -> str:
    return str(_accounts().LAST_ADMINS_MESSAGE)


@admin.register(Person)
class PersonAdmin(PortalAdmin):
    """Löschen nimmt die Einträge im Änderungsprotokoll über die Person und ihren Benutzer mit. Der letzte aktive
    Vereinsadministrator lässt sich nicht löschen (auch nicht in der Sammelaktion)."""

    list_display = ("last_name", "first_name", "birth_date", "city")
    search_fields = ("first_name", "last_name", "email")

    # Ersetzt Djangos Sammellöschen (gleicher Name, die Bestätigungsseite schickt ``action=delete_selected``).
    actions = ["delete_selected"]

    @admin.action(permissions=["delete"], description=django_delete_selected.short_description)  # type: ignore[attr-defined]
    def delete_selected(self, request: HttpRequest, queryset: Any) -> Any:
        """Sammellöschen von Django, aber nie alle verbleibenden Vereinsadministratoren auf einmal."""
        if removes_last_admins(set(queryset.values_list("pk", flat=True))):
            self.message_user(request, last_admins_message(), messages.ERROR)
            return None
        return django_delete_selected(self, request, queryset)

    def delete_queryset(self, request: HttpRequest, queryset: Any) -> None:
        # Sicherheitsnetz, falls die Prüfung der Aktion umgangen wird: Transaktion zurückrollen, Meldung statt
        # Fehler 500
        try:
            super().delete_queryset(request, queryset)
        except PermissionError as error:
            self.message_user(request, str(error), messages.ERROR)

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        if obj is not None and is_last_admin(obj):
            return False
        return super().has_delete_permission(request, obj)

    def delete_view(self, request: HttpRequest, object_id: str, extra_context: Any = None) -> HttpResponse:
        person = Person.objects.filter(pk=object_id).first() if str(object_id).isdigit() else None
        if person is not None and is_last_admin(person):
            self.message_user(request, last_admin_message(person), messages.ERROR)
            return HttpResponseRedirect(reverse("admin:people_person_change", args=[person.pk]))
        try:
            return super().delete_view(request, object_id, extra_context)
        except PermissionError as error:
            self.message_user(request, str(error), messages.ERROR)
            return HttpResponseRedirect(reverse("admin:people_person_change", args=[object_id]))

    def remove(self, request: HttpRequest, obj: Any) -> None:
        # Aufrufer (delete_model, delete_queryset) laufen in einer Transaktion.
        from portal.accounts.services import user_of

        if is_last_admin(obj):
            raise PermissionError(last_admin_message(obj))
        name, person_id = str(obj), obj.pk
        user = user_of(obj)
        audit.forget_person(person_id)
        if user is not None:
            audit.forget_user(user.pk)
        obj.delete()
        audit.log(Area.ADMIN, "admin_delete", f"Person „{name}“ gelöscht", actor=request.user, person_id=person_id)


@admin.register(ClubMembership)
class ClubMembershipAdmin(PortalAdmin):
    list_display = ("person", "member_number", "joined_on", "left_on")
    search_fields = ("person__first_name", "person__last_name", "member_number")


@admin.register(DepartmentMembership)
class DepartmentMembershipAdmin(PortalAdmin):
    list_display = ("person", "department", "joined_on", "left_on")
    list_filter = ("department",)


class RoleAssignmentForm(ModelForm):
    """Die Rolle Vereinsadministrator des letzten aktiven Vereinsadministrators lässt sich weder einer anderen
    Person geben noch in eine andere Rolle ändern. Die Rolle Gast entsteht nur beim Eintragen eines Gastes im Portal
    und bleibt unverändert bei ihrer Person und ihrem Veranstalter."""

    class Meta:
        model = RoleAssignment
        fields = ("person", "kind", "department", "allows_self_approval")

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        old = RoleAssignment.objects.filter(pk=self.instance.pk).select_related("person").first()
        if data.get("kind") == RoleKind.GUEST and (old is None or old.kind != RoleKind.GUEST):
            raise ValidationError({"kind": "Die Rolle Gast entsteht nur beim Eintragen eines Gastes."})
        if (
            old is not None
            and old.kind == RoleKind.GUEST
            and (
                data.get("kind") != RoleKind.GUEST
                or data.get("person") != old.person
                or data.get("department") != old.department
            )
        ):
            raise ValidationError("Die Rolle Gast lässt sich weder ändern noch anders zuordnen.")
        if old is not None and old.kind == RoleKind.CLUB_ADMIN:
            moved = data.get("kind") != RoleKind.CLUB_ADMIN or data.get("person") != old.person
            if moved and is_last_admin(old.person):
                raise ValidationError(last_admin_message(old.person))
        return data


@admin.register(RoleAssignment)
class RoleAssignmentAdmin(PortalAdmin):
    """Nach jedem Anlegen, Ändern und Löschen folgt der Zugang zur technischen Verwaltung der Rolle
    Vereinsadministrator (``services.sync_staff``), bei geänderter Person für die alte und die neue. Die Rolle des
    letzten aktiven Vereinsadministrators lässt sich weder löschen noch ändern."""

    form = RoleAssignmentForm
    list_display = ("person", "kind", "department", "allows_self_approval")
    list_filter = ("kind", "department")
    actions = ["delete_selected"]

    @staticmethod
    def _removes_last_admin(assignments: Any) -> bool:
        ids = set(assignments.filter(kind=RoleKind.CLUB_ADMIN).values_list("person_id", flat=True))
        return removes_last_admins(ids)

    @admin.action(permissions=["delete"], description=django_delete_selected.short_description)  # type: ignore[attr-defined]
    def delete_selected(self, request: HttpRequest, queryset: Any) -> Any:
        if self._removes_last_admin(queryset):
            self.message_user(request, last_admins_message(), messages.ERROR)
            return None
        return django_delete_selected(self, request, queryset)

    def delete_queryset(self, request: HttpRequest, queryset: Any) -> None:
        try:
            super().delete_queryset(request, queryset)
        except PermissionError as error:
            self.message_user(request, str(error), messages.ERROR)

    def delete_view(self, request: HttpRequest, object_id: str, extra_context: Any = None) -> HttpResponse:
        role = RoleAssignment.objects.filter(pk=object_id).first() if str(object_id).isdigit() else None
        if role is not None and self._removes_last_admin(RoleAssignment.objects.filter(pk=role.pk)):
            self.message_user(request, last_admin_message(role.person), messages.ERROR)
            return HttpResponseRedirect(reverse("admin:people_roleassignment_change", args=[role.pk]))
        try:
            return super().delete_view(request, object_id, extra_context)
        except PermissionError as error:
            # Zwischen Prüfung und Löschen wurde sie doch die letzte: zurückgerollt, Meldung statt Fehler 500
            self.message_user(request, str(error), messages.ERROR)
            return HttpResponseRedirect(reverse("admin:people_roleassignment_change", args=[object_id]))

    def save_model(self, request: HttpRequest, obj: Any, form: ModelForm, change: bool) -> None:
        old_person_id = RoleAssignment.objects.filter(pk=obj.pk).values_list("person_id", flat=True).first()
        super().save_model(request, obj, form, change)
        services.sync_staff(obj.person)
        if old_person_id is not None and old_person_id != obj.person_id:
            services.sync_staff(Person.objects.get(pk=old_person_id))

    def remove(self, request: HttpRequest, obj: Any) -> None:
        # Sicherheitsnetz, falls die Prüfung der Aktion umgangen wird (läuft in einer Transaktion)
        if obj.kind == RoleKind.CLUB_ADMIN and is_last_admin(obj.person):
            raise PermissionError(last_admin_message(obj.person))
        person = obj.person
        super().remove(request, obj)
        services.sync_staff(person)


@admin.register(Representation)
class RepresentationAdmin(PortalAdmin):
    list_display = ("representative", "represented")


class FieldOptionInline(admin.TabularInline):
    model = FieldOption
    extra = 0


@admin.register(FieldDefinition)
class FieldDefinitionAdmin(PortalAdmin):
    list_display = ("label", "department", "type", "required", "self_editable", "is_active")
    list_filter = ("department", "type", "is_active")
    inlines = [FieldOptionInline]


@admin.register(DepartmentProfile)
class DepartmentProfileAdmin(PortalAdmin):
    """Werte nur lesen: Änderungen laufen über ``fields.set_values`` (Prüfung und Protokoll mit lesbaren Werten)."""

    list_display = ("person", "department")
    list_filter = ("department",)
    readonly_fields = ("values",)
