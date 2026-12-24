from django.apps import AppConfig


class PrivacyConfig(AppConfig):
    """Datenschutz: Grund für die Speicherung, Vormerkung zur Löschung, Löschsperren (Etappe 5).

    ``privacy`` darf alle bestehenden Apps importieren; keine bestehende App importiert ``privacy``."""

    name = "portal.privacy"
    label = "privacy"
    verbose_name = "Datenschutz"

    def ready(self) -> None:
        from portal.core import overview, scheduler
        from portal.core import todo as todos
        from portal.people import demo as demo_data
        from portal.people import services as people

        from . import demo, display, holds, jobs, majority, todo, views

        demo_data.register(demo.create, phase=demo.PHASE)
        holds.register_hold(holds.billing_holds)
        holds.register_hold(holds.shop_holds)
        holds.register_hold(holds.mandate_holds)
        todos.register(todo.deletions)
        overview.register_figures(todo.figures)
        scheduler.register_daily(jobs.daily)
        scheduler.register_periodic(majority.announce_job)
        people.register_person_notes(display.notes)
        people.register_person_actions(display.actions)
        people.register_my_data_section(views.my_data_section)
        people.register_person_filter(display.FILTER_KEY, display.FILTER_LABEL, display.scheduled)
