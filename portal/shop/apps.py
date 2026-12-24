from django.apps import AppConfig


class ShopConfig(AppConfig):
    name = "portal.shop"
    label = "shop"
    verbose_name = "Shop"

    def ready(self) -> None:
        from django.db.models.signals import post_delete

        from portal.core import areas, overview, scheduler
        from portal.core import todo as todos
        from portal.people import demo as demo_data

        from . import catalog, demo, images, menu, todo
        from .models import Product

        areas.register_menu(menu.area_items)
        todos.register(todo.todos)
        overview.register_figures(todo.figures)
        post_delete.connect(images.remove_file, sender=Product)
        scheduler.register_periodic(catalog.close_due_rounds_job)
        demo_data.register(demo.create, phase=demo.PHASE)
