from django.apps import AppConfig


class ClubConfig(AppConfig):
    name = "portal.club"
    label = "club"
    verbose_name = "Verein und Abteilungen"

    def ready(self) -> None:
        from portal.core import areas

        from . import menu

        areas.register_menu(menu.area_items)
