"""Gemeinsame Basis der technischen Verwaltung (`/technik/`).

Jedes Modell des Portals ist dort erreichbar. Weil der Django-Admin an den Services vorbei speichert, protokolliert
``PortalAdmin`` jedes Anlegen, Ändern und Löschen – auch in Unterlisten – mit ``audit.log``. Geheimnisse (Tokens,
Schlüssel) lassen sich dort weder ändern noch vollständig lesen.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.contrib import admin
from django.db import models, transaction
from django.forms import BaseInlineFormSet, ModelForm
from django.http import HttpRequest

from . import audit
from .models import Area, AuditEntry

admin.site.index_title = (
    "Nur für Korrekturen: Änderungen hier umgehen Prüfungen und Benachrichtigungen des Portals. "
    "Jede Änderung wird protokolliert."
)


def mask(value: Any) -> str:
    """Geheimnis gekürzt anzeigen: genug zum Wiedererkennen, nicht genug zum Benutzen."""
    text = str(value or "")
    return f"{text[:4]}…" if len(text) >= 32 else ("…" if text else "")


def _refs(obj: models.Model, parent: models.Model | None = None) -> dict[str, Any]:
    """Bezug des Eintrags (Person, Benutzer), damit Auskunft und Löschen ihn finden. ``core`` kennt die Fach-Apps
    nicht, deshalb über den Modellnamen bzw. die üblichen Fremdschlüssel."""
    label = obj._meta.label
    if label == "people.Person":
        return {"person_id": obj.pk}
    if label == settings.AUTH_USER_MODEL:
        return {"user_id": obj.pk}
    refs = {"person_id": getattr(obj, "person_id", None), "user_id": getattr(obj, "user_id", None)}
    # Unterliste ohne eigenen Bezug (z. B. Zeile einer Abrechnung): Bezug des übergeordneten Datensatzes
    if parent is not None and not any(refs.values()):
        refs = _refs(parent)
    return refs


def _fields(obj: models.Model, names: list[str] | None = None, secret: tuple[str, ...] = ()) -> list[str]:
    """Modellfelder für den Schnappschuss: die geänderten bzw. alle bearbeitbaren, ohne Geheimnisse."""
    model_fields = {
        f.name
        for f in obj._meta.get_fields()
        if (getattr(f, "concrete", False) or f.many_to_many) and not isinstance(f, models.FileField)
    }
    model_fields -= {"id", "password", *secret}
    if names is None:
        names = [f.name for f in obj._meta.get_fields() if getattr(f, "editable", False)]
    return [name for name in names if name in model_fields]


def _fresh(obj: models.Model) -> models.Model | None:
    return type(obj)._default_manager.filter(pk=obj.pk).first() if obj.pk else None


VERBS = {"add": "angelegt", "change": "geändert", "delete": "gelöscht"}


def log_admin(
    request: HttpRequest,
    obj: models.Model,
    verb: str,
    changes: dict[str, Any] | None = None,
    parent: models.Model | None = None,
) -> AuditEntry:
    name = str(obj._meta.verbose_name)
    return audit.log(
        Area.ADMIN,
        f"admin_{verb}",
        f"{name} „{obj}“ {VERBS[verb]}",
        actor=request.user,
        changes=changes,
        **_refs(obj, parent),
    )


class PortalAdmin(admin.ModelAdmin):
    """Basis für alle Modelle des Portals: protokolliert Änderungen, verbirgt Geheimnisse.

    ``secret_fields`` werden nicht im Formular angeboten, sondern nur gekürzt angezeigt und nie protokolliert.
    """

    secret_fields: tuple[str, ...] = ()
    # False, wo ein Datensatz nur im Portal sinnvoll entsteht (Geheimnis, Einwilligung, Gerät des Benutzers)
    allow_add = True

    def has_add_permission(self, request: HttpRequest) -> bool:
        return self.allow_add and super().has_add_permission(request)

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        for name in cls.secret_fields:
            setattr(cls, f"{name}_masked", cls._masked_display(name))

    @staticmethod
    def _masked_display(name: str) -> Any:
        @admin.display(description=f"{name} (gekürzt)")
        def display(self: PortalAdmin, obj: models.Model) -> str:
            return mask(getattr(obj, name, ""))

        return display

    def get_exclude(self, request: HttpRequest, obj: models.Model | None = None) -> Any:
        return (*(super().get_exclude(request, obj) or ()), *self.secret_fields)

    def get_readonly_fields(self, request: HttpRequest, obj: models.Model | None = None) -> Any:
        return (*super().get_readonly_fields(request, obj), *(f"{name}_masked" for name in self.secret_fields))

    # Protokoll

    def save_model(self, request: HttpRequest, obj: Any, form: ModelForm, change: bool) -> None:
        names = _fields(obj, list(form.changed_data) if change else None, self.secret_fields)
        old = _fresh(obj) if change else None
        request._portal_admin_before = audit.snapshot(old, names) if old else {}  # type: ignore[attr-defined]
        super().save_model(request, obj, form, change)

    def save_related(self, request: HttpRequest, form: ModelForm, formsets: Any, change: bool) -> None:
        obj = form.instance
        before = getattr(request, "_portal_admin_before", {})
        names = _fields(obj, list(form.changed_data) if change else None, self.secret_fields)
        # erst die m:n-Felder speichern, dann den Hauptdatensatz protokollieren, danach die Unterlisten
        form.save_m2m()
        changes = audit.diff(before, audit.snapshot(obj, names), audit.labels_for(type(obj), names))
        if not change or changes:
            log_admin(request, obj, "change" if change else "add", changes)
        for formset in formsets:
            self.save_formset(request, form, formset, change=change)

    def save_formset(self, request: HttpRequest, form: ModelForm, formset: BaseInlineFormSet, change: bool) -> None:
        before: dict[int, dict[str, Any]] = {}
        for inline_form in formset.initial_forms:
            obj = inline_form.instance
            if obj.pk and inline_form.has_changed():
                old = _fresh(obj)
                if old is not None:
                    before[obj.pk] = audit.snapshot(old, _fields(obj, list(inline_form.changed_data)))
        deleted = [f.instance for f in formset.deleted_forms if f.instance.pk]
        parent = form.instance
        for obj in deleted:
            log_admin(request, obj, "delete", parent=parent)
        super().save_formset(request, form, formset, change)
        for obj in formset.new_objects:
            names = _fields(obj)
            changes = audit.diff({}, audit.snapshot(obj, names), audit.labels_for(type(obj), names))
            log_admin(request, obj, "add", changes, parent=parent)
        for obj, changed in formset.changed_objects:
            names = _fields(obj, list(changed))
            changes = audit.diff(before.get(obj.pk, {}), audit.snapshot(obj, names), audit.labels_for(type(obj), names))
            if changes:
                log_admin(request, obj, "change", changes, parent=parent)

    def remove(self, request: HttpRequest, obj: Any) -> None:
        """Einen Datensatz löschen und protokollieren. Personen und Benutzer überschreiben das und nehmen dabei ihre
        Einträge im Änderungsprotokoll mit (``audit.forget_person`` bzw. ``audit.forget_user``); die Person
        verweigert außerdem das Löschen des letzten aktiven Vereinsadministrators. Läuft in einer Transaktion."""
        log_admin(request, obj, "delete")
        obj.delete()

    def delete_model(self, request: HttpRequest, obj: Any) -> None:
        with transaction.atomic():
            self.remove(request, obj)

    def delete_queryset(self, request: HttpRequest, queryset: Any) -> None:
        with transaction.atomic():
            for obj in queryset:
                self.remove(request, obj)


class ReadOnlyAdmin(PortalAdmin):
    """Nur ansehen (und löschen, protokolliert): Protokolle, versendete Benachrichtigungen, Gespräche."""

    allow_add = False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


class ReadOnlyInline(admin.TabularInline):
    extra = 0
    can_delete = False

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(AuditEntry)
# Bewusst kein PortalAdmin: Das Protokoll protokolliert sich nicht selbst und ist nur lesbar.
class AuditEntryAdmin(admin.ModelAdmin):
    """Das Protokoll selbst: nur lesen, auch nicht löschen (das macht nach einem Jahr ``audit.cleanup``)."""

    actions = None

    list_display = ("at", "actor_name", "area", "action", "summary")
    list_filter = ("area",)
    search_fields = ("summary", "actor_name")
    readonly_fields = [field.name for field in AuditEntry._meta.fields]

    def has_add_permission(self, request: object) -> bool:
        return False

    def has_change_permission(self, request: object, obj: object = None) -> bool:
        return False

    def has_delete_permission(self, request: object, obj: object = None) -> bool:
        return False
