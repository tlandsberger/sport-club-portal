from django.apps import AppConfig


class ComplianceConfig(AppConfig):
    name = "portal.compliance"
    label = "compliance"
    verbose_name = "Erklärungen und Nachweise"

    def ready(self) -> None:
        from django.db.models.signals import post_delete

        from portal.core import scheduler
        from portal.events import services as event_services

        from . import audience, catalog, declarations, proofs, status
        from .models import Kind, Proof

        catalog.register_usage(declarations.answered_versions)
        catalog.register_usage(proofs.answered_versions)
        status.register_answers(Kind.DECLARATION, declarations.answers)
        status.register_answers(Kind.PROOF, proofs.answers)
        post_delete.connect(proofs.remove_file, sender=Proof)
        scheduler.register_daily(audience.record_activity)

        def export(person: object) -> dict[str, object]:
            given = declarations.export_person(person)
            submitted = proofs.export_person(person)
            return (
                audience.export_person(person)
                | ({"Erklärungen": given} if given else {})
                | ({"Nachweise": submitted} if submitted else {})
            )

        event_services.register_export("Erklärungen und Nachweise", export)
