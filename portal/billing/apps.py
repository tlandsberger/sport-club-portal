from django.apps import AppConfig


class BillingConfig(AppConfig):
    name = "portal.billing"
    label = "billing"
    verbose_name = "Abrechnung"

    def ready(self) -> None:
        from portal.events import services as event_services
        from portal.events import trainers
        from portal.people import demo as demo_data

        from . import demo, rates

        trainers.register_function_check(rates.function_check)
        event_services.register_export("Stundensätze", rates.export_person)
        event_services.register_function_usage(rates.function_usage)
        demo_data.register(demo.create, phase=demo.PHASE)
