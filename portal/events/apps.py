from django.apps import AppConfig


class EventsConfig(AppConfig):
    name = "portal.events"
    label = "events"
    verbose_name = "Veranstaltungen"

    def ready(self) -> None:
        from django.db.models.signals import post_delete

        from portal.club import services as club_services
        from portal.core import areas, overview, scheduler
        from portal.people import demo as demo_data
        from portal.people import rights

        from . import attachments, demo, guests, menu, notices, services
        from .models import EventAttachment

        areas.register_menu(menu.area_items)
        overview.register_figures(menu.figures)

        club_services.register_deactivation_check(services.upcoming_blockers)
        notices.register_hooks()
        notices.register_actions()
        notices.register_jobs()
        demo_data.register(demo.create_catalog, phase=demo.CATALOG_PHASE)
        demo_data.register(demo.create, phase=demo.EVENTS_PHASE)
        rights.register_department_persons(guests.department_guests)
        scheduler.register_periodic(guests.cleanup_unconfirmed_job)
        scheduler.register_daily(guests.cleanup_job)
        post_delete.connect(attachments.remove_file, sender=EventAttachment)
