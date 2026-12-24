"""Seiten für Zielgruppen, Termin-Zielgruppen, Vorlagen und „Wer passt?“: Rechte, Speichern, Protokoll."""

from datetime import time, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from portal.core.models import Area, AuditEntry
from portal.events import schedules
from portal.events.models import Event, Occurrence, OccurrenceTargetGroup, TargetGroup, TargetGroupTemplate
from portal.people.models import DepartmentProfile, FieldDefinition, FieldOption, FieldType

pytestmark = pytest.mark.django_db


def event_of(department, title="Training"):
    return Event.objects.create(department=department, title=title)


def occurrence(event, days=7):
    day = timezone.localdate() + timedelta(days=days)
    return Occurrence.objects.create(
        event=event,
        starts_at=schedules.local_datetime(day, time(18)),
        ends_at=schedules.local_datetime(day, time(19)),
    )


def actions():
    return list(AuditEntry.objects.filter(area=Area.EVENTS).order_by("pk").values_list("action", flat=True))


# Vorlagen


def test_template_page_rights(client_for, turnen, athletics):
    template = TargetGroupTemplate.objects.create(department=turnen, name="Kinder")
    pages = [
        reverse("target_group_templates", args=[turnen.pk]),
        reverse("target_group_template_create", args=[turnen.pk]),
        reverse("target_group_template_edit", args=[turnen.pk, template.pk]),
    ]
    for page in pages:
        assert client_for("turnen_head").get(page).status_code == 403
        assert client_for("turnen_admin").get(page).status_code == 200
        # ohne Amt in Turnen: über den Verein mit Filter
        assert client_for("club_admin").get(page, follow=True).status_code == 200
        assert client_for("trainer").get(page, follow=True).status_code == 404
        assert client_for("parent").get(page).status_code == 404
    assert client_for("turnen_admin").get(reverse("target_group_templates", args=[athletics.pk])).status_code == 404
    assert client_for("club_head").get(reverse("target_group_templates", args=["verein"])).status_code == 403
    assert client_for("club_admin").get(reverse("target_group_templates", args=["verein"])).status_code == 200
    foreign = reverse("target_group_template_edit", args=[athletics.pk, template.pk])
    assert client_for("club_admin").get(foreign, follow=True).status_code == 404
    delete = reverse("target_group_template_delete", args=[turnen.pk, template.pk])
    assert client_for("turnen_head").post(delete, {"confirmed": "1"}).status_code == 403
    assert TargetGroupTemplate.objects.exists()


def test_template_create_edit_delete(client_for, turnen):
    level = FieldDefinition.objects.create(department=turnen, label="Stufe", type=FieldType.CHOICE)
    option = FieldOption.objects.create(field=level, label="A")
    client = client_for("turnen_admin")
    response = client.post(
        reverse("target_group_template_create", args=[turnen.pk]),
        {"name": "Anfänger", "description": "Für den Einstieg", "min_age": "6", f"field_{level.pk}": [option.pk]},
    )
    assert response.status_code == 302
    template = TargetGroupTemplate.objects.get()
    assert template.department == turnen and template.min_age == 6
    assert template.field_criteria == {str(level.pk): {"options": [option.pk]}}
    page = client.get(reverse("target_group_templates", args=[turnen.pk])).content.decode()
    assert "Anfänger" in page and "ab 6 Jahren" in page and "Stufe: A" in page
    edit = reverse("target_group_template_edit", args=[turnen.pk, template.pk])
    client.post(edit, {"name": "Anfänger", "min_age": "7"})
    template.refresh_from_db()
    assert template.min_age == 7 and template.field_criteria == {}
    delete = reverse("target_group_template_delete", args=[turnen.pk, template.pk])
    assert client.post(delete).url.endswith(f"?loeschen=zielgruppe-{template.pk}")
    client.post(delete, {"confirmed": "1"})
    assert not TargetGroupTemplate.objects.exists()
    assert actions() == ["target_group_template_create", "target_group_template_update", "target_group_template_delete"]


# Zielgruppen der Veranstaltung


def test_event_group_rights(client_for, turnen, athletics):
    event = event_of(turnen)
    group = TargetGroup.objects.create(event=event, name="Kinder")
    pages = [reverse("target_group_create", args=[event.pk]), reverse("target_group_edit", args=[event.pk, group.pk])]
    for page in pages:
        assert client_for("turnen_head").get(page).status_code == 200
        assert client_for("club_head").get(page).status_code == 200
        assert client_for("trainer").get(page, follow=True).status_code == 404
        assert client_for("athletics_member").get(page).status_code == 404
    club_event = event_of(None)
    assert client_for("turnen_head").get(reverse("target_group_create", args=[club_event.pk])).status_code == 403
    other = event_of(athletics)
    assert client_for("turnen_head").get(reverse("target_group_edit", args=[other.pk, group.pk])).status_code == 404
    delete = reverse("target_group_delete", args=[event.pk, group.pk])
    assert client_for("trainer").post(delete, {"confirmed": "1"}).status_code == 404
    assert TargetGroup.objects.exists()


def test_event_group_create_edit_delete(client_for, turnen, athletics):
    weight = FieldDefinition.objects.create(department=turnen, label="Gewicht", type=FieldType.NUMBER, unit="kg")
    foreign = FieldDefinition.objects.create(department=athletics, label="Weite", type=FieldType.NUMBER)
    event = event_of(turnen)
    client = client_for("turnen_head")
    response = client.post(
        reverse("target_group_create", args=[event.pk]),
        {"name": "Leicht", "genders": ["w"], f"field_{weight.pk}_max": "40", f"field_{foreign.pk}_min": "3"},
    )
    assert response.status_code == 302
    group = TargetGroup.objects.get()
    assert group.genders == ["w"]
    assert group.field_criteria == {str(weight.pk): {"min": None, "max": 40}}
    detail = client.get(reverse("event_detail", args=[event.pk])).content.decode()
    assert "Leicht" in detail and "weiblich" in detail and "Gewicht: bis 40 kg" in detail
    client.post(reverse("target_group_edit", args=[event.pk, group.pk]), {"name": "Leicht", "max_age": "12"})
    group.refresh_from_db()
    assert group.max_age == 12 and group.genders == [] and group.field_criteria == {}
    client.post(reverse("target_group_delete", args=[event.pk, group.pk]), {"confirmed": "1"})
    assert not TargetGroup.objects.exists()
    assert actions() == ["target_group_create", "target_group_update", "target_group_delete"]
    entry = AuditEntry.objects.get(action="target_group_update")
    assert entry.changes["Alter bis"] == [None, 12]
    assert entry.changes["Gewicht"] == ["bis 40 kg", None]


def test_club_event_group_departments(client_for, turnen, athletics):
    event = event_of(None)
    client = client_for("club_head")
    page = client.get(reverse("target_group_create", args=[event.pk])).content.decode()
    assert "Abteilungen" in page
    client.post(reverse("target_group_create", args=[event.pk]), {"departments": [athletics.pk]})
    assert list(TargetGroup.objects.get().departments.all()) == [athletics]


def test_save_as_template_needs_configure_right(client_for, turnen):
    event = event_of(turnen)
    group = TargetGroup.objects.create(event=event, name="Kinder", min_age=6)
    url = reverse("target_group_save_template", args=[event.pk, group.pk])
    assert client_for("turnen_head").get(url).status_code == 403
    assert client_for("trainer").get(url).status_code == 404
    head_page = client_for("turnen_head").get(reverse("event_detail", args=[event.pk])).content.decode()
    assert url not in head_page
    admin = client_for("turnen_admin")
    assert url in admin.get(reverse("event_detail", args=[event.pk])).content.decode()
    assert admin.post(url, {"name": "Kinder ab 6"}).status_code == 302
    template = TargetGroupTemplate.objects.get()
    assert template.department == turnen and template.min_age == 6


def test_apply_template(client_for, turnen, athletics):
    event = event_of(turnen)
    own = TargetGroupTemplate.objects.create(department=turnen, name="Kinder", max_age=10)
    foreign = TargetGroupTemplate.objects.create(department=athletics, name="Fremd")
    club = TargetGroupTemplate.objects.create(department=None, name="Verein")
    client = client_for("turnen_head")
    url = reverse("target_group_apply_template", args=[event.pk])
    assert "Aus Vorlage übernehmen" in client.get(reverse("event_detail", args=[event.pk])).content.decode()
    assert client.post(url, {"template": foreign.pk}).status_code == 404
    assert client.post(url, {"template": club.pk}).status_code == 404
    assert client.post(url, {"template": "x"}).status_code == 404
    assert client.get(url).status_code == 405
    assert client_for("trainer").post(url, {"template": own.pk}).status_code == 404
    assert client.post(url, {"template": own.pk}).status_code == 302
    copied = TargetGroup.objects.get()
    assert copied.event == event and copied.name == "Kinder" and copied.max_age == 10


# Termin-Zielgruppen und „Wer passt?“


def test_occurrence_customize_and_reset(client_for, turnen):
    event = event_of(turnen)
    TargetGroup.objects.create(event=event, name="Kinder", max_age=10)
    occ = occurrence(event)
    client = client_for("turnen_head")
    page = reverse("occurrence_target_groups", args=[occ.pk])
    assert "Für diesen Termin anpassen" in client.get(page).content.decode()
    assert client.get(reverse("occurrence_target_group_create", args=[occ.pk])).status_code == 404
    assert client_for("trainer").post(reverse("occurrence_target_groups_customize", args=[occ.pk])).status_code == 404
    assert client.get(reverse("occurrence_target_groups_customize", args=[occ.pk])).status_code == 405
    client.post(reverse("occurrence_target_groups_customize", args=[occ.pk]))
    occ.refresh_from_db()
    assert occ.custom_target_groups
    copy = OccurrenceTargetGroup.objects.get()
    assert "Wieder wie die Veranstaltung" in client.get(page).content.decode()
    client.post(
        reverse("occurrence_target_group_edit", args=[occ.pk, copy.pk]), {"name": "Alle ab 30", "min_age": "30"}
    )
    copy.refresh_from_db()
    assert copy.min_age == 30 and copy.max_age is None
    assert TargetGroup.objects.get().max_age == 10
    client.post(reverse("occurrence_target_group_create", args=[occ.pk]), {"name": "Zweite"})
    assert occ.target_groups.count() == 2
    client.post(reverse("occurrence_target_group_delete", args=[occ.pk, copy.pk]), {"confirmed": "1"})
    assert occ.target_groups.count() == 1
    client.post(reverse("occurrence_target_groups_reset", args=[occ.pk]))
    occ.refresh_from_db()
    assert not occ.custom_target_groups and not OccurrenceTargetGroup.objects.exists()
    assert actions() == [
        "target_groups_customize",
        "occurrence_target_group_update",
        "occurrence_target_group_create",
        "occurrence_target_group_delete",
        "target_groups_reset",
    ]


def test_occurrence_group_of_other_occurrence_is_404(client_for, turnen):
    event = event_of(turnen)
    first, second = occurrence(event), occurrence(event, days=14)
    for item in (first, second):
        item.custom_target_groups = True
        item.save()
    group = OccurrenceTargetGroup.objects.create(occurrence=second)
    assert (
        client_for("turnen_head").get(reverse("occurrence_target_group_edit", args=[first.pk, group.pk])).status_code
        == 404
    )


def test_who_fits_page(client_for, users, turnen, athletics, child):
    level = FieldDefinition.objects.create(department=turnen, label="Stufe", type=FieldType.CHOICE)
    option = FieldOption.objects.create(field=level, label="A")
    event = event_of(turnen)
    TargetGroup.objects.create(event=event, field_criteria={str(level.pk): {"options": [option.pk]}})
    occ = occurrence(event)
    DepartmentProfile.objects.update_or_create(
        person=child, department=turnen, defaults={"values": {level.key: option.pk}}
    )
    child.email = "kim@example.org"
    child.save()
    page = reverse("occurrence_target_groups", args=[occ.pk])
    assert client_for("trainer").get(page).status_code == 404
    assert client_for("athletics_member").get(page).status_code == 404
    content = client_for("turnen_head").get(page).content.decode()
    assert "Kim Beispiel" in content and "(2015)" in content
    assert "kim@example.org" not in content
    # Tom (Abteilungsleiter, Mitglied von Turnen) hat keinen Wert: vielleicht; Lea (Leichtathletik) fehlt.
    assert "Tom Muster" in content and "vielleicht" in content
    assert "Lea Muster" not in content
    detail = client_for("turnen_head").get(reverse("event_detail", args=[event.pk])).content.decode()
    assert page in detail and "Wer passt?" in detail


def test_customized_occurrence_is_kept_on_regenerate(turnen):
    from portal.events import services

    event = event_of(turnen)
    start = timezone.localdate() + timedelta(days=1)
    schedule = event.schedules.create(weekday=start.weekday(), start_time=time(18), end_time=time(19), valid_from=start)
    schedules.generate(schedule)
    first = schedule.occurrences.order_by("starts_at").first()
    services.customize_target_groups(first, by=None)
    schedule.start_time = time(17)
    schedule.save()
    kept = schedules.regenerate(schedule)
    assert [item.pk for item in kept] == [first.pk]


def test_admin_target_groups_read_only_and_delete_logged(client_for, turnen):
    event = event_of(turnen)
    group = TargetGroup.objects.create(event=event, name="Kinder")
    client = client_for("club_admin")
    assert client.get(reverse("admin:events_targetgroup_add")).status_code == 403
    assert client.get(reverse("admin:events_targetgroup_change", args=[group.pk])).status_code == 200
    assert client.get(reverse("admin:events_targetgrouptemplate_add")).status_code == 403
    client.post(reverse("admin:events_targetgroup_delete", args=[group.pk]), {"post": "yes"})
    assert not TargetGroup.objects.exists()
    assert actions() == ["target_group_delete"]


def test_who_fits_link_skips_cancelled(client_for, turnen):
    event = event_of(turnen)
    cancelled, later = occurrence(event, days=3), occurrence(event, days=10)
    cancelled.cancelled_at = timezone.now()
    cancelled.save()
    detail = client_for("turnen_head").get(reverse("event_detail", args=[event.pk])).content.decode()
    target = f"{reverse('occurrence_target_groups', args=[later.pk])}?bereich={turnen.pk}"
    link = f'href="{target}"><i class="bi bi-person-check"'
    assert link in detail
    assert (
        f'href="{reverse("occurrence_target_groups", args=[cancelled.pk])}"><i class="bi bi-person-check"' not in detail
    )
