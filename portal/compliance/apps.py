from django.apps import AppConfig


class ComplianceConfig(AppConfig):
    name = "portal.compliance"
    label = "compliance"
    verbose_name = "Erklärungen und Nachweise"

    def ready(self) -> None:
        from django.db.models.signals import post_delete

        from portal.billing import services as billing
        from portal.core import areas, scheduler
        from portal.core import todo as todos
        from portal.events import guests, trainers
        from portal.events import services as event_services
        from portal.people import demo as demo_data
        from portal.people import services as people

        from . import (
            audience,
            catalog,
            consents,
            declarations,
            demo,
            hints,
            menu,
            notices,
            proofs,
            retention,
            status,
            todo,
            views,
        )
        from .models import Kind, Proof

        areas.register_menu(menu.area_items)
        todos.register(todo.records)
        todos.register(todo.reviews)

        catalog.register_usage(declarations.answered_versions)
        catalog.register_usage(proofs.answered_versions)
        catalog.register_usage(consents.answered_versions)
        status.register_answers(Kind.DECLARATION, declarations.answers)
        status.register_answers(Kind.PROOF, proofs.answers)
        status.register_answers(Kind.CONSENT, consents.answers)
        post_delete.connect(proofs.remove_file, sender=Proof)
        scheduler.register_daily(audience.record_activity)
        # Nach ``record_activity``: der Löschjob braucht den heute festgehaltenen letzten Tag.
        scheduler.register_daily(retention.daily)
        scheduler.register_periodic(notices.daily)
        scheduler.register_periodic(notices.weekly)
        scheduler.register_periodic(notices.coming_of_age)
        people.register_my_data_section(views.my_data_section)
        guests.register_guest_page_section(views.guest_section, views.guest_handle)
        trainers.register_assign_hint(hints.assign_hint, hints.assign_hints)
        billing.register_submit_hint(hints.missing)
        demo_data.register(demo.create, phase=demo.PHASE)

        def export(person: object) -> dict[str, object]:
            given = declarations.export_person(person)
            submitted = proofs.export_person(person)
            consented = consents.export_person(person)
            return (
                audience.export_person(person)
                | ({"Erklärungen": given} if given else {})
                | ({"Nachweise": submitted} if submitted else {})
                | ({"Einwilligungen": consented} if consented else {})
            )

        event_services.register_export("Erklärungen, Nachweise und Einwilligungen", export)
