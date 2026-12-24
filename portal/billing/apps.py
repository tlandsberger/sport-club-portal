from django.apps import AppConfig


class BillingConfig(AppConfig):
    name = "portal.billing"
    label = "billing"
    verbose_name = "Abrechnung"

    def ready(self) -> None:
        from portal.club import services as club_services
        from portal.core import areas
        from portal.core import todo as todos
        from portal.events import guests, locks, trainers
        from portal.events import services as event_services
        from portal.people import demo as demo_data

        from . import demo, menu, notices, rates, services, todo

        areas.register_menu(menu.area_items)
        for source in (todo.hours, todo.submissions, todo.approvals):
            todos.register(source)

        trainers.register_function_check(rates.function_check, rates.function_check_batch)
        locks.register_lock(services.lock_reason, services.lock_reasons)
        event_services.register_export("Stundensätze", rates.export_person)
        event_services.register_export("Abrechnungen", services.export_person)
        event_services.register_participation_reference(services.participations_referenced)
        guests.register_binding(services.bound_persons)
        guests.register_binding(rates.bound_persons)
        event_services.register_function_usage(rates.function_usage)
        demo_data.register(demo.create, phase=demo.PHASE)
        demo_data.register(demo.create_claims, phase=demo.CLAIMS_PHASE)
        club_services.register_club_warning(services.undecidable_warnings)
        notices.register_jobs()
