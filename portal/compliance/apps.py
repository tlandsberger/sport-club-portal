from django.apps import AppConfig


class ComplianceConfig(AppConfig):
    name = "portal.compliance"
    label = "compliance"
    verbose_name = "Erklärungen und Nachweise"

    def ready(self) -> None:
        from portal.core import scheduler
        from portal.events import services as event_services

        from . import audience

        scheduler.register_daily(audience.record_activity)
        event_services.register_export("Erklärungen und Nachweise", audience.export_person)
