from django.apps import AppConfig


class PeopleConfig(AppConfig):
    name = "portal.people"
    label = "people"
    verbose_name = "Personen"

    def ready(self) -> None:
        from portal.core import scheduler

        from . import csv_import, services

        scheduler.register_daily(services.remove_roles_after_leaving_job)
        scheduler.register_daily(csv_import.cleanup_uploads_job)
