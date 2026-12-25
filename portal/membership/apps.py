from django.apps import AppConfig


class MembershipConfig(AppConfig):
    name = "portal.membership"
    label = "membership"
    verbose_name = "Mitgliedschaft"

    def ready(self) -> None:
        from portal.core import areas, scheduler
        from portal.core import todo as todos
        from portal.people import demo as demo_data
        from portal.people import services as people

        from . import demo, mandates, menu, person_views, retention, services, signals, sync, todo

        areas.register_menu(menu.area_items)
        todos.register(todo.requests)
        todos.register(todo.resignations)
        todos.register(todo.tariff_review)
        todos.register(todo.new_bank_accounts)
        scheduler.register_daily(mandates.end_for_left_members_job)
        scheduler.register_daily(retention.daily_job)
        scheduler.register_daily(services.end_guests_of_new_members_job)
        scheduler.register_periodic(services.expire_form_states_job)
        people.register_membership_change(sync.on_membership_change)
        people.register_person_section(person_views.person_section)
        people.register_my_data_section(person_views.my_data_section)
        signals.resignation_declared.connect(mandates.on_declared, dispatch_uid="membership_mandate_declared")
        signals.resignation_date_changed.connect(mandates.on_date_changed, dispatch_uid="membership_mandate_date")
        signals.resignation_withdrawn.connect(mandates.on_withdrawn, dispatch_uid="membership_mandate_withdrawn")
        demo_data.register(demo.create, phase=demo.PHASE)
