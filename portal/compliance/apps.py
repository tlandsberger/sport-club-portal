from django.apps import AppConfig


class ComplianceConfig(AppConfig):
    name = "portal.compliance"
    label = "compliance"
    verbose_name = "Erklärungen und Nachweise"

    def ready(self) -> None:
        from portal.core import scheduler
        from portal.events import services as event_services

        from . import audience, catalog, declarations, status
        from .models import Kind

        catalog.register_usage(declarations.answered_versions)
        status.register_answers(Kind.DECLARATION, declarations.answers)
        scheduler.register_daily(audience.record_activity)

        def export(person: object) -> dict[str, object]:
            given = declarations.export_person(person)
            return audience.export_person(person) | ({"Erklärungen": given} if given else {})

        event_services.register_export("Erklärungen und Nachweise", export)
