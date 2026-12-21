from django.apps import AppConfig


class EventsConfig(AppConfig):
    name = "portal.events"
    label = "events"
    verbose_name = "Veranstaltungen"

    def ready(self) -> None:
        from portal.club import services as club_services

        from . import services

        club_services.register_deactivation_check(services.upcoming_blockers)
