from typing import Any

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import ProtectedError
from django.http import HttpRequest

from portal.core.admin import PortalAdmin, ReadOnlyAdmin

from . import attachments, closures, registration, services, trainers
from .models import (
    CalendarFeed,
    CalendarHint,
    Closure,
    ClosurePeriod,
    Event,
    EventAttachment,
    EventFavorite,
    EventFunction,
    EventQuestion,
    EventType,
    GuestProfile,
    GuestSignupLog,
    Occurrence,
    OccurrenceTargetGroup,
    Participation,
    QuickLink,
    Schedule,
    ScheduleTrainer,
    TargetGroup,
    TargetGroupTemplate,
)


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


@admin.register(Event)
class EventAdmin(PortalAdmin):
    list_display = ("title", "department", "event_type", "guests_welcome")
    list_filter = ("department",)
    search_fields = ("title",)
    secret_fields = ("guest_token",)

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> Any:
        """Veranstalter steht fest; abgefragte Abteilungsfelder pflegt die Seite „Angaben“ (nur Felder des
        Veranstalters)."""
        fields = (*super().get_readonly_fields(request, obj), "registration_fields")
        return (*fields, "department") if obj else fields

    def save_model(self, request: HttpRequest, obj: Any, form: forms.ModelForm, change: bool) -> None:
        """Änderungen laufen über ``services.update_event`` (Protokoll, Nachrücken bei höherer Höchstzahl, Haken)."""
        old = Event.objects.filter(pk=obj.pk).first() if change else None
        super().save_model(request, obj, form, change)
        if old is not None:
            services.update_event(obj, services.event_snapshot(old), by=request.user)

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Veranstaltungen mit Anmeldungen lassen sich nicht löschen (Termine absagen)."""
        return super().has_delete_permission(request, obj) and not (obj and services.has_registrations(obj))

    def remove(self, request: HttpRequest, obj: Any) -> None:
        try:
            services.delete_event(obj, request.user)
        except ValidationError as error:  # Sammellöschung aus der Liste
            messages.error(request, " ".join(error.messages))


@admin.register(EventAttachment)
class EventAttachmentAdmin(PortalAdmin):
    """Hochladen nur im Portal (Prüfung von Endung und Größe); Löschen läuft über ``attachments.delete``."""

    list_display = ("title", "event", "filename", "public", "uploaded_at")
    list_filter = ("event__department", "public")
    search_fields = ("title", "filename", "event__title")
    list_select_related = ("event",)
    allow_add = False
    exclude = ("file",)
    readonly_fields = ("event", "filename", "size", "uploaded_by", "uploaded_at")

    def remove(self, request: HttpRequest, obj: Any) -> None:
        attachments.delete(obj, request.user)


@admin.register(Schedule)
class ScheduleAdmin(PortalAdmin):
    """Neue Zeitpläne und geänderte Zeiten im Portal anlegen, damit die Termine entstehen."""

    list_display = ("event", "weekday", "start_time", "valid_from", "valid_until")
    allow_add = False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def remove(self, request: HttpRequest, obj: Any) -> None:
        services.delete_schedule(obj, request.user)


@admin.register(Occurrence)
class OccurrenceAdmin(PortalAdmin):
    """Termine entstehen im Portal; Zeit und Absage ändern sich dort, damit Protokoll und Haken greifen."""

    allow_add = False
    service_fields = (
        "event",
        "schedule",
        "scheduled_on",
        "starts_at",
        "ends_at",
        "cancelled_at",
        "cancel_reason",
        "closure_period",
        "closure_exempt",
        "is_modified",
    )
    list_display = ("event", "starts_at", "cancelled_at", "is_modified")
    list_filter = ("event__department",)
    search_fields = ("event__title",)
    list_select_related = ("event",)

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> Any:
        fields = super().get_readonly_fields(request, obj)
        return (*fields, *self.service_fields) if obj else fields

    def remove(self, request: HttpRequest, obj: Any) -> None:
        """Löschen wie üblich; Teilnahmen eingereichter oder freigegebener Abrechnungen sind geschützt, dann eine
        Meldung statt Fehler 500 (Sicherheitsnetz)."""
        try:
            with transaction.atomic():
                super().remove(request, obj)
        except ProtectedError:
            messages.error(request, registration.OCCURRENCE_IN_USE)

    def save_model(self, request: HttpRequest, obj: Any, form: forms.ModelForm, change: bool) -> None:
        """Zählen Übungsleiter nicht mehr zur Höchstzahl, rücken Wartende nach (wie ``services.update_occurrence``)."""
        super().save_model(request, obj, form, change)
        if change and "trainers_count" in form.changed_data:
            registration.promote(obj, by=request.user)


class CriteriaAdmin(ReadOnlyAdmin):
    """Zielgruppen und Vorlagen entstehen und ändern sich im Portal (Prüfung der Felder, Protokoll); hier nur ansehen
    und löschen."""

    def remove(self, request: HttpRequest, obj: Any) -> None:
        services.delete_target_group(obj, by=request.user)


@admin.register(TargetGroup)
class TargetGroupAdmin(CriteriaAdmin):
    list_display = ("__str__", "event", "min_age", "max_age")
    list_filter = ("event__department",)
    search_fields = ("name", "event__title")
    list_select_related = ("event",)


@admin.register(OccurrenceTargetGroup)
class OccurrenceTargetGroupAdmin(CriteriaAdmin):
    list_display = ("__str__", "occurrence", "min_age", "max_age")
    list_filter = ("occurrence__event__department",)
    search_fields = ("name", "occurrence__event__title")
    list_select_related = ("occurrence__event",)


@admin.register(TargetGroupTemplate)
class TargetGroupTemplateAdmin(CriteriaAdmin):
    list_display = ("name", "department", "min_age", "max_age")
    list_filter = ("department",)
    search_fields = ("name",)


@admin.register(EventFavorite)
class EventFavoriteAdmin(PortalAdmin):
    list_display = ("person", "event", "created_at")
    list_filter = ("event__department",)
    search_fields = ("person__first_name", "person__last_name", "event__title")
    list_select_related = ("person", "event")
    raw_id_fields = ("person", "event")


@admin.register(QuickLink)
class QuickLinkAdmin(PortalAdmin):
    list_display = ("code", "event", "occurrence", "created_at")
    search_fields = ("code", "event__title", "occurrence__event__title")
    list_select_related = ("event", "occurrence__event")
    raw_id_fields = ("event", "occurrence")


@admin.register(CalendarFeed)
class CalendarFeedAdmin(ReadOnlyAdmin):
    """Abos entstehen auf der Seite „Kalender abonnieren“; hier nur ansehen und löschen (der Link gilt dann nicht
    mehr)."""

    list_display = ("person", "user", "created_at", "last_fetched_at")
    search_fields = ("person__first_name", "person__last_name", "user__email")
    list_select_related = ("person", "user")
    secret_fields = ("token",)


@admin.register(CalendarHint)
class CalendarHintAdmin(PortalAdmin):
    """Erledigter Hinweis aufs Kalender-Abo; Löschen zeigt ihn wieder."""

    list_display = ("user", "dismissed_at")
    search_fields = ("user__email",)
    list_select_related = ("user",)
    raw_id_fields = ("user",)


@admin.register(EventQuestion)
class EventQuestionAdmin(PortalAdmin):
    list_display = ("label", "event", "type", "required", "position")
    list_filter = ("event__department",)
    search_fields = ("label", "event__title")
    list_select_related = ("event",)
    raw_id_fields = ("event",)


@admin.register(GuestProfile)
class GuestProfileAdmin(PortalAdmin):
    """Gastdaten entstehen beim Eintragen eines Gastes im Portal (mit Rolle und Teilnahme); hier nur korrigieren."""

    list_display = ("person", "home_club", "consent_at", "confirmed_at", "created_at")
    search_fields = ("person__first_name", "person__last_name", "home_club")
    list_select_related = ("person",)
    raw_id_fields = ("person",)
    secret_fields = ("token",)
    allow_add = False


@admin.register(GuestSignupLog)
class GuestSignupLogAdmin(ReadOnlyAdmin):
    """Anmeldungen über den Anmeldelink je IP-Adresse (nur als Hash), für die Begrenzung; nach einem Tag gelöscht."""

    list_display = ("created_at", "ip_hash")
    date_hierarchy = "created_at"


@admin.register(Participation)
class ParticipationAdmin(ReadOnlyAdmin):
    """Teilnahmen entstehen und ändern sich im Portal (Höchstzahl, Warteliste, Protokoll); hier nur ansehen und
    löschen."""

    list_display = ("person", "occurrence", "status", "function", "off_target")
    list_filter = ("status", "occurrence__event__department")
    search_fields = ("person__first_name", "person__last_name", "occurrence__event__title")
    list_select_related = ("person", "occurrence__event", "function")

    def remove(self, request: HttpRequest, obj: Any) -> None:
        try:
            registration.delete_participation(obj, request.user)
        except ValidationError as error:  # Teilnahme einer eingereichten oder freigegebenen Abrechnung
            messages.error(request, " ".join(error.messages))


@admin.register(ScheduleTrainer)
class ScheduleTrainerAdmin(ReadOnlyAdmin):
    """Feste Einteilungen entstehen im Portal (Prüfung der Funktion, künftige Termine, Protokoll); hier nur ansehen
    und aufheben."""

    list_display = ("person", "function", "schedule")
    list_filter = ("schedule__event__department",)
    search_fields = ("person__first_name", "person__last_name", "schedule__event__title")
    list_select_related = ("person", "function", "schedule__event")

    def remove(self, request: HttpRequest, obj: Any) -> None:
        trainers.remove_schedule_trainer(obj, request.user)


@admin.register(Closure)
class ClosureAdmin(ReadOnlyAdmin):
    """Ferien und Feiertage entstehen im Portal (Abgleich mit den Terminen); hier nur ansehen und löschen."""

    list_display = ("name", "department")
    list_filter = ("department",)
    search_fields = ("name",)

    def remove(self, request: HttpRequest, obj: Any) -> None:
        closures.delete_closure(obj, request.user)


@admin.register(ClosurePeriod)
class ClosurePeriodAdmin(ReadOnlyAdmin):
    list_display = ("name", "closure", "first", "last")
    list_filter = ("closure__department",)
    search_fields = ("name", "closure__name")
    list_select_related = ("closure",)

    def remove(self, request: HttpRequest, obj: Any) -> None:
        closures.delete_periods([obj], request.user)
