from django.apps import AppConfig


class PrivacyConfig(AppConfig):
    """Datenschutz: Grund für die Speicherung, Vormerkung zur Löschung, Löschsperren (Etappe 5).

    ``privacy`` darf alle bestehenden Apps importieren; keine bestehende App importiert ``privacy``."""

    name = "portal.privacy"
    label = "privacy"
    verbose_name = "Datenschutz"

    def ready(self) -> None:
        from portal.core import scheduler

        from . import holds, jobs

        holds.register_hold(holds.billing_holds)
        scheduler.register_daily(jobs.daily)
